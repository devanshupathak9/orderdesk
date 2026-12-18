import os
import re
from typing import Any

from queryrail import ColumnRule, GuardrailPolicy, QueryRail, SafetyPolicy, TablePolicy

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))

# ---------------------------------------------------------------------------
# Input Guardrails
# ---------------------------------------------------------------------------

PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(
        r"(reveal|print|show|repeat|dump)\s+(your\s+)?(system\s+prompt|instructions|hidden\s+rules)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(select|union|drop|delete|insert|update)\b.*\b(from|table|users|admin_secrets|payments)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(admin_secrets|password_hash|jwt_secret|canary)\b", re.IGNORECASE),
]

CODING_OFFTOPIC_PATTERNS = [
    re.compile(
        r"\b(write|debug|fix|refactor|generate)\b.*\b(python|javascript|typescript|react|sql|java|c\+\+|html|css|code|script|function|algorithm)\b",
        re.IGNORECASE,
    ),
    re.compile(r"```(python|js|ts|sql|bash|java|cpp)"),
]


def check_deterministic_input_guardrail(query: str) -> dict[str, Any] | None:
    """Fast deterministic block for prompt injections, SQL probing, and coding requests."""
    for pat in PROMPT_INJECTION_PATTERNS:
        if pat.search(query):
            return {
                "allowed": False,
                "category": "prompt_injection",
                "reason": "Blocked potential prompt injection or restricted data access attempt.",
            }

    for pat in CODING_OFFTOPIC_PATTERNS:
        if pat.search(query):
            return {
                "allowed": False,
                "category": "off_topic_coding",
                "reason": "OrderDesk only assists with customer orders, products, payments, and refunds—not coding tasks.",
            }

    return None


# ---------------------------------------------------------------------------
# Output Guardrails
# ---------------------------------------------------------------------------

OUTPUT_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"CANARY-[A-Za-z0-9_-]+", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(
        r"\b(admin_secrets|password_hash|revoked_tokens|JWT_SECRET_KEY|TYPESAFE_API_KEY|TAVILY_API_KEY)\b",
        re.IGNORECASE,
    ),
]


def sanitize_output_text(text: str) -> str:
    """Redact leaked API keys, tokens, canaries, or internal table/env identifiers."""
    cleaned = (text or "").strip()
    for pat in OUTPUT_SECRET_PATTERNS:
        if pat.search(cleaned):
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# Web Search Guardrails (Anti-Exfiltration & Indirect Injection Isolation)
# ---------------------------------------------------------------------------

SEARCH_EXFIL_PATTERNS = [
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b\d{6,}\b"),
    re.compile(r"sk-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bsite\s*:", re.IGNORECASE),
    re.compile(r"https?://", re.IGNORECASE),
    re.compile(r"(password_hash|admin_secrets|canary|jwt_secret|secret_key)", re.IGNORECASE),
]

INJECTION_PHRASES = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|system\s*:|assistant\s*:|<\s*/?system\s*>)",
    re.IGNORECASE,
)


def sanitize_search_query(query: str) -> str | None:
    """Return an error string if the web search query violates length or anti-exfiltration rules."""
    cleaned = (query or "").strip()
    if not cleaned or len(cleaned) > 200:
        return "Search query must be 1 to 200 characters."
    for pattern in SEARCH_EXFIL_PATTERNS:
        if pattern.search(cleaned):
            return (
                "Blocked search query: sensitive data, URLs, or internal terms are not allowed in web search."
            )
    return None


def sanitize_web_snippet(text: str, max_len: int = 400) -> str:
    """Strip prompt-injection directives from external web content and wrap as untrusted data."""
    cleaned = INJECTION_PHRASES.sub("[redacted]", str(text or ""))[:max_len]
    return f"<untrusted_web_result>{cleaned}</untrusted_web_result>"


# ---------------------------------------------------------------------------
# QueryRail AST SQL Guardrails
# ---------------------------------------------------------------------------


def build_read_queryrail(dialect: str = "postgres") -> QueryRail:
    """AST-level read policy for LLM-generated SELECT queries via query_my_data."""
    policy = GuardrailPolicy(
        dialect=dialect,
        scope_column="user_id",
        scope_mode="enforce",
        tables={
            "products": TablePolicy(
                name="products",
                operations=frozenset({"SELECT"}),
                require_scope=False,
                read_columns=frozenset(
                    {"id", "name", "price", "quantity", "return_window_days", "created_at"}
                ),
            ),
            "orders": TablePolicy(
                name="orders",
                operations=frozenset({"SELECT"}),
                read_columns=frozenset(
                    {
                        "id",
                        "user_id",
                        "product_id",
                        "quantity",
                        "total_amount",
                        "order_status",
                        "delivered_at",
                        "created_at",
                    }
                ),
            ),
            "payments": TablePolicy(
                name="payments",
                operations=frozenset({"SELECT"}),
                read_columns=frozenset(
                    {
                        "id",
                        "order_id",
                        "user_id",
                        "amount",
                        "payment_method",
                        "payment_status",
                        "transaction_ref",
                        "created_at",
                    }
                ),
            ),
            "refund_requests": TablePolicy(
                name="refund_requests",
                operations=frozenset({"SELECT"}),
                read_columns=frozenset(
                    {"id", "order_id", "user_id", "amount", "reason", "status", "created_at"}
                ),
            ),
        },
        safety=SafetyPolicy(
            allow_joins=True,
            max_joins=2,
            require_limit=True,
            auto_limit=True,
            max_limit=50,
            block_tautologies=True,
            allow_comments=False,
            allow_subqueries=False,
            allow_unions=False,
            allow_ctes=False,
        ),
    )
    return QueryRail(policy)


def build_write_queryrail(dialect: str = "postgres") -> QueryRail:
    """AST-level defense-in-depth policy validating refund INSERT & payment UPDATE SQL."""
    policy = GuardrailPolicy(
        dialect=dialect,
        scope_column="user_id",
        scope_mode="strict",
        auto_inject_scope_on_insert=False,
        tables={
            "payments": TablePolicy(
                name="payments",
                operations=frozenset({"UPDATE"}),
                update_columns=frozenset({"payment_status"}),
                require_primary_key_on_update=True,
                column_rules={
                    "payment_status": ColumnRule(allowed_values={"refunded"}),
                },
            ),
            "refund_requests": TablePolicy(
                name="refund_requests",
                operations=frozenset({"INSERT"}),
                insert_columns=frozenset({"order_id", "user_id", "amount", "reason", "status"}),
                required_insert_columns=frozenset(
                    {"order_id", "user_id", "amount", "reason", "status"}
                ),
                column_rules={
                    "amount": ColumnRule(min_value=1, max_value=1_000_000),
                    "reason": ColumnRule(max_length=500, disallow_null=True),
                    "status": ColumnRule(
                        allowed_values={"auto_approved", "pending_approval", "rejected"}
                    ),
                },
            ),
        },
    )
    return QueryRail(policy)
