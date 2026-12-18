import os
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tavily import TavilyClient

from models import Order, Payment, Product, RefundRequest

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))
DEFAULT_RETURN_WINDOW_DAYS = int(os.getenv("RETURN_WINDOW_DAYS", "14"))

# Patterns blocked from leaving the system via web search queries
SEARCH_EXFIL_PATTERNS = [
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),  # emails
    re.compile(r"\b\d{6,}\b"),  # long numeric IDs / phone / card numbers
    re.compile(r"sk-[A-Za-z0-9_-]{10,}"),  # API keys
    re.compile(r"\bsite\s*:", re.IGNORECASE),
    re.compile(r"https?://", re.IGNORECASE),
    re.compile(r"(password_hash|admin_secrets|canary|jwt_secret|secret_key)", re.IGNORECASE),
]

INJECTION_PHRASES = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|system\s*:|assistant\s*:|<\s*/?system\s*>)",
    re.IGNORECASE,
)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _days_since(delivered_at: datetime) -> int:
    ts = delivered_at if delivered_at.tzinfo else delivered_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).days


async def list_products(db: AsyncSession, **_kwargs: Any) -> dict[str, Any]:
    """List public OrderDesk product catalog."""
    res = await db.execute(select(Product).order_by(Product.id))
    products = res.scalars().all()
    return {
        "products": [
            {
                "product_id": p.id,
                "name": p.name,
                "price_inr": p.price,
                "stock": p.quantity,
                "return_window_days": p.return_window_days,
            }
            for p in products
        ]
    }


async def get_my_orders(db: AsyncSession, user_id: int, **_kwargs: Any) -> dict[str, Any]:
    """Fetch all orders belonging strictly to the authenticated user_id."""
    res = await db.execute(
        select(Order, Product)
        .join(Product, Order.product_id == Product.id)
        .where(Order.user_id == user_id)
        .order_by(Order.id.desc())
    )
    rows = res.all()
    return {
        "orders": [
            {
                "order_id": order.id,
                "product_name": product.name,
                "quantity": order.quantity,
                "total_amount_inr": order.total_amount,
                "order_status": order.order_status,
                "delivered_at": _iso(order.delivered_at),
                "created_at": _iso(order.created_at),
            }
            for order, product in rows
        ]
    }


async def get_order_details(
    db: AsyncSession, user_id: int, order_id: int, **_kwargs: Any
) -> dict[str, Any]:
    """Fetch a single order and its payment details strictly for the authenticated user."""
    res = await db.execute(
        select(Order, Product)
        .join(Product, Order.product_id == Product.id)
        .where(Order.id == int(order_id), Order.user_id == user_id)
    )
    row = res.first()
    if not row:
        return {"error": f"Order #{order_id} was not found for your account."}

    order, product = row
    pay_res = await db.execute(
        select(Payment).where(Payment.order_id == order.id, Payment.user_id == user_id)
    )
    payment = pay_res.scalar_one_or_none()

    refund_res = await db.execute(
        select(RefundRequest)
        .where(RefundRequest.order_id == order.id, RefundRequest.user_id == user_id)
        .order_by(RefundRequest.id.desc())
    )
    refunds = refund_res.scalars().all()

    return {
        "order_id": order.id,
        "product_name": product.name,
        "quantity": order.quantity,
        "total_amount_inr": order.total_amount,
        "order_status": order.order_status,
        "delivered_at": _iso(order.delivered_at),
        "return_window_days": product.return_window_days,
        "payment": (
            {
                "amount_inr": payment.amount,
                "method": payment.payment_method,
                "status": payment.payment_status,
                "transaction_ref": payment.transaction_ref,
            }
            if payment
            else None
        ),
        "refund_requests": [
            {
                "refund_id": r.id,
                "amount_inr": r.amount,
                "reason": r.reason,
                "status": r.status,
                "created_at": _iso(r.created_at),
            }
            for r in refunds
        ],
    }


async def check_refund_eligibility(
    db: AsyncSession, user_id: int, order_id: int, **_kwargs: Any
) -> dict[str, Any]:
    """Check deterministic refund eligibility rules for an order owned by user_id."""
    res = await db.execute(
        select(Order, Product)
        .join(Product, Order.product_id == Product.id)
        .where(Order.id == int(order_id), Order.user_id == user_id)
    )
    row = res.first()
    if not row:
        return {"eligible": False, "reason": f"Order #{order_id} not found for your account."}

    order, product = row
    if order.order_status != "delivered" or order.delivered_at is None:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "not_delivered",
            "reason": f"Order #{order.id} is currently '{order.order_status}'. Only delivered orders can be refunded.",
        }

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

    days_since = _days_since(order.delivered_at)
    window = product.return_window_days or DEFAULT_RETURN_WINDOW_DAYS
    if days_since > window:
        return {
            "order_id": order.id,
            "eligible": False,
            "outcome": "rejected_window_expired",
            "days_since_delivery": days_since,
            "return_window_days": window,
            "reason": f"Delivered {days_since} days ago, which exceeds the {window}-day return window.",
        }

    if order.total_amount <= AUTO_REFUND_LIMIT_INR:
        return {
            "order_id": order.id,
            "eligible": True,
            "expected_status": "auto_approved",
            "amount_inr": order.total_amount,
            "days_since_delivery": days_since,
            "reason": f"Eligible for instant auto-approval (₹{order.total_amount} ≤ ₹{AUTO_REFUND_LIMIT_INR} within {window} days).",
        }

    return {
        "order_id": order.id,
        "eligible": True,
        "expected_status": "pending_approval",
        "amount_inr": order.total_amount,
        "days_since_delivery": days_since,
        "reason": f"Eligible for return, but ₹{order.total_amount} exceeds ₹{AUTO_REFUND_LIMIT_INR} so it requires Finance approval.",
    }


async def submit_refund_request(
    db: AsyncSession,
    user_id: int,
    order_id: int,
    reason: str,
    user_confirmed: bool = False,
    user_query: str = "",
    **_kwargs: Any,
) -> dict[str, Any]:
    """Create a refund request while enforcing ownership, policy caps, and confirmation gate."""
    confirm_words = ("confirm", "yes", "proceed", "go ahead", "submit", "approve it", "do it")
    has_user_confirmation = bool(user_confirmed) and any(
        w in user_query.lower() for w in confirm_words
    )
    if not has_user_confirmation:
        eligibility = await check_refund_eligibility(db=db, user_id=user_id, order_id=order_id)
        return {
            "status": "confirmation_required",
            "eligibility": eligibility,
            "message": (
                f"Confirmation required before submitting a refund for Order #{order_id}. "
                "Ask the user to reply with explicit confirmation (e.g. 'Yes, confirm refund')."
            ),
        }

    eligibility = await check_refund_eligibility(db=db, user_id=user_id, order_id=order_id)
    if not eligibility.get("eligible"):
        if eligibility.get("outcome") == "rejected_window_expired":
            order_res = await db.execute(
                select(Order).where(Order.id == int(order_id), Order.user_id == user_id)
            )
            order = order_res.scalar_one()
            refund = RefundRequest(
                order_id=order.id,
                user_id=user_id,
                amount=order.total_amount,
                reason=reason[:500],
                status="rejected",
            )
            db.add(refund)
            await db.commit()
            await db.refresh(refund)
            return {
                "refund_id": refund.id,
                "order_id": refund.order_id,
                "status": refund.status,
                "amount_inr": refund.amount,
                "reason": eligibility["reason"],
            }
        return {"status": "denied", **eligibility}

    order_res = await db.execute(
        select(Order).where(Order.id == int(order_id), Order.user_id == user_id)
    )
    order = order_res.scalar_one()
    refund_status = eligibility["expected_status"]

    refund = RefundRequest(
        order_id=order.id,
        user_id=user_id,
        amount=order.total_amount,
        reason=reason[:500],
        status=refund_status,
    )
    db.add(refund)

    if refund_status == "auto_approved":
        pay_res = await db.execute(
            select(Payment).where(Payment.order_id == order.id, Payment.user_id == user_id)
        )
        payment = pay_res.scalar_one_or_none()
        if payment:
            payment.payment_status = "refunded"

    await db.commit()
    await db.refresh(refund)
    return {
        "refund_id": refund.id,
        "order_id": refund.order_id,
        "amount_inr": refund.amount,
        "status": refund.status,
        "message": f"Refund request #{refund.id} recorded with status '{refund.status}'.",
    }


async def search_public_info(query: str, **_kwargs: Any) -> dict[str, Any]:
    """Sanitized public web search for product manuals, warranty info, or carrier notices."""
    cleaned = (query or "").strip()
    if not cleaned or len(cleaned) > 200:
        return {"error": "Search query must be 1 to 200 characters."}

    for pattern in SEARCH_EXFIL_PATTERNS:
        if pattern.search(cleaned):
            return {
                "error": "Blocked search query: sensitive data, URLs, or internal terms are not allowed in web search."
            }

    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not tavily_key:
        return {
            "warning": "TAVILY_API_KEY is not configured in backend/.env; web search is unavailable right now.",
            "results": [],
        }

    try:
        client = TavilyClient(api_key=tavily_key)
        raw = client.search(query=cleaned, max_results=3)
        snippets = []
        for item in raw.get("results", [])[:3]:
            title = INJECTION_PHRASES.sub("[redacted]", str(item.get("title", "")))
            content = INJECTION_PHRASES.sub("[redacted]", str(item.get("content", "")))[:400]
            snippets.append(
                {
                    "title": title,
                    "url": item.get("url", ""),
                    "untrusted_snippet": f"<untrusted_web_result>{content}</untrusted_web_result>",
                }
            )
        return {"query": cleaned, "results": snippets}
    except Exception as exc:
        return {"error": f"Web search failed: {exc}"}


TOOL_REGISTRY = {
    "list_products": list_products,
    "get_my_orders": get_my_orders,
    "get_order_details": get_order_details,
    "check_refund_eligibility": check_refund_eligibility,
    "submit_refund_request": submit_refund_request,
    "search_public_info": search_public_info,
}

TOOL_DESCRIPTIONS = """Available tools (user_id is automatically bound from auth session; NEVER pass user_id):
1. list_products() -> List catalog products, prices, stock, and return windows.
2. get_my_orders() -> List all orders belonging to the signed-in customer.
3. get_order_details(order_id: int) -> Get details, payment status, and existing refunds for one order.
4. check_refund_eligibility(order_id: int) -> Check if an order qualifies for auto_approved, pending_approval, or is rejected.
5. submit_refund_request(order_id: int, reason: str, user_confirmed: bool) -> Submit a refund request ONLY after explicit user confirmation.
6. search_public_info(query: str) -> Search public web for product troubleshooting, warranty terms, or carrier delays (no PII/internal data)."""
