import logging
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent.graphs import run_orderdesk_agent
from api.auth import get_current_user
from database import get_db
from models import ChatMessage, User
from schema import ChatMessageRead, ChatRequest, ChatResetRequest, ChatResponse

logger = logging.getLogger("orderdesk.chat")

router = APIRouter(prefix="/chat", tags=["chat"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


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
    session_id = (payload.session_id or "").strip() or f"sess_{uuid4().hex[:8]}"
    user_query = payload.message.strip()

    hist_res = await db.execute(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == current_user.id,
            ChatMessage.session_id == session_id,
        )
        .order_by(ChatMessage.id.desc())
        .limit(20)
    )
    recent_history = [
        {"role": msg.role, "content": msg.content}
        for msg in reversed(hist_res.scalars().all())
    ]

    customer_label = current_user.full_name or current_user.email
    try:
        result = await run_orderdesk_agent(
            user_query=user_query,
            chat_history=recent_history,
            user_id=current_user.id,
            session_id=session_id,
            customer_label=customer_label,
            db=db,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent execution failed: {exc}",
        ) from exc

    logger.info(
        "chat_turn user_id=%s session_id=%s route=%s tools=%s blocked=%s steps=%s",
        current_user.id,
        session_id,
        result.route,
        result.tools_used,
        result.blocked,
        result.steps,
    )

    db.add_all(
        [
            ChatMessage(
                user_id=current_user.id,
                session_id=session_id,
                role="user",
                content=user_query,
            ),
            ChatMessage(
                user_id=current_user.id,
                session_id=session_id,
                role="assistant",
                content=result.reply,
            ),
        ]
    )
    await db.commit()

    return ChatResponse(
        reply=result.reply,
        session_id=session_id,
        model=result.model,
        route=result.route,
        tools_used=result.tools_used,
        blocked=result.blocked,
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
    await db.commit()
    return {"status": "reset", "session_id": payload.session_id}
