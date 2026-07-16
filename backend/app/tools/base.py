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
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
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
    rail), and the design-system/brand scope it operates in."""
    llm: LLMClient
    usage: UsageTracker
    design_system_id: Any
    brand_id: Any = None


class UXTool(ABC):
    name: str
    description: str
    preconditions: str    # when to use it
    postconditions: str   # when NOT to use it / output expectations
    input_schema: Type[BaseModel]

    @abstractmethod
    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        """Run the tool; returns the artifact row persisted to the store."""

    def to_llm_tool_definition(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": (
                f"{self.description}\nWhen to use: {self.preconditions}\n"
                f"When not to use / output: {self.postconditions}"
            ),
            "parameters": self.input_schema.model_json_schema(),
        }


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
