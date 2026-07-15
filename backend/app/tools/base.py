from abc import ABC, abstractmethod
from typing import List, Dict, Any, Type
from pydantic import BaseModel, Field

from enum import Enum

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
    DESIGN_SYSTEM = "design_system"
    SCREEN_DESIGN = "screen_design"
    USABILITY_TEST = "usability_test"
    HANDOFF_SPEC = "handoff_spec"

class Artifact(BaseModel):
    id: str
    type: UXArtifactType  # Validated against UX Artifact Taxonomy
    version: int
    status: str = "draft"  # draft/in-review/approved/superseded/rejected
    depends_on: List[str] = Field(default_factory=list)
    created_by_tool: str
    reasoning: str
    content: Dict[str, Any]  # The actual artifact payload

class UXTool(ABC):
    name: str
    description: str
    preconditions: str  # When to use it / preconditions
    postconditions: str  # When NOT to use it / output expectations
    input_schema: Type[BaseModel]
    
    @abstractmethod
    def execute(self, inputs: Dict[str, Any], context: Dict[str, Any]) -> Artifact:
        """
        Executes the tool with the given inputs and context, returning a versioned Artifact.
        """
        pass

    def to_llm_tool_definition(self) -> Dict[str, Any]:
        """
        Converts the tool definition into a format suitable for LLM tool calling.
        """
        return {
            "name": self.name,
            "description": f"{self.description}\nPreconditions: {self.preconditions}\nPostconditions: {self.postconditions}",
            "parameters": self.input_schema.model_json_schema()
        }
