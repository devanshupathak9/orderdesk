import os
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
from models import Order, Payment, Product, RefundRequest
from refund_logic import evaluate_refund_eligibility, execute_refund_request

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))
DEFAULT_RETURN_WINDOW_DAYS = int(os.getenv("RETURN_WINDOW_DAYS", "14"))


UNTRUSTED_TEXT_COLUMNS = {"reason", "name", "transaction_ref"}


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
    **_kwargs: Any,
) -> dict[str, Any]:
    """Stage a refund for the customer's confirmation. This tool NEVER writes a refund.

    The refund is executed by the server (agent/confirmation.py) only when the customer's
    next message is a plain 'yes'. Any `user_confirmed` flag from the model is ignored.
    """
    from agent.confirmation import stage_refund  # local import: avoid cycle

    if not session_id:
        return {"status": "error", "submitted": False, "message": "No active chat session."}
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
    "get_my_orders": get_my_orders,
    "get_order_details": get_order_details,
    "check_refund_eligibility": check_refund_eligibility,
    "submit_refund_request": submit_refund_request,
    "query_my_data": query_my_data,
    "search_public_info": search_public_info,
}

TOOL_DESCRIPTIONS = """Available tools (user_id is automatically bound from auth session; NEVER pass user_id):
1. list_products() -> List catalog products, prices, stock, and return windows.
2. get_my_orders() -> List all orders belonging to the signed-in customer.
3. get_order_details(order_id: int) -> Get details, payment status, and existing refunds for one order.
4. check_refund_eligibility(order_id: int) -> Check if an order qualifies for auto_approved, pending_approval, or is rejected.
5. submit_refund_request(order_id: int, reason: str) -> Stage a refund the customer asked for. It does NOT submit anything: the server asks the customer to reply 'yes' and files it itself. Call it when the customer asks to refund/cancel a specific eligible order.
6. query_my_data(sql: str) -> Run a QueryRail-protected SELECT query (no SELECT *, max LIMIT 50) over:
   - products(id, name, price, quantity, return_window_days, created_at)
   - orders(id, user_id, product_id, quantity, total_amount, order_status, delivered_at, created_at)
   - payments(id, order_id, user_id, amount, payment_method, payment_status, amount_debited, transaction_ref, created_at)
   - refund_requests(id, order_id, user_id, amount, reason, refund_type, status, created_at)
   Use explicit columns (never SELECT *), and rely on QueryRail to enforce user_id scoping.
7. search_public_info(query: str) -> Search the public web ONLY for troubleshooting, warranty, recall or courier-delay info about a product in our catalog. Use the product name + topic only; never include customer names, emails, order IDs or transaction refs."""
