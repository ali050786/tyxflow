"""The v0 request/response shape (roadmap Phase 0; Technical Document §2).

A natural-language request in; a run result out: the artifacts created or
updated, plus the plan and reasoning that produced them. The frontend renders
this as chat-left (plan + reasoning log) / artifact-panel-right (artifacts).
"""
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    """A natural-language request against one design system."""
    request: str = Field(..., min_length=1, description="Natural-language UX request.")
    design_system_id: Optional[UUID] = Field(
        None, description="Target design system; defaults to the synthetic fixture in v1."
    )
    brand_id: Optional[UUID] = Field(
        None, description="Optional brand scope. Null means shared/brand-agnostic work."
    )
    llm_provider: Optional[Literal["groq", "openrouter", "anthropic"]] = Field(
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


class ResumeRequest(BaseModel):
    """The human's batched call on a paused run's consolidated review."""
    decision: Literal["approve", "reject"]
    notes: Optional[str] = Field(
        None, description="Optional context for the why-trail."
    )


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
