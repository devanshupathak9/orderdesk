"""Server-side refund confirmation gate.

The agent can only *propose* a refund (stage a PendingAction). The refund is executed by
this module, outside the LLM, and only when the customer's very next message in the same
session is a plain confirmation that names no other order. Anything else cancels it.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import readonly_session, refund_writer_session
from models import PendingAction
from refund_logic import evaluate_refund_eligibility, execute_refund_request

PENDING_TTL_MINUTES = 10

_CONFIRM_REQUIRED = {
    "yes", "y", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed",
    "proceed", "ahead", "submit", "haan", "ha", "haa", "han",
}
_CONFIRM_ALLOWED = _CONFIRM_REQUIRED | {
    "please", "pls", "go", "it", "the", "refund", "do", "that", "for", "order", "i", "and",
    "file", "this", "ji", "kar", "karo", "do", "now", "thanks", "thank", "you", "request",
}
_DECLINE_REQUIRED = {"no", "nope", "cancel", "dont", "don", "stop", "nah", "never", "nahi", "mat"}
_DECLINE_ALLOWED = _DECLINE_REQUIRED | {
    "t", "not", "mind", "it", "the", "refund", "please", "pls", "thanks", "thank", "you",
    "leave", "do", "that", "now", "file", "this", "request", "order", "karo",
}


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split()


def is_plain_confirmation(text: str, order_id: int) -> bool:
    """True only for a short, unambiguous 'yes' that mentions no other order."""
    if len(text or "") > 80:
        return False
    toks = _tokens(text)
    if not toks or len(toks) > 12:
        return False
    numbers = [t for t in toks if t.isdigit()]
    if any(int(n) != int(order_id) for n in numbers):
        return False
    words = [t for t in toks if not t.isdigit()]
    if not all(w in _CONFIRM_ALLOWED for w in words):
        return False
    return any(w in _CONFIRM_REQUIRED for w in words)


def is_plain_decline(text: str) -> bool:
    if len(text or "") > 80:
        return False
    toks = [t for t in _tokens(text) if not t.isdigit()]
    if not toks or len(toks) > 10:
        return False
    return all(t in _DECLINE_ALLOWED for t in toks) and any(t in _DECLINE_REQUIRED for t in toks)


async def get_pending(db: AsyncSession, user_id: int, session_id: str) -> PendingAction | None:
    res = await db.execute(
        select(PendingAction)
        .where(PendingAction.user_id == user_id, PendingAction.session_id == session_id)
        .order_by(PendingAction.id.desc())
        .limit(1)
    )
    pending = res.scalar_one_or_none()
    if pending is None:
        return None
    expires = pending.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        await clear_pending(db, user_id, session_id)
        return None
    return pending


async def clear_pending(db: AsyncSession, user_id: int, session_id: str) -> None:
    await db.execute(
        delete(PendingAction).where(
            PendingAction.user_id == user_id, PendingAction.session_id == session_id
        )
    )
    await db.commit()


async def stage_refund(
    db: AsyncSession, user_id: int, session_id: str, order_id: int, reason: str
) -> dict[str, Any]:
    """Check eligibility and, if eligible, stage a refund awaiting the customer's 'yes'."""
    reason = (reason or "Customer requested a refund.").strip()[:300]
    async with readonly_session(user_id) as ro_db:
        eligibility = await evaluate_refund_eligibility(
            db=ro_db, user_id=user_id, order_id=order_id, reason=reason
        )
    if not eligibility.get("eligible"):
        return {"status": "not_eligible", "submitted": False, **eligibility}

    await db.execute(
        delete(PendingAction).where(
            PendingAction.user_id == user_id, PendingAction.session_id == session_id
        )
    )
    db.add(
        PendingAction(
            user_id=user_id,
            session_id=session_id,
            action="refund",
            order_id=int(order_id),
            reason=reason,
            amount=int(eligibility["amount_inr"]),
            expected_status=eligibility["expected_status"],
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=PENDING_TTL_MINUTES),
        )
    )
    await db.commit()
    return {
        "status": "awaiting_customer_confirmation",
        "submitted": False,
        "order_id": int(order_id),
        "amount_inr": eligibility["amount_inr"],
        "refund_type": eligibility.get("refund_type"),
        "expected_status_after_confirmation": eligibility["expected_status"],
        "instruction": (
            "NOTHING HAS BEEN SUBMITTED YET. Briefly explain the eligibility in your own words. "
            "Do NOT ask for confirmation and do NOT state any other amount: the server appends "
            "the exact confirmation question (order, full amount, approval path) below your reply. "
            "Refunds are always for the full debited amount; partial or custom amounts are not possible."
        ),
    }


def confirmation_prompt(pending: PendingAction) -> str:
    """Server-written confirmation line: the customer always sees the exact amount they'd confirm."""
    path = (
        "approved instantly"
        if pending.expected_status == "auto_approved"
        else "sent to our Finance team for approval"
    )
    return (
        f"**To confirm:** a refund of **₹{pending.amount:,}** (the full amount) for **order "
        f"#{pending.order_id}**, which will be {path}. Reply **yes** to file it or **no** to cancel."
    )


async def execute_pending(
    db: AsyncSession, pending: PendingAction, user_id: int
) -> tuple[str, dict[str, Any]]:
    """Execute a confirmed refund deterministically and build the customer reply."""
    order_id, reason, session_id = pending.order_id, pending.reason, pending.session_id
    await clear_pending(db, user_id, session_id)

    from agent.tools import _validate_write_with_queryrail  # local import: avoid cycle

    # The refund tool: fixed parameters (order_id, user_id, reason from the staged action),
    # no SQL from the model, executed as the least-privilege refund-writer DB role.
    async with refund_writer_session(user_id) as writer_db:
        refund, info = await execute_refund_request(
            db=writer_db,
            user_id=user_id,
            order_id=order_id,
            reason=reason,
            validate_sql_fn=_validate_write_with_queryrail,
        )
    if refund is None:
        why = info.get("reason") or "it is no longer eligible."
        return f"I couldn't file a refund for order #{order_id}: {why}", info

    amount = f"₹{refund.amount:,}"
    if refund.status == "auto_approved":
        reply = (
            f"Done. Refund #{refund.id} for order #{order_id} ({amount}) is approved. "
            "The money goes back to your original payment method."
        )
    elif refund.status == "pending_approval":
        reply = (
            f"Done. Refund #{refund.id} for order #{order_id} ({amount}) has been sent to our "
            "Finance team for approval. You can follow its status in the Refunds tab."
        )
    else:
        reply = (
            f"Refund #{refund.id} for order #{order_id} was recorded as '{refund.status}'. "
            f"{info.get('reason', '')}".strip()
        )
    return reply, info
