"""Skills — expertise on demand (Roadmap Phase B, slice B4 — Architecture
§6.2).

Each `expertise/*.md` doc is a SKILL: a one-line description rides in the
system prompt (near-zero cost, always visible), and the full document loads
into the model's context only when it invokes `use_skill(name)` — the same
"never RAG a tool's expertise; load the whole doc" rule as v1, but paid only
when relevant. This is what makes the workbench write path expert-grade:
read the store (B1), load the craft (B4), stage the artifact (B2).

New expertise is added by dropping a file — the loader scans the directory
on every prompt assembly, no code change (a dropped file gets the generic
description until it earns a line in DESCRIPTIONS).

The generators still inject their expertise internally (untouched until
their B5 retirements); use_skill is the workbench's path to the same docs.
"""
from pathlib import Path
from typing import Any, Dict, List

from pydantic import BaseModel, Field

from app.tools.base import ToolContext, UXTool, load_expertise

SKILLS_DIR = Path(__file__).parent / "expertise"

# One line per skill for the system prompt — the pitch, never the content.
# A doc without an entry falls back to a generic line, so drop-a-file works.
DESCRIPTIONS: Dict[str, str] = {
    "persona": "evidence-grounded personas — JTBD framing, concrete "
               "behaviors, design implications",
    "user_story": "user stories with testable Given/When/Then acceptance "
                  "criteria",
    "user_flow": "flow graphs with the unhappy paths — the house method, "
                 "step by step: cancel/back/error branches, stable ids",
    "ia_decision": "navigation trees with a recorded organising principle "
                   "and rationale",
    "edge_case": "edge cases across the canonical state categories, tied "
                 "to real flow nodes",
    "wireframe": "layout specs composed from approved design-system "
                 "components — archetypes, regions, hierarchy",
}


def list_skills() -> List[Dict[str, str]]:
    """Every skill on disk, name + one-line description. A fresh directory
    scan each call — dropping a new expertise file needs no restart."""
    skills = []
    for path in sorted(SKILLS_DIR.glob("*.md")):
        name = path.stem
        skills.append({
            "name": name,
            "description": DESCRIPTIONS.get(
                name, f"working expertise for '{name}' artifacts"),
        })
    return skills


def skills_block() -> str:
    """The system-prompt block: descriptions only. Full content enters
    context exclusively through a use_skill tool result."""
    lines = "\n".join(f"- {s['name']}: {s['description']}"
                      for s in list_skills())
    return (
        "Skills — deep working expertise, loaded on demand. Before crafting "
        "an artifact type YOURSELF (with stage_artifact), load its skill "
        "with use_skill(name) and follow it; the one-liners below are only "
        "the catalogue:\n" + lines
    )


class UseSkillInput(BaseModel):
    name: str = Field(
        ..., description="The skill to load, e.g. 'user_flow' — one of the "
                         "names listed in the system prompt's skills "
                         "catalogue.")


class UseSkillTool(UXTool):
    name = "use_skill"
    description = (
        "Loads one skill's FULL expertise document into your context — the "
        "frameworks, house method, pitfalls, and style contract for that "
        "artifact type. The system prompt lists only one-line descriptions; "
        "this is how you get the craft itself."
    )
    preconditions = (
        "Use before crafting an artifact type yourself with stage_artifact, "
        "or when judging existing artifacts of that type in depth."
    )
    postconditions = (
        "Writes nothing. Load a skill once per session — the document stays "
        "in your context; do not reload it. Generator tools already carry "
        "their own expertise internally and need no skill loaded first."
    )
    input_schema = UseSkillInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        name = validated.name.strip()
        try:
            expertise = load_expertise(name)
        except (FileNotFoundError, ValueError):
            available = ", ".join(s["name"] for s in list_skills())
            raise ValueError(
                f"no skill named {name!r}; available skills: {available}"
            ) from None
        return {"skill": name, "expertise": expertise}
