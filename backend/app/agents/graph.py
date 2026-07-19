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
from langgraph.types import Command, interrupt

from app.core.config import settings
from app.core.llm import UsageTracker, get_client
from app.core.tracing import finish_run_trace, run_trace, step_span
from app.db import artifacts as artifact_store
from app.tools.base import ToolContext, UXTool
from app.tools.generate_edge_cases import GenerateEdgeCasesTool
from app.tools.generate_ia import GenerateIATool
from app.tools.generate_persona import GeneratePersonaTool
from app.tools.generate_user_flow import GenerateUserFlowTool
from app.tools.generate_user_stories import GenerateUserStoriesTool
from app.tools.generate_wireframe import GenerateWireframeTool
from app.tools.run_diff_analysis import RunDiffAnalysisTool

logger = logging.getLogger(__name__)

TOOL_REGISTRY: Dict[str, UXTool] = {
    tool.name: tool for tool in [
        GeneratePersonaTool(),
        GenerateUserStoriesTool(),
        GenerateUserFlowTool(),
        GenerateIATool(),
        GenerateEdgeCasesTool(),
        GenerateWireframeTool(),
        RunDiffAnalysisTool(),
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
- The converse also holds: never SKIP a deliverable the request explicitly \
named, and never substitute a different artifact type for it. Before you \
finish, check every deliverable the request listed against steps_so_far — if \
the request named a screen / wireframe / mockup / UI and no wireframe artifact \
was produced yet, call generate_wireframe; do not treat a flow, IA, or edge \
cases as standing in for a screen.
- One tool call produces exactly ONE artifact. If the request asks for several \
of a kind ("two personas", "screens for login and the dashboard", "a few user \
flows"), call that tool once per item, each with distinct args (a different \
persona_name / screen_description), and do NOT finish until every requested \
item exists in steps_so_far. Count them.
- If no available tool applies to the request, finish and say so honestly in \
the summary — do not call an inapplicable tool just to act.
- If a tool failed twice with the same error, finish and report it.
- Step results include the row_id of every artifact written this run. When a \
tool should build on an artifact produced earlier in THIS run (still a \
draft), pass its row_id in that tool's *_row_ids argument. Otherwise leave \
those arguments empty — tools find the latest approved artifacts themselves.
- When the request implies CHANGING existing approved state (cut, reduce, \
modify, redesign, or remove something that already exists), never treat it \
as fresh generation: first stage the change as a draft new version (e.g. \
generate_user_flow with revise=true), then call run_diff_analysis with the \
staged row_id. If the blast radius requires it, the run pauses for one \
consolidated human review on its own — after a human_review step appears in \
the history, act on its decision (normally: finish and summarize it).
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
    pending_review: Optional[Dict[str, Any]]  # consolidated review awaiting a human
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

    pending_review = None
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
        if row["type"] == "impact_analysis":
            # The blast-radius call: surface it to the planner, and stage the
            # consolidated review pause when a human decision is required.
            content = row["content"]
            observation["requires_human_review"] = content["requires_human_review"]
            observation["review_note"] = content["review_note"]
            if content["requires_human_review"]:
                pending_review = {
                    "impact_analysis_row_id": str(row["row_id"]),
                    **_json_safe(content),
                }
                log += (f" — blast radius requires review: "
                        f"{content['review_note']}")
    except Exception as exc:
        logger.exception("tool %s failed", tool.name)
        observation = {"tool": tool.name, "status": "error", "error": str(exc)}
        artifact_rows = state["artifact_rows"]
        log = f"{tool.name} failed: {exc}"

    return {
        **state,
        "pending_step": None,
        "pending_review": pending_review,
        "prompt_tokens": state["prompt_tokens"] + usage.prompt_tokens,
        "completion_tokens": state["completion_tokens"] + usage.completion_tokens,
        "plan": state["plan"] + [step],
        "observations": state["observations"] + [observation],
        "artifact_rows": artifact_rows,
        "logs": state["logs"] + [log],
    }


def review_node(state: AgentState) -> AgentState:
    """The consolidated human review (roadmap Phase 4): ONE batched decision
    per change — here's what auto-updates, here's what needs your call —
    never one-by-one prompts.

    interrupt() pauses the run on the Phase 1 checkpointer; the API surfaces
    the payload; resume_run() feeds the human decision back in, and execution
    continues from this exact point. Everything before the interrupt call
    re-runs on resume, so it stays side-effect free; everything after runs
    exactly once."""
    payload = state["pending_review"]
    decision = interrupt(payload) or {}

    action = decision.get("decision")
    if action not in ("approve", "reject"):
        raise ValueError(
            f"review decision must be 'approve' or 'reject', got {action!r}"
        )
    staged_row_id = payload["staged_change"]["row_id"]
    if action == "approve":
        # The transactional flip (§5.2.2): staged draft → approved, previous
        # approved version → superseded, one transaction.
        updated = artifact_store.approve(staged_row_id)
        outcome = (f"human approved the staged change; "
                   f"{updated['type']} v{updated['version']} is now approved "
                   f"(previous version superseded transactionally)")
    else:
        updated = artifact_store.reject(staged_row_id)
        outcome = (f"human rejected the staged change; "
                   f"{updated['type']} v{updated['version']} marked rejected")

    updated_safe = _json_safe(updated)
    artifact_rows = [
        updated_safe if r["row_id"] == str(updated["row_id"]) else r
        for r in state["artifact_rows"]
    ]
    if not any(r["row_id"] == str(updated["row_id"]) for r in artifact_rows):
        artifact_rows.append(updated_safe)

    step = {
        "tool": "human_review",
        "args": {"decision": action},
        "reasoning": ("blast radius required one consolidated human decision: "
                      + payload.get("review_note", "")),
    }
    observation = {
        "tool": "human_review",
        "status": "success",
        "decision": action,
        "notes": decision.get("notes"),
        "staged_row_id": staged_row_id,
        "staged_status": updated["status"],
        "outcome": outcome,
    }
    return {
        **state,
        "pending_review": None,
        # The human decision may have taken hours; the wall-clock rail should
        # budget the resumed leg, not the wait.
        "deadline": time.monotonic() + settings.RUN_TIMEOUT_SECONDS,
        "plan": state["plan"] + [step],
        "observations": state["observations"] + [observation],
        "artifact_rows": artifact_rows,
        "logs": state["logs"] + [f"human_review: {outcome}"],
    }


def _json_safe(row: dict) -> dict:
    """UUID/datetime → str so state stays cleanly serializable end to end."""
    return json.loads(json.dumps(row, default=str))


def _route_after_planner(state: AgentState) -> str:
    if state["status"] == "in_progress":
        return "executor" if state["pending_step"] else "planner"
    return "end"


def _route_after_executor(state: AgentState) -> str:
    return "review" if state["pending_review"] else "planner"


def build_graph(checkpointer=None):
    workflow = StateGraph(AgentState)
    workflow.add_node("planner", planner_node)
    workflow.add_node("executor", executor_node)
    workflow.add_node("review", review_node)
    workflow.set_entry_point("planner")
    workflow.add_conditional_edges(
        "planner", _route_after_planner,
        {"executor": "executor", "planner": "planner", "end": END},
    )
    workflow.add_conditional_edges(
        "executor", _route_after_executor,
        {"review": "review", "planner": "planner"},
    )
    workflow.add_edge("review", "planner")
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
        "pending_review": None,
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
        final = _invoke(graph, initial, config, initial)
        finish_run_trace(span, _trace_output(final))
    return final


def resume_run(run_id, decision: Dict[str, Any], graph=None) -> AgentState:
    """Resume a run paused at the consolidated review, from its checkpoint.

    `decision` is the human's batched call: {"decision": "approve"|"reject",
    "notes": ...}. It re-enters the review node exactly where interrupt()
    paused; the node applies the decision (transactional approve / reject of
    the staged change) and the loop continues to the planner."""
    graph = graph or get_graph()
    config = {
        "configurable": {"thread_id": str(run_id)},
        "recursion_limit": settings.RUN_RECURSION_LIMIT,
    }
    snapshot = graph.get_state(config)
    if snapshot is None or not snapshot.values:
        raise ValueError(f"run {run_id} not found")
    if not any(getattr(t, "interrupts", ()) for t in (snapshot.tasks or ())):
        raise ValueError(f"run {run_id} is not awaiting review")

    with run_trace(run_id, f"resume with decision: {decision.get('decision')}",
                   metadata={"resumed": True}) as span:
        final = _invoke(graph, Command(resume=decision), config,
                        dict(snapshot.values))
        finish_run_trace(span, _trace_output(final))
    return final


def _invoke(graph, payload, config, recovery_state) -> AgentState:
    """One graph invocation with the shared rail/interrupt handling: the
    iteration rail reports gracefully, and a pending interrupt comes back as
    status awaiting_review (checkpointed state stays in_progress — the run
    isn't over, it's parked)."""
    try:
        final = dict(graph.invoke(payload, config))
    except GraphRecursionError:
        snapshot = graph.get_state(config)
        recovered = dict(snapshot.values) if snapshot and snapshot.values else dict(recovery_state)
        return _out_of_budget(
            recovered,
            f"iteration limit reached (recursion_limit={settings.RUN_RECURSION_LIMIT})",
        )
    if final.pop("__interrupt__", None):
        final["status"] = "awaiting_review"
        final["logs"] = final["logs"] + [
            "run paused: consolidated review awaiting a human decision"
        ]
    return final


def _trace_output(final: AgentState) -> dict:
    return {
        "status": final["status"],
        "termination_reason": final.get("termination_reason"),
        "summary": final.get("summary"),
        "artifacts": len(final["artifact_rows"]),
        "total_tokens": final["prompt_tokens"] + final["completion_tokens"],
    }
