from typing import Any

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from agent.nodes import (
    answer_generation_node,
    context_manager_node,
    evaluator_node,
    input_guardrail_node,
    output_guardrail_node,
    planner_node,
    router_node,
    simple_answer_node,
    tool_caller_node,
)
from agent.schemas import AgentRunResult, AgentState


def _route_after_router(state: AgentState) -> str:
    route = state.get("route", "simple")
    if route == "blocked":
        return "output_guardrail"
    if route == "complex":
        return "planner"
    return "simple_answer"


def _route_after_evaluator(state: AgentState) -> str:
    if state.get("is_sufficient", True):
        return "answer_generation"
    return "planner"


def build_orderdesk_graph():
    builder = StateGraph(AgentState)

    builder.add_node("input_guardrail", input_guardrail_node)
    builder.add_node("context_manager", context_manager_node)
    builder.add_node("router", router_node)
    builder.add_node("simple_answer", simple_answer_node)
    builder.add_node("planner", planner_node)
    builder.add_node("tool_caller", tool_caller_node)
    builder.add_node("evaluator", evaluator_node)
    builder.add_node("answer_generation", answer_generation_node)
    builder.add_node("output_guardrail", output_guardrail_node)

    builder.add_edge(START, "input_guardrail")
    builder.add_edge("input_guardrail", "context_manager")
    builder.add_edge("context_manager", "router")

    builder.add_conditional_edges(
        "router",
        _route_after_router,
        {
            "output_guardrail": "output_guardrail",
            "simple_answer": "simple_answer",
            "planner": "planner",
        },
    )

    builder.add_edge("simple_answer", "output_guardrail")
    builder.add_edge("planner", "tool_caller")
    builder.add_edge("tool_caller", "evaluator")

    builder.add_conditional_edges(
        "evaluator",
        _route_after_evaluator,
        {
            "planner": "planner",
            "answer_generation": "answer_generation",
        },
    )

    builder.add_edge("answer_generation", "output_guardrail")
    builder.add_edge("output_guardrail", END)

    return builder.compile()


orderdesk_graph = build_orderdesk_graph()


def get_workflow_mermaid() -> str:
    return orderdesk_graph.get_graph().draw_mermaid()


async def run_orderdesk_agent(
    *,
    user_query: str,
    chat_history: list[dict[str, str]],
    user_id: int,
    session_id: str,
    customer_label: str,
    db: AsyncSession,
) -> AgentRunResult:
    initial_state: AgentState = {
        "user_query": user_query,
        "chat_history": chat_history,
        "user_id": user_id,
        "session_id": session_id,
        "customer_label": customer_label,
        "max_iterations": 3,
    }
    final_state: dict[str, Any] = await orderdesk_graph.ainvoke(
        initial_state,
        config={"configurable": {"db": db}},
    )
    return AgentRunResult(
        reply=final_state.get("final_reply", ""),
        route=final_state.get("route", "simple"),
        tools_used=final_state.get("tools_used", []),
        model=final_state.get("model_used", "unknown"),
        blocked=bool(final_state.get("blocked", False)),
        steps=int(final_state.get("iteration", 0)),
    )
