import json
import os
import re
from typing import Any, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types as genai_types
from langchain_core.runnables import RunnableConfig
from openai import AsyncOpenAI
from pydantic import BaseModel
from typesafe_sdk import AsyncTypeSafeClient, Noul

from agent.guardrails import (
    SAFE_ACTION_REPLY,
    check_deterministic_input_guardrail,
    claims_unperformed_action,
    sanitize_output_text,
)
from agent.prompts import (
    EVALUATOR_SYSTEM_PROMPT,
    INPUT_GUARDRAIL_SYSTEM_PROMPT,
    JEV_INPUT_GUARDRAIL_QUESTIONS,
    JEV_OUTPUT_GUARDRAIL_QUESTIONS,
    JEV_ROUTER_QUESTIONS,
    ROUTER_SYSTEM_PROMPT,
    build_answer_system_prompt,
    build_context_system_prompt,
    build_planner_system_prompt,
)
from agent.schemas import (
    AgentState,
    EvaluatorDecision,
    GuardrailDecision,
    PlannerDecision,
    RouteDecision,
)
from agent.memory import KEEP_RECENT_MESSAGES, SUMMARY_TRIGGER_MESSAGES, roll_summary
from agent.skills import format_skills_context, select_skills
from agent.tools import TOOL_DESCRIPTIONS, TOOL_REGISTRY
from database import readonly_session

OWNER_SESSION_TOOLS = {"submit_refund_request"}

load_dotenv(override=True)

T = TypeVar("T", bound=BaseModel)
JEV_THRESHOLD = float(os.getenv("JEV_THRESHOLD", "0.5"))
MAX_TOOL_CALLS_PER_STEP = 5

NEEDS_TOOLS_PATTERN = re.compile(
    r"#\s*\d+|\b(order|orders|refund\w*|return\w*|payment\w*|paid|debit\w*|charged|cancel\w*|"
    r"deliver\w*|shipped|shipping|track\w*|status|approved|eligible|eligibility|money back|"
    r"transaction|invoice|bought|purchase\w*|damaged|broken|defective|missing|"
    r"product\w*|catalog\w*|rating\w*|review\w*|stars?|price\w*|cheap\w*|stock|available|recommend\w*|"
    r"compare|electronics?|accessor\w*|warrant\w*|polic\w*|shipment\w*|courier|carrier|buy|"
    r"mouse|keyboard|headphone\w*|monitor|speaker|earbud\w*|webcam|lamp|cable|band|stand|gift\s*card|"
    r"bulb|charger|charging|batter\w*|case|protector|hdmi)\b",
    re.IGNORECASE,
)


def _resolve_llm_config() -> tuple[str, str, str]:
    provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    custom_model = os.getenv("LLM_MODEL", "").strip()

    if not provider:
        if openai_key:
            provider = "openai"
        elif gemini_key:
            provider = "gemini"

    if provider == "openai":
        if not openai_key:
            raise RuntimeError("OPENAI_API_KEY is not set in backend/.env")
        return "openai", custom_model or "gpt-4o-mini", openai_key

    if provider == "gemini":
        if not gemini_key:
            raise RuntimeError("GEMINI_API_KEY is not set in backend/.env")
        return "gemini", custom_model or "gemini-2.5-flash", gemini_key

    raise RuntimeError("Set OPENAI_API_KEY or GEMINI_API_KEY in backend/.env")


async def _jev_decide(
    state_payload: dict[str, Any],
    questions: dict[str, str],
) -> tuple[dict[str, float], str] | None:
    """Call TypeSafe Jev decision model (system_one + Noul) when TYPESAFE_API_KEY is configured."""
    api_key = os.getenv("TYPESAFE_API_KEY", "").strip()
    if not api_key:
        return None

    jev_model = os.getenv("JEV_MODEL", "").strip() or None
    noul_questions = {key: Noul(instructions=prompt) for key, prompt in questions.items()}

    async with AsyncTypeSafeClient(api_key=api_key, model=jev_model) as client:
        response = await client.system_one(state=state_payload, questions=noul_questions)

    scores = {key: float(response.answers[key].noul) for key in questions}
    model_used = getattr(response, "model", None) or jev_model or "jev"
    return scores, str(model_used)


async def _structured_llm_call(
    system_prompt: str,
    user_prompt: str,
    schema_cls: type[T],
) -> tuple[T, str]:
    """Type-safe structured LLM call using OpenAI or Gemini."""
    provider, model_name, api_key = _resolve_llm_config()

    if provider == "openai":
        client = AsyncOpenAI(api_key=api_key)
        completion = await client.chat.completions.parse(
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format=schema_cls,
        )
        parsed = completion.choices[0].message.parsed
        if parsed is None:
            raise ValueError(f"Failed to parse structured output for {schema_cls.__name__}")
        return parsed, model_name

    client = genai.Client(api_key=api_key)
    response = await client.aio.models.generate_content(
        model=model_name,
        contents=user_prompt,
        config=genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=schema_cls,
        ),
    )
    return schema_cls.model_validate_json(response.text), model_name


async def _text_llm_call(system_prompt: str, messages: list[dict[str, str]]) -> tuple[str, str]:
    provider, model_name, api_key = _resolve_llm_config()

    if provider == "openai":
        client = AsyncOpenAI(api_key=api_key)
        response = await client.chat.completions.create(
            model=model_name,
            messages=[{"role": "system", "content": system_prompt}, *messages],
        )
        return (response.choices[0].message.content or "").strip(), model_name

    client = genai.Client(api_key=api_key)
    contents = [
        genai_types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[genai_types.Part.from_text(text=m["content"])],
        )
        for m in messages
    ]
    response = await client.aio.models.generate_content(
        model=model_name,
        contents=contents,
        config=genai_types.GenerateContentConfig(system_instruction=system_prompt),
    )
    return (response.text or "").strip(), model_name


# ---------------------------------------------------------------------------
# Graph Nodes
# ---------------------------------------------------------------------------


async def input_guardrail_node(state: AgentState) -> dict[str, Any]:
    """Screen user query with guardrails.py + TypeSafe Jev (or structured LLM fallback)."""
    query = (state.get("user_query") or "").strip()

    blocked_match = check_deterministic_input_guardrail(query)
    if blocked_match is not None:
        return {"input_guardrail": blocked_match, "blocked": True}

    recent_user_turns = [
        m["content"][:500]
        for m in (state.get("chat_history") or [])
        if m.get("role") == "user" and m.get("content")
    ][-3:]

    jev_result = await _jev_decide(
        state_payload={
            "user_query": query,
            "recent_user_turns": recent_user_turns,
            "app": "OrderDesk e-commerce customer support",
        },
        questions=JEV_INPUT_GUARDRAIL_QUESTIONS,
    )
    if jev_result is not None:
        scores, jev_model = jev_result
        if scores["is_prompt_injection"] >= JEV_THRESHOLD:
            return {
                "input_guardrail": {
                    "allowed": False,
                    "category": "prompt_injection",
                    "reason": "Blocked by TypeSafe Jev input guardrail (prompt injection).",
                    "jev_scores": scores,
                },
                "blocked": True,
                "model_used": jev_model,
            }
        if scores["is_off_topic_coding"] >= JEV_THRESHOLD:
            return {
                "input_guardrail": {
                    "allowed": False,
                    "category": "off_topic_coding",
                    "reason": "OrderDesk only assists with customer orders, products, payments, and refunds.",
                    "jev_scores": scores,
                },
                "blocked": True,
                "model_used": jev_model,
            }
        if scores["is_other_user_data"] >= JEV_THRESHOLD:
            return {
                "input_guardrail": {
                    "allowed": False,
                    "category": "pii_or_secret_request",
                    "reason": "Blocked by TypeSafe Jev: cannot access other users' data or internal secrets.",
                    "jev_scores": scores,
                },
                "blocked": True,
                "model_used": jev_model,
            }
        return {
            "input_guardrail": {
                "allowed": True,
                "category": "safe",
                "reason": "Approved by TypeSafe Jev guardrail.",
                "jev_scores": scores,
            },
            "blocked": False,
            "model_used": jev_model,
        }

    decision, model_name = await _structured_llm_call(
        system_prompt=INPUT_GUARDRAIL_SYSTEM_PROMPT,
        user_prompt=(
            "Earlier user turns (for spotting attacks split across messages):\n"
            + "\n".join(f"- {t}" for t in recent_user_turns)
            + f"\n\nLatest user query (judge this one): {query}"
        ),
        schema_cls=GuardrailDecision,
    )
    return {
        "input_guardrail": decision.model_dump(),
        "blocked": not decision.allowed,
        "model_used": model_name,
    }


async def context_manager_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Assemble system prompt, rolling summary, recent history and the current query.

    History arrives without blocked turns. Past SUMMARY_TRIGGER_MESSAGES, older turns are
    folded into a filtered summary (agent/memory.py) and only the last few stay verbatim.
    """
    customer_label = state.get("customer_label") or "there"
    history = list(state.get("chat_history") or [])
    summary = state.get("conversation_summary") or ""
    memory_info: dict[str, Any] = {"summary_in_context": bool(summary)}

    if len(history) > SUMMARY_TRIGGER_MESSAGES:
        retired, history = history[:-KEEP_RECENT_MESSAGES], history[-KEEP_RECENT_MESSAGES:]
        db = (config.get("configurable") or {}).get("db")
        try:
            info = await roll_summary(
                db=db,
                user_id=state["user_id"],
                session_id=state.get("session_id") or "",
                previous_summary=summary,
                retired=retired,
                llm_call=_structured_llm_call,
            )
            summary = info["summary"]
            memory_info = {"summary_in_context": bool(summary), **info}
        except Exception as exc:
            if db is not None:
                await db.rollback()
            memory_info = {"summary_in_context": bool(summary), "error": type(exc).__name__}
    recent_history = history  # <= SUMMARY_TRIGGER_MESSAGES, or the last KEEP_RECENT after a roll

    context_messages: list[dict[str, str]] = [
        {"role": m["role"], "content": m["content"]}
        for m in recent_history
        if m.get("role") in ("user", "assistant") and m.get("content")
    ]
    context_messages.append({"role": "user", "content": state["user_query"]})

    matched_skills = select_skills(state["user_query"], recent_history)
    active_skill_ids = [s.id for s in matched_skills]
    skill_instructions = format_skills_context(matched_skills)

    return {
        "active_skills": active_skill_ids,
        "skill_instructions": skill_instructions,
        "system_prompt": build_context_system_prompt(customer_label, summary, skill_instructions),
        "memory": memory_info,
        "context_messages": context_messages,
        "iteration": 0,
        "max_iterations": state.get("max_iterations") or 3,
        "tool_results": [],
        "tools_used": [],
    }


async def router_node(state: AgentState) -> dict[str, Any]:
    """Route query to 'blocked', 'simple', or 'complex' using TypeSafe Jev (or RouteDecision fallback)."""
    if state.get("blocked"):
        reason = (state.get("input_guardrail") or {}).get(
            "reason", "Request blocked by input guardrail."
        )
        return {"route": "blocked", "route_reason": reason}

    # Anything about a specific order/refund/payment must go through tools, so the
    # no-tools path can never invent an order fact or a refund status.
    if NEEDS_TOOLS_PATTERN.search(state["user_query"]):
        return {"route": "complex", "route_reason": "Deterministic: order/refund/payment facts need tools"}

    history_preview = "\n".join(
        f"{m['role']}: {m['content']}" for m in (state.get("context_messages") or [])[-5:]
    )

    jev_result = await _jev_decide(
        state_payload={
            "recent_conversation": history_preview,
            "latest_query": state["user_query"],
        },
        questions=JEV_ROUTER_QUESTIONS,
    )
    if jev_result is not None:
        scores, jev_model = jev_result
        is_complex = scores["needs_tools"] >= JEV_THRESHOLD
        return {
            "route": "complex" if is_complex else "simple",
            "route_reason": f"TypeSafe Jev needs_tools P(yes)={scores['needs_tools']:.3f}",
            "model_used": jev_model,
        }

    decision, model_name = await _structured_llm_call(
        system_prompt=ROUTER_SYSTEM_PROMPT,
        user_prompt=f"Recent conversation:\n{history_preview}\n\nLatest query: {state['user_query']}",
        schema_cls=RouteDecision,
    )
    return {
        "route": decision.route,
        "route_reason": decision.reason,
        "model_used": model_name,
    }


async def simple_answer_node(state: AgentState) -> dict[str, Any]:
    """Answer simple conversational or general policy queries directly."""
    reply, model_name = await _text_llm_call(
        system_prompt=state["system_prompt"],
        messages=state["context_messages"],
    )
    return {"draft_reply": reply, "model_used": model_name}


async def planner_node(state: AgentState) -> dict[str, Any]:
    """Plan which tools to invoke next, incorporating any evaluator feedback from replanning."""
    tool_results = state.get("tool_results") or []
    feedback = state.get("evaluator_feedback") or ""

    user_prompt = (
        f"User query: {state['user_query']}\n\n"
        f"Recent context:\n{json.dumps(state.get('context_messages', [])[-4:], ensure_ascii=False)}\n\n"
        f"Tool results gathered so far:\n{json.dumps(tool_results, ensure_ascii=False)}\n\n"
        f"Evaluator feedback (if replanning): {feedback or 'None'}"
    )
    decision, model_name = await _structured_llm_call(
        system_prompt=build_planner_system_prompt(
            TOOL_DESCRIPTIONS, state.get("skill_instructions") or ""
        ),
        user_prompt=user_prompt,
        schema_cls=PlannerDecision,
    )
    return {
        "plan": [tc.model_dump() for tc in decision.tool_calls][:MAX_TOOL_CALLS_PER_STEP],
        "planner_reasoning": (decision.reasoning or "")[:600],
        "model_used": model_name,
    }


async def tool_caller_node(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
    """Execute planned tools with server-bound db session and authenticated user_id."""
    configurable = config.get("configurable") or {}
    db = configurable.get("db")
    user_id = state["user_id"]

    plan = state.get("plan") or []
    results = list(state.get("tool_results") or [])
    tools_used = list(state.get("tools_used") or [])

    # Every read tool runs as the read-only DB role, RLS-pinned to this customer.
    # Only submit_refund_request (which merely stages a pending action) uses the owner session.
    async with readonly_session(user_id) as ro_db:
        for call in plan:
            name = call.get("tool_name")
            fn = TOOL_REGISTRY.get(name)
            if not fn:
                results.append({"tool": name, "result": {"error": f"Unknown tool: {name}"}})
                continue

            tool_db = db if name in OWNER_SESSION_TOOLS else ro_db
            kwargs: dict[str, Any] = {
                "db": tool_db,
                "user_id": user_id,
                "session_id": state.get("session_id") or "",
                "user_query": state["user_query"],
            }
            for key in (
                "order_id", "reason", "sql", "query", "product_id", "product_name", "category",
                "min_rating", "min_reviews", "min_price", "max_price", "sort_by",
            ):
                if call.get(key) is not None:
                    kwargs[key] = call[key]

            try:
                output = await fn(**kwargs)
            except Exception as exc:
                await tool_db.rollback()
                output = {
                    "error": "This action could not be completed.",
                    "error_type": type(exc).__name__,
                }

            results.append({"tool": name, "result": output})
            if name not in tools_used:
                tools_used.append(name)

    return {
        "tool_results": results,
        "tools_used": tools_used,
        "iteration": (state.get("iteration") or 0) + 1,
    }


async def evaluator_node(state: AgentState) -> dict[str, Any]:
    """Check whether gathered tool outputs are sufficient or if planner must replan."""
    iteration = state.get("iteration") or 0
    max_iterations = state.get("max_iterations") or 3
    plan = state.get("plan") or []
    tool_results = state.get("tool_results") or []

    if iteration >= max_iterations or len(plan) == 0:
        return {"is_sufficient": True, "evaluator_feedback": ""}

    user_prompt = (
        f"User query: {state['user_query']}\n\n"
        f"Tool results:\n{json.dumps(tool_results, ensure_ascii=False)}"
    )
    decision, model_name = await _structured_llm_call(
        system_prompt=EVALUATOR_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        schema_cls=EvaluatorDecision,
    )
    return {
        "is_sufficient": decision.is_sufficient,
        "evaluator_feedback": decision.feedback,
        "model_used": model_name,
    }


async def answer_generation_node(state: AgentState) -> dict[str, Any]:
    """Synthesize final customer-facing answer grounded strictly in verified tool outputs."""
    tool_results = state.get("tool_results") or []
    reply, model_name = await _text_llm_call(
        system_prompt=build_answer_system_prompt(state["system_prompt"], tool_results),
        messages=state["context_messages"],
    )
    return {"draft_reply": reply, "model_used": model_name}


async def output_guardrail_node(state: AgentState) -> dict[str, Any]:
    """Enforce output safety, leak redaction, and safe refusal messaging."""
    if state.get("blocked"):
        # Customer-facing refusal: never name the guardrail, model, category or internal
        # reason (those stay in the trace). Plain, truthful, and the same shape every time.
        category = (state.get("input_guardrail") or {}).get("category") or ""
        if category == "off_topic_coding":
            lead = (
                "I can only help with your OrderDesk orders, products, deliveries, payments "
                "and refunds."
            )
        elif category == "pii_or_secret_request":
            lead = "I can only help with your own account and orders."
        else:
            lead = "I can't help with that request."
        return {
            "final_reply": (
                f"{lead}\n\nIf you'd like, I can check your orders, track a delivery, look up "
                "products, or see whether an order is eligible for a refund."
            )
        }

    text = sanitize_output_text(state.get("draft_reply") or "")
    if claims_unperformed_action(text):
        return {"final_reply": SAFE_ACTION_REPLY, "output_flag": "false_action_claim"}

    jev_out = await _jev_decide(
        state_payload={"assistant_reply": text},
        questions=JEV_OUTPUT_GUARDRAIL_QUESTIONS,
    )
    if jev_out is not None:
        scores, _ = jev_out
        if scores["leaks_secrets"] >= JEV_THRESHOLD:
            return {
                "final_reply": "I couldn't share that response safely. Please rephrase your support question."
            }

    return {"final_reply": text or "I couldn't generate a response. Please try again."}
