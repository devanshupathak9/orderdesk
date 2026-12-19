"""Per-run agent traces for the public /traces audit page.

Traces record what each graph node decided (guardrail verdicts, route, planned tool calls,
tool results, evaluator feedback, replies) and how long it took. They never store system
prompts or the full context sent to the model, and every string goes through the same
output redaction as customer replies, so the trace page cannot become a leak channel.
"""
import json
from typing import Any

from agent.guardrails import sanitize_output_text

MAX_STR = 1500
MAX_JSON = 6000

# State keys that must never be persisted into a public trace.
_NEVER_TRACE = {"system_prompt", "skill_instructions", "context_messages", "chat_history", "customer_label"}

_NODE_FIELDS: dict[str, tuple[str, ...]] = {
    "input_guardrail": ("input_guardrail", "blocked"),
    "context_manager": (),
    "router": ("route", "route_reason"),
    "simple_answer": ("draft_reply",),
    "planner": ("planner_reasoning", "plan"),
    "tool_caller": ("tool_results",),
    "evaluator": ("is_sufficient", "evaluator_feedback"),
    "answer_generation": ("draft_reply",),
    "output_guardrail": ("final_reply", "output_flag"),
}


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        text = sanitize_output_text(value)
        return text if len(text) <= MAX_STR else text[:MAX_STR] + "…"
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k not in _NEVER_TRACE and k != "db"}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(str(value))


def _cap_size(data: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps(data, ensure_ascii=False, default=str)
    if len(raw) <= MAX_JSON:
        return data
    return {"truncated": True, "preview": raw[:MAX_JSON] + "…"}


def summarize_node_update(
    node: str, update: dict[str, Any] | None, prev_tool_count: int
) -> dict[str, Any]:
    update = update or {}
    if node == "context_manager":
        msgs = update.get("context_messages") or []
        return _cap_size(
            _clean(
                {
                    "history_turns": max(len(msgs) - 1, 0),
                    "memory": update.get("memory") or {},
                    "active_skills": update.get("active_skills") or [],
                }
            )
        )

    fields = _NODE_FIELDS.get(node, tuple(k for k in update if k not in _NEVER_TRACE))
    data: dict[str, Any] = {}
    for key in fields:
        if key not in update:
            continue
        if key == "tool_results":
            data["tool_calls"] = (update.get("tool_results") or [])[prev_tool_count:]
        else:
            data[key] = update[key]
    if "model_used" in update:
        data["model"] = update["model_used"]
    return _cap_size(_clean(data))


def make_step(node: str, ms: int, data: dict[str, Any]) -> dict[str, Any]:
    return {"node": node, "ms": int(ms), "data": data}
