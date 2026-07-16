"""On-demand subagent dispatch (Technical Document §3).

A subagent is an isolated LLM context a tool spins up for heavy sub-work —
not a pre-wired pipeline stage. Isolation is the point: the subagent gets its
own system prompt and task, and its (potentially large) raw output is
returned only to the dispatching tool, which distills it into the artifact
it persists. The planner never sees the subagent's output — its observation
stays the usual compact row ids — so the main loop's context stays clean.

Budget and tracing are NOT isolated, deliberately: the subagent's tokens
count against the run's ceiling via the shared UsageTracker, and the
dispatch appears as its own span in the run trace.
"""
import json

from app.core.tracing import step_span
from app.tools.base import ToolContext


def dispatch_subagent(
    name: str,
    system_prompt: str,
    task: dict,
    ctx: ToolContext,
) -> dict:
    """Run one isolated subagent call and return its JSON result to the
    dispatching tool. `task` is serialized as the subagent's user message."""
    with step_span(f"subagent:{name}", input={"task_keys": sorted(task)}):
        return ctx.llm.chat_json(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(task, indent=2, default=str)},
            ],
            usage=ctx.usage,
            name=f"subagent:{name}",
        )
