import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models import AgentTrace, User

router = APIRouter(prefix="/traces", tags=["traces"])
DBSession = Annotated[AsyncSession, Depends(get_db)]


def _ensure_enabled() -> None:
    enabled = os.getenv("ENABLE_TRACES_EXPLORER", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Trace explorer is disabled (ENABLE_TRACES_EXPLORER=false).",
        )


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


def _summary(t: AgentTrace, email: str | None) -> dict:
    return {
        "trace_id": t.trace_id,
        "user_id": t.user_id,
        "user_email": email,
        "session_id": t.session_id,
        "user_message": t.user_message,
        "route": t.route,
        "blocked": t.blocked,
        "block_category": t.block_category,
        "tools_used": t.tools_used or [],
        "step_count": len(t.steps or []),
        "latency_ms": t.latency_ms,
        "model": t.model,
        "error": t.error,
        "created_at": _iso(t.created_at),
    }


@router.get("")
async def list_traces(
    db: DBSession,
    limit: int = Query(100, ge=1, le=500),
    user_id: int | None = None,
    blocked: bool | None = None,
    route: str | None = Query(None, max_length=32),
):
    """Public audit view: every agent run with its route, guardrail verdict and tools."""
    _ensure_enabled()
    stmt = select(AgentTrace, User.email).join(User, User.id == AgentTrace.user_id)
    if user_id is not None:
        stmt = stmt.where(AgentTrace.user_id == user_id)
    if blocked is not None:
        stmt = stmt.where(AgentTrace.blocked == blocked)
    if route:
        stmt = stmt.where(AgentTrace.route == route)
    rows = (await db.execute(stmt.order_by(AgentTrace.id.desc()).limit(limit))).all()

    totals = (
        await db.execute(
            select(
                func.count(AgentTrace.id),
                func.sum(case((AgentTrace.blocked.is_(True), 1), else_=0)),
                func.avg(AgentTrace.latency_ms),
            )
        )
    ).one()
    return {
        "stats": {
            "total_runs": int(totals[0] or 0),
            "blocked_runs": int(totals[1] or 0),
            "avg_latency_ms": int(totals[2] or 0),
        },
        "traces": [_summary(t, email) for t, email in rows],
    }


@router.get("/{trace_id}")
async def get_trace(trace_id: str, db: DBSession):
    _ensure_enabled()
    row = (
        await db.execute(
            select(AgentTrace, User.email)
            .join(User, User.id == AgentTrace.user_id)
            .where(AgentTrace.trace_id == trace_id)
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Trace not found")
    trace, email = row
    return {**_summary(trace, email), "steps": trace.steps or [], "final_reply": trace.final_reply}
