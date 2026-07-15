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
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Type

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
