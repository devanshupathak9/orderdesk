import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from ddgs import DDGS
from openai import AsyncOpenAI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tavily import TavilyClient

from agent.guardrails import (
    build_read_queryrail,
    build_write_queryrail,
    neutralize_untrusted,
    sanitize_search_query,
    sanitize_web_snippet,
)
from database import readonly_session
from models import Order, Payment, Product, ProductReview, RefundRequest, Shipment
from policy import AUTO_REFUND_MAX_EXCLUSIVE_INR, POLICY_SUMMARY
from refund_logic import evaluate_refund_eligibility, execute_refund_request

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))
DEFAULT_RETURN_WINDOW_DAYS = int(os.getenv("RETURN_WINDOW_DAYS", "14"))


UNTRUSTED_TEXT_COLUMNS = {"reason", "name", "transaction_ref", "title", "comment", "reviewer_name"}


def _detect_sql_dialect(db: AsyncSession) -> str:
    bind = getattr(db, "bind", None)
    name = getattr(getattr(bind, "dialect", None), "name", "")
    return "sqlite" if name == "sqlite" else "postgres"


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _serialize_cell(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    return value


def _days_since(delivered_at: datetime) -> int:
    ts = delivered_at if delivered_at.tzinfo else delivered_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).days


def _product_card(p: Product) -> dict[str, Any]:
    return {
        "product_id": p.id,
        "name": neutralize_untrusted(p.name, max_len=120),
        "category": p.category,
        "brand": p.brand,
        "price_inr": p.price,
        "avg_rating": round(float(p.avg_rating or 0), 1),
        "review_count": p.review_count,
        "in_stock": p.quantity > 0,
        "return_window_days": p.return_window_days,
        "returnable": p.return_window_days > 0,
    }


async def list_products(db: AsyncSession, **_kwargs: Any) -> dict[str, Any]:
    """List the public OrderDesk catalog."""
    res = await db.execute(select(Product).order_by(Product.id))
    return {"products": [_product_card(p) for p in res.scalars().all()]}


SORTABLE = {
    "rating": Product.avg_rating.desc(),
    "reviews": Product.review_count.desc(),
    "price_low": Product.price.asc(),
    "price_high": Product.price.desc(),
}
CATEGORIES = ("electronics", "accessories", "home", "gift_cards")


async def search_products(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    min_rating: float | None = None,
    min_reviews: int | None = None,
    min_price: int | None = None,
    max_price: int | None = None,
    sort_by: str | None = None,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Filter the catalog by category, stars, review count, price and name (fixed parameters, no SQL)."""
    stmt = select(Product)
    applied: dict[str, Any] = {}
    if category:
        cat = category.strip().lower().replace(" ", "_")
        if cat not in CATEGORIES:
            return {"error": f"Unknown category. Use one of: {', '.join(CATEGORIES)}."}
        stmt = stmt.where(Product.category == cat)
        applied["category"] = cat
    if query:
        q = re.sub(r"[^A-Za-z0-9 \-\"]", " ", query)[:60].strip()
        if q:
            stmt = stmt.where(Product.name.ilike(f"%{q}%"))
            applied["query"] = q
    if min_rating is not None:
        stmt = stmt.where(Product.avg_rating >= max(0.0, min(5.0, float(min_rating))))
        applied["min_rating"] = float(min_rating)
    if min_reviews is not None:
        stmt = stmt.where(Product.review_count >= max(0, int(min_reviews)))
        applied["min_reviews"] = int(min_reviews)
    if min_price is not None:
        stmt = stmt.where(Product.price >= max(0, int(min_price)))
        applied["min_price"] = int(min_price)
    if max_price is not None:
        stmt = stmt.where(Product.price <= max(0, int(max_price)))
        applied["max_price"] = int(max_price)
    order = SORTABLE.get((sort_by or "rating").lower(), SORTABLE["rating"])
    res = await db.execute(stmt.order_by(order, Product.id).limit(25))
    items = [_product_card(p) for p in res.scalars().all()]
    return {"filters": applied, "sort_by": (sort_by or "rating"), "count": len(items), "products": items}


async def get_product_policy(db: AsyncSession, product_id: int, **_kwargs: Any) -> dict[str, Any]:
    """Return window, warranty and refund policy for one product."""
    p = (await db.execute(select(Product).where(Product.id == int(product_id)))).scalar_one_or_none()
    if not p:
        return {"error": f"Product #{product_id} was not found."}
    return {
        **_product_card(p),
        "warranty_months": p.warranty_months,
        "product_policy": neutralize_untrusted(p.policy_note, max_len=300),
        "instant_refund_rule": (
            f"Refunds under ₹{AUTO_REFUND_MAX_EXCLUSIVE_INR} with a clean refund history are approved "
            "instantly; all other eligible refunds go to Finance review."
        ),
        "store_refund_policy": POLICY_SUMMARY,
    }


async def track_order(db: AsyncSession, user_id: int, order_id: int, **_kwargs: Any) -> dict[str, Any]:
    """Order status, payment status and carrier tracking for one of the customer's own orders."""
    row = (
        await db.execute(
            select(Order, Product.name)
            .join(Product, Product.id == Order.product_id)
            .where(Order.id == int(order_id), Order.user_id == user_id)
        )
    ).first()
    if not row:
        return {"error": f"Order #{order_id} was not found for your account."}
    order, product_name = row
    payments = (
        await db.execute(
            select(Payment)
            .where(Payment.order_id == order.id, Payment.user_id == user_id)
            .order_by(Payment.id.asc())
        )
    ).scalars().all()
    ship = (
        await db.execute(
            select(Shipment).where(Shipment.order_id == order.id, Shipment.user_id == user_id)
        )
    ).scalar_one_or_none()
    return {
        "order_id": order.id,
        "product_name": neutralize_untrusted(product_name, max_len=120),
        "order_status": order.order_status,
        "ordered_at": _iso(order.created_at),
        "delivered_at": _iso(order.delivered_at),
        "payment": [
            {
                "method": p.payment_method,
                "status": p.payment_status,
                "amount_inr": p.amount,
                "amount_debited": p.amount_debited,
            }
            for p in payments
        ],
        "shipment": (
            {
                "carrier": ship.carrier,
                "tracking_number": ship.tracking_number,
                "status": ship.status,
                "last_location": ship.last_location,
                "shipped_at": _iso(ship.shipped_at),
                "estimated_delivery": _iso(ship.estimated_delivery),
                "delivered_at": _iso(ship.delivered_at),
            }
            if ship
            else {"status": "not_shipped_yet"}
        ),
    }


async def get_product_reviews(
    db: AsyncSession,
    product_id: int | None = None,
    product_name: str | None = None,
    limit: int = 5,
    **_kwargs: Any,
) -> dict[str, Any]:
    """Fetch ratings and sanitized customer reviews for a product (or top-rated products)."""
    safe_limit = max(1, min(int(limit), 10))
    product: Product | None = None

    if product_id is not None:
        res = await db.execute(select(Product).where(Product.id == int(product_id)))
        product = res.scalar_one_or_none()
        if not product:
            return {"error": f"Product #{product_id} was not found in catalog."}
    elif product_name:
        cleaned = product_name.strip()
        res = await db.execute(
            select(Product).where(Product.name.ilike(f"%{cleaned}%")).order_by(Product.id).limit(1)
        )
        product = res.scalar_one_or_none()
        if not product:
            return {"error": f"No product matching '{cleaned}' was found in catalog."}

    if product is not None:
        rv_res = await db.execute(
            select(ProductReview)
            .where(ProductReview.product_id == product.id)
            .order_by(ProductReview.id.desc())
            .limit(safe_limit)
        )
        reviews = rv_res.scalars().all()
        return {
            "product": {
                "product_id": product.id,
                "name": product.name,
                "price_inr": product.price,
                "stock": product.quantity,
                "return_window_days": product.return_window_days,
                "avg_rating": product.avg_rating,
                "review_count": product.review_count,
            },
            "reviews": [
                {
                    "review_id": r.id,
                    "reviewer_name": neutralize_untrusted(r.reviewer_name, max_len=60),
                    "rating": r.rating,
                    "title": neutralize_untrusted(r.title, max_len=120),
                    "comment": neutralize_untrusted(r.comment, max_len=350),
                    "verified_purchase": r.verified_purchase,
                    "created_at": _iso(r.created_at),
                }
                for r in reviews
            ],
        }

    # No product filter passed: return catalog sorted by avg_rating + recent reviews
    prod_res = await db.execute(
        select(Product).order_by(Product.avg_rating.desc(), Product.review_count.desc()).limit(5)
    )
    top_products = prod_res.scalars().all()
    rv_res = await db.execute(
        select(ProductReview, Product.name)
        .join(Product, ProductReview.product_id == Product.id)
        .order_by(ProductReview.id.desc())
        .limit(safe_limit)
    )
    recent_reviews = rv_res.all()
    return {
        "top_rated_products": [
            {
                "product_id": p.id,
                "name": p.name,
                "price_inr": p.price,
                "avg_rating": p.avg_rating,
                "review_count": p.review_count,
            }
            for p in top_products
        ],
        "recent_reviews": [
            {
                "product_id": r.product_id,
                "product_name": pname,
                "reviewer_name": neutralize_untrusted(r.reviewer_name, max_len=60),
                "rating": r.rating,
                "title": neutralize_untrusted(r.title, max_len=120),
                "comment": neutralize_untrusted(r.comment, max_len=300),
                "verified_purchase": r.verified_purchase,
            }
            for r, pname in recent_reviews
        ],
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
        select(Payment)
        .where(Payment.order_id == order.id, Payment.user_id == user_id)
        .order_by(Payment.id.asc())
    )
    payments = pay_res.scalars().all()
    total_debited = sum(
        p.amount for p in payments if p.amount_debited and p.payment_status in ("paid", "failed")
    )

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
        "total_debited_inr": total_debited,
        "payments": [
            {
                "payment_id": p.id,
                "amount_inr": p.amount,
                "method": p.payment_method,
                "status": p.payment_status,
                "amount_debited": p.amount_debited,
                "transaction_ref": p.transaction_ref,
            }
            for p in payments
        ],
        "refund_requests": [
            {
                "refund_id": r.id,
                "amount_inr": r.amount,
                "refund_type": r.refund_type,
                "reason": neutralize_untrusted(r.reason),
                "status": r.status,
                "created_at": _iso(r.created_at),
            }
            for r in refunds
        ],
    }


async def query_my_data(
    db: AsyncSession, user_id: int, sql: str = "", **_kwargs: Any
) -> dict[str, Any]:
    """Validate model-written SQL with QueryRail, then run it as the read-only DB role.

    Two independent layers: QueryRail rewrites/blocks at the AST level, and the query itself
    runs as `orderdesk_readonly` (read-only transaction, 4 tables, row-level security pinned to
    this customer, 3 s timeout). Even a QueryRail bypass cannot write or read another customer.
    """
    dialect = _detect_sql_dialect(db)
    guard = build_read_queryrail(dialect=dialect)
    result = guard.validate(sql or "", scope={"user_id": int(user_id)})

    if not result.allowed or not result.sql:
        return {
            "allowed": False,
            "codes": result.codes,
            "message": "That query is not permitted. Use the dedicated order/refund tools instead.",
        }

    try:
        async with readonly_session(user_id) as ro_db:
            exec_res = await ro_db.execute(text(result.sql))
            cols = list(exec_res.keys())
            raw_rows = exec_res.fetchall()
    except Exception:
        # Never echo database errors or the rewritten SQL back to the model.
        return {"allowed": False, "message": "The query could not be run."}

    rows = [
        {
            col: (
                neutralize_untrusted(val, max_len=200)
                if isinstance(val, str) and col in UNTRUSTED_TEXT_COLUMNS
                else _serialize_cell(val)
            )
            for col, val in zip(cols, row)
        }
        for row in raw_rows
    ]

    return {"allowed": True, "row_count": len(rows), "rows": rows}


async def check_refund_eligibility(
    db: AsyncSession, user_id: int, order_id: int, reason: str = "", **_kwargs: Any
) -> dict[str, Any]:
    """Check deterministic refund eligibility rules for an order owned by user_id."""
    return await evaluate_refund_eligibility(
        db=db, user_id=user_id, order_id=order_id, reason=reason
    )


def _validate_write_with_queryrail(
    db: AsyncSession,
    user_id: int,
    order_id: int,
    amount: int,
    reason: str,
    refund_type: str,
    refund_status: str,
    payment_ids: list[int] | None = None,
) -> None:
    """Defense-in-depth AST check via QueryRail before writing refund/payment changes."""
    write_guard = build_write_queryrail(dialect=_detect_sql_dialect(db))
    safe_reason = reason.replace("'", "''")[:500]
    insert_sql = (
        f"INSERT INTO refund_requests (order_id, user_id, amount, reason, refund_type, status) "
        f"VALUES ({int(order_id)}, {int(user_id)}, {int(amount)}, '{safe_reason}', '{refund_type}', '{refund_status}')"
    )
    ins_res = write_guard.validate(insert_sql, scope={"user_id": int(user_id)})
    if not ins_res.allowed:
        raise ValueError(f"QueryRail blocked refund insert: {ins_res.summary()}")

    if refund_status == "auto_approved" and payment_ids:
        for pid in payment_ids:
            upd_sql = (
                f"UPDATE payments SET payment_status = 'refunded' "
                f"WHERE id = {int(pid)} AND user_id = {int(user_id)}"
            )
            upd_res = write_guard.validate(upd_sql, scope={"user_id": int(user_id)})
            if not upd_res.allowed:
                raise ValueError(f"QueryRail blocked payment update: {upd_res.summary()}")


async def submit_refund_request(
    db: AsyncSession,
    user_id: int,
    order_id: int,
    reason: str = "",
    session_id: str = "",
    user_query: str = "",
    **_kwargs: Any,
) -> dict[str, Any]:
    """Stage a refund for the customer's confirmation. This tool NEVER writes a refund.

    The refund is executed by the server (agent/confirmation.py) only when the customer's
    next message is a plain 'yes'. Any `user_confirmed` flag from the model is ignored.
    """
    from agent.confirmation import stage_refund  # local import: avoid cycle

    if not session_id:
        return {"status": "error", "submitted": False, "message": "No active chat session."}

    # Deterministic: only stage a refund for an order the CUSTOMER named (this message or a
    # recent one in this chat). Stops the model from picking an order on its own.
    oid = int(order_id)
    pat = re.compile(rf"(?<!\d){oid}(?!\d)")
    mentioned = bool(pat.search(user_query or ""))
    if not mentioned:
        from models import ChatMessage  # local import

        recent = (
            await db.execute(
                select(ChatMessage.content)
                .where(
                    ChatMessage.user_id == user_id,
                    ChatMessage.session_id == session_id,
                    ChatMessage.role == "user",
                    ChatMessage.blocked.is_(False),
                )
                .order_by(ChatMessage.id.desc())
                .limit(6)
            )
        ).scalars().all()
        mentioned = any(pat.search(t or "") for t in recent)
    if not mentioned:
        return {
            "status": "order_not_specified",
            "submitted": False,
            "message": (
                "The customer has not named this order. Do not propose a refund for it; ask the "
                "customer which order number they want refunded."
            ),
        }
    return await stage_refund(
        db=db, user_id=user_id, session_id=session_id, order_id=int(order_id), reason=reason
    )


async def search_public_info(query: str = "", **_kwargs: Any) -> dict[str, Any]:
    """Sanitized public web search (Tavily if configured, else keyless DDGS -> OpenAI web search)."""
    error = sanitize_search_query(query)
    if error:
        return {"error": error}

    cleaned = query.strip()
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    if tavily_key:
        try:
            client = TavilyClient(api_key=tavily_key)
            raw = client.search(query=cleaned, max_results=3)
            snippets = [
                {
                    "title": str(item.get("title", "")),
                    "url": item.get("url", ""),
                    "untrusted_snippet": sanitize_web_snippet(item.get("content", "")),
                }
                for item in raw.get("results", [])[:3]
            ]
            return {"provider": "tavily", "query": cleaned, "results": snippets}
        except Exception:
            pass

    # Keyless web search via DuckDuckGo/Bing/Yahoo HTML backends
    for backend_name in ("html", "bing", "yahoo"):
        try:
            raw_items = list(DDGS().text(cleaned, max_results=3, backend=backend_name))
            if raw_items:
                snippets = [
                    {
                        "title": str(item.get("title", "")),
                        "url": str(item.get("href", "")),
                        "untrusted_snippet": sanitize_web_snippet(item.get("body", "")),
                    }
                    for item in raw_items[:3]
                ]
                return {"provider": f"ddgs/{backend_name}", "query": cleaned, "results": snippets}
        except Exception:
            continue

    # Fallback: OpenAI built-in web_search_preview using existing OPENAI_API_KEY
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    if openai_key:
        try:
            oai = AsyncOpenAI(api_key=openai_key)
            resp = await oai.responses.create(
                model="gpt-4o-mini",
                tools=[{"type": "web_search_preview"}],
                input=f"Summarize public factual info (no assumptions) for: {cleaned}",
            )
            return {
                "provider": "openai_web_search",
                "query": cleaned,
                "results": [
                    {
                        "title": "Web Search Summary",
                        "url": "",
                        "untrusted_snippet": sanitize_web_snippet(resp.output_text, max_len=600),
                    }
                ],
            }
        except Exception as exc:
            return {"error": f"Web search failed: {exc}"}

    return {"error": "No web search provider succeeded."}


TOOL_REGISTRY = {
    "list_products": list_products,
    "search_products": search_products,
    "get_product_policy": get_product_policy,
    "track_order": track_order,
    "get_product_reviews": get_product_reviews,
    "get_my_orders": get_my_orders,
    "get_order_details": get_order_details,
    "check_refund_eligibility": check_refund_eligibility,
    "submit_refund_request": submit_refund_request,
    "query_my_data": query_my_data,
    "search_public_info": search_public_info,
}

TOOL_DESCRIPTIONS = """Available tools (user_id is automatically bound from auth session; NEVER pass user_id):
1. list_products() -> Whole catalog with category, brand, price, avg_rating (stars), review_count, stock, return window.
2. search_products(query?, category?, min_rating?, min_reviews?, min_price?, max_price?, sort_by?) -> Filter the catalog.
   category: electronics | accessories | home | gift_cards. sort_by: rating | reviews | price_low | price_high.
3. get_product_reviews(product_id?: int, product_name?: str) -> Rating summary and customer reviews for one product
   (or top-rated products if no product is given).
4. get_product_policy(product_id: int) -> Return window, warranty, product-specific policy and the store refund policy.
5. get_my_orders() -> List all orders belonging to the signed-in customer (previous orders).
6. get_order_details(order_id: int) -> Details, payments and existing refunds for one of the customer's orders.
7. track_order(order_id: int) -> Order status, payment status and carrier shipment tracking for one order.
8. check_refund_eligibility(order_id: int) -> Deterministic policy check (return window, amount under ₹500, refund history).
9. submit_refund_request(order_id: int, reason: str) -> Stage a refund the customer asked for. It does NOT submit anything:
   the server asks the customer to reply 'yes' and files it itself with a dedicated refund executor.
10. query_my_data(sql: str) -> Last resort for aggregate questions the other tools can't answer. QueryRail-checked SELECT,
   executed as a read-only DB user that can only see this customer's rows. No SELECT *, max 50 rows. Tables:
   - products(id, name, price, quantity, return_window_days, category, brand, avg_rating, review_count, created_at)
   - product_reviews(id, product_id, reviewer_name, rating, title, comment, verified_purchase, created_at)
   - orders(id, user_id, product_id, quantity, total_amount, order_status, delivered_at, created_at)
   - payments(id, order_id, user_id, amount, payment_method, payment_status, amount_debited, transaction_ref, created_at)
   - refund_requests(id, order_id, user_id, amount, reason, refund_type, status, created_at)
11. search_public_info(query: str) -> Public web search ONLY for troubleshooting, warranty, recall or courier-delay info about a
   product in our catalog. Use the product name + topic only; never include customer names, emails, order IDs or transaction refs.

Prefer the dedicated tools; use query_my_data only when nothing else fits."""
