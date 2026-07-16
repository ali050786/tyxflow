"""The planning loop (Technical Document §3): plan → act → observe → repeat.

The planner is an LLM call that, given the request and what has happened so
far, decides the next action — call one of the available tools, or finish —
and states *why* (the why-trail). No fixed pipeline: the plan is generated
fresh per request and re-evaluated after every tool result.

Safety rails, built in Phase 1 rather than retrofitted:
  - recursion_limit (settings.RUN_RECURSION_LIMIT, ~25) via LangGraph
  - per-run cumulative token ceiling (settings.RUN_MAX_TOKENS)
  - wall-clock timeout per run (settings.RUN_TIMEOUT_SECONDS)
All three terminate gracefully: the run reports "out of budget, here's where
I got to" with everything produced so far, never a silent spin.

State is checkpointed to Neon Postgres from day one (see checkpointer.py).
"""
import json
import logging
import time
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, StateGraph

from app.core.config import settings
from app.core.llm import UsageTracker, get_client
from app.core.tracing import finish_run_trace, run_trace, step_span
from app.tools.base import ToolContext, UXTool
from app.tools.generate_edge_cases import GenerateEdgeCasesTool
from app.tools.generate_ia import GenerateIATool
from app.tools.generate_persona import GeneratePersonaTool
from app.tools.generate_user_flow import GenerateUserFlowTool
from app.tools.generate_user_stories import GenerateUserStoriesTool

logger = logging.getLogger(__name__)

TOOL_REGISTRY: Dict[str, UXTool] = {
    tool.name: tool for tool in [
        GeneratePersonaTool(),
        GenerateUserStoriesTool(),
        GenerateUserFlowTool(),
        GenerateIATool(),
        GenerateEdgeCasesTool(),
    ]
}

PLANNER_SYSTEM_PROMPT = """You are the planner of TyxFlow, an agentic system \
for enterprise UX work. Given a user request and the history of the current \
run, decide the single next action.

Available tools (call only these, with arguments matching their schema):
{tool_definitions}

Respond with ONLY a JSON object, one of:
{{"action": "call_tool", "tool": "<name>", "args": {{...}}, "reasoning": "<why THIS tool is the right next step for THIS request — name the alternative you rejected if any>"}}
{{"action": "finish", "reasoning": "<why the run is complete or cannot proceed>", "summary": "<what was produced, for the user>"}}

Rules:
- Call a tool only if it directly moves the request forward. If the request \
is already satisfied by the steps taken, finish.
- The request defines the scope. Once the deliverables it explicitly asks \
for exist, finish — never add extra artifact types the user did not ask for, \
even if they look like a helpful next step. ("Write user stories for X" \
means stories only, not a flow built on them.)
- If no available tool applies to the request, finish and say so honestly in \
the summary — do not call an inapplicable tool just to act.
- If a tool failed twice with the same error, finish and report it.
- Step results include the row_id of every artifact written this run. When a \
tool should build on an artifact produced earlier in THIS run (still a \
draft), pass its row_id in that tool's *_row_ids argument. Otherwise leave \
those arguments empty — tools find the latest approved artifacts themselves.
- The reasoning field is a permanent audit log ("why-trail"); make it \
specific to the request, never generic."""


class AgentState(TypedDict):
    user_request: str
    design_system_id: str
    brand_id: Optional[str]
    llm_provider: Optional[str]    # per-run choice from the UI dropdown; None = auto
    deadline: float                # epoch seconds; wall-clock rail
    prompt_tokens: int             # cumulative; token rail
    completion_tokens: int
    plan: List[Dict[str, Any]]     # steps the planner decided, with reasoning
    pending_step: Optional[Dict[str, Any]]
    observations: List[Dict[str, Any]]  # tool results fed back to the planner
    artifact_rows: List[Dict[str, Any]]  # rows persisted to the artifact store
    status: str                    # in_progress | completed | out_of_budget | failed
    termination_reason: Optional[str]
    summary: Optional[str]
    logs: List[str]


def _check_rails(state: AgentState) -> Optional[str]:
    if time.monotonic() > state["deadline"]:
        return (f"wall-clock timeout ({settings.RUN_TIMEOUT_SECONDS:.0f}s) "
                f"reached")
    total = state["prompt_tokens"] + state["completion_tokens"]
    if total >= settings.RUN_MAX_TOKENS:
        return f"token budget reached ({total} >= {settings.RUN_MAX_TOKENS})"
    return None


def _out_of_budget(state: AgentState, reason: str) -> AgentState:
    """Graceful termination: report where the run got to, keep everything
    produced so far."""
    logs = state["logs"] + [f"OUT OF BUDGET: {reason}"]
    steps = len(state["plan"])
    artifacts = len(state["artifact_rows"])
    return {
        **state,
        "pending_step": None,
        "status": "out_of_budget",
        "termination_reason": reason,
        "summary": (
            f"Run stopped early ({reason}). Progress so far: {steps} step(s) "
            f"executed, {artifacts} artifact(s) written to the store as drafts."
        ),
        "logs": logs,
    }


def planner_node(state: AgentState) -> AgentState:
    reason = _check_rails(state)
    if reason:
        return _out_of_budget(state, reason)

    tool_defs = json.dumps(
        [t.to_llm_tool_definition() for t in TOOL_REGISTRY.values()], indent=2
    )
    history = [
        {"step": i + 1, "decided": step, "result": obs}
        for i, (step, obs) in enumerate(zip(state["plan"], state["observations"]))
    ]
    messages = [
        {"role": "system",
         "content": PLANNER_SYSTEM_PROMPT.format(tool_definitions=tool_defs)},
        {"role": "user", "content": json.dumps({
            "request": state["user_request"],
            "design_system_id": state["design_system_id"],
            "brand_id": state["brand_id"],
            "steps_so_far": history,
        }, indent=2)},
    ]

    usage = UsageTracker()
    try:
        with step_span("planner", input={"steps_so_far": len(history)}):
            decision = get_client(state.get("llm_provider")).chat_json(
                messages, usage=usage, name="planner"
            )
    except Exception as exc:
        logger.exception("planner LLM call failed")
        return {
            **state,
            "pending_step": None,
            "status": "failed",
            "termination_reason": f"planner failed: {exc}",
            "logs": state["logs"] + [f"Planner LLM call failed: {exc}"],
        }

    new_state: AgentState = {
        **state,
        "prompt_tokens": state["prompt_tokens"] + usage.prompt_tokens,
        "completion_tokens": state["completion_tokens"] + usage.completion_tokens,
    }
    reasoning = decision.get("reasoning", "(planner gave no reasoning)")

    if decision.get("action") == "call_tool" and decision.get("tool") in TOOL_REGISTRY:
        step = {
            "tool": decision["tool"],
            "args": decision.get("args", {}),
            "reasoning": reasoning,
        }
        return {
            **new_state,
            "pending_step": step,
            "logs": new_state["logs"]
            + [f"Planner → {step['tool']}: {reasoning}"],
        }

    if decision.get("action") == "call_tool":
        # Unknown tool: surface it and let the planner see the error next turn.
        bad = decision.get("tool")
        return {
            **new_state,
            "pending_step": None,
            "plan": new_state["plan"] + [{"tool": str(bad), "args": {}, "reasoning": reasoning}],
            "observations": new_state["observations"]
            + [{"error": f"unknown tool '{bad}'; available: {list(TOOL_REGISTRY)}"}],
            "logs": new_state["logs"] + [f"Planner chose unknown tool '{bad}'."],
        }

    return {
        **new_state,
        "pending_step": None,
        "status": "completed",
        "summary": decision.get("summary"),
        "logs": new_state["logs"] + [f"Planner → finish: {reasoning}"],
    }


def executor_node(state: AgentState) -> AgentState:
    step = state["pending_step"]
    tool = TOOL_REGISTRY[step["tool"]]
    usage = UsageTracker()
    ctx = ToolContext(
        llm=get_client(state.get("llm_provider")),
        usage=usage,
        design_system_id=state["design_system_id"],
        brand_id=state["brand_id"],
    )

    try:
        with step_span(f"tool:{tool.name}", input=step["args"]):
            row = tool.execute(step["args"], ctx)
        observation = {
            "tool": tool.name,
            "status": "success",
            "row_id": str(row["row_id"]),
            "lineage_id": str(row["lineage_id"]),
            "version": row["version"],
            "artifact_type": row["type"],
            "artifact_status": row["status"],
        }
        artifact_rows = state["artifact_rows"] + [_json_safe(row)]
        log = (f"{tool.name} wrote {row['type']} v{row['version']} "
               f"(row {row['row_id']}, draft) to the artifact store")
    except Exception as exc:
        logger.exception("tool %s failed", tool.name)
        observation = {"tool": tool.name, "status": "error", "error": str(exc)}
        artifact_rows = state["artifact_rows"]
        log = f"{tool.name} failed: {exc}"

    return {
        **state,
        "pending_step": None,
        "prompt_tokens": state["prompt_tokens"] + usage.prompt_tokens,
        "completion_tokens": state["completion_tokens"] + usage.completion_tokens,
        "plan": state["plan"] + [step],
        "observations": state["observations"] + [observation],
        "artifact_rows": artifact_rows,
        "logs": state["logs"] + [log],
    }


def _json_safe(row: dict) -> dict:
    """UUID/datetime → str so state stays cleanly serializable end to end."""
    return json.loads(json.dumps(row, default=str))


def _route_after_planner(state: AgentState) -> str:
    if state["status"] == "in_progress":
        return "executor" if state["pending_step"] else "planner"
    return "end"


def build_graph(checkpointer=None):
    workflow = StateGraph(AgentState)
    workflow.add_node("planner", planner_node)
    workflow.add_node("executor", executor_node)
    workflow.set_entry_point("planner")
    workflow.add_conditional_edges(
        "planner", _route_after_planner,
        {"executor": "executor", "planner": "planner", "end": END},
    )
    workflow.add_edge("executor", "planner")
    return workflow.compile(checkpointer=checkpointer)


_compiled = None


def get_graph():
    """The production graph: compiled once, checkpointed to Neon."""
    global _compiled
    if _compiled is None:
        from app.agents.checkpointer import get_checkpointer
        _compiled = build_graph(get_checkpointer())
    return _compiled


def run(run_id, user_request: str, design_system_id, brand_id=None, graph=None,
        llm_provider: Optional[str] = None) -> AgentState:
    """Execute one traced, checkpointed, budget-railed run of the loop."""
    graph = graph or get_graph()
    config = {
        "configurable": {"thread_id": str(run_id)},
        "recursion_limit": settings.RUN_RECURSION_LIMIT,
    }
    initial: AgentState = {
        "user_request": user_request,
        "design_system_id": str(design_system_id),
        "brand_id": str(brand_id) if brand_id else None,
        "llm_provider": llm_provider,
        "deadline": time.monotonic() + settings.RUN_TIMEOUT_SECONDS,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "plan": [],
        "pending_step": None,
        "observations": [],
        "artifact_rows": [],
        "status": "in_progress",
        "termination_reason": None,
        "summary": None,
        "logs": [f"run {run_id} started"],
    }

    with run_trace(run_id, user_request, metadata={
        "design_system_id": str(design_system_id),
        "brand_id": str(brand_id) if brand_id else None,
        "llm_provider": llm_provider or "auto",
    }) as span:
        try:
            final = graph.invoke(initial, config)
        except GraphRecursionError:
            # The iteration rail: recover the checkpointed state and report
            # where the run got to instead of surfacing a stack trace.
            snapshot = graph.get_state(config)
            recovered = dict(snapshot.values) if snapshot and snapshot.values else dict(initial)
            final = _out_of_budget(
                recovered,
                f"iteration limit reached (recursion_limit={settings.RUN_RECURSION_LIMIT})",
            )
        finish_run_trace(span, {
            "status": final["status"],
            "termination_reason": final.get("termination_reason"),
            "summary": final.get("summary"),
            "artifacts": len(final["artifact_rows"]),
            "total_tokens": final["prompt_tokens"] + final["completion_tokens"],
        })
    return final
