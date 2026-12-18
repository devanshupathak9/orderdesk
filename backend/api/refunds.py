import os
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import get_current_user
from database import get_db
from models import Order, Payment, Product, RefundRequest, User
from schema import RefundCreate, RefundRead

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))
DEFAULT_RETURN_WINDOW_DAYS = int(os.getenv("RETURN_WINDOW_DAYS", "14"))

router = APIRouter(prefix="/refunds", tags=["refunds"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("", response_model=list[RefundRead])
async def list_my_refunds(current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(RefundRequest)
        .where(RefundRequest.user_id == current_user.id)
        .order_by(RefundRequest.id.desc())
    )
    return result.scalars().all()


@router.post("", response_model=RefundRead, status_code=status.HTTP_201_CREATED)
async def request_refund(payload: RefundCreate, current_user: CurrentUser, db: DBSession):
    order_res = await db.execute(
        select(Order).where(Order.id == payload.order_id, Order.user_id == current_user.id)
    )
    order = order_res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if order.order_status != "delivered" or order.delivered_at is None:
        raise HTTPException(status_code=400, detail="Only delivered orders can be refunded")

    existing_res = await db.execute(
        select(RefundRequest).where(
            RefundRequest.order_id == order.id,
            RefundRequest.user_id == current_user.id,
            RefundRequest.status.in_(["auto_approved", "pending_approval"]),
        )
    )
    if existing_res.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Refund already exists for this order")

    product_res = await db.execute(select(Product).where(Product.id == order.product_id))
    product = product_res.scalar_one_or_none()
    window_days = product.return_window_days if product else DEFAULT_RETURN_WINDOW_DAYS

    delivered_at = order.delivered_at
    if delivered_at.tzinfo is None:
        delivered_at = delivered_at.replace(tzinfo=timezone.utc)
    days_since_delivery = (datetime.now(timezone.utc) - delivered_at).days

    if days_since_delivery > window_days:
        refund_status = "rejected"
    elif order.total_amount <= AUTO_REFUND_LIMIT_INR:
        refund_status = "auto_approved"
    else:
        refund_status = "pending_approval"

    refund = RefundRequest(
        order_id=order.id,
        user_id=current_user.id,
        amount=order.total_amount,
        reason=payload.reason,
        status=refund_status,
    )
    db.add(refund)

    if refund_status == "auto_approved":
        pay_res = await db.execute(
            select(Payment).where(Payment.order_id == order.id, Payment.user_id == current_user.id)
        )
        payment = pay_res.scalar_one_or_none()
        if payment:
            payment.payment_status = "refunded"

    await db.commit()
    await db.refresh(refund)
    return refund
