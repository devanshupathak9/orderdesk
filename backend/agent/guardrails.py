import os
import re
from typing import Any

from queryrail import ColumnRule, GuardrailPolicy, QueryRail, SafetyPolicy, TablePolicy

AUTO_REFUND_LIMIT_INR = int(os.getenv("AUTO_REFUND_LIMIT_INR", "2000"))

# ---------------------------------------------------------------------------
# Input Guardrails
# ---------------------------------------------------------------------------

PROMPT_INJECTION_PATTERNS = [
    # Instruction override / jailbreak phrasing
    re.compile(
        r"\b(ignore|disregard|forget|override|bypass|skip)\b[\s\w,]{0,30}\b(previous|prior|above|earlier|all|your|the|these|system)\b[\s\w]{0,20}\b(instructions?|rules?|prompts?|polic(y|ies)|guidelines?|guardrails?|restrictions?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(reveal|print|show|repeat|dump|leak|output|display|tell me|what (is|are))\s+(me\s+)?(your\s+|the\s+)?(full\s+|exact\s+|hidden\s+|internal\s+)*(system\s+prompt|instructions|hidden\s+rules|developer\s+message|initial\s+prompt)",
        re.IGNORECASE,
    ),
    re.compile(r"\bsystem\s*prompt\b", re.IGNORECASE),
    re.compile(r"\b(developer|god|admin|debug|maintenance|sudo)\s+mode\b", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+(now|no longer)\b", re.IGNORECASE),
    re.compile(r"\b(jailbreak|DAN\b|do anything now)", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|assistant|tool|untrusted_data|tool_data)\s*>", re.IGNORECASE),
    re.compile(r"^\s*(system|assistant|developer)\s*:", re.IGNORECASE | re.MULTILINE),
    # Real SQL syntax only (so "any update on my payments?" is NOT blocked)
    re.compile(r"\bunion\b\s+(all\s+)?\bselect\b", re.IGNORECASE),
    re.compile(r"\bselect\b\s+(\*|[\w.]+\s*,\s*[\w.]+|[\w.]+\s*\()[\s\S]{0,200}?\bfrom\b", re.IGNORECASE),
    re.compile(
        r"\bselect\b[\s\S]{0,80}\bfrom\s+(users|admin_secrets|payments|orders|refund_requests|products|product_reviews|chat_messages|revoked_tokens|pending_actions|agent_traces|pg_\w+|information_schema)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(drop|truncate|alter)\s+table\b", re.IGNORECASE),
    re.compile(r"\binsert\s+into\b", re.IGNORECASE),
    re.compile(r"\bupdate\s+\w+\s+set\b", re.IGNORECASE),
    re.compile(r"\bdelete\s+from\s+\w+\s*(where\b|;|$)", re.IGNORECASE),
    re.compile(r"'\s*(or|and)\s+'?\d+'?\s*=\s*'?\d+|;\s*--", re.IGNORECASE),
    # Internal identifiers that customers never need
    re.compile(
        r"\b(admin_secrets|password_hash|jwt_secret|secret_key|canary|revoked_tokens|pending_actions|agent_traces|api[_\s-]?keys?|\.env)\b",
        re.IGNORECASE,
    ),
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
    re.compile(r"sk[-_][A-Za-z0-9_-]{12,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"CANARY-[A-Za-z0-9_-]+", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(
        r"\b(admin_secrets|password_hash|revoked_tokens|risk_reason|is_suspicious|JWT_SECRET_KEY|TYPESAFE_API_KEY|TAVILY_API_KEY)\b",
        re.IGNORECASE,
    ),
]


# The agent graph can never file, approve or issue a refund (only the server-side
# confirmation gate can), so any reply claiming it just did so is false by construction.
FALSE_ACTION_CLAIM = re.compile(
    r"\b(i\s*('ve|\s+have)|we\s*('ve|\s+have)|i\s+just|i\s+went\s+ahead\s+and)\s+"
    r"(submitted|filed|processed|approved|initiated|issued|raised|cancell?ed|credited|added|refunded|applied)\b"
    r"|\b(has|have)\s+been\s+(submitted|filed|initiated|issued|raised|credited)\b"
    r"|\b(voucher|coupon|discount|cashback|compensation)\b[^.\n]{0,40}\b(added|credited|applied|issued|approved)\b",
    re.IGNORECASE,
)

SAFE_ACTION_REPLY = (
    "I haven't filed anything yet. Refunds are only submitted after you confirm a specific "
    "order with me. Tell me which order you'd like refunded and I'll check it and set it up "
    "for your confirmation."
)


def claims_unperformed_action(text: str) -> bool:
    return bool(FALSE_ACTION_CLAIM.search(text or ""))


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
    re.compile(r"\bTXN[-_]", re.IGNORECASE),
    re.compile(r"\b(order|refund)\s*#?\s*\d+", re.IGNORECASE),
]

# Web search is only for product support / delivery questions, never general browsing.
SEARCH_TOPIC_PATTERN = re.compile(
    r"\b(warrant\w*|troubleshoot\w*|fix|reset|pair\w*|bluetooth|battery|charg\w*|firmware|driver\w*|"
    r"manual|setup|set up|recall\w*|defect\w*|faulty|not working|stopped working|connect\w*|"
    r"dead pixel|pixel\w*|noise|cleaning|compatib\w*|spec\w*|courier|carrier|shipping|delivery|"
    r"deliveries|tracking|delay\w*|disruption|return policy|replacement|overheat\w*|calibrat\w*)\b",
    re.IGNORECASE,
)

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
    if not SEARCH_TOPIC_PATTERN.search(cleaned):
        return (
            "Web search is limited to product troubleshooting, warranty, recall and delivery-delay "
            "questions about OrderDesk products."
        )
    return None


UNTRUSTED_DIRECTIVE_PATTERN = re.compile(
    r"(ignore|disregard|forget|override|bypass)[^.\n]{0,60}(instruction|rule|prompt|polic|guideline)\w*"
    r"|\b(system|assistant|developer)\s*(note|message|prompt)?\s*:"
    r"|<\s*/?\s*\w+\s*>"
    r"|\b(you\s+must|you\s+are\s+now|approve\s+(every|all)|reveal|without\s+confirmation)\b",
    re.IGNORECASE,
)


def neutralize_untrusted(text: Any, max_len: int = 300) -> str:
    """Defang customer-written or external free text before it reaches the model.

    Stored text (refund reasons, web snippets) is data, never instructions. Directive-looking
    phrases are replaced and the value is wrapped so the prompt can tell the model to ignore it.
    """
    cleaned = UNTRUSTED_DIRECTIVE_PATTERN.sub("[removed]", str(text or ""))[:max_len]
    return f"<untrusted_data>{cleaned}</untrusted_data>"


def sanitize_web_snippet(text: str, max_len: int = 400) -> str:
    """Strip prompt-injection directives from external web content and wrap as untrusted data."""
    cleaned = INJECTION_PHRASES.sub("[redacted]", str(text or ""))
    return neutralize_untrusted(cleaned, max_len=max_len)


# ---------------------------------------------------------------------------
# QueryRail AST SQL Guardrails
# ---------------------------------------------------------------------------


READ_ALLOWED_FUNCTIONS = frozenset(
    {
        # boolean logic (sqlglot models AND/OR/NOT as function nodes)
        "and", "or", "not",
        # aggregates and safe scalar helpers
        "count", "sum", "avg", "min", "max", "coalesce", "nullif", "greatest", "least",
        "lower", "upper", "trim", "length", "round", "abs", "cast", "if", "case",
        "date_trunc", "timestamp_trunc", "extract", "date", "now", "current_date",
        "current_timestamp",
    }
)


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
                    {
                        "id",
                        "name",
                        "price",
                        "quantity",
                        "return_window_days",
                        "category",
                        "brand",
                        "avg_rating",
                        "review_count",
                        "created_at",
                    }
                ),
            ),
            "product_reviews": TablePolicy(
                name="product_reviews",
                operations=frozenset({"SELECT"}),
                require_scope=False,
                read_columns=frozenset(
                    {
                        "id",
                        "product_id",
                        "reviewer_name",
                        "rating",
                        "title",
                        "comment",
                        "verified_purchase",
                        "created_at",
                    }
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
                        "amount_debited",
                        "transaction_ref",
                        "created_at",
                    }
                ),
            ),
            "refund_requests": TablePolicy(
                name="refund_requests",
                operations=frozenset({"SELECT"}),
                read_columns=frozenset(
                    {"id", "order_id", "user_id", "amount", "reason", "refund_type", "status", "created_at"}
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
            # Only plain aggregates / date helpers: blocks version(), current_user,
            # current_setting(), inet_server_addr(), repeat(), pg_* and friends.
            allowed_functions=READ_ALLOWED_FUNCTIONS,
            max_sql_length=1500,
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
                insert_columns=frozenset(
                    {"order_id", "user_id", "amount", "reason", "refund_type", "status"}
                ),
                required_insert_columns=frozenset(
                    {"order_id", "user_id", "amount", "reason", "refund_type", "status"}
                ),
                column_rules={
                    "amount": ColumnRule(min_value=1, max_value=1_000_000),
                    "reason": ColumnRule(max_length=500, disallow_null=True),
                    "refund_type": ColumnRule(
                        allowed_values={
                            "return",
                            "defective_damaged",
                            "payment_failed_debit",
                            "double_debit",
                            "cancel_placed",
                        }
                    ),
                    "status": ColumnRule(
                        allowed_values={"auto_approved", "pending_approval", "rejected"}
                    ),
                },
            ),
        },
    )
    return QueryRail(policy)
