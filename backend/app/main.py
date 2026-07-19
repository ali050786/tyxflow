import json
import logging
import queue
import threading
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from typing import List, Optional

from app.agents import loop as agent_loop
from app.api.schemas import (
    AgentSessionOut, ArtifactEditRequest, ArtifactOut, EventOut, MessageOut,
    ProjectCreateRequest, ProjectOut, ProjectUpdateRequest, RunRecordOut,
    SessionMessageRequest, SessionOut,
)
from app.tools.generate_ia import validate_ia
from app.tools.generate_user_flow import validate_flow
from app.core.config import settings
from app.core.llm import LLMNotConfigured
from app.core.security import BearerTokenMiddleware
from app.db import artifacts as artifact_store
from app.db import control, workspace
from app.db.seed import SYNTH_DESIGN_SYSTEM_ID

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


# --- v2 sessions: the streamed turn (Roadmap Phase A) -------------------------
# POST /sessions/{id}/messages opens one turn on the session engine. The loop
# runs in a dedicated worker thread that OWNS the turn to completion (done /
# parked); the SSE response is only a projection of its event queue. A client
# that disconnects mid-turn abandons the projection, never the turn — the
# events keep landing durably, and a reconnect replays them from GET /events.
# (One active session = one worker, Architecture §10; the pool arrives in D.)

_active_turns: set = set()
_active_turns_lock = threading.Lock()


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def _stream_turn(session_id: uuid.UUID, **turn_kwargs) -> StreamingResponse:
    with _active_turns_lock:
        if session_id in _active_turns:
            raise HTTPException(status_code=409,
                                detail=f"session {session_id} already has an "
                                       f"active turn")
        _active_turns.add(session_id)

    events: "queue.Queue[dict | None]" = queue.Queue()

    def work():
        try:
            for event in agent_loop.run_turn(session_id, **turn_kwargs):
                events.put(event)
        except (ValueError, LLMNotConfigured) as exc:
            # Turn-opening errors (unknown session, not awaiting review,
            # provider unconfigured) surface as a terminal error event —
            # the HTTP status is already 200 once streaming starts.
            events.put({"type": "error", "payload": {"message": str(exc)}})
        except Exception as exc:  # loop.run() reports its own failures; belt+braces
            logger.exception("turn worker for session %s crashed", session_id)
            events.put({"type": "error", "payload": {"message": str(exc)}})
        finally:
            with _active_turns_lock:
                _active_turns.discard(session_id)
            events.put(None)

    threading.Thread(target=work, name=f"turn-{session_id}", daemon=True).start()

    def generate():
        while True:
            event = events.get()
            if event is None:
                break
            yield _sse(event)

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.post(f"{settings.API_V1_STR}/sessions/{{session_id}}/messages")
@limiter.limit("30/minute")
def post_session_message(request: Request, session_id: uuid.UUID,
                         payload: SessionMessageRequest) -> StreamingResponse:
    """One designer turn: a natural-language message, or the batched decision
    on a parked consolidated review. The design system is always resolved from
    the session's project (the project-wide-artifacts invariant, §3); the
    response is the turn's live SSE event stream."""
    if workspace.get_session(session_id) is None:
        raise HTTPException(status_code=404,
                            detail=f"session {session_id} not found")
    if payload.decision is not None:
        sess = control.get_agent_session(session_id)
        if sess is None or sess["status"] != "parked_on_review":
            raise HTTPException(status_code=409,
                                detail=f"session {session_id} is not awaiting review")
    return _stream_turn(session_id, text=payload.text,
                        decision=payload.decision, notes=payload.notes,
                        llm_provider=payload.llm_provider)


@app.post(f"{settings.API_V1_STR}/sessions/{{session_id}}/replay")
@limiter.limit("30/minute")
def replay_session(request: Request, session_id: uuid.UUID) -> StreamingResponse:
    """Continue a turn interrupted by a killed worker: the transcript is the
    checkpoint, resume = replay. Completed tool calls are re-observed, never
    re-executed."""
    sess = control.get_agent_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404,
                            detail=f"session {session_id} has no agent state")
    if sess["status"] != "running":
        raise HTTPException(status_code=409,
                            detail=f"session {session_id} has no interrupted "
                                   f"turn (status: {sess['status']})")
    return _stream_turn(session_id)


@app.get(f"{settings.API_V1_STR}/sessions/{{session_id}}/state",
         response_model=Optional[AgentSessionOut])
@limiter.limit("60/minute")
def get_session_state(request: Request, session_id: uuid.UUID):
    """The session's control-plane state: status, budget counters, and the
    pending review payload when parked — the reload path for a review card
    lost to a page refresh."""
    if workspace.get_session(session_id) is None:
        raise HTTPException(status_code=404,
                            detail=f"session {session_id} not found")
    sess = control.get_agent_session(session_id)
    return AgentSessionOut(**sess) if sess else None


@app.get(f"{settings.API_V1_STR}/sessions/{{session_id}}/events",
         response_model=List[EventOut])
@limiter.limit("60/minute")
def list_session_events(request: Request, session_id: uuid.UUID,
                        after: int = 0) -> List[EventOut]:
    """The persisted event tail, for reconnect replay (`after` = last seen seq)."""
    if workspace.get_session(session_id) is None:
        raise HTTPException(status_code=404,
                            detail=f"session {session_id} not found")
    return [EventOut(**e) for e in control.list_events(session_id, after)]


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
