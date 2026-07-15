"""Mechanically verify the Phase 2 exit criteria (roadmap):

    the planner demonstrably makes different tool-call decisions for
    different request types, and the staleness view catches a real staleness
    case created by normal operation.

Two modes:
  python -m app.agents.verify_phase2           # mock LLM: the chain mechanics.
      Full-chain run (persona → stories → flow) with in-run draft references,
      exact version pinning, a partial run, a deliberate staleness case, and
      the flow-graph contract. Artifact writes run in one transaction and are
      rolled back (rows are immutable — a committed test row is forever).
      Checkpoint rows do persist; they are operational data, not artifacts.
  python -m app.agents.verify_phase2 --real    # two real runs on the
      configured provider: the full-chain request vs. the partial request,
      checking the planner actually decides differently. Commits.
"""
import copy
import json
import sys
import uuid

import psycopg2
import psycopg2.extras

from app.agents import graph as agent_graph
from app.core.config import settings
from app.core.llm import UsageTracker, set_client_override
from app.db import artifacts as store
from app.db import database
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID
from app.tools.base import ToolContext
from app.tools.generate_user_flow import GenerateUserFlowTool, flow_to_mermaid
from app.tools.generate_user_stories import GenerateUserStoriesTool

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


# --------------------------------------------------------------------------
# Canned tool outputs (what the scripted "LLM" returns inside each tool)
# --------------------------------------------------------------------------

PERSONA_JSON = {
    "name": "Dana Okafor",
    "role": "Retail deposit customer",
    "demographics": {"age": 34, "education": "B.A.", "tech_savviness": "Medium"},
    "behaviors": ["Banks on mobile in short sessions", "Abandons long forms", "Reads fee tables closely"],
    "goals": ["Open an account in one sitting", "Know limits before committing", "Keep proof of every step"],
    "frustrations": ["Re-entering data after timeouts", "Opaque verification failures", "No way back to fix a step"],
    "design_implications": ["Autosave every registration step", "Explain verification failures inline", "Always offer an edit path from review"],
}

STORIES_JSON = {
    "feature": "AuraBank retail registration",
    "stories": [
        {
            "id": "US-1", "title": "Choose an account type",
            "as_a": "retail deposit customer", "i_want": "to pick the account type that fits me",
            "so_that": "I only complete requirements that apply",
            "acceptance_criteria": [
                "Given the registration start, when I view account types, then eligibility and limits are shown per type",
                "Given an ineligible choice, when I proceed, then I see why and the nearest alternative",
            ],
            "priority": "must",
        },
        {
            "id": "US-2", "title": "Recover from a failed identity check",
            "as_a": "retail deposit customer", "i_want": "to correct my details after verification fails",
            "so_that": "one typo does not end my registration",
            "acceptance_criteria": [
                "Given a failed identity check, when I return to the details step, then my previous entries are preserved",
                "Given a second failure, when I retry, then I am offered a manual-review path",
            ],
            "priority": "must",
        },
        {
            "id": "US-3", "title": "Resume after a session timeout",
            "as_a": "retail deposit customer", "i_want": "to resume a half-finished registration",
            "so_that": "a 15-minute timeout does not cost me my progress",
            "acceptance_criteria": [
                "Given an expired session, when I sign back in, then registration resumes at the last completed step",
                "Given saved progress, when 30 days pass, then the draft expires with notice",
            ],
            "priority": "should",
        },
    ],
}

FLOW_JSON = {
    "name": "Retail registration",
    "description": "Account-type selection through identity verification to confirmation, with cancel, backtrack, and error exits.",
    "nodes": [
        {"id": "flow_start", "kind": "start", "label": "Registration started"},
        {"id": "account_type", "kind": "screen", "label": "Choose account type"},
        {"id": "personal_details", "kind": "screen", "label": "Personal details"},
        {"id": "identity_check", "kind": "system", "label": "Identity verification"},
        {"id": "review_confirm", "kind": "screen", "label": "Review and confirm"},
        {"id": "done", "kind": "end", "label": "Account created"},
        {"id": "exit_cancel", "kind": "end", "label": "Registration abandoned"},
    ],
    "edges": [
        {"from": "flow_start", "to": "account_type", "label": "begin", "kind": "primary"},
        {"from": "account_type", "to": "personal_details", "label": "type selected", "kind": "primary"},
        {"from": "personal_details", "to": "identity_check", "label": "submit details", "kind": "primary"},
        {"from": "identity_check", "to": "review_confirm", "label": "verified", "kind": "primary"},
        {"from": "identity_check", "to": "personal_details", "label": "verification failed", "kind": "error"},
        {"from": "review_confirm", "to": "personal_details", "label": "edit details", "kind": "back"},
        {"from": "review_confirm", "to": "done", "label": "confirm", "kind": "primary"},
        {"from": "account_type", "to": "exit_cancel", "label": "cancel", "kind": "cancel"},
        {"from": "personal_details", "to": "exit_cancel", "label": "cancel", "kind": "cancel"},
    ],
}

TOOL_OUTPUTS = {
    "generate_persona": PERSONA_JSON,
    "generate_user_stories": STORIES_JSON,
    "generate_user_flow": FLOW_JSON,
}


class ScriptedLLM:
    """Deterministic stand-in for the provider. Planner turns play back the
    script (entries may be callables receiving the parsed planner payload, so
    a scripted decision can reference row_ids produced earlier in the run);
    tool calls return the canned output for that tool."""

    def __init__(self, planner_script, tool_outputs=TOOL_OUTPUTS, tokens_per_call=700):
        self.planner_script = list(planner_script)
        self.tool_outputs = tool_outputs
        self.tokens_per_call = tokens_per_call

    def chat_json(self, messages, usage, name="llm-call", **kwargs):
        usage.prompt_tokens += self.tokens_per_call
        usage.completion_tokens += 100
        usage.calls += 1
        if name == "planner":
            entry = self.planner_script.pop(0) if self.planner_script else _FINISH
            if callable(entry):
                entry = entry(json.loads(messages[-1]["content"]))
            return copy.deepcopy(entry)
        return copy.deepcopy(self.tool_outputs[name])


def _row_id_of(payload, tool_name: str) -> str:
    """row_id of the given tool's successful step, from the planner payload —
    exactly what a real planner reads out of steps_so_far."""
    for step in payload["steps_so_far"]:
        if step["decided"]["tool"] == tool_name and step["result"].get("status") == "success":
            return step["result"]["row_id"]
    raise AssertionError(f"no successful {tool_name} step in planner payload")


_CALL_PERSONA = {
    "action": "call_tool",
    "tool": "generate_persona",
    "args": {
        "project_description": "AuraBank retail deposit account registration",
        "target_audience": "Retail customers opening deposit accounts online",
    },
    "reasoning": "Nothing exists for this initiative yet; stories and a flow both "
                 "need a grounded persona first, so generate_persona over the others.",
}


def _call_stories(payload):
    return {
        "action": "call_tool",
        "tool": "generate_user_stories",
        "args": {
            "feature_description": "AuraBank retail registration, account-type selection to confirmation",
            "persona_row_ids": [_row_id_of(payload, "generate_persona")],
        },
        "reasoning": "The persona drafted this run is the audience for the flow; "
                     "referencing its row_id so the stories build on it rather than "
                     "on no persona at all. A flow without stories would be ungrounded.",
    }


def _call_flow(payload):
    return {
        "action": "call_tool",
        "tool": "generate_user_flow",
        "args": {
            "flow_description": "Customer registration from account-type selection through identity verification to confirmation",
            "story_row_ids": [_row_id_of(payload, "generate_user_stories")],
        },
        "reasoning": "Stories now define the testable requirements; the flow is the "
                     "remaining deliverable, built on those exact drafts.",
    }


_CALL_STORIES_FROM_APPROVED = {
    "action": "call_tool",
    "tool": "generate_user_stories",
    "args": {
        "feature_description": "Acceptance criteria for resuming a half-finished registration after session timeout",
    },
    "reasoning": "The request only asks for acceptance criteria; an approved persona "
                 "already exists, so no persona or flow generation is needed.",
}

_FINISH = {
    "action": "finish",
    "reasoning": "Everything the request asked for has been drafted.",
    "summary": "Requested artifacts written to the store as drafts.",
}


def _run(graph, script, request):
    set_client_override(ScriptedLLM(script))
    try:
        return agent_graph.run(
            uuid.uuid4(), request, SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
        )
    finally:
        set_client_override(None)


def _stored(final, artifact_type):
    for r in final["artifact_rows"]:
        if r["type"] == artifact_type:
            return store.get_row(uuid.UUID(r["row_id"]))
    return None


def run_mock(graph):
    print("\n— Full-chain run: persona → user stories → user flow —")
    final = _run(graph, [_CALL_PERSONA, _call_stories, _call_flow, _FINISH],
                 "Design a new registration flow for AuraBank retail deposit accounts")
    check("run completed", final["status"] == "completed",
          final.get("termination_reason") or final["status"])
    sequence = [s["tool"] for s in final["plan"]]
    check("planner sequenced persona → stories → flow",
          sequence == ["generate_persona", "generate_user_stories", "generate_user_flow"],
          str(sequence))

    persona = _stored(final, "persona")
    stories = _stored(final, "user_story")
    flow = _stored(final, "user_flow")
    check("three draft artifacts written (persona, user_story, user_flow), all v1",
          all(r is not None and r["status"] == "draft" and r["version"] == 1
              for r in (persona, stories, flow)))

    print("\n— depends_on pins the exact versions actually used —")
    if persona and stories and flow:
        persona_pin = {"lineage_id": str(persona["lineage_id"]), "version": 1}
        check("stories pin the in-run persona draft (exact lineage+version)",
              persona_pin in stories["depends_on"], json.dumps(stories["depends_on"]))
        check("stories also pin approved business rules",
              len(stories["depends_on"]) >= 3, json.dumps(stories["depends_on"]))
        stories_pin = {"lineage_id": str(stories["lineage_id"]), "version": 1}
        check("flow pins the in-run stories draft (exact lineage+version)",
              stories_pin in flow["depends_on"], json.dumps(flow["depends_on"]))
        check("stories reasoning notes the draft reference",
              "referenced from this run" in (stories["reasoning"] or ""))

        edge_kinds = {e["kind"] for e in flow["content"]["edges"]}
        check("flow graph includes branches, not just the happy path "
              "(cancel/back + error edges)",
              bool(edge_kinds & {"cancel", "back"}) and "error" in edge_kinds,
              str(edge_kinds))
        mermaid = flow_to_mermaid(flow["content"])
        check("flow renders to Mermaid",
              mermaid.startswith("---") and "flowchart TD" in mermaid
              and "identity_check -.->" in mermaid)
    else:
        for label in ("stories pin persona", "stories pin rules", "flow pins stories",
                      "stories reasoning", "flow branches", "mermaid render"):
            check(label, False, "skipped: chain artifacts missing")

    print("\n— Partial run: acceptance criteria only, generation skipped —")
    approved_persona = store.approve(persona["row_id"]) if persona else None
    if stories:
        store.approve(stories["row_id"])
    partial = _run(graph, [_CALL_STORIES_FROM_APPROVED, _FINISH],
                   "Write acceptance criteria for resuming registration after a session timeout")
    partial_seq = [s["tool"] for s in partial["plan"]]
    check("only generate_user_stories called (no persona, no flow)",
          partial_seq == ["generate_user_stories"], str(partial_seq))
    partial_stories = _stored(partial, "user_story")
    if partial_stories and approved_persona:
        check("partial-run stories pin the now-approved persona v1",
              {"lineage_id": str(approved_persona["lineage_id"]), "version": 1}
              in partial_stories["depends_on"],
              json.dumps(partial_stories["depends_on"]))
    else:
        check("partial-run stories pin the approved persona", False, "skipped")

    print("\n— Deliberate staleness, caught by the Phase 0 view —")
    if persona and stories and flow:
        fresh = store.staleness(stories["row_id"])
        check("before: stories fresh (persona v1 still latest approved)",
              fresh is not None and fresh["is_stale"] is False)

        v2 = store.insert_artifact(
            design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
            type="persona", content=dict(PERSONA_JSON, name="Dana Okafor (rev)"),
            created_by={"actor_type": "human", "actor_id": "verify_phase2"},
            reasoning="Persona revised after stories consumed v1 — the deliberate staleness case.",
            lineage_id=persona["lineage_id"],
        )
        store.approve(v2["row_id"])

        stale = store.staleness(stories["row_id"])
        check("after approving persona v2: stories reported stale",
              stale is not None and stale["is_stale"] is True)
        detail_ok = stale and any(
            d["lineage_id"] == str(persona["lineage_id"])
            and d["pinned_version"] == 1 and d["latest_approved_version"] == 2
            for d in stale["stale_dependencies"]
        )
        check("staleness detail: pinned v1 vs latest approved v2 on the persona lineage",
              bool(detail_ok), json.dumps(stale["stale_dependencies"] if stale else None))

        flow_staleness = store.staleness(flow["row_id"])
        check("flow stays fresh (its pinned stories are still latest approved)",
              flow_staleness is not None and flow_staleness["is_stale"] is False)
    else:
        for label in ("stories fresh", "stories stale", "stale detail", "flow fresh"):
            check(label, False, "skipped: chain artifacts missing")

    print("\n— The flow-graph contract rejects invalid output —")
    ctx = lambda bad: ToolContext(  # noqa: E731
        llm=ScriptedLLM([], tool_outputs=bad), usage=UsageTracker(),
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
    )

    bad_flow = copy.deepcopy(FLOW_JSON)
    bad_flow["edges"].append({"from": "review_confirm", "to": "ghost_screen",
                              "label": "??", "kind": "primary"})
    check("edge to an unknown node rejected",
          _raises(lambda: GenerateUserFlowTool().execute(
              {"flow_description": "x"}, ctx({"generate_user_flow": bad_flow}))))

    happy_only = copy.deepcopy(FLOW_JSON)
    happy_only["edges"] = [e for e in happy_only["edges"] if e["kind"] == "primary"]
    check("happy-path-only flow (no cancel/back/error branches) rejected",
          _raises(lambda: GenerateUserFlowTool().execute(
              {"flow_description": "x"}, ctx({"generate_user_flow": happy_only}))))

    bare_story = copy.deepcopy(STORIES_JSON)
    bare_story["stories"][0]["acceptance_criteria"] = []
    check("story without acceptance criteria rejected",
          _raises(lambda: GenerateUserStoriesTool().execute(
              {"feature_description": "x"}, ctx({"generate_user_stories": bare_story}))))


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except ValueError:
        return True


# --------------------------------------------------------------------------
# --real: the exit criterion mocks cannot prove — the planner deciding
# differently for different request types, on a live model.
# --------------------------------------------------------------------------

FULL_CHAIN_REQUEST = (
    "Design a new customer registration flow for AuraBank retail deposit "
    "accounts, from account-type selection through identity verification to "
    "confirmation. This initiative has nothing yet — no persona, no user "
    "stories, no flow."
)
PARTIAL_REQUEST = (
    "We already have an approved persona. Write user stories with acceptance "
    "criteria for how a returning customer resumes a half-finished "
    "registration after a session timeout."
)


def run_real():
    from app.core.llm import resolve_provider
    provider = resolve_provider()
    print(f"\n— Real run 1/2: full-chain request (provider={provider}) —")
    final1 = agent_graph.run(uuid.uuid4(), FULL_CHAIN_REQUEST,
                             SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK)
    seq1 = [s["tool"] for s in final1["plan"]]
    _print_run(final1)
    check("run 1 terminated cleanly", final1["status"] in ("completed", "out_of_budget"),
          final1.get("termination_reason") or "")
    check("run 1 called all three generation tools",
          {"generate_persona", "generate_user_stories", "generate_user_flow"} <= set(seq1),
          str(seq1))
    ordered = (
        {"generate_persona", "generate_user_stories", "generate_user_flow"} <= set(seq1)
        and seq1.index("generate_persona")
        < seq1.index("generate_user_stories")
        < seq1.index("generate_user_flow")
    )
    check("run 1 sequenced persona → stories → flow", ordered, str(seq1))
    flow_rows = [r for r in final1["artifact_rows"] if r["type"] == "user_flow"]
    check("run 1 wrote a user_flow artifact", bool(flow_rows))
    if flow_rows:
        row = store.get_row(uuid.UUID(flow_rows[0]["row_id"]))
        print("  mermaid preview:\n    " +
              "\n    ".join(flow_to_mermaid(row["content"]).splitlines()[:8]) + "\n    ...")

    # Ground run 2: make sure an approved persona actually exists.
    persona_rows = [r for r in final1["artifact_rows"] if r["type"] == "persona"]
    if persona_rows:
        approved = store.approve(uuid.UUID(persona_rows[0]["row_id"]))
        print(f"  approved run-1 persona {approved['row_id']} for the partial-request test")

    print("\n— Real run 2/2: partial request (should skip generation) —")
    final2 = agent_graph.run(uuid.uuid4(), PARTIAL_REQUEST,
                             SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK)
    seq2 = [s["tool"] for s in final2["plan"]]
    _print_run(final2)
    check("run 2 terminated cleanly", final2["status"] in ("completed", "out_of_budget"),
          final2.get("termination_reason") or "")
    check("run 2 called generate_user_stories", "generate_user_stories" in seq2, str(seq2))
    check("run 2 skipped persona and flow generation",
          "generate_persona" not in seq2 and "generate_user_flow" not in seq2, str(seq2))

    check("exit criterion: different decisions for different request types",
          seq1 != seq2, f"run1={seq1} run2={seq2}")
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        print("  NOTE: Langfuse keys not set — these runs were NOT traced.")


def _print_run(final):
    tokens = final["prompt_tokens"] + final["completion_tokens"]
    print(f"  status={final['status']}, steps={len(final['plan'])}, tokens={tokens}")
    for r in final["artifact_rows"]:
        print(f"  artifact: {r['type']} v{r['version']} row_id={r['row_id']} ({r['status']})")
    for line in final["logs"]:
        print(f"    log: {line}")


def main():
    real = "--real" in sys.argv
    print(f"Phase 2 verification ({'REAL runs, commits' if real else 'mock LLM, rolled back'})")

    if real:
        run_real()
    else:
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                graph = agent_graph.get_graph()  # real Neon checkpointer
                run_mock(graph)
        finally:
            conn.rollback()
            conn.close()
            print("\n(artifact transaction rolled back — store left untouched)")

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
