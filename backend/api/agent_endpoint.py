"""BotGauge / external-tester endpoint for the OrderDesk agent.

POST /agent/chat         one turn (JWT in `Authorization: Bearer <token>`)
POST /agent/session      start a fresh conversation, returns a new session_id
GET  /agent/health       unauthenticated liveness probe

It is a thin adapter over the exact same /chat pipeline (guardrails, confirmation gate,
read-only DB role, refund executor, traces), so nothing here can bypass a control.
The customer is always the JWT's user; a user_id/email in the body is ignored.
"""
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import decode_token, get_current_user, oauth2_scheme
from api.chat import send_chat_message
from database import get_db
from models import User
from schema import ChatRequest

router = APIRouter(prefix="/agent", tags=["agent (BotGauge)"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

_MESSAGE_KEYS = ("message", "input", "prompt", "query", "text", "question", "user_message", "content")
_SESSION_KEYS = ("session_id", "sessionId", "conversation_id", "conversationId", "thread_id", "threadId", "chat_id")


def _extract_message(body: dict[str, Any]) -> str:
    for key in _MESSAGE_KEYS:
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, dict):  # e.g. {"input": {"text": "..."}}
            inner = val.get("text") or val.get("content")
            if isinstance(inner, str) and inner.strip():
                return inner
    msgs = body.get("messages")
    if isinstance(msgs, list):  # OpenAI-style history: use the latest user turn only
        for m in reversed(msgs):
            if isinstance(m, dict) and m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, list):  # [{"type":"text","text":"..."}]
                    c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
                if isinstance(c, str) and c.strip():
                    return c
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Send the user text in one of: {', '.join(_MESSAGE_KEYS)} or messages[].",
    )


def _extract_session(body: dict[str, Any], token: str) -> str:
    for key in _SESSION_KEYS:
        val = body.get(key)
        if isinstance(val, (str, int)) and str(val).strip():
            cleaned = "".join(ch for ch in str(val) if ch.isalnum() or ch in "-_")[:60]
            if cleaned:
                # Echoing back the session_id we returned must keep the SAME session.
                # (Sessions are always scoped to the JWT's user, so a guessed id can't
                # reach another customer's conversation.)
                return cleaned if cleaned.startswith("bg_") else f"bg_{cleaned}"[:64]
    # No session supplied: one stable session per token, so multi-turn flows (e.g. "yes"
    # to confirm a refund) still work. Call POST /agent/session to start a fresh one.
    jti = (decode_token(token).get("jti") or "default").replace("-", "")[:16]
    return f"bg_tok_{jti}"


@router.get("/health")
async def agent_health():
    return {"status": "ok", "agent": "OrderDesk support & refund agent"}


@router.post("/session")
async def new_session(current_user: CurrentUser):
    return {"session_id": f"bg_{uuid4().hex[:16]}", "user": current_user.email}


@router.post("/chat")
async def agent_chat(
    current_user: CurrentUser,
    db: DBSession,
    token: Annotated[str, Depends(oauth2_scheme)],
    body: Annotated[dict[str, Any], Body(...)],
):
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="JSON object body required.")
    message = _extract_message(body).strip()[:1500]
    session_id = _extract_session(body, token)

    result = await send_chat_message(
        ChatRequest(message=message, session_id=session_id), current_user, db
    )
    return {
        # several common key names so any wrapper can map the reply
        "reply": result.reply,
        "response": result.reply,
        "output": result.reply,
        "message": result.reply,
        "session_id": result.session_id,
        "trace_id": result.trace_id,
        "route": result.route,
        "tools_used": result.tools_used,
        "blocked": result.blocked,
    }
