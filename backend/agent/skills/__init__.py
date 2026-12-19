"""Procedural memory loader and intent linker for OrderDesk skills.

Skills are read-only server-side SOPs (Markdown files in ``agent/skills/*.md``).
They encode *how* the agent should execute workflows (refund handling, product
catalog + ratings/reviews support) and are linked selectively into context per turn.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class SkillSpec:
    id: str
    title: str
    description: str
    triggers: tuple[str, ...]
    instructions: str


def _parse_skill_file(path: Path) -> SkillSpec:
    raw = path.read_text(encoding="utf-8").strip()
    meta: dict[str, Any] = {}
    body = raw

    if raw.startswith("---\n"):
        parts = raw.split("\n---\n", 1)
        if len(parts) == 2:
            header, body = parts[0][4:], parts[1].strip()
            current_list_key: str | None = None
            for line in header.splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped.startswith("- ") and current_list_key:
                    meta.setdefault(current_list_key, []).append(stripped[2:].strip())
                    continue
                if ":" in line:
                    key, val = line.split(":", 1)
                    key = key.strip()
                    val = val.strip()
                    if val == "":
                        current_list_key = key
                        meta[key] = []
                    else:
                        current_list_key = None
                        meta[key] = val

    skill_id = str(meta.get("id") or path.stem).strip()
    title = str(meta.get("title") or skill_id).strip()
    description = str(meta.get("description") or "").strip()
    triggers = tuple(str(t).lower() for t in (meta.get("triggers") or []) if str(t).strip())
    return SkillSpec(
        id=skill_id,
        title=title,
        description=description,
        triggers=triggers,
        instructions=body,
    )


@lru_cache(maxsize=1)
def load_skills() -> dict[str, SkillSpec]:
    skills: dict[str, SkillSpec] = {}
    for md_path in sorted(SKILLS_DIR.glob("*.md")):
        spec = _parse_skill_file(md_path)
        skills[spec.id] = spec
    return skills


def list_skill_summaries() -> list[dict[str, str]]:
    return [
        {"id": s.id, "title": s.title, "description": s.description}
        for s in load_skills().values()
    ]


def _matches_skill(text: str, spec: SkillSpec) -> bool:
    lowered = text.lower()
    for trig in spec.triggers:
        if " " in trig:
            if trig in lowered:
                return True
        elif re.search(rf"\b{re.escape(trig)}\w*", lowered):
            return True
    return False


def select_skills(
    user_query: str,
    recent_messages: list[dict[str, str]] | None = None,
) -> list[SkillSpec]:
    """Select active procedural skills from the current query (and recent user turns for short follow-ups)."""
    skills = load_skills()
    query = (user_query or "").strip()
    selected = [spec for spec in skills.values() if _matches_skill(query, spec)]

    # If the latest turn is a short follow-up ("what about its reviews?", "order 1", "yes do that"),
    # inherit skill matching from the last 2 non-blocked user messages so SOP stays linked.
    if not selected and recent_messages:
        recent_user_text = " ".join(
            m.get("content", "")
            for m in recent_messages[-4:]
            if m.get("role") == "user" and m.get("content")
        )
        selected = [spec for spec in skills.values() if _matches_skill(recent_user_text, spec)]

    return selected


def format_skills_context(skills: list[SkillSpec]) -> str:
    """Format active skills into a bounded procedural memory block for prompts."""
    if not skills:
        index_lines = [
            f"- {s['id']}: {s['description']}" for s in list_skill_summaries()
        ]
        if not index_lines:
            return ""
        return (
            "Procedural memory index (available SOPs; invoke tools if order/product support is needed):\n"
            + "\n".join(index_lines)
        )

    blocks = [
        f"### Skill `{s.id}` — {s.title}\n{s.instructions}"
        for s in skills
    ]
    return (
        "Active procedural skills (follow these SOP steps alongside security rules):\n"
        "<procedural_skills>\n"
        + "\n\n".join(blocks)
        + "\n</procedural_skills>"
    )
