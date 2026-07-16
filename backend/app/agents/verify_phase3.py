"""Mechanically verify the Phase 3 exit criteria (roadmap):

    five tools live (persona, user stories, user flow, IA, edge cases),
    planner sequences correctly per request, one subagent dispatch proven —
    with the main loop's context staying clean while the subagent handles
    the heavy sub-task.

Two modes:
  python -m app.agents.verify_phase3           # mock LLM: chain mechanics,
      pins, subagent dispatch + context isolation (a marker planted in the
      subagent's raw output must never reach a planner message or the
      checkpointed state), and the new tools' validation contracts. Artifact
      writes run in one transaction and are rolled back.
  python -m app.agents.verify_phase3 --real    # one real run on the
      configured provider: IA + edge cases for the approved flow; the planner
      must skip persona/stories/flow generation. Commits.
"""
import copy
import json
import sys
import uuid

import psycopg2

from app.agents import graph as agent_graph
from app.core.config import settings
from app.core.llm import UsageTracker, set_client_override
from app.db import artifacts as store
from app.db import database
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID
from app.tools.base import ToolContext
from app.tools.generate_edge_cases import GenerateEdgeCasesTool
from app.tools.generate_ia import GenerateIATool
from app.agents.verify_phase2 import FLOW_JSON

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


# --------------------------------------------------------------------------
# Canned outputs
# --------------------------------------------------------------------------

IA_JSON = {
    "name": "Retail onboarding IA",
    "description": "Navigation structure covering registration and account setup.",
    "navigation": [
        {"id": "onboarding", "label": "Onboarding", "children": [
            {"id": "registration", "label": "Registration", "children": [
                {"id": "reg_account_type", "label": "Account type", "children": []},
                {"id": "reg_details", "label": "Personal details", "children": []},
                {"id": "reg_review", "label": "Review & confirm", "children": []},
            ]},
        ]},
        {"id": "help_support", "label": "Help & support", "children": []},
    ],
    "rationale": "Task-based grouping chosen over object-based: registration is a "
                 "linear task, so navigation mirrors the flow's stages. Rejected a "
                 "flat structure because review/edit loops need a stable parent.",
}

# A marker string that must NEVER leave the tool call: if it shows up in any
# planner message or in checkpointed state, subagent isolation is broken.
INVENTORY_MARKER = "SUBAGENT_RAW_INVENTORY_DO_NOT_SURFACE"

INVENTORY_JSON = {
    "inventory": [
        {"node": "account_type", "candidate_states": [
            {"category": "empty_state", "note": f"{INVENTORY_MARKER}: no account types configured"},
            {"category": "first_time_vs_returning", "note": "returning user with saved draft"},
        ]},
        {"node": "personal_details", "candidate_states": [
            {"category": "session_timeout", "note": "15-min timeout mid-form per SEC-001"},
            {"category": "partial_completion", "note": "user abandons halfway"},
            {"category": "error_state", "note": "validation failure on identity fields"},
        ]},
        {"node": "identity_check", "candidate_states": [
            {"category": "loading", "note": "verification can take >10s"},
            {"category": "error_state", "note": "provider outage"},
            {"category": "offline", "note": "connection lost during check"},
        ]},
        {"node": "review_confirm", "candidate_states": [
            {"category": "boundary_condition", "note": "deposit at exactly the $10k limit per AUR-101"},
            {"category": "concurrent_edit", "note": "same registration open in two tabs"},
        ]},
    ],
}

EDGE_CASES_JSON = {
    "feature": "AuraBank retail registration",
    "edge_cases": [
        {"id": "EC-1", "category": "session_timeout", "title": "Timeout mid-form",
         "scenario": "Session expires at 15 minutes while personal details are half-entered (SEC-001).",
         "expected_behavior": "Entries autosaved; on re-auth the user resumes at personal details with data intact.",
         "affected_flow_nodes": ["personal_details"]},
        {"id": "EC-2", "category": "error_state", "title": "Identity verification fails",
         "scenario": "Identity provider rejects or errors during verification.",
         "expected_behavior": "Return to details with fields preserved, failure reason shown inline, retry and manual-review paths offered.",
         "affected_flow_nodes": ["identity_check", "personal_details"]},
        {"id": "EC-3", "category": "loading", "title": "Slow verification",
         "scenario": "Identity check exceeds 10 seconds.",
         "expected_behavior": "Progress state with explanation; user may safely leave and return without restarting.",
         "affected_flow_nodes": ["identity_check"]},
        {"id": "EC-4", "category": "partial_completion", "title": "Abandoned registration",
         "scenario": "User closes the tab after selecting an account type.",
         "expected_behavior": "Draft persists; returning user is offered resume-or-restart.",
         "affected_flow_nodes": ["account_type", "personal_details"]},
        {"id": "EC-5", "category": "boundary_condition", "title": "Deposit at the exact limit",
         "scenario": "Initial deposit equals the $10,000 limit exactly (AUR-101).",
         "expected_behavior": "Treated as within limit; two-step verification triggered at, not above, the threshold, stated inline before submit.",
         "affected_flow_nodes": ["review_confirm"]},
        {"id": "EC-6", "category": "concurrent_edit", "title": "Two tabs, one registration",
         "scenario": "The same in-progress registration is edited in two browser tabs.",
         "expected_behavior": "Last-write-wins with a visible conflict notice; no silent data loss on review.",
         "affected_flow_nodes": ["review_confirm", "personal_details"]},
        {"id": "EC-7", "category": "offline", "title": "Connection lost during identity check",
         "scenario": "Network drops while verification is in flight.",
         "expected_behavior": "Non-destructive retry screen; verification result reconciled on reconnect.",
         "affected_flow_nodes": ["identity_check"]},
    ],
}

TOOL_OUTPUTS = {
    "generate_ia": IA_JSON,
    "subagent:flow_state_analysis": INVENTORY_JSON,
    "generate_edge_cases": EDGE_CASES_JSON,
}


class ScriptedLLM:
    """Deterministic provider stand-in that also records every call so the
    isolation check can inspect exactly what the planner was shown."""

    def __init__(self, planner_script, tool_outputs=TOOL_OUTPUTS, tokens_per_call=700):
        self.planner_script = list(planner_script)
        self.tool_outputs = tool_outputs
        self.tokens_per_call = tokens_per_call
        self.calls: list[tuple[str, str]] = []  # (name, concatenated message content)

    def chat_json(self, messages, usage, name="llm-call", **kwargs):
        self.calls.append((name, "\n".join(m["content"] for m in messages)))
        usage.prompt_tokens += self.tokens_per_call
        usage.completion_tokens += 100
        usage.calls += 1
        if name == "planner":
            entry = self.planner_script.pop(0) if self.planner_script else _FINISH
            if callable(entry):
                entry = entry(json.loads(messages[-1]["content"]))
            return copy.deepcopy(entry)
        return copy.deepcopy(self.tool_outputs[name])


_CALL_IA = {
    "action": "call_tool",
    "tool": "generate_ia",
    "args": {"scope_description": "Navigation for retail onboarding including registration"},
    "reasoning": "An approved registration flow exists; the request asks for IA and "
                 "edge cases. IA first — edge cases read both the flow and the IA.",
}


def _call_edge_cases(payload):
    for step in payload["steps_so_far"]:
        if step["decided"]["tool"] == "generate_ia" and step["result"].get("status") == "success":
            ia_row_id = step["result"]["row_id"]
            break
    else:
        raise AssertionError("no successful generate_ia step in planner payload")
    return {
        "action": "call_tool",
        "tool": "generate_edge_cases",
        "args": {
            "feature_description": "AuraBank retail registration",
            "ia_row_ids": [ia_row_id],
        },
        "reasoning": "With the IA drafted this run (referenced by row_id) and the "
                     "approved flow, the edge-case inventory is the remaining deliverable.",
    }


_FINISH = {
    "action": "finish",
    "reasoning": "IA and edge cases both written as drafts; the request is satisfied.",
    "summary": "IA decision and edge-case inventory written to the store as drafts.",
}


def run_mock(graph):
    print("\n— Registry: five tools live —")
    expected = ["generate_persona", "generate_user_stories", "generate_user_flow",
                "generate_ia", "generate_edge_cases"]
    # Later phases add tools (Phase 4: run_diff_analysis); the Phase 3
    # criterion is that these five lead the registry, not that they are alone.
    check("TOOL_REGISTRY holds the five Phase 3 tools, in order",
          list(agent_graph.TOOL_REGISTRY)[:5] == expected, str(list(agent_graph.TOOL_REGISTRY)))

    # An approved flow for the tools to consume, created via normal operation.
    flow = store.insert_artifact(
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
        type="user_flow", content=copy.deepcopy(FLOW_JSON),
        created_by={"actor_type": "human", "actor_id": "verify_phase3"},
        reasoning="Approved flow fixture for Phase 3 verification.",
    )
    store.approve(flow["row_id"])

    print("\n— IA + edge-case run against the approved flow —")
    client = ScriptedLLM([_CALL_IA, _call_edge_cases, _FINISH])
    set_client_override(client)
    try:
        final = agent_graph.run(
            uuid.uuid4(),
            "Create the information architecture and edge cases for the registration flow",
            SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
        )
    finally:
        set_client_override(None)

    check("run completed", final["status"] == "completed",
          final.get("termination_reason") or final["status"])
    sequence = [s["tool"] for s in final["plan"]]
    check("planner sequenced IA → edge cases",
          sequence == ["generate_ia", "generate_edge_cases"], str(sequence))

    ia = edge = None
    for r in final["artifact_rows"]:
        row = store.get_row(uuid.UUID(r["row_id"]))
        if r["type"] == "ia_decision":
            ia = row
        elif r["type"] == "edge_case":
            edge = row
    check("ia_decision and edge_case drafts written, both v1",
          all(r is not None and r["status"] == "draft" and r["version"] == 1
              for r in (ia, edge)))

    flow_pin = {"lineage_id": str(flow["lineage_id"]), "version": 1}
    if ia and edge:
        check("IA pins the approved flow (exact lineage+version)",
              flow_pin in ia["depends_on"], json.dumps(ia["depends_on"]))
        ia_pin = {"lineage_id": str(ia["lineage_id"]), "version": 1}
        check("edge cases pin the approved flow AND the in-run IA draft",
              flow_pin in edge["depends_on"] and ia_pin in edge["depends_on"],
              json.dumps(edge["depends_on"]))
        categories = {c["category"] for c in edge["content"]["edge_cases"]}
        check("edge cases span ≥5 canonical categories",
              len(categories) >= 5, str(sorted(categories)))
        flow_nodes = {n["id"] for n in flow["content"]["nodes"]}
        check("every edge case ties to real flow nodes",
              all(set(c["affected_flow_nodes"]) <= flow_nodes
                  for c in edge["content"]["edge_cases"]))
    else:
        for label in ("IA pins flow", "edge pins flow+IA", "categories", "nodes"):
            check(label, False, "skipped: artifacts missing")

    print("\n— Subagent dispatch, with the main loop's context kept clean —")
    call_names = [name for name, _ in client.calls]
    check("flow_state_analysis subagent was dispatched from within the tool call",
          "subagent:flow_state_analysis" in call_names, str(call_names))
    idx = call_names.index("subagent:flow_state_analysis") if "subagent:flow_state_analysis" in call_names else -1
    check("dispatch order: inside generate_edge_cases, before its synthesis call",
          idx > 0 and call_names[idx + 1] == "generate_edge_cases", str(call_names))
    planner_saw = "\n".join(content for name, content in client.calls if name == "planner")
    check("planner messages never contain the subagent's raw inventory",
          INVENTORY_MARKER not in planner_saw)
    check("checkpointed run state never contains the subagent's raw inventory",
          INVENTORY_MARKER not in json.dumps(final, default=str))
    synthesis = next((c for n, c in client.calls if n == "generate_edge_cases"), "")
    check("the dispatching tool DID receive the inventory (isolation, not loss)",
          INVENTORY_MARKER in synthesis)
    check("edge-case reasoning records the subagent dispatch",
          "subagent flow_state_analysis" in (edge["reasoning"] if edge else ""))

    print("\n— Validation contracts of the new tools —")
    ctx = lambda outputs: ToolContext(  # noqa: E731
        llm=ScriptedLLM([], tool_outputs=outputs), usage=UsageTracker(),
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
    )

    bad_ia = copy.deepcopy(IA_JSON)
    del bad_ia["rationale"]
    check("IA without rationale rejected",
          _raises(lambda: GenerateIATool().execute(
              {"scope_description": "x"}, ctx({"generate_ia": bad_ia}))))

    dup_ia = copy.deepcopy(IA_JSON)
    dup_ia["navigation"][1]["id"] = "onboarding"
    check("IA with duplicate node ids rejected",
          _raises(lambda: GenerateIATool().execute(
              {"scope_description": "x"}, ctx({"generate_ia": dup_ia}))))

    bad_cat = copy.deepcopy(EDGE_CASES_JSON)
    bad_cat["edge_cases"][0]["category"] = "weird_state"
    check("non-canonical edge-case category rejected",
          _raises(lambda: GenerateEdgeCasesTool().execute(
              {"feature_description": "x"},
              ctx({"subagent:flow_state_analysis": INVENTORY_JSON,
                   "generate_edge_cases": bad_cat}))))

    narrow = copy.deepcopy(EDGE_CASES_JSON)
    narrow["edge_cases"] = narrow["edge_cases"][:3]
    check("fewer than 5 distinct categories rejected",
          _raises(lambda: GenerateEdgeCasesTool().execute(
              {"feature_description": "x"},
              ctx({"subagent:flow_state_analysis": INVENTORY_JSON,
                   "generate_edge_cases": narrow}))))

    ghost = copy.deepcopy(EDGE_CASES_JSON)
    ghost["edge_cases"][0]["affected_flow_nodes"] = ["ghost_screen"]
    check("edge case referencing unknown flow nodes rejected",
          _raises(lambda: GenerateEdgeCasesTool().execute(
              {"feature_description": "x"},
              ctx({"subagent:flow_state_analysis": INVENTORY_JSON,
                   "generate_edge_cases": ghost}))))


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except ValueError:
        return True


# --------------------------------------------------------------------------
# --real
# --------------------------------------------------------------------------

REAL_REQUEST = (
    "For the approved retail registration flow, create the information "
    "architecture and a full edge-case / system-state inventory."
)


def run_real():
    from app.core.llm import resolve_provider
    provider = resolve_provider()

    # The tools read approved flows; approve the newest draft flow if none is.
    approved_flows = store.latest_approved(
        SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, types=["user_flow"]
    )
    if not approved_flows:
        with database.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT row_id FROM artifacts WHERE design_system_id = %s "
                    "AND brand_id = %s AND type = 'user_flow' AND status = 'draft' "
                    "ORDER BY created_at DESC LIMIT 1",
                    (SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK),
                )
                row = cur.fetchone()
        if row is None:
            print("no user_flow in the store — run verify_phase2 --real first")
            sys.exit(1)
        approved = store.approve(row[0])
        print(f"  approved draft flow {approved['row_id']} as the fixture")

    print(f"\n— Real run: IA + edge cases (provider={provider}) —")
    final = agent_graph.run(uuid.uuid4(), REAL_REQUEST,
                            SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK)
    seq = [s["tool"] for s in final["plan"]]
    tokens = final["prompt_tokens"] + final["completion_tokens"]
    print(f"  status={final['status']}, steps={len(final['plan'])}, tokens={tokens}")
    for r in final["artifact_rows"]:
        print(f"  artifact: {r['type']} v{r['version']} row_id={r['row_id']} ({r['status']})")
    for line in final["logs"]:
        print(f"    log: {line}")

    check("run terminated cleanly", final["status"] in ("completed", "out_of_budget"),
          final.get("termination_reason") or "")
    check("planner called generate_ia", "generate_ia" in seq, str(seq))
    check("planner called generate_edge_cases", "generate_edge_cases" in seq, str(seq))
    check("planner skipped persona/stories/flow generation",
          not {"generate_persona", "generate_user_stories", "generate_user_flow"} & set(seq),
          str(seq))

    edge_rows = [r for r in final["artifact_rows"] if r["type"] == "edge_case"]
    check("edge_case artifact written", bool(edge_rows))
    if edge_rows:
        row = store.get_row(uuid.UUID(edge_rows[0]["row_id"]))
        categories = sorted({c["category"] for c in row["content"]["edge_cases"]})
        check("edge cases span ≥5 canonical categories (live model)",
              len(categories) >= 5, str(categories))
        check("subagent dispatch recorded in the artifact's why-trail",
              "subagent flow_state_analysis" in (row["reasoning"] or ""))
        print(f"  categories covered: {categories}")
    else:
        check("edge-case content checks", False, "skipped: no edge_case artifact")

    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        print("  NOTE: Langfuse keys not set — this run was NOT traced.")


def main():
    real = "--real" in sys.argv
    print(f"Phase 3 verification ({'REAL run, commits' if real else 'mock LLM, rolled back'})")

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
