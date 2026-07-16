import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from typing import List, Optional

from app.agents import graph as agent_graph
from app.api.schemas import ArtifactOut, PlanStep, ResumeRequest, RunRequest, RunResult
from app.core.config import settings
from app.core.llm import LLMNotConfigured
from app.core.security import BearerTokenMiddleware
from app.db import artifacts as artifact_store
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
    """
    run_id = uuid.uuid4()
    design_system_id = payload.design_system_id or SYNTH_DESIGN_SYSTEM_ID
    brand_id = payload.brand_id or BRAND_AURABANK

    try:
        final = agent_graph.run(run_id, payload.request, design_system_id, brand_id,
                                llm_provider=payload.llm_provider)
    except LLMNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        logger.exception("run %s failed", run_id)  # keep the traceback in the log
        raise HTTPException(status_code=500, detail=str(exc))

    return _run_result(run_id, payload.request, design_system_id, brand_id, final)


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

    return _run_result(
        run_id, final.get("user_request", ""),
        uuid.UUID(final["design_system_id"]),
        uuid.UUID(final["brand_id"]) if final.get("brand_id") else None,
        final,
    )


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


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
