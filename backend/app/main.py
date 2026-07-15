import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.agents.graph import app_graph, Artifact
from app.api.schemas import ArtifactOut, PlanStep, RunRequest, RunResult
from app.core.config import settings
from app.core.security import BearerTokenMiddleware
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID

# Rate limiting on the public endpoint (Technical Document §9): protects the
# droplet and the LLM budget from abuse or accidents. Nginx adds a second
# layer in front (deploy/nginx.conf).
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


@app.post(f"{settings.API_V1_STR}/runs", response_model=RunResult)
@limiter.limit("10/minute")
async def create_run(request: Request, payload: RunRequest) -> RunResult:
    """v0 shape: natural-language request in, run result out (artifacts +
    the plan and reasoning that produced them).

    Phase 1 replaces the placeholder graph below with the real planning loop
    (LLM planner, artifact-store writes, Langfuse tracing, checkpointing).
    """
    run_id = uuid.uuid4()
    design_system_id = payload.design_system_id or SYNTH_DESIGN_SYSTEM_ID
    brand_id = payload.brand_id or BRAND_AURABANK

    try:
        result = app_graph.invoke({
            "user_request": payload.request,
            "brand_id": str(brand_id),
            "plan": [],
            "current_step_index": 0,
            "history": [],
            "artifacts": [],
            "status": "in_progress",
            "logs": [f"run {run_id} initialized"],
        })
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    # Adapt the placeholder graph's output to the v0 contract. Once tools
    # write to the artifact store (Phase 1), these rows come from Postgres.
    artifacts_created = []
    for art in result.get("artifacts", []):
        if not isinstance(art, Artifact):
            continue
        artifacts_created.append(ArtifactOut(
            row_id=uuid.uuid4(),
            lineage_id=uuid.uuid4(),
            version=art.version,
            design_system_id=design_system_id,
            brand_id=brand_id,
            type=art.type.value,
            status="draft",
            content=art.content,
            depends_on=[],
            created_by={"actor_type": "tool", "actor_id": art.created_by_tool},
            reasoning=art.reasoning,
        ))

    return RunResult(
        run_id=run_id,
        request=payload.request,
        design_system_id=design_system_id,
        brand_id=brand_id,
        status="completed",
        plan=[PlanStep(**step) for step in result.get("plan", [])],
        artifacts_created=artifacts_created,
        artifacts_updated=[],
        reasoning_log=result.get("logs", []),
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=True)
