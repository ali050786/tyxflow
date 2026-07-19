"""The v0 request/response shape (roadmap Phase 0; Technical Document §2).

A natural-language request in; a run result out: the artifacts created or
updated, plus the plan and reasoning that produced them. The frontend renders
this as chat-left (plan + reasoning log) / artifact-panel-right (artifacts).
"""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    """A natural-language request against one design system."""
    request: str = Field(..., min_length=1, description="Natural-language UX request.")
    session_id: Optional[UUID] = Field(
        None,
        description="Chat session this run belongs to. When set, the run is "
                    "persisted (message + run record) and the design system is "
                    "resolved from the session's project — the design_system_id "
                    "field below is IGNORED. Null = legacy unpersisted path.",
    )
    design_system_id: Optional[UUID] = Field(
        None,
        description="Target design system; defaults to the synthetic fixture in "
                    "v1. Ignored when session_id is set (the project decides).",
    )
    brand_id: Optional[UUID] = Field(
        None, description="Optional brand scope. Null means shared/brand-agnostic work."
    )
    llm_provider: Optional[Literal["groq", "openrouter", "deepseek", "anthropic"]] = Field(
        None,
        description="LLM provider for this run (UI dropdown). Null = auto "
                    "(free harness tiers; Claude is never chosen implicitly).",
    )


class PlanStep(BaseModel):
    """One step the planner decided on, with the why-trail entry for it."""
    tool: str
    args: Dict[str, Any] = Field(default_factory=dict)
    reasoning: str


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


class ResumeRequest(BaseModel):
    """The human's batched call on a paused run's consolidated review."""
    decision: Literal["approve", "reject"]
    notes: Optional[str] = Field(
        None, description="Optional context for the why-trail."
    )


class ArtifactEditRequest(BaseModel):
    """A human canvas edit (Artifact Display §5): the edited layer-1 content
    for a user_flow / ia_decision. It is written as a new human-attributed
    version of the same lineage — never an in-place mutation."""
    content: Dict[str, Any] = Field(..., description="The full edited artifact content.")
    note: Optional[str] = Field(None, description="Optional why-trail note for the edit.")


class RunResult(BaseModel):
    """What a run produced and why. Every run is traceable end-to-end by run_id."""
    run_id: UUID
    request: str
    design_system_id: UUID
    brand_id: Optional[UUID] = None
    status: Literal["completed", "failed", "out_of_budget", "awaiting_review"]
    plan: List[PlanStep]
    artifacts_created: List[ArtifactOut] = Field(default_factory=list)
    artifacts_updated: List[ArtifactOut] = Field(default_factory=list)
    reasoning_log: List[str] = Field(default_factory=list)
    # Set only when status is awaiting_review: the one consolidated review —
    # what auto-updates, what needs the human's call. Resume the run with
    # POST /runs/{run_id}/resume.
    review: Optional[Dict[str, Any]] = None
    # Set only for persisted runs (session_id was provided): where the run and
    # its messages were logged, so the frontend can attach them to the session.
    session_id: Optional[UUID] = None
    project_id: Optional[UUID] = None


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
