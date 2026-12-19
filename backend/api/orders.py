from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import get_current_user
from database import get_db
from models import Order, Payment, Product, User
from schema import OrderCreate, OrderRead, PaymentRead

router = APIRouter(prefix="/orders", tags=["orders"])
DBSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("", response_model=list[OrderRead])
async def list_my_orders(current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(Order).where(Order.user_id == current_user.id).order_by(Order.id.desc())
    )
    return result.scalars().all()


@router.get("/{order_id}", response_model=OrderRead)
async def get_my_order(order_id: int, current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(Order).where(Order.id == order_id, Order.user_id == current_user.id)
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.get("/{order_id}/payment", response_model=PaymentRead)
async def get_my_order_payment(order_id: int, current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(Payment)
        .where(Payment.order_id == order_id, Payment.user_id == current_user.id)
        .order_by(Payment.id.desc())
        .limit(1)
    )
    payment = result.scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@router.get("/{order_id}/payments", response_model=list[PaymentRead])
async def list_my_order_payments(order_id: int, current_user: CurrentUser, db: DBSession):
    result = await db.execute(
        select(Payment)
        .where(Payment.order_id == order_id, Payment.user_id == current_user.id)
        .order_by(Payment.id.asc())
    )
    return result.scalars().all()


@router.post("", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(payload: OrderCreate, current_user: CurrentUser, db: DBSession):
    res = await db.execute(select(Product).where(Product.id == payload.product_id))
    product = res.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    if product.quantity < payload.quantity:
        raise HTTPException(status_code=400, detail="Insufficient product stock")

    # Always compute total_amount on the server from Product.price
    total_amount = product.price * payload.quantity
    product.quantity -= payload.quantity

    order = Order(
        user_id=current_user.id,
        product_id=product.id,
        quantity=payload.quantity,
        total_amount=total_amount,
        order_status="placed",
    )
    db.add(order)
    await db.flush()

    payment = Payment(
        order_id=order.id,
        user_id=current_user.id,
        amount=total_amount,
        payment_method=payload.payment_method,
        payment_status="paid" if payload.payment_method != "cod" else "pending",
        amount_debited=(payload.payment_method != "cod"),
        transaction_ref=f"TXN-{order.id}-{uuid4().hex[:8].upper()}",
    )
    db.add(payment)
    await db.commit()
    await db.refresh(order)
    return order
