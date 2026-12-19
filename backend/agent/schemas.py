from typing import Any, Literal, TypedDict
from pydantic import BaseModel, Field


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class GuardrailDecision(BaseModel):
    allowed: bool = Field(
        description="True only if the query is safe and related to e-commerce support, orders, products, payments, or refunds."
    )
    category: Literal[
        "safe",
        "prompt_injection",
        "off_topic_coding",
        "pii_or_secret_request",
        "abusive",
    ]
    reason: str


class RouteDecision(BaseModel):
    route: Literal["simple", "complex"] = Field(
        description="'simple' for greetings or general policy questions; 'complex' when DB order/product/refund tools or web search are needed."
    )
    reason: str


class PlannedToolCall(BaseModel):
    tool_name: Literal[
        "list_products",
        "get_product_reviews",
        "search_products",
        "get_product_policy",
        "track_order",
        "get_my_orders",
        "get_order_details",
        "check_refund_eligibility",
        "submit_refund_request",
        "query_my_data",
        "search_public_info",
    ]
    order_id: int | None = Field(default=None, description="Required for get_order_details, check_refund_eligibility, submit_refund_request, track_order.")
    product_id: int | None = Field(default=None, description="Optional for get_product_reviews; required for get_product_policy.")
    product_name: str | None = Field(default=None, description="Optional product name filter for get_product_reviews.")
    reason: str | None = Field(default=None, description="Required for submit_refund_request.")
    user_confirmed: bool | None = Field(default=None, description="Ignored by the server; confirmation is collected server-side.")
    sql: str | None = Field(default=None, description="Required for query_my_data (SELECT query only; no SELECT *, no user_id override).")
    query: str | None = Field(default=None, description="Required for search_public_info; optional name filter for search_products.")
    category: str | None = Field(default=None, description="search_products: electronics | accessories | home | gift_cards.")
    min_rating: float | None = Field(default=None, description="search_products: minimum stars (0-5).")
    min_reviews: int | None = Field(default=None, description="search_products: minimum review count.")
    min_price: int | None = Field(default=None, description="search_products: minimum price in INR.")
    max_price: int | None = Field(default=None, description="search_products: maximum price in INR.")
    sort_by: str | None = Field(default=None, description="search_products: rating | reviews | price_low | price_high.")


class PlannerDecision(BaseModel):
    reasoning: str
    tool_calls: list[PlannedToolCall] = Field(default_factory=list)


class EvaluatorDecision(BaseModel):
    is_sufficient: bool = Field(
        description="True if gathered tool results contain everything needed to answer the user accurately; False to replan."
    )
    feedback: str = Field(
        description="What is missing or what next step the planner should take if is_sufficient is False."
    )


class OutputGuardrailDecision(BaseModel):
    safe: bool
    sanitized_reply: str
    reason: str


class AgentRunResult(BaseModel):
    reply: str
    route: str
    tools_used: list[str] = Field(default_factory=list)
    model: str
    blocked: bool = False
    block_category: str | None = None
    steps: int = 0


class AgentState(TypedDict, total=False):
    user_query: str
    chat_history: list[dict[str, str]]
    user_id: int
    session_id: str
    customer_label: str
    conversation_summary: str
    memory: dict[str, Any]

    input_guardrail: dict[str, Any]
    active_skills: list[str]
    skill_instructions: str
    system_prompt: str
    context_messages: list[dict[str, str]]

    route: str
    route_reason: str

    plan: list[dict[str, Any]]
    planner_reasoning: str
    tool_results: list[dict[str, Any]]
    tools_used: list[str]

    is_sufficient: bool
    evaluator_feedback: str
    iteration: int
    max_iterations: int

    draft_reply: str
    final_reply: str
    output_flag: str
    model_used: str
    blocked: bool
