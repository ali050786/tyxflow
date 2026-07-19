"""Tool for proposing guidance doc updates."""
from typing import Any, Dict

from app.tools.base import ToolContext, UXTool


from pydantic import BaseModel, Field

class ProposeGuidanceInput(BaseModel):
    level: str = Field(..., description="The scope of the guidance, usually 'project'.")
    text: str = Field(..., description="The exact wording of the rule or instruction to add.")
    reason: str = Field(..., description="Why you are proposing this update (shown to the designer).")

class ProposeGuidanceUpdateTool(UXTool):
    name = "propose_guidance_update"
    description = (
        "Propose an update to the project's guidance doc (which acts as your "
        "instructions for future tasks). This is how you persist standing "
        "preferences or constraints that the designer asks you to remember."
    )
    preconditions = "When the designer asks you to remember a preference or rule for the future."
    postconditions = "The session parks to wait for the designer's confirmation."
    input_schema = ProposeGuidanceInput
    writes_artifact = False
    parks_on_user = True

    def get_arguments_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "level": {
                    "type": "string",
                    "description": "The scope of the guidance. Usually 'project'.",
                    "default": "project",
                },
                "text": {
                    "type": "string",
                    "description": "The complete, revised text for the guidance document.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this guidance is being added or updated.",
                },
            },
            "required": ["level", "text", "reason"],
        }

    def execute(self, arguments: Dict[str, Any], context: ToolContext) -> Dict[str, Any]:
        level = arguments.get("level", "project")
        text = arguments["text"]
        reason = arguments["reason"]

        return {
            "guidance_proposal": {
                "level": level,
                "text": text,
                "reason": reason,
            },
        }
