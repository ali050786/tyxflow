"""Bearer-token protection for the public API (Technical Document §9).

The FastAPI service is public internet even in solo v1; a static token in an
env var keeps it from being an open LLM-spend proxy. Real auth arrives with
team features.
"""
import hmac
import logging

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings

logger = logging.getLogger(__name__)

# Endpoints reachable without a token (droplet/uptime checks).
PUBLIC_PATHS = {"/health"}


class BearerTokenMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path in PUBLIC_PATHS or request.method == "OPTIONS":
            return await call_next(request)

        if not settings.API_BEARER_TOKEN:
            logger.error("API_BEARER_TOKEN is not configured; refusing request.")
            return JSONResponse(
                status_code=503,
                content={"detail": "Server misconfigured: API_BEARER_TOKEN is not set."},
            )

        auth_header = request.headers.get("Authorization", "")
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            token, settings.API_BEARER_TOKEN
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Missing or invalid bearer token."},
            )

        return await call_next(request)
