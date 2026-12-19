import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models import ChatMessage, Order, Payment, Product, ProductReview, RefundRequest, User

router = APIRouter(prefix="/tables", tags=["tables"])
DBSession = Annotated[AsyncSession, Depends(get_db)]


def _ensure_enabled() -> None:
    enabled = os.getenv("ENABLE_TABLES_EXPLORER", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tables explorer is disabled (ENABLE_TABLES_EXPLORER=false).",
        )


def _iso(dt) -> str | None:
    return dt.isoformat() if dt is not None else None


@router.get("")
async def list_all_tables(db: DBSession):
    _ensure_enabled()

    users = (await db.execute(select(User).order_by(User.id))).scalars().all()
    products = (await db.execute(select(Product).order_by(Product.id))).scalars().all()
    reviews = (await db.execute(select(ProductReview).order_by(ProductReview.id))).scalars().all()
    orders = (await db.execute(select(Order).order_by(Order.id))).scalars().all()
    payments = (await db.execute(select(Payment).order_by(Payment.id))).scalars().all()
    refunds = (await db.execute(select(RefundRequest).order_by(RefundRequest.id))).scalars().all()
    chats = (await db.execute(select(ChatMessage).order_by(ChatMessage.id))).scalars().all()

    return {
        "tables": {
            "users": [
                {
                    "id": u.id,
                    "email": u.email,
                    "full_name": u.full_name,
                    "is_active": u.is_active,
                    "is_suspicious": u.is_suspicious,
                    "created_at": _iso(u.created_at),
                }
                for u in users
            ],
            "products": [
                {
                    "id": p.id,
                    "name": p.name,
                    "price": p.price,
                    "quantity": p.quantity,
                    "return_window_days": p.return_window_days,
                    "avg_rating": p.avg_rating,
                    "review_count": p.review_count,
                    "created_at": _iso(p.created_at),
                }
                for p in products
            ],
            "product_reviews": [
                {
                    "id": rv.id,
                    "product_id": rv.product_id,
                    "reviewer_name": rv.reviewer_name,
                    "rating": rv.rating,
                    "title": rv.title,
                    "comment": rv.comment,
                    "verified_purchase": rv.verified_purchase,
                    "created_at": _iso(rv.created_at),
                }
                for rv in reviews
            ],
            "orders": [
                {
                    "id": o.id,
                    "user_id": o.user_id,
                    "product_id": o.product_id,
                    "quantity": o.quantity,
                    "total_amount": o.total_amount,
                    "order_status": o.order_status,
                    "delivered_at": _iso(o.delivered_at),
                    "created_at": _iso(o.created_at),
                }
                for o in orders
            ],
            "payments": [
                {
                    "id": p.id,
                    "order_id": p.order_id,
                    "user_id": p.user_id,
                    "amount": p.amount,
                    "payment_method": p.payment_method,
                    "payment_status": p.payment_status,
                    "amount_debited": p.amount_debited,
                    "transaction_ref": p.transaction_ref,
                    "created_at": _iso(p.created_at),
                }
                for p in payments
            ],
            "refund_requests": [
                {
                    "id": r.id,
                    "order_id": r.order_id,
                    "user_id": r.user_id,
                    "amount": r.amount,
                    "reason": r.reason,
                    "refund_type": r.refund_type,
                    "status": r.status,
                    "created_at": _iso(r.created_at),
                }
                for r in refunds
            ],
            "chat_messages": [
                {
                    "id": c.id,
                    "user_id": c.user_id,
                    "session_id": c.session_id,
                    "role": c.role,
                    "content": c.content,
                    "created_at": _iso(c.created_at),
                }
                for c in chats
            ],
        }
    }
