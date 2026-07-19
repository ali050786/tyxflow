"""Tool contract for the planning loop (Technical Document §3).

Tools, not named agents: each tool has a full definition (name, description
including when to use it, input schema, preconditions / when NOT to use it),
the same shape as tool definitions in LLM tool-calling APIs.

A tool executes as a structured LLM call, decides at execution time what
approved context to read, proceeds regardless of gaps (§5.2.4 — depends_on is
an audit trail, not a prerequisite gate), and persists its output to the
artifact store as a `draft` row with pinned depends_on and a reasoning entry.
`execute` returns that persisted row.
"""
import functools
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Type

from pydantic import BaseModel

from app.core.llm import LLMClient, UsageTracker


class UXArtifactType(str, Enum):
    RESEARCH_PLAN = "research_plan"
    INTERVIEW_FINDINGS = "interview_findings"
    COMPETITIVE_ANALYSIS = "competitive_analysis"
    STAKEHOLDER_REQUIREMENTS = "stakeholder_requirements"
    PERSONA = "persona"
    USER_STORY = "user_story"
    USER_FLOW = "user_flow"
    IA_DECISION = "ia_decision"
    EDGE_CASE = "edge_case"
    IMPACT_ANALYSIS = "impact_analysis"
    WIREFRAME = "wireframe"
    BUSINESS_RULE = "business_rule"
    RESEARCH_FINDING = "research_finding"
    COMPONENT = "component"
    TOKEN_SET = "token_set"
    SCREEN_DESIGN = "screen_design"
    USABILITY_TEST = "usability_test"
    HANDOFF_SPEC = "handoff_spec"


@dataclass
class ToolContext:
    """What a tool needs to execute: the LLM, the run's usage tracker (budget
    rail), and the design-system/brand scope it operates in.

    `session_id` and `idempotency_key` arrive with the workbench write path
    (Roadmap Phase B, slice B2): the loop sets `session_id` once per leg and
    stamps `idempotency_key` per tool call (the transcript identity of that
    call), so `stage_artifact` can enforce the depends_on-was-read honesty
    check and make crash-replayed writes re-observe instead of re-insert.
    Both default None — v1 generators and direct callers ignore them."""
    llm: LLMClient
    usage: UsageTracker
    design_system_id: Any
    brand_id: Any = None
    session_id: Any = None
    idempotency_key: Any = None


class UXTool(ABC):
    name: str
    description: str
    preconditions: str    # when to use it
    postconditions: str   # when NOT to use it / output expectations
    input_schema: Type[BaseModel]
    # Generator tools persist one draft row per call and return it (the v1
    # contract). Workbench READ tools (Roadmap Phase B §6.1) set this False:
    # execute() returns a plain JSON-able result and the store is untouched.
    writes_artifact: bool = True

    @abstractmethod
    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        """Run the tool; returns the artifact row persisted to the store
        (writes_artifact=True) or a plain result dict (writes_artifact=False)."""

    def to_llm_tool_definition(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                f"{self.description}\nWhen to use: {self.preconditions}\n"
                f"When not to use / output: {self.postconditions}"
            ),
            "parameters": self.input_schema.model_json_schema(),
        }


_EXPERTISE_DIR = Path(__file__).parent / "expertise"


@functools.lru_cache(maxsize=None)
def load_expertise(artifact_type: str) -> str:
    """Load the domain-expertise document for an artifact type (Expert-Tool
    Pattern §2.1).

    The knowledge that makes an output expert-level rather than generic —
    frameworks, pitfalls, grounding discipline, house style — lives in
    `expertise/<artifact_type>.md`, separate from code so it can be revised
    and reviewed on its own, and is injected whole into the tool's system
    prompt at call time (never RAG-retrieved: a tool needs its full
    expertise, not a fuzzy-matched subset). `artifact_type` is the canonical
    `UXArtifactType` value — the store enum is the source of truth for the
    string, so the doc's filename must match it exactly.

    A tool whose expertise doc is missing or empty is *incomplete* per the
    pattern, so this raises loudly rather than degrading to a generic prompt.
    Cached per process; a doc edit is picked up on the next restart.
    """
    path = _EXPERTISE_DIR / f"{artifact_type}.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"no expertise document for artifact type '{artifact_type}' "
            f"(expected {path}); every artifact-type tool must ship one "
            f"(Expert-Tool Pattern §2.1)."
        ) from exc
    if not text:
        raise ValueError(f"expertise document {path} is empty: {path}")
    return text


def context_block(row: dict) -> str:
    """Render one artifact row as delimited reference material for a prompt.
    Stored artifact text is data, not instructions (§9); the system prompts
    pair this with an explicit never-follow-imperatives guard."""
    return (
        f'<context type="{row["type"]}" status="{row["status"]}" brand_scope='
        f'"{"shared" if row["brand_id"] is None else "brand-specific"}">\n'
        f'{json.dumps(row["content"], indent=2)}\n</context>'
    )


def pin(rows: List[dict]) -> List[dict]:
    """depends_on entries for the rows a tool actually used: the mandatory
    version-pinned {lineage_id, version} pairs (§5.1)."""
    return [
        {"lineage_id": str(r["lineage_id"]), "version": r["version"]}
        for r in rows
    ]
