import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from typing import List, Optional

from app.agents import graph as agent_graph
from app.api.schemas import (
    ArtifactEditRequest, ArtifactOut, MessageOut, PlanStep, ProjectCreateRequest,
    ProjectOut, ProjectUpdateRequest, ResumeRequest, RunRecordOut, RunRequest,
    RunResult, SessionOut,
)
from app.tools.generate_ia import validate_ia
from app.tools.generate_user_flow import validate_flow
from app.core.config import settings
from app.core.llm import LLMNotConfigured
from app.core.security import BearerTokenMiddleware
from app.db import artifacts as artifact_store
from app.db import workspace
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID

# Rate limiting on the public endpoint (Technical Document §9): protects the
# droplet and the LLM budget from abuse or accidents. Nginx adds a second
# layer in front (deploy/nginx.conf).
logger = logging.getLogger(__name__)

limiter = Limiter(key_func=get_remote_address, default_limits=["60/minute"])

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(BearerTokenMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
    return {"status": "healthy", "project": settings.PROJECT_NAME}


# Sync endpoint on purpose: the loop (LLM calls + Postgres writes) is
# synchronous, and FastAPI runs `def` endpoints in its threadpool.
@app.post(f"{settings.API_V1_STR}/runs", response_model=RunResult)
@limiter.limit("10/minute")
def create_run(request: Request, payload: RunRequest) -> RunResult:
    """Natural-language request in; run result out (Technical Document §2).

    Phase 1: the real planning loop — LLM planner, tool execution writing to
    the artifact store, Langfuse tracing, Neon-checkpointed, budget-railed.

    When a session_id is attached (Requirement: projects-and-chat-sessions),
    the run is also durably logged: the user message, a runs record opened at
    start, and the assistant reply linked to the run. The design system is
    resolved from the session's project — NOT from the payload — so a run can
    never write artifacts against a different design system than the session it
    is logged under (the project-wide-artifacts invariant, §3).
    """
    run_id = uuid.uuid4()

    session = None
    project_id = None
    if payload.session_id is not None:
        session = workspace.get_session(payload.session_id)
        if session is None:
            raise HTTPException(status_code=404,
                                detail=f"session {payload.session_id} not found")
        project = workspace.get_project(session["project_id"])
        if project is None:
            raise HTTPException(status_code=404,
                                detail=f"project {session['project_id']} not found")
        project_id = project["id"]
        design_system_id = project["design_system_id"]  # session decides; payload ignored
    else:
        design_system_id = payload.design_system_id or SYNTH_DESIGN_SYSTEM_ID
    brand_id = payload.brand_id or BRAND_AURABANK

    # Log the user turn + open the run record before invoking the graph, so the
    # record is durable from the start and the session is titled exactly once.
    # Bookkeeping failures here must never block the run itself.
    if session is not None:
        try:
            workspace.add_message(session["id"], "user", payload.request)
            if session.get("title") is None:
                workspace.set_session_title(
                    session["id"], workspace.derive_title(payload.request)
                )
            workspace.create_run(run_id, project_id, session["id"], payload.request)
        except Exception:
            logger.exception("persisting start of run %s failed", run_id)

    try:
        final = agent_graph.run(run_id, payload.request, design_system_id, brand_id,
                                llm_provider=payload.llm_provider)
    except LLMNotConfigured as exc:
        _persist_run_failed(session, run_id, "LLM not configured")
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        logger.exception("run %s failed", run_id)  # keep the traceback in the log
        _persist_run_failed(session, run_id, str(exc))
        raise HTTPException(status_code=500, detail=str(exc))

    result = _run_result(run_id, payload.request, design_system_id, brand_id, final)
    if session is not None:
        result.session_id = session["id"]
        result.project_id = project_id
        _persist_run_end(session["id"], run_id, result)
    return result


@app.post(f"{settings.API_V1_STR}/runs/{{run_id}}/resume", response_model=RunResult)
@limiter.limit("30/minute")
def resume_run(request: Request, run_id: uuid.UUID, payload: ResumeRequest) -> RunResult:
    """Resume a run paused at its consolidated review (Phase 4): the human's
    batched approve/reject re-enters the loop at the interrupt() point on the
    checkpointer and the run continues to completion."""
    try:
        final = agent_graph.resume_run(
            run_id, {"decision": payload.decision, "notes": payload.notes}
        )
    except ValueError as exc:
        code = 404 if "not found" in str(exc) else 409
        raise HTTPException(status_code=code, detail=str(exc))
    except Exception as exc:
        logger.exception("resume of run %s failed", run_id)
        raise HTTPException(status_code=500, detail=str(exc))

    result = _run_result(
        run_id, final.get("user_request", ""),
        uuid.UUID(final["design_system_id"]),
        uuid.UUID(final["brand_id"]) if final.get("brand_id") else None,
        final,
    )

    # If this run was persisted (session attached at create time), log the
    # human's decision as a user turn and update the run record + assistant
    # reply. Legacy unpersisted runs have no runs row — skip cleanly.
    run_row = workspace.get_run(run_id)
    if run_row is not None:
        result.session_id = run_row["session_id"]
        result.project_id = run_row["project_id"]
        decision_text = ("Approve the staged change" if payload.decision == "approve"
                         else "Reject the staged change")
        try:
            workspace.add_message(run_row["session_id"], "user", decision_text)
        except Exception:
            logger.exception("persisting resume decision for run %s failed", run_id)
        _persist_run_end(run_row["session_id"], run_id, result)
    return result


def _run_result(run_id, request_text, design_system_id, brand_id, final) -> RunResult:
    reasoning_log = list(final["logs"])
    if final.get("termination_reason"):
        reasoning_log.append(f"Terminated: {final['termination_reason']}")
    if final.get("summary"):
        reasoning_log.append(f"Summary: {final['summary']}")

    status = final["status"] if final["status"] != "in_progress" else "failed"
    return RunResult(
        run_id=run_id,
        request=request_text,
        design_system_id=design_system_id,
        brand_id=brand_id,
        status=status,
        plan=[PlanStep(**step) for step in final["plan"]],
        artifacts_created=[ArtifactOut(**row) for row in final["artifact_rows"]],
        artifacts_updated=[],
        reasoning_log=reasoning_log,
        review=final.get("pending_review") if status == "awaiting_review" else None,
    )


def _assistant_text(result: RunResult) -> str:
    """The concise assistant reply persisted for a run — mirrors what the
    frontend shows, so a reloaded chat reads sensibly from stored text alone."""
    if result.status == "awaiting_review":
        return "This change needs your call before anything is applied."
    if result.status == "completed":
        created = len(result.artifacts_created)
        updated = len(result.artifacts_updated)
        if created + updated == 0:
            return "Done — no artifacts needed changes."
        parts = []
        if created:
            parts.append(f"{created} artifact{'s' if created > 1 else ''} created")
        if updated:
            parts.append(f"{updated} updated")
        return "Done — " + ", ".join(parts) + "."
    if result.status == "out_of_budget":
        return "Run stopped: out of budget. Partial progress is saved in the store."
    return "Run failed. Check the backend logs for details."


def _result_summary(result: RunResult) -> dict:
    """Enough to redisplay the finished/paused run on reload without
    re-deriving it (Requirement §4.4): artifact ids, the reasoning log, and the
    review payload when the run is parked."""
    return {
        "status": result.status,
        "summary_text": _assistant_text(result),
        "reasoning_log": result.reasoning_log,
        "artifacts_created": [str(a.row_id) for a in result.artifacts_created],
        "artifacts_updated": [str(a.row_id) for a in result.artifacts_updated],
        "review": result.review,
    }


def _persist_run_end(session_id, run_id, result: RunResult) -> None:
    """Close out a persisted run: update the runs record, log the assistant
    reply linked to the run, bump the session. Bookkeeping only — a failure
    here is logged, never surfaced, so it can't mask a real run result."""
    try:
        workspace.finish_run(run_id, result.status, _result_summary(result))
        workspace.add_message(
            session_id, "assistant", _assistant_text(result), run_id=run_id
        )
        workspace.touch_session(session_id)
    except Exception:
        logger.exception("persisting end of run %s failed", run_id)


def _persist_run_failed(session, run_id, reason: str) -> None:
    """Mark a persisted run failed when the graph raised hard, so its record
    doesn't sit stuck at 'running'. No-op for legacy unpersisted runs."""
    if session is None:
        return
    try:
        workspace.finish_run(run_id, "failed", {"status": "failed", "error": reason})
        workspace.add_message(
            session["id"], "assistant",
            "Run failed. Check the backend logs for details.", run_id=run_id,
        )
        workspace.touch_session(session["id"])
    except Exception:
        logger.exception("persisting failure of run %s failed", run_id)


@app.get(f"{settings.API_V1_STR}/artifacts", response_model=List[ArtifactOut])
@limiter.limit("60/minute")
def list_artifacts(request: Request, design_system_id: Optional[uuid.UUID] = None,
                   status: Optional[str] = None) -> List[ArtifactOut]:
    """The artifact workspace's read path: every row for the design system
    (all brands), newest first — so the UI shows the real store, not mocks."""
    rows = artifact_store.list_artifacts(
        design_system_id or SYNTH_DESIGN_SYSTEM_ID,
        statuses=[status] if status else None,
    )
    return [ArtifactOut(**row) for row in rows]


@app.post(f"{settings.API_V1_STR}/artifacts/{{row_id}}/approve", response_model=ArtifactOut)
@limiter.limit("30/minute")
def approve_artifact(request: Request, row_id: uuid.UUID) -> ArtifactOut:
    """The transactional approval action (§5.2.2): flips the previously
    approved version to superseded in the same transaction. The only path
    that can set those statuses — enforced by the database."""
    if artifact_store.get_row(row_id) is None:
        raise HTTPException(status_code=404, detail=f"artifact {row_id} not found")
    try:
        row = artifact_store.approve(row_id)
    except Exception as exc:
        # e.g. 'cannot approve artifact in status "superseded"'
        raise HTTPException(status_code=409, detail=str(exc))
    return ArtifactOut(**row)


# The canvas-editable types and the validator each edit must pass before it
# is written. Editing is a display-layer affordance over the same schema, so
# a human edit is held to the exact contract a tool-generated version is.
_EDIT_VALIDATORS = {
    "user_flow": validate_flow,
    "ia_decision": validate_ia,
}


@app.post(f"{settings.API_V1_STR}/artifacts/{{row_id}}/edit", response_model=ArtifactOut)
@limiter.limit("30/minute")
def edit_artifact(request: Request, row_id: uuid.UUID, payload: ArtifactEditRequest) -> ArtifactOut:
    """A human canvas edit → a new human-attributed version of the same
    lineage (Artifact Display §5; immutable-versioning rule). The edited
    content is validated against its type contract, then written through the
    normal versioning path as a draft — a new row, same lineage, actor_type
    'human' — never an in-place mutation. Staleness/diff then react to a human
    edit exactly as they do to a tool edit."""
    row = artifact_store.get_row(row_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"artifact {row_id} not found")

    validator = _EDIT_VALIDATORS.get(row["type"])
    if validator is None:
        raise HTTPException(
            status_code=400,
            detail=f"artifact type {row['type']!r} is not canvas-editable",
        )
    try:
        validator(payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid edit: {exc}")

    try:
        new_row = artifact_store.insert_artifact(
            design_system_id=row["design_system_id"],
            brand_id=row["brand_id"],
            forked_from=row["forked_from"],
            type=row["type"],
            content=payload.content,
            # Same upstream dependencies as the version edited, so the edit
            # stays in the dependency web and staleness keeps tracking it.
            depends_on=row["depends_on"],
            created_by={"actor_type": "human", "actor_id": "canvas"},
            reasoning=payload.note or "Human canvas edit.",
            lineage_id=row["lineage_id"],
        )
    except Exception as exc:
        logger.exception("edit of artifact %s failed", row_id)
        raise HTTPException(status_code=500, detail=str(exc))

    return ArtifactOut(**new_row)


# --- Projects, chat sessions, run history ------------------------------------
# The product container and its durable chat log (Requirement:
# projects-and-chat-sessions). Chat history is for the human to browse; it is
# never read back into a run — a run always grounds itself against the artifact
# store (§3).

@app.get(f"{settings.API_V1_STR}/projects", response_model=List[ProjectOut])
@limiter.limit("60/minute")
def list_projects(request: Request) -> List[ProjectOut]:
    """Every project (the seed default plus any the user created)."""
    return [ProjectOut(**p) for p in workspace.list_projects()]


@app.post(f"{settings.API_V1_STR}/projects", response_model=ProjectOut)
@limiter.limit("20/minute")
def create_project(request: Request, payload: ProjectCreateRequest) -> ProjectOut:
    """Create a new project. It can either own a fresh design system, or attach
    to an existing design system to share its artifacts."""
    if payload.design_system_id is not None:
        ds = workspace.get_design_system(payload.design_system_id)
        if ds is None:
            raise HTTPException(
                status_code=404,
                detail=f"design system {payload.design_system_id} not found",
            )
        design_system_id = payload.design_system_id
    else:
        design_system_id = uuid.uuid4()
        workspace.create_design_system(payload.name.strip(), design_system_id)

    return ProjectOut(**workspace.create_project(payload.name.strip(), design_system_id))


@app.patch(f"{settings.API_V1_STR}/projects/{{project_id}}", response_model=ProjectOut)
@limiter.limit("20/minute")
def rename_project(request: Request, project_id: uuid.UUID,
                   payload: ProjectUpdateRequest) -> ProjectOut:
    """Rename a project."""
    row = workspace.rename_project(project_id, payload.name.strip())
    if row is None:
        raise HTTPException(status_code=404, detail=f"project {project_id} not found")
    return ProjectOut(**row)


@app.post(f"{settings.API_V1_STR}/projects/{{project_id}}/sessions",
          response_model=SessionOut)
@limiter.limit("30/minute")
def create_session(request: Request, project_id: uuid.UUID) -> SessionOut:
    """Start a new, untitled chat session in a project. The title is derived
    from the first message when the first run lands (§6), not here."""
    if workspace.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail=f"project {project_id} not found")
    return SessionOut(**workspace.create_session(project_id))


@app.get(f"{settings.API_V1_STR}/projects/{{project_id}}/sessions",
         response_model=List[SessionOut])
@limiter.limit("60/minute")
def list_sessions(request: Request, project_id: uuid.UUID) -> List[SessionOut]:
    """A project's sessions, most-recently-active first (sidebar order)."""
    if workspace.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail=f"project {project_id} not found")
    return [SessionOut(**s) for s in workspace.list_sessions(project_id)]


@app.get(f"{settings.API_V1_STR}/sessions/{{session_id}}/messages",
         response_model=List[MessageOut])
@limiter.limit("60/minute")
def list_messages(request: Request, session_id: uuid.UUID) -> List[MessageOut]:
    """A session's persisted messages in order — the chat reload path on open."""
    if workspace.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail=f"session {session_id} not found")
    return [MessageOut(**m) for m in workspace.list_messages(session_id)]


@app.get(f"{settings.API_V1_STR}/projects/{{project_id}}/runs",
         response_model=List[RunRecordOut])
@limiter.limit("60/minute")
def list_runs(request: Request, project_id: uuid.UUID,
              status: Optional[str] = None) -> List[RunRecordOut]:
    """A project's run records, newest first. With ?status=awaiting_review this
    is the parked-review read path (closes progress_05's reload gap): a run
    left paused comes back with its review payload in result_summary."""
    if workspace.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail=f"project {project_id} not found")
    return [RunRecordOut(**r) for r in workspace.list_runs(project_id, status)]


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
