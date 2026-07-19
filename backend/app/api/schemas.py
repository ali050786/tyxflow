"""API request/response shapes (Technical Document §2; Roadmap Phase A).

v2: a designer message opens a streamed session turn (SSE event protocol,
Architecture §11) instead of a blocking run. The artifact/project/session
CRUD shapes survive from v1 unchanged.
"""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class SessionMessageRequest(BaseModel):
    """One designer turn on a session: a natural-language message, OR the
    batched decision on a parked consolidated review."""
    text: Optional[str] = Field(
        None, min_length=1, description="Natural-language UX request.")
    decision: Optional[Literal["approve", "reject"]] = Field(
        None, description="Resolve a parked consolidated review instead of "
                          "sending text.")
    notes: Optional[str] = Field(
        None, description="Optional context for the why-trail (with decision).")
    llm_provider: Optional[Literal["groq", "openrouter", "deepseek", "anthropic"]] = Field(
        None,
        description="LLM provider for this turn (UI dropdown). Null = auto "
                    "(free harness tiers; Claude is never chosen implicitly).",
    )

    @model_validator(mode="after")
    def _text_xor_decision(self):
        if bool(self.text) == bool(self.decision):
            raise ValueError("provide exactly one of 'text' or 'decision'")
        return self


class AgentSessionOut(BaseModel):
    """The v2 control-plane state of a session: the state machine, the current
    leg's budget counters, and the parked review payload when present."""
    id: UUID
    project_id: UUID
    status: Literal["running", "parked_on_user", "parked_on_review", "done"]
    prompt_tokens: int
    completion_tokens: int
    steps: int
    pending_review: Optional[Dict[str, Any]] = None
    llm_provider: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class EventOut(BaseModel):
    """One persisted session event — the reconnect-replay read path."""
    session_id: UUID
    seq: int
    type: str
    payload: Dict[str, Any]
    created_at: datetime


class ArtifactOut(BaseModel):
    """An artifact row as surfaced to the workspace panel (mirrors §5.1)."""
    row_id: UUID
    lineage_id: UUID
    version: int
    design_system_id: UUID
    brand_id: Optional[UUID] = None
    forked_from: Optional[UUID] = None
    type: str
    status: Literal["draft", "in_review", "approved", "superseded", "rejected"]
    content: Dict[str, Any]
    depends_on: List[Dict[str, Any]] = Field(default_factory=list)
    created_by: Dict[str, str]
    reasoning: Optional[str] = None
    # Model-authored render for persona/user_story/wireframe; NULL for every
    # other type (requirement: ai-crafted-html-rendering §2).
    rendered_html: Optional[str] = None


class ArtifactEditRequest(BaseModel):
    """A human canvas edit (Artifact Display §5): the edited layer-1 content
    for a user_flow / ia_decision. It is written as a new human-attributed
    version of the same lineage — never an in-place mutation."""
    content: Dict[str, Any] = Field(..., description="The full edited artifact content.")
    note: Optional[str] = Field(None, description="Optional why-trail note for the edit.")


# --- Projects, chat sessions, run history ------------------------------------

class ProjectCreateRequest(BaseModel):
    """Create a new project (owns a fresh, isolated design system)."""
    name: str = Field(..., min_length=1, max_length=120, description="Project name.")
    design_system_id: Optional[UUID] = Field(
        None,
        description="Optional existing design system to share. If absent, a fresh one is created.",
    )


class ProjectUpdateRequest(BaseModel):
    """Rename an existing project."""
    name: str = Field(..., min_length=1, max_length=120, description="New project name.")


class ProjectOut(BaseModel):
    """A project: the container owning one design system and its chat sessions."""
    id: UUID
    name: str
    design_system_id: UUID
    created_at: datetime


class SessionOut(BaseModel):
    """A chat session within a project. `title` is NULL until the first message."""
    id: UUID
    project_id: UUID
    title: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    """One persisted chat message; `run_id` links it to the run it triggered."""
    id: UUID
    session_id: UUID
    role: Literal["user", "assistant"]
    text: str
    run_id: Optional[UUID] = None
    created_at: datetime


class RunRecordOut(BaseModel):
    """A durable run record. With status 'awaiting_review', result_summary
    carries the review payload — the parked-review reload path."""
    id: UUID
    project_id: UUID
    session_id: UUID
    request_text: str
    status: Literal["running", "completed", "awaiting_review",
                    "out_of_budget", "failed"]
    result_summary: Optional[Dict[str, Any]] = None
    created_at: datetime
    finished_at: Optional[datetime] = None
