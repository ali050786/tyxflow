import uuid
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field
from app.tools.base import UXTool, Artifact

class GeneratePersonaInput(BaseModel):
    project_description: str = Field(..., description="High-level description of the enterprise project.")
    target_audience: str = Field(..., description="Target user group or demographic.")
    persona_name: Optional[str] = Field(None, description="Optional name for the persona. If not provided, one will be generated.")
    focus_goals: Optional[List[str]] = Field(default_factory=list, description="Specific goals/needs this persona should focus on.")

class GeneratePersonaTool(UXTool):
    name = "generate_persona"
    description = "Generates a detailed user persona for target products based on project description and audience constraints."
    preconditions = "Should be called during definition/research phase or when a target audience represents a new user segment."
    postconditions = "Produces a versioned persona artifact containing demographic details, behaviors, goals, frustrations, and design implications."
    input_schema = GeneratePersonaInput

    def execute(self, inputs: Dict[str, Any], context: Dict[str, Any]) -> Artifact:
        # Validate inputs
        validated_inputs = self.input_schema(**inputs)
        
        name = validated_inputs.persona_name or "Alex Mercer"
        audience = validated_inputs.target_audience
        project = validated_inputs.project_description
        
        # Here we mock the LLM output. In production, this will invoke Claude or Gemini API.
        # Let's check if we can simulate a response.
        content = {
            "name": name,
            "role": "Lead Operations Manager",
            "demographics": {
                "age": 34,
                "education": "B.Sc. in Operations Management",
                "tech_savviness": "High (Desktop & Mobile)"
            },
            "behaviors": [
                "Frequently multitasks across 4-5 open tabs",
                "Relies heavily on keyboard shortcuts",
                "Prefers dense tables over large cards/whitespace"
            ],
            "goals": validated_inputs.focus_goals or [
                "Reduce daily report generation time from 15 minutes to under 2 minutes",
                "Easily spot anomalies in system performance dashboards"
            ],
            "frustrations": [
                "Slow page loads causing flow interruption",
                "Unclear error messages that don't explain how to resolve the issue"
            ],
            "design_implications": [
                "Implement robust keyboard shortcuts for navigation",
                "Design dense list views with customizable column layouts"
            ]
        }
        
        artifact_id = f"art_persona_{uuid.uuid4().hex[:8]}"
        reasoning = f"Generated persona '{name}' focusing on {audience} for project: '{project}'."
        
        return Artifact(
            id=artifact_id,
            type="persona",
            version=1,
            status="draft",
            depends_on=[],
            created_by_tool=self.name,
            reasoning=reasoning,
            content=content
        )
