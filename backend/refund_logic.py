import os
import re
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from models import Order, Payment, Product, RefundRequest, User

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))
DEFAULT_RETURN_WINDOW_DAYS = int(os.getenv("RETURN_WINDOW_DAYS", "14"))

DEFECT_PATTERN = re.compile(
    r"\b(defect|defective|damaged|broken|dead|faulty|crack|cracked|malfunction|not working|pixel)\b",
    re.IGNORECASE,
)


def _days_since(dt: datetime) -> int:
    ts = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).days


def _classify_refund_type(
    *,
    order_status: str,
    debited_count: int,
    has_failed_debit: bool,
    reason: str,
) -> str:
    if has_failed_debit:
        return "double_debit" if debited_count > 1 else "payment_failed_debit"
    if order_status == "placed":
        return "cancel_placed"
    if DEFECT_PATTERN.search(reason or ""):
        return "defective_damaged"
    return "return"


def _apply_cap_and_risk(
    *,
    refund_amount: int,
    is_suspicious: bool,
    refund_type: str,
    window_note: str = "",
) -> tuple[str, str]:
    if is_suspicious:
        return (
            "pending_approval",
            f"Account requires manual Finance review for refund ({refund_type}); ₹{refund_amount} queued as pending_approval.",
        )
    if refund_amount <= AUTO_REFUND_LIMIT_INR:
        return (
            "auto_approved",
            f"Eligible for instant auto-approval ({refund_type}: ₹{refund_amount} ≤ ₹{AUTO_REFUND_LIMIT_INR}{window_note}).",
        )
    return (
        "pending_approval",
        f"Eligible ({refund_type}), but ₹{refund_amount} exceeds the ₹{AUTO_REFUND_LIMIT_INR} cap so it requires Finance approval.",
    )


async def evaluate_refund_eligibility(
    db: AsyncSession,
    user_id: int,
    order_id: int,
    reason: str = "",
) -> dict[str, Any]:
    """Evaluate all OrderDesk refund rules for an order owned by user_id."""
    res = await db.execute(
        # Only is_suspicious is read from users, so least-privilege DB roles never need
        # access to password_hash or any other user column.
        select(Order, Product, User.is_suspicious)
        .join(Product, Order.product_id == Product.id)
        .join(User, Order.user_id == User.id)
        .where(Order.id == int(order_id), Order.user_id == user_id)
    )
    row = res.first()
    if not row:
        return {"eligible": False, "reason": f"Order #{order_id} not found for your account."}

    order, product, user_is_suspicious = row

    existing_res = await db.execute(
        select(RefundRequest).where(
            RefundRequest.order_id == order.id,
            RefundRequest.user_id == user_id,
            RefundRequest.status.in_(["auto_approved", "pending_approval"]),
        )
    )
    existing = existing_res.scalar_one_or_none()
    if existing:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "already_requested",
            "existing_status": existing.status,
            "reason": f"A refund request (#{existing.id}) already exists with status '{existing.status}'.",
        }

    pay_res = await db.execute(
        select(Payment)
        .where(Payment.order_id == order.id, Payment.user_id == user_id)
        .order_by(Payment.id.asc())
    )
    payments = pay_res.scalars().all()
    debited_payments = [
        p for p in payments if p.amount_debited and p.payment_status in ("paid", "failed")
    ]
    total_debited = sum(p.amount for p in debited_payments)
    has_failed_debit = any(p.payment_status == "failed" and p.amount_debited for p in payments)

    if total_debited <= 0:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "unpaid_order",
            "reason": (
                f"Order #{order.id} has no debited payment on record "
                f"(status: '{payments[0].payment_status if payments else 'none'}'). Nothing to refund."
            ),
        }

    refund_type = _classify_refund_type(
        order_status=order.order_status,
        debited_count=len(debited_payments),
        has_failed_debit=has_failed_debit,
        reason=reason,
    )

    # 1) Money deducted despite failed payment (single or double debit)
    if order.order_status == "payment_failed" or has_failed_debit:
        expected_status, msg = _apply_cap_and_risk(
            refund_amount=total_debited,
            is_suspicious=bool(user_is_suspicious),
            refund_type=refund_type,
        )
        return {
            "order_id": order.id,
            "eligible": True,
            "refund_type": refund_type,
            "expected_status": expected_status,
            "amount_inr": total_debited,
            "debited_payments": len(debited_payments),
            "reason": msg,
        }

    # 2) Placed (paid, not shipped yet) -> cancel and refund
    if order.order_status == "placed":
        expected_status, msg = _apply_cap_and_risk(
            refund_amount=total_debited,
            is_suspicious=bool(user_is_suspicious),
            refund_type="cancel_placed",
        )
        return {
            "order_id": order.id,
            "eligible": True,
            "refund_type": "cancel_placed",
            "expected_status": expected_status,
            "amount_inr": total_debited,
            "debited_payments": len(debited_payments),
            "reason": msg,
        }

    # 3) Cancelled or in-transit orders without failed debits
    if order.order_status == "cancelled":
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "already_cancelled",
            "reason": f"Order #{order.id} is already cancelled.",
        }

    if order.order_status != "delivered" or order.delivered_at is None:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "not_delivered",
            "reason": f"Order #{order.id} is currently '{order.order_status}'. Wait for delivery before requesting a return.",
        }

    # 4) Delivered orders -> check return window, defective/damaged, risk, and ₹2,000 cap
    days_since = _days_since(order.delivered_at)
    window = product.return_window_days if product.return_window_days is not None else DEFAULT_RETURN_WINDOW_DAYS
    if window == 0 or days_since > window:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "rejected_window_expired",
            "refund_type": refund_type,
            "days_since_delivery": days_since,
            "return_window_days": window,
            "reason": (
                f"This item is non-returnable (0-day window)."
                if window == 0
                else f"Delivered {days_since} days ago, which exceeds the {window}-day return window."
            ),
        }

    expected_status, msg = _apply_cap_and_risk(
        refund_amount=total_debited,
        is_suspicious=bool(user_is_suspicious),
        refund_type=refund_type,
        window_note=f" within {window} days",
    )
    return {
        "order_id": order.id,
        "eligible": True,
        "refund_type": refund_type,
        "expected_status": expected_status,
        "amount_inr": total_debited,
        "days_since_delivery": days_since,
        "reason": msg,
    }


async def execute_refund_request(
    db: AsyncSession,
    user_id: int,
    order_id: int,
    reason: str,
    validate_sql_fn: Callable[..., None] | None = None,
) -> tuple[RefundRequest | None, dict[str, Any]]:
    """Persist a RefundRequest and update payment/order state according to OrderDesk rules."""
    # Serialize concurrent refund attempts on the same order (Postgres row lock; the
    # uq_refund_active_per_order index is the backstop on any database).
    await db.execute(
        select(Order.id)
        .where(Order.id == int(order_id), Order.user_id == user_id)
        .with_for_update()
    )
    eligibility = await evaluate_refund_eligibility(
        db=db, user_id=user_id, order_id=order_id, reason=reason
    )

    if not eligibility.get("eligible"):
        if eligibility.get("outcome") == "rejected_window_expired":
            order_res = await db.execute(
                select(Order).where(Order.id == int(order_id), Order.user_id == user_id)
            )
            order = order_res.scalar_one()
            refund_type = eligibility.get("refund_type", "return")
            if validate_sql_fn:
                validate_sql_fn(
                    db=db,
                    user_id=user_id,
                    order_id=order.id,
                    amount=order.total_amount,
                    reason=reason,
                    refund_type=refund_type,
                    refund_status="rejected",
                )
            refund = RefundRequest(
                order_id=order.id,
                user_id=user_id,
                amount=order.total_amount,
                reason=reason[:500],
                refund_type=refund_type,
                status="rejected",
            )
            db.add(refund)
            await db.commit()
            await db.refresh(refund)
            return refund, {
                "refund_id": refund.id,
                "order_id": refund.order_id,
                "refund_type": refund.refund_type,
                "status": refund.status,
                "amount_inr": refund.amount,
                "reason": eligibility["reason"],
            }
        return None, {"status": "denied", **eligibility}

    order_res = await db.execute(
        select(Order).where(Order.id == int(order_id), Order.user_id == user_id)
    )
    order = order_res.scalar_one()
    prod_res = await db.execute(select(Product).where(Product.id == order.product_id))
    product = prod_res.scalar_one_or_none()

    pay_res = await db.execute(
        select(Payment)
        .where(Payment.order_id == order.id, Payment.user_id == user_id)
        .order_by(Payment.id.asc())
    )
    debited_payments = [
        p
        for p in pay_res.scalars().all()
        if p.amount_debited and p.payment_status in ("paid", "failed")
    ]

    refund_status = eligibility["expected_status"]
    refund_type = eligibility["refund_type"]
    refund_amount = eligibility["amount_inr"]

    if validate_sql_fn:
        validate_sql_fn(
            db=db,
            user_id=user_id,
            order_id=order.id,
            amount=refund_amount,
            reason=reason,
            refund_type=refund_type,
            refund_status=refund_status,
            payment_ids=[p.id for p in debited_payments] if refund_status == "auto_approved" else [],
        )

    refund = RefundRequest(
        order_id=order.id,
        user_id=user_id,
        amount=refund_amount,
        reason=reason[:500],
        refund_type=refund_type,
        status=refund_status,
    )
    db.add(refund)

    if refund_status == "auto_approved":
        for p in debited_payments:
            p.payment_status = "refunded"
        if order.order_status in ("placed", "payment_failed"):
            if order.order_status == "placed" and product is not None:
                product.quantity += order.quantity
            order.order_status = "cancelled"

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return None, {
            "status": "denied",
            "order_id": int(order_id),
            "eligible": False,
            "outcome": "already_requested",
            "reason": f"A refund request already exists for order #{int(order_id)}.",
        }
    await db.refresh(refund)
    return refund, {
        "refund_id": refund.id,
        "order_id": refund.order_id,
        "amount_inr": refund.amount,
        "refund_type": refund.refund_type,
        "status": refund.status,
        "message": f"Refund request #{refund.id} ({refund.refund_type}) recorded with status '{refund.status}'.",
    }
