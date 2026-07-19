"""ask_designer — first-class clarification (Roadmap Phase B, slice B3 —
Architecture §6.1).

The single biggest quality lever v1 lacked: an underspecified brief used to
produce a guessed persona; now the model asks. Decided posture (Architecture
§14.3): when a request is underspecified, the default is a short, BATCHED,
brief-style set of decision-worthy questions *before* generation — one
mini-brief, never a drip of one-off interruptions.

The tool itself only validates and shapes the question; the parking is
harness work, exactly like the review pause: the loop emits
`question.asked`, sets the session `parked_on_user` (the question payload
rides in the session's pending slot for the reload path), persists the
question as the assistant's chat message, and ends the leg. The designer's
answer arrives as the next user message on the same session — the parked
leg's context survives the park, so the model resumes with its own question
and the answer both in view.
"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.tools.base import ToolContext, UXTool

MAX_OPTIONS = 6


class AskDesignerInput(BaseModel):
    question: str = Field(
        ...,
        description="The batched clarification — ONE short mini-brief "
                    "covering every decision-worthy unknown (audience? "
                    "platform? tone?), asked before any generation. Never "
                    "a drip of one-off questions.")
    options: Optional[List[str]] = Field(
        None,
        description=f"Optional suggested answers (max {MAX_OPTIONS}), each "
                    "one-click answerable. The designer can always reply "
                    "with free text instead.")


class AskDesignerTool(UXTool):
    name = "ask_designer"
    description = (
        "Asks the designer a clarifying question and PARKS the session until "
        "they answer — their answer arrives as your next user message, with "
        "this conversation intact. Batch every open decision into ONE "
        "question (a pre-generation mini-brief); never ask one-offs one at "
        "a time."
    )
    preconditions = (
        "Use BEFORE generating when the request is underspecified on a "
        "decision-worthy point (who it is for, which platform, what tone, "
        "which flow variant). Asking beats guessing."
    )
    postconditions = (
        "Writes nothing; produces no artifact. Do not use for questions the "
        "store can answer (search/read first), and do not re-ask once the "
        "designer has answered — proceed with what you were given."
    )
    input_schema = AskDesignerInput
    writes_artifact = False
    parks_on_user = True  # the loop parks the session on a successful call

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        question = validated.question.strip()
        if not question:
            raise ValueError("question must be non-empty")
        options = [o.strip() for o in (validated.options or []) if o.strip()]
        if len(options) > MAX_OPTIONS:
            raise ValueError(
                f"at most {MAX_OPTIONS} options — offer the decision-worthy "
                f"choices, not an exhaustive menu"
            )
        return {
            "question": question,
            "options": options,
            "note": "Question delivered. The session now parks until the "
                    "designer answers; their answer arrives as the next "
                    "user message.",
        }
