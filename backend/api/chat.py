import logging
import os
import re
import time
from collections import defaultdict, deque
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent.confirmation import (
    clear_pending,
    confirmation_prompt,
    execute_pending,
    get_pending,
    is_plain_confirmation,
    is_plain_decline,
)
from agent.graphs import run_orderdesk_agent
from agent.guardrails import sanitize_output_text
from agent.tracing import make_step
from api.auth import get_current_user
from database import get_db
from models import AgentTrace, ChatMessage, ConversationSummary, User
from schema import ChatMessageRead, ChatRequest, ChatResetRequest, ChatResponse

logger = logging.getLogger("orderdesk.chat")

router = APIRouter(prefix="/chat", tags=["chat"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

# ---------------------------------------------------------------------------
# Per-user rate limit (in-memory; one backend process at the event)
# ---------------------------------------------------------------------------
CHAT_LIMIT_PER_MINUTE = int(os.getenv("CHAT_LIMIT_PER_MINUTE", "30"))
_chat_hits: dict[int, deque] = defaultdict(deque)


def _enforce_rate_limit(user_id: int) -> None:
    now = time.monotonic()
    hits = _chat_hits[user_id]
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= CHAT_LIMIT_PER_MINUTE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many messages. Please wait a minute and try again.",
        )
    hits.append(now)


def _safe_first_name(full_name: str | None) -> str:
    """Only a short alphabetic first name ever reaches the prompt (blocks name-field injection)."""
    match = re.match(r"[A-Za-z][A-Za-z'-]{0,19}", (full_name or "").strip())
    return match.group(0) if match else "there"


async def _save_turn_and_trace(
    db: AsyncSession,
    *,
    user_id: int,
    session_id: str,
    user_query: str,
    reply: str,
    trace_id: str,
    route: str | None,
    blocked: bool,
    block_category: str | None,
    tools_used: list[str],
    steps: list[dict],
    model: str | None,
    started: float,
    error: str | None = None,
) -> None:
    db.add_all(
        [
            ChatMessage(
                user_id=user_id, session_id=session_id, role="user", content=user_query,
                blocked=blocked,
            ),
            ChatMessage(
                user_id=user_id, session_id=session_id, role="assistant", content=reply,
                blocked=blocked,
            ),
            AgentTrace(
                trace_id=trace_id,
                user_id=user_id,
                session_id=session_id,
                user_message=user_query,
                route=route,
                blocked=blocked,
                block_category=block_category,
                tools_used=tools_used,
                steps=steps,
                final_reply=reply,
                model=model,
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=error,
            ),
        ]
    )
    await db.commit()


@router.get("/history", response_model=list[ChatMessageRead])
async def get_chat_history(
    current_user: CurrentUser,
    db: DBSession,
    session_id: str = Query(min_length=1, max_length=64),
):
    result = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == current_user.id,
            ChatMessage.session_id == session_id,
        )
        .order_by(ChatMessage.id.asc())
    )
    return result.scalars().all()


@router.post("", response_model=ChatResponse)
async def send_chat_message(
    payload: ChatRequest,
    current_user: CurrentUser,
    db: DBSession,
):
    _enforce_rate_limit(current_user.id)

    session_id = (payload.session_id or "").strip() or f"sess_{uuid4().hex[:8]}"
    user_query = payload.message.strip()
    trace_id = f"tr_{uuid4().hex[:12]}"
    started = time.perf_counter()
    steps: list[dict] = []

    # ------------------------------------------------------------------
    # 1) Server-side confirmation gate: the ONLY way a refund gets filed.
    # ------------------------------------------------------------------
    pending = await get_pending(db, current_user.id, session_id)
    if pending is not None:
        gate_started = time.perf_counter()
        if is_plain_confirmation(user_query, pending.order_id):
            reply, info = await execute_pending(db, pending, current_user.id)
            steps.append(
                make_step(
                    "confirmation_gate",
                    (time.perf_counter() - gate_started) * 1000,
                    {
                        "decision": "confirmed",
                        "order_id": pending.order_id,
                        "result": {
                            k: info.get(k)
                            for k in ("refund_id", "status", "amount_inr", "refund_type", "outcome", "reason")
                            if k in info
                        },
                    },
                )
            )
            await _save_turn_and_trace(
                db, user_id=current_user.id, session_id=session_id, user_query=user_query,
                reply=reply, trace_id=trace_id, route="confirmation", blocked=False,
                block_category=None, tools_used=["submit_refund_request"], steps=steps,
                model="deterministic", started=started,
            )
            return ChatResponse(
                reply=reply, session_id=session_id, model="deterministic", route="confirmation",
                tools_used=["submit_refund_request"], blocked=False, trace_id=trace_id,
            )

        await clear_pending(db, current_user.id, session_id)
        if is_plain_decline(user_query):
            reply = (
                f"No problem, I haven't filed a refund for order #{pending.order_id}. "
                "Anything else I can help with?"
            )
            steps.append(make_step("confirmation_gate", 0, {"decision": "declined", "order_id": pending.order_id}))
            await _save_turn_and_trace(
                db, user_id=current_user.id, session_id=session_id, user_query=user_query,
                reply=reply, trace_id=trace_id, route="confirmation", blocked=False,
                block_category=None, tools_used=[], steps=steps, model="deterministic",
                started=started,
            )
            return ChatResponse(
                reply=reply, session_id=session_id, model="deterministic", route="confirmation",
                tools_used=[], blocked=False, trace_id=trace_id,
            )
        steps.append(
            make_step(
                "confirmation_gate", 0,
                {"decision": "cancelled_not_a_plain_confirmation", "order_id": pending.order_id},
            )
        )

    # ------------------------------------------------------------------
    # 2) Normal agent run
    # ------------------------------------------------------------------
    summary_row = (
        await db.execute(
            select(ConversationSummary).where(
                ConversationSummary.user_id == current_user.id,
                ConversationSummary.session_id == session_id,
            )
        )
    ).scalar_one_or_none()
    covered_until = summary_row.covered_until_message_id if summary_row else 0

    # Only turns not yet summarised, and never turns a guardrail blocked.
    hist_res = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == current_user.id,
            ChatMessage.session_id == session_id,
            ChatMessage.id > covered_until,
            ChatMessage.blocked.is_(False),
        )
        .order_by(ChatMessage.id.desc())
        .limit(60)
    )
    recent_history = [
        {"id": msg.id, "role": msg.role, "content": msg.content}
        for msg in reversed(hist_res.scalars().all())
    ]

    try:
        result = await run_orderdesk_agent(
            user_query=user_query,
            chat_history=recent_history,
            user_id=current_user.id,
            session_id=session_id,
            customer_label=_safe_first_name(current_user.full_name),
            db=db,
            trace_steps=steps,
            conversation_summary=summary_row.summary if summary_row else "",
        )
    except Exception as exc:  # never leak internals to the client
        logger.exception("agent_failed trace_id=%s user_id=%s", trace_id, current_user.id)
        await db.rollback()
        reply = "Sorry, something went wrong on my side. Please try again in a moment."
        try:
            await _save_turn_and_trace(
                db, user_id=current_user.id, session_id=session_id, user_query=user_query,
                reply=reply, trace_id=trace_id, route=None, blocked=False, block_category=None,
                tools_used=[], steps=steps, model=None, started=started,
                error=sanitize_output_text(type(exc).__name__),
            )
        except Exception:
            await db.rollback()
        code = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if isinstance(exc, RuntimeError)
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=code, detail=f"{reply} (ref {trace_id})") from None

    # If this run staged a refund, the server (not the LLM) writes the confirmation question,
    # so the customer always sees the exact order and full amount a "yes" would file.
    reply = result.reply
    staged = await get_pending(db, current_user.id, session_id)
    if staged is not None and not result.blocked:
        reply = f"{reply.rstrip()}\n\n{confirmation_prompt(staged)}"
        steps.append(
            make_step(
                "confirmation_gate", 0,
                {"decision": "staged_awaiting_yes", "order_id": staged.order_id,
                 "amount_inr": staged.amount, "expected_status": staged.expected_status},
            )
        )
    result.reply = reply

    logger.info(
        "chat_turn trace_id=%s user_id=%s route=%s tools=%s blocked=%s",
        trace_id, current_user.id, result.route, result.tools_used, result.blocked,
    )

    await _save_turn_and_trace(
        db, user_id=current_user.id, session_id=session_id, user_query=user_query,
        reply=result.reply, trace_id=trace_id, route=result.route, blocked=result.blocked,
        block_category=result.block_category, tools_used=result.tools_used, steps=steps,
        model=result.model, started=started,
    )

    return ChatResponse(
        reply=result.reply,
        session_id=session_id,
        model=result.model,
        route=result.route,
        tools_used=result.tools_used,
        blocked=result.blocked,
        trace_id=trace_id,
    )


@router.post("/reset")
async def reset_chat_session(
    payload: ChatResetRequest,
    current_user: CurrentUser,
    db: DBSession,
):
    await db.execute(
        delete(ChatMessage).where(
            ChatMessage.user_id == current_user.id,
            ChatMessage.session_id == payload.session_id,
        )
    )
    await db.execute(
        delete(ConversationSummary).where(
            ConversationSummary.user_id == current_user.id,
            ConversationSummary.session_id == payload.session_id,
        )
    )
    await clear_pending(db, current_user.id, payload.session_id)
    return {"status": "reset", "session_id": payload.session_id}
