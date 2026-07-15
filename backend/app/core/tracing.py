"""Langfuse observability, wired from the first run (Technical Document §6).

Every run gets a `run_id` and is traced end-to-end: the run itself is a trace,
each planner/tool step is a span, and every LLM call is a generation (tokens,
cost, latency captured automatically via the langfuse.openai wrapper).

Degrades to a clean no-op when Langfuse keys are not configured — the loop
never depends on observability being up, but "never debug blind" means the
keys should be set for anything beyond a smoke test.
"""
import logging
import os
from contextlib import contextmanager, nullcontext

from app.core.config import settings

logger = logging.getLogger(__name__)


def langfuse_enabled() -> bool:
    return bool(settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY)


_client = None


def _get_client():
    """Create/register the Langfuse client once, credentials from settings.

    pydantic-settings reads .env without exporting to os.environ, so the
    langfuse.openai drop-in (which reads env vars) needs them exported here.
    """
    global _client
    if _client is None:
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.LANGFUSE_PUBLIC_KEY)
        os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.LANGFUSE_SECRET_KEY)
        os.environ.setdefault("LANGFUSE_HOST", settings.LANGFUSE_HOST)
        from langfuse import Langfuse
        _client = Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            host=settings.LANGFUSE_HOST,
        )
    return _client


def openai_client_class():
    """OpenAI client class: Langfuse's drop-in wrapper when tracing is on
    (auto-traces every chat call as a generation), plain client otherwise."""
    if langfuse_enabled():
        _get_client()
        from langfuse.openai import OpenAI
        return OpenAI
    from openai import OpenAI
    return OpenAI


@contextmanager
def run_trace(run_id, request: str, metadata: dict | None = None):
    """Trace one run end-to-end. Yields the span (or None when disabled)."""
    if not langfuse_enabled():
        logger.warning(
            "Langfuse keys not configured — run %s is NOT being traced.", run_id
        )
        with nullcontext():
            yield None
        return

    from langfuse import propagate_attributes

    client = _get_client()
    meta = {"run_id": str(run_id)}
    meta.update({k: str(v) for k, v in (metadata or {}).items() if v is not None})
    with propagate_attributes(
        trace_name="tyxflow-run", session_id=str(run_id), metadata=meta
    ):
        with client.start_as_current_observation(
            name="tyxflow-run", as_type="span", input=request
        ) as span:
            span.set_trace_io(input=request)
            try:
                yield span
            finally:
                client.flush()


def finish_run_trace(span, output: dict) -> None:
    """Record the run outcome on both the root span and the trace."""
    if span is None:
        return
    span.update(output=output)
    span.set_trace_io(output=output)


@contextmanager
def step_span(name: str, input: dict | str | None = None):
    """Span for one planner/tool step, nested in the current run trace."""
    if not langfuse_enabled():
        with nullcontext():
            yield None
        return
    client = _get_client()
    with client.start_as_current_observation(
        name=name, as_type="span", input=input
    ) as span:
        yield span
