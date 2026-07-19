"""Mechanically verify the Phase 4 exit criteria (roadmap):

    a staged change in the synthetic system correctly triggers diff analysis
    unprompted, surfaces everything it should (nothing it shouldn't), pauses
    for one consolidated human review, and resumes cleanly.

Two modes:
  python -m app.agents.verify_phase4           # mock LLM: full blast-radius
      mechanics on a hand-built dependency web (direct + transitive
      dependents, orphaned edge cases, §5.4 brand fork flagged, unrelated
      artifacts excluded), the interrupt() pause with ONE consolidated
      review, resume with approve (transactional flip) and reject, the
      auto-resolve path that never pauses, and the tool's validation
      contracts. Artifact writes run in one transaction and are rolled back.
  python -m app.agents.verify_phase4 --real    # one real run: "cut the
      registration flow to 5 screens" must trigger revise + diff analysis
      unprompted, pause, then resume cleanly on approve. Commits.
"""
import copy
import json
import sys
import uuid

import psycopg2

from app.agents import graph as agent_graph
from app.agents.verify_phase3 import ScriptedLLM
from app.core.config import settings
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database
from app.db.seed import BRAND_APEXCAPITAL, BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


# --------------------------------------------------------------------------
# Fixture: the 8-screen registration flow and its dependency web
# --------------------------------------------------------------------------

FLOW8_JSON = {
    "name": "Retail registration (8 screens)",
    "description": "Full registration: welcome through review, identity verified.",
    "nodes": [
        {"id": "start", "kind": "start", "label": "Start"},
        {"id": "welcome", "kind": "screen", "label": "Welcome"},
        {"id": "account_type", "kind": "screen", "label": "Account type"},
        {"id": "personal_details", "kind": "screen", "label": "Personal details"},
        {"id": "address_details", "kind": "screen", "label": "Address details"},
        {"id": "identity_upload", "kind": "screen", "label": "Identity upload"},
        {"id": "identity_check", "kind": "system", "label": "Identity verification"},
        {"id": "security_questions", "kind": "screen", "label": "Security questions"},
        {"id": "funding_setup", "kind": "screen", "label": "Funding setup"},
        {"id": "review_confirm", "kind": "screen", "label": "Review & confirm"},
        {"id": "registered", "kind": "end", "label": "Registered"},
        {"id": "cancelled", "kind": "end", "label": "Cancelled"},
    ],
    "edges": [
        {"from": "start", "to": "welcome", "label": "open", "kind": "primary"},
        {"from": "welcome", "to": "account_type", "label": "begin", "kind": "primary"},
        {"from": "account_type", "to": "personal_details", "label": "next", "kind": "primary"},
        {"from": "personal_details", "to": "address_details", "label": "next", "kind": "primary"},
        {"from": "address_details", "to": "identity_upload", "label": "next", "kind": "primary"},
        {"from": "identity_upload", "to": "identity_check", "label": "submit", "kind": "primary"},
        {"from": "identity_check", "to": "security_questions", "label": "verified", "kind": "primary"},
        {"from": "security_questions", "to": "funding_setup", "label": "next", "kind": "primary"},
        {"from": "funding_setup", "to": "review_confirm", "label": "next", "kind": "primary"},
        {"from": "review_confirm", "to": "registered", "label": "confirm", "kind": "primary"},
        {"from": "welcome", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "personal_details", "to": "account_type", "label": "back", "kind": "back"},
        {"from": "identity_check", "to": "identity_upload", "label": "verification failed", "kind": "error"},
    ],
}

# The staged change: 5 screens. Removed: address_details, identity_upload,
# security_questions. Surviving node ids kept stable (the revise contract).
FLOW5_JSON = {
    "name": "Retail registration (5 screens)",
    "description": "Condensed registration: address merged into details, identity inline, security deferred.",
    "nodes": [
        {"id": "start", "kind": "start", "label": "Start"},
        {"id": "welcome", "kind": "screen", "label": "Welcome"},
        {"id": "account_type", "kind": "screen", "label": "Account type"},
        {"id": "personal_details", "kind": "screen", "label": "Personal & address details"},
        {"id": "identity_check", "kind": "system", "label": "Inline identity verification"},
        {"id": "funding_setup", "kind": "screen", "label": "Funding setup"},
        {"id": "review_confirm", "kind": "screen", "label": "Review & confirm"},
        {"id": "registered", "kind": "end", "label": "Registered"},
        {"id": "cancelled", "kind": "end", "label": "Cancelled"},
    ],
    "edges": [
        {"from": "start", "to": "welcome", "label": "open", "kind": "primary"},
        {"from": "welcome", "to": "account_type", "label": "begin", "kind": "primary"},
        {"from": "account_type", "to": "personal_details", "label": "next", "kind": "primary"},
        {"from": "personal_details", "to": "identity_check", "label": "submit", "kind": "primary"},
        {"from": "identity_check", "to": "funding_setup", "label": "verified", "kind": "primary"},
        {"from": "funding_setup", "to": "review_confirm", "label": "next", "kind": "primary"},
        {"from": "review_confirm", "to": "registered", "label": "confirm", "kind": "primary"},
        {"from": "welcome", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "personal_details", "to": "account_type", "label": "back", "kind": "back"},
        {"from": "identity_check", "to": "personal_details", "label": "verification failed", "kind": "error"},
    ],
}

REMOVED_IN_V2 = {"address_details", "identity_upload", "security_questions"}

# The second staged change (reject scenario): v3 drops review_confirm too.
FLOW4_JSON = {
    "name": "Retail registration (4 screens)",
    "description": "Aggressive cut: instant confirmation, no review screen.",
    "nodes": [n for n in FLOW5_JSON["nodes"] if n["id"] != "review_confirm"],
    "edges": [
        {"from": "start", "to": "welcome", "label": "open", "kind": "primary"},
        {"from": "welcome", "to": "account_type", "label": "begin", "kind": "primary"},
        {"from": "account_type", "to": "personal_details", "label": "next", "kind": "primary"},
        {"from": "personal_details", "to": "identity_check", "label": "submit", "kind": "primary"},
        {"from": "identity_check", "to": "funding_setup", "label": "verified", "kind": "primary"},
        {"from": "funding_setup", "to": "registered", "label": "finish", "kind": "primary"},
        {"from": "welcome", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "personal_details", "to": "account_type", "label": "back", "kind": "back"},
        {"from": "identity_check", "to": "personal_details", "label": "verification failed", "kind": "error"},
    ],
}

EDGE_CASES_FIXTURE = {
    "feature": "Retail registration",
    "edge_cases": [
        {"id": "EC-1", "category": "session_timeout", "title": "Timeout mid-form",
         "scenario": "Session expires while personal details are half-entered.",
         "expected_behavior": "Autosave; resume after re-auth.",
         "affected_flow_nodes": ["personal_details"]},
        {"id": "EC-2", "category": "error_state", "title": "Document upload fails",
         "scenario": "Identity document upload errors out.",
         "expected_behavior": "Inline retry with the file preserved.",
         "affected_flow_nodes": ["identity_upload"]},
        {"id": "EC-3", "category": "partial_completion", "title": "Abandoned at security questions",
         "scenario": "User closes the tab on the security questions screen.",
         "expected_behavior": "Draft persists; resume offered.",
         "affected_flow_nodes": ["security_questions"]},
        {"id": "EC-4", "category": "boundary_condition", "title": "Deposit at the exact limit",
         "scenario": "Initial deposit equals the limit exactly.",
         "expected_behavior": "Treated as within limit; stated inline before submit.",
         "affected_flow_nodes": ["review_confirm"]},
        {"id": "EC-5", "category": "offline", "title": "Connection lost on address entry",
         "scenario": "Network drops between address and personal details.",
         "expected_behavior": "Non-destructive retry; entries preserved.",
         "affected_flow_nodes": ["address_details", "personal_details"]},
    ],
}
# EC-2, EC-3, EC-5 reference nodes REMOVED_IN_V2 removes → orphans of v2.
ORPHANS_OF_V2 = {"EC-2", "EC-3", "EC-5"}

IA_FIXTURE = {
    "name": "Onboarding IA",
    "description": "Navigation covering registration.",
    "navigation": [
        {"id": "onboarding", "label": "Onboarding", "children": [
            {"id": "registration", "label": "Registration", "children": []},
        ]},
    ],
    "rationale": "Task-based grouping; rejected flat structure.",
}

WIREFRAME_FIXTURE = {
    "name": "Registration wireframe",
    "screen": "personal_details",
    "regions": [{"name": "form", "components": ["Input", "Button"]}],
}

# Scenario 2 (auto-resolve): a small flow whose only dependent references
# nothing the change removes.
PROFILE_FLOW_V1 = {
    "name": "Profile settings",
    "description": "View and edit the user profile.",
    "nodes": [
        {"id": "start", "kind": "start", "label": "Start"},
        {"id": "profile_home", "kind": "screen", "label": "Profile"},
        {"id": "edit_profile", "kind": "screen", "label": "Edit profile"},
        {"id": "legacy_prefs", "kind": "screen", "label": "Legacy preferences"},
        {"id": "save_confirm", "kind": "system", "label": "Save"},
        {"id": "saved", "kind": "end", "label": "Saved"},
        {"id": "cancelled", "kind": "end", "label": "Cancelled"},
    ],
    "edges": [
        {"from": "start", "to": "profile_home", "label": "open", "kind": "primary"},
        {"from": "profile_home", "to": "edit_profile", "label": "edit", "kind": "primary"},
        {"from": "edit_profile", "to": "save_confirm", "label": "save", "kind": "primary"},
        {"from": "save_confirm", "to": "saved", "label": "done", "kind": "primary"},
        {"from": "profile_home", "to": "legacy_prefs", "label": "legacy", "kind": "branch"},
        {"from": "legacy_prefs", "to": "profile_home", "label": "back", "kind": "back"},
        {"from": "profile_home", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "save_confirm", "to": "edit_profile", "label": "save failed", "kind": "error"},
    ],
}

PROFILE_FLOW_V2 = {
    "name": "Profile settings",
    "description": "View and edit the user profile; legacy preferences retired.",
    "nodes": [n for n in PROFILE_FLOW_V1["nodes"] if n["id"] != "legacy_prefs"],
    "edges": [e for e in PROFILE_FLOW_V1["edges"]
              if "legacy_prefs" not in (e["from"], e["to"])]
    + [{"from": "edit_profile", "to": "profile_home", "label": "back", "kind": "back"}],
}

PROFILE_EDGE_CASES = {
    "feature": "Profile settings",
    "edge_cases": [
        {"id": "PEC-1", "category": "session_timeout", "title": "Timeout while editing",
         "scenario": "Session expires mid-edit.", "expected_behavior": "Autosave draft.",
         "affected_flow_nodes": ["edit_profile"]},
        {"id": "PEC-2", "category": "error_state", "title": "Save fails",
         "scenario": "Backend rejects the save.", "expected_behavior": "Inline error, retry.",
         "affected_flow_nodes": ["save_confirm", "edit_profile"]},
        {"id": "PEC-3", "category": "concurrent_edit", "title": "Two tabs",
         "scenario": "Profile edited in two tabs.", "expected_behavior": "Conflict notice.",
         "affected_flow_nodes": ["edit_profile"]},
        {"id": "PEC-4", "category": "offline", "title": "Offline save",
         "scenario": "Network drops on save.", "expected_behavior": "Queue and retry.",
         "affected_flow_nodes": ["save_confirm"]},
        {"id": "PEC-5", "category": "empty_state", "title": "Empty profile",
         "scenario": "Brand-new user opens profile.", "expected_behavior": "Guided setup.",
         "affected_flow_nodes": ["profile_home"]},
    ],
}


def _approved(design_system_id, brand_id, type_, content, depends_on=None,
              forked_from=None, lineage_id=None):
    row = store.insert_artifact(
        design_system_id=design_system_id, brand_id=brand_id, type=type_,
        content=copy.deepcopy(content), depends_on=depends_on or [],
        created_by={"actor_type": "human", "actor_id": "verify_phase4"},
        reasoning="Phase 4 verification fixture.",
        forked_from=forked_from, lineage_id=lineage_id,
    )
    return store.approve(row["row_id"])


def _pin(row):
    return {"lineage_id": str(row["lineage_id"]), "version": row["version"]}


def build_fixture():
    """The dependency web: flow ← {edge cases, IA ← wireframe, brand fork},
    plus an unrelated artifact that must never surface."""
    flow = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "user_flow", FLOW8_JSON)
    edge = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "edge_case",
                     EDGE_CASES_FIXTURE, depends_on=[_pin(flow)])
    ia = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "ia_decision",
                   IA_FIXTURE, depends_on=[_pin(flow)])
    wireframe = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "wireframe",
                          WIREFRAME_FIXTURE, depends_on=[_pin(ia)])
    fork = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_APEXCAPITAL, "user_flow",
                     {**copy.deepcopy(FLOW8_JSON), "name": "ApexCapital registration"},
                     depends_on=[_pin(flow)], forked_from=flow["lineage_id"])
    unrelated = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "persona",
                          {"name": "Unrelated Persona", "role": "Bystander"})
    return {"flow": flow, "edge": edge, "ia": ia, "wireframe": wireframe,
            "fork": fork, "unrelated": unrelated}


# --------------------------------------------------------------------------
# Scripted planner decisions
# --------------------------------------------------------------------------

def _revise_step(description, lineage_id=None):
    args = {"flow_description": description, "revise": True}
    if lineage_id:
        args["revise_lineage_id"] = str(lineage_id)
    return {
        "action": "call_tool", "tool": "generate_user_flow", "args": args,
        "reasoning": "The request changes existing approved state, so the "
                     "revision is staged as a draft new version first — "
                     "rejected generating a fresh flow lineage.",
    }


def _diff_step(description):
    def build(payload):
        for step in payload["steps_so_far"]:
            if (step["decided"]["tool"] == "generate_user_flow"
                    and step["result"].get("status") == "success"):
                staged_row_id = step["result"]["row_id"]
                break
        else:
            raise AssertionError("no staged flow in planner payload")
        return {
            "action": "call_tool", "tool": "run_diff_analysis",
            "args": {"change_description": description,
                     "staged_row_id": staged_row_id},
            "reasoning": "A staged change to approved state must be impact-"
                         "analyzed before anything is approved or propagated.",
        }
    return build


_FINISH = {
    "action": "finish",
    "reasoning": "The staged change went through diff analysis and the human "
                 "decision was applied; the request is complete.",
    "summary": "Change staged, blast radius analyzed, decision applied.",
}


def run_mock(graph):
    print("\n— Registry: all generation tools live —")
    expected = ["generate_persona", "generate_user_stories", "generate_user_flow",
                "generate_ia", "generate_edge_cases", "generate_wireframe",
                "run_diff_analysis"]
    check("TOOL_REGISTRY holds exactly the expected tools",
          list(agent_graph.TOOL_REGISTRY) == expected, str(list(agent_graph.TOOL_REGISTRY)))

    fx = build_fixture()

    # ---------------- Scenario 1: big cut → pause → approve ----------------
    print("\n— Staged 8→5 change: impact walk + consolidated pause —")
    # Lineage passed explicitly: the shared store may already hold other
    # approved flows from earlier real runs, so bare revise=true would
    # (correctly) come back with a candidate list instead.
    client = ScriptedLLM(
        [_revise_step("Cut the registration flow from 8 screens to 5",
                      fx["flow"]["lineage_id"]),
         _diff_step("Cut the registration flow from 8 screens to 5"),
         _FINISH],
        tool_outputs={"generate_user_flow": FLOW5_JSON},
    )
    set_client_override(client)
    run_id = uuid.uuid4()
    try:
        paused = agent_graph.run(
            run_id, "Cut the registration flow from 8 screens to 5",
            SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
        )

        check("run paused as awaiting_review", paused["status"] == "awaiting_review",
              paused.get("termination_reason") or paused["status"])

        staged_rows = [r for r in paused["artifact_rows"] if r["type"] == "user_flow"]
        staged = staged_rows[0] if staged_rows else None
        check("revision staged as v2 of the existing lineage",
              staged is not None and staged["version"] == 2
              and staged["lineage_id"] == str(fx["flow"]["lineage_id"]),
              json.dumps(staged, default=str) if staged else "no user_flow row")

        analysis_rows = [r for r in paused["artifact_rows"] if r["type"] == "impact_analysis"]
        analysis = store.get_row(uuid.UUID(analysis_rows[0]["row_id"])) if analysis_rows else None
        check("impact_analysis artifact written as draft",
              analysis is not None and analysis["status"] == "draft")

        review = paused.get("pending_review") or {}
        content = analysis["content"] if analysis else {}
        check("exactly ONE consolidated review payload (batch, not drip)",
              bool(review) and review.get("impact_analysis_row_id") == (
                  str(analysis["row_id"]) if analysis else None))

        impacted_ids = {e["row_id"] for e in
                        content.get("auto_resolved", []) + content.get("needs_review", [])}
        check("direct dependents surfaced (edge cases, IA, brand fork)",
              {str(fx["edge"]["row_id"]), str(fx["ia"]["row_id"]),
               str(fx["fork"]["row_id"])} <= impacted_ids, str(impacted_ids))
        check("transitive dependent surfaced (wireframe via IA, depth 2)",
              str(fx["wireframe"]["row_id"]) in impacted_ids
              and any(e["row_id"] == str(fx["wireframe"]["row_id"]) and e["depth"] == 2
                      for e in content.get("auto_resolved", [])))
        check("unrelated artifact NOT in the impact set",
              str(fx["unrelated"]["row_id"]) not in impacted_ids)

        review_ids = {e["row_id"]: e for e in content.get("needs_review", [])}
        fork_entry = review_ids.get(str(fx["fork"]["row_id"]))
        check("brand fork flagged for review, not auto-propagated (§5.4)",
              fork_entry is not None and "fork" in fork_entry.get("review_reason", ""),
              json.dumps(fork_entry))
        edge_entry = review_ids.get(str(fx["edge"]["row_id"]))
        orphan_ids = {c["case_id"] for c in (edge_entry or {}).get("orphaned_cases", [])}
        check("orphaned edge cases surfaced — exactly the ones tied to removed screens",
              orphan_ids == ORPHANS_OF_V2, str(orphan_ids))
        check("diff reports the removed screens exactly",
              set(content.get("diff", {}).get("removed_nodes", [])) == REMOVED_IN_V2,
              str(content.get("diff", {}).get("removed_nodes")))
        check("IA and wireframe classified auto-resolve (structurally unaffected)",
              {str(fx["ia"]["row_id"]), str(fx["wireframe"]["row_id"])} <=
              {e["row_id"] for e in content.get("auto_resolved", [])})
        check("analysis pins staged draft + approved baseline + every impacted row",
              analysis is not None and all(
                  p in analysis["depends_on"] for p in (
                      [{"lineage_id": str(fx["flow"]["lineage_id"]), "version": 2},
                       {"lineage_id": str(fx["flow"]["lineage_id"]), "version": 1}]
                      + [_pin(fx[k]) for k in ("edge", "ia", "wireframe", "fork")])),
              json.dumps(analysis["depends_on"]) if analysis else "")

        print("\n— Resume with approve: transactional flip + clean completion —")
        final = agent_graph.resume_run(run_id, {"decision": "approve"}, graph=graph)
        check("resumed run completed (no second pause)",
              final["status"] == "completed",
              final.get("termination_reason") or final["status"])
        v2 = store.get_row(uuid.UUID(staged["row_id"])) if staged else None
        v1 = store.get_row(fx["flow"]["row_id"])
        check("staged v2 approved and v1 superseded, transactionally",
              v2 is not None and v2["status"] == "approved" and v1["status"] == "superseded",
              f"v2={v2 and v2['status']}, v1={v1['status']}")
        check("human_review step recorded in the why-trail",
              any(s["tool"] == "human_review" for s in final["plan"])
              and any(o.get("tool") == "human_review" and o.get("decision") == "approve"
                      for o in final["observations"]))
        stale = store.staleness(fx["edge"]["row_id"])
        check("staleness view confirms the walk: edge cases now stale on flow v2",
              stale is not None and stale["is_stale"] is True, json.dumps(stale, default=str))
    finally:
        set_client_override(None)

    # ---------------- Scenario 2: small change → auto-resolve, no pause ----
    print("\n— Small staged change: auto-resolves without pausing —")
    profile = _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "user_flow", PROFILE_FLOW_V1)
    _approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, "edge_case",
              PROFILE_EDGE_CASES, depends_on=[_pin(profile)])
    client = ScriptedLLM(
        [_revise_step("Retire the legacy preferences screen", profile["lineage_id"]),
         _diff_step("Retire the legacy preferences screen"),
         _FINISH],
        tool_outputs={"generate_user_flow": PROFILE_FLOW_V2},
    )
    set_client_override(client)
    try:
        final = agent_graph.run(
            uuid.uuid4(), "Retire the legacy preferences screen from profile settings",
            SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
        )
    finally:
        set_client_override(None)
    check("run completed without pausing", final["status"] == "completed",
          final.get("termination_reason") or final["status"])
    profile_staged = next((r for r in final["artifact_rows"]
                           if r["type"] == "user_flow"), None)
    auto_analysis = next((r for r in final["artifact_rows"]
                          if r["type"] == "impact_analysis"), None)
    auto_content = (store.get_row(uuid.UUID(auto_analysis["row_id"]))["content"]
                    if auto_analysis else {})
    check("blast radius classified auto-resolve (no orphans, no forks, small set)",
          auto_content.get("requires_human_review") is False
          and len(auto_content.get("needs_review", [])) == 0
          and len(auto_content.get("auto_resolved", [])) == 1,
          json.dumps({k: auto_content.get(k) for k in
                      ("requires_human_review", "review_note")}))
    check("planner observation carried the no-review verdict",
          any(o.get("tool") == "run_diff_analysis"
              and o.get("requires_human_review") is False
              for o in final["observations"]))

    # ---------------- Scenario 3: pause → reject ---------------------------
    print("\n— Second staged change: reject at the review —")
    client = ScriptedLLM(
        [_revise_step("Drop the review screen too", fx["flow"]["lineage_id"]),
         _diff_step("Drop the review screen for instant confirmation"),
         _FINISH],
        tool_outputs={"generate_user_flow": FLOW4_JSON},
    )
    set_client_override(client)
    run_id = uuid.uuid4()
    try:
        paused = agent_graph.run(
            run_id, "Drop the review screen for instant confirmation",
            SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, graph=graph,
        )
        check("second change paused too (fork still needs the call)",
              paused["status"] == "awaiting_review")
        v3_row = next((r for r in paused["artifact_rows"] if r["type"] == "user_flow"), None)
        check("staged as v3 against the newly approved v2",
              v3_row is not None and v3_row["version"] == 3
              and (paused.get("pending_review") or {}).get("staged_change", {})
              .get("from_version") == 2,
              json.dumps((paused.get("pending_review") or {}).get("staged_change")))
        final = agent_graph.resume_run(run_id, {"decision": "reject"}, graph=graph)
        check("resumed run completed after reject", final["status"] == "completed")
        v3 = store.get_row(uuid.UUID(v3_row["row_id"])) if v3_row else None
        v2 = store.get_row(uuid.UUID(staged["row_id"])) if staged else None
        check("staged v3 rejected; approved version still v2",
              v3 is not None and v3["status"] == "rejected"
              and v2 is not None and v2["status"] == "approved",
              f"v3={v3 and v3['status']}, v2={v2 and v2['status']}")
    finally:
        set_client_override(None)

    # ---------------- Validation contracts ---------------------------------
    print("\n— Validation contracts —")
    from app.core.llm import UsageTracker
    from app.tools.base import ToolContext
    from app.tools.generate_user_flow import GenerateUserFlowTool
    from app.tools.run_diff_analysis import RunDiffAnalysisTool

    ctx = ToolContext(llm=ScriptedLLM([], tool_outputs={}), usage=UsageTracker(),
                      design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK)

    check("diff analysis on an already-approved row rejected",
          _raises(lambda: RunDiffAnalysisTool().execute(
              {"change_description": "x",
               "staged_row_id": str(fx["ia"]["row_id"])}, ctx)))
    # Auto-detect must resolve to the newest UNDECIDED staged revision: the
    # profile v2 draft (auto-resolved runs leave the draft for the approval
    # queue), never the rejected v3 or any impact_analysis row.
    detected = RunDiffAnalysisTool._resolve_staged_row(None, ctx)
    check("auto-detect resolves the newest undecided staged draft",
          profile_staged is not None
          and str(detected["row_id"]) == profile_staged["row_id"],
          f"detected {detected['type']} {detected['row_id']}")
    check("revise with multiple approved flows and no lineage_id rejected with candidates",
          _raises(lambda: GenerateUserFlowTool().execute(
              {"flow_description": "x", "revise": True}, ctx), "Candidates"))
    check("resume of a run that is not awaiting review rejected",
          _raises(lambda: agent_graph.resume_run(
              uuid.uuid4(), {"decision": "approve"}, graph=graph)))


def _raises(fn, must_contain: str = "") -> bool:
    try:
        fn()
        return False
    except ValueError as exc:
        return must_contain in str(exc)


# --------------------------------------------------------------------------
# --real
# --------------------------------------------------------------------------

REAL_REQUEST = (
    "Cut the approved retail registration flow down to at most 5 screens by "
    "merging steps; keep surviving screen ids stable."
)


def run_real():
    from app.core.llm import resolve_provider
    provider = resolve_provider()

    flows = store.latest_approved(SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, types=["user_flow"])
    if not flows:
        print("no approved user_flow in the store — run verify_phase3 --real first")
        sys.exit(1)

    print(f"\n— Real run: staged cut + diff analysis (provider={provider}) —")
    run_id = uuid.uuid4()
    final = agent_graph.run(run_id, REAL_REQUEST, SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK)
    seq = [s["tool"] for s in final["plan"]]
    tokens = final["prompt_tokens"] + final["completion_tokens"]
    print(f"  status={final['status']}, steps={len(final['plan'])}, tokens={tokens}")
    for line in final["logs"]:
        print(f"    log: {line}")

    check("planner staged the change with a flow revision",
          "generate_user_flow" in seq, str(seq))
    check("planner reached for run_diff_analysis unprompted",
          "run_diff_analysis" in seq, str(seq))
    check("planner did NOT generate personas/stories for a change request",
          not {"generate_persona", "generate_user_stories"} & set(seq), str(seq))

    if final["status"] != "awaiting_review":
        # Legitimate when the store has no dependents needing a call; report.
        analysis = next((r for r in final["artifact_rows"]
                         if r["type"] == "impact_analysis"), None)
        note = (store.get_row(uuid.UUID(analysis["row_id"]))["content"]["review_note"]
                if analysis else "no impact_analysis written")
        check("run paused for consolidated review", False,
              f"status={final['status']}; review_note={note}")
        return

    check("run paused for consolidated review", True)
    review = final["pending_review"]
    print(f"  review_note: {review['review_note']}")
    print(f"  needs_review: {[e['type'] for e in review['needs_review']]}")
    print(f"  auto_resolved: {[e['type'] for e in review['auto_resolved']]}")

    resumed = agent_graph.resume_run(run_id, {"decision": "approve"})
    check("resumed cleanly to completion", resumed["status"] == "completed",
          resumed.get("termination_reason") or resumed["status"])
    staged_id = review["staged_change"]["row_id"]
    staged = store.get_row(uuid.UUID(staged_id))
    check("staged revision approved transactionally on resume",
          staged is not None and staged["status"] == "approved")
    check("human_review recorded in the why-trail",
          any(s["tool"] == "human_review" for s in resumed["plan"]))

    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        print("  NOTE: Langfuse keys not set — this run was NOT traced.")


def main():
    real = "--real" in sys.argv
    print(f"Phase 4 verification ({'REAL run, commits' if real else 'mock LLM, rolled back'})")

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
