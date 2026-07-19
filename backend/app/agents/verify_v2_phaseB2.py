"""Mechanically verify Roadmap Phase B slice B2 — stage_artifact.

Everything runs inside one rolled-back transaction on the real store (via
database.override_connection), through the real session loop with a scripted
LLM (no live tokens) and transcripts in a temp dir. The green checkpoint,
proven not asserted:

  1. An invalid staged flow returns the validator's errors as the tool
     result, and the model corrects on a later turn (validators are a
     feedback loop, not a hard stop).
  2. depends_on honesty: a pin referencing a row never read this session is
     rejected; after read_artifact the same staging succeeds, and rows
     staged earlier this session count as read.
  3. Replaying a staging turn writes no duplicate: the harness-stamped
     idempotency key (session id + tool_call id, inside created_by JSONB —
     no schema change) makes a crash-replayed call re-observe its existing
     row instead of inserting a twin.

    python -m app.agents.verify_v2_phaseB2
"""
import sys
import tempfile
import uuid

import psycopg2

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import (
    FLOW5_JSON,
    FLOW8_JSON,
    PERSONA_JSON,
    ScriptedToolLLM,
)
from app.core.llm import UsageTracker, set_client_override
from app.db import artifacts as store
from app.db import control, database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
from app.tools.base import ToolContext
from app.tools.stage_artifact import StageArtifactTool

PASS, FAIL = "✓", "✗"
results: list[bool] = []

# FLOW5 stripped to happy-path edges only — fails the flow contract
# ("must include a cancel or back edge").
INVALID_FLOW = {**FLOW5_JSON,
                "edges": [e for e in FLOW5_JSON["edges"]
                          if e["kind"] == "primary"]}

# Edge cases against FLOW5's nodes, five canonical categories.
EDGE_CASES_V5 = {
    "feature": "Condensed registration",
    "edge_cases": [
        {"id": "EC-1", "category": "session_timeout", "title": "Timeout mid-form",
         "scenario": "Session expires during details entry.",
         "expected_behavior": "Autosave; resume after re-auth.",
         "affected_flow_nodes": ["personal_details"]},
        {"id": "EC-2", "category": "error_state", "title": "Inline verification fails",
         "scenario": "Identity verification errors inline.",
         "expected_behavior": "Retry with entries preserved.",
         "affected_flow_nodes": ["identity_check"]},
        {"id": "EC-3", "category": "partial_completion", "title": "Abandoned at funding",
         "scenario": "User closes the tab on funding setup.",
         "expected_behavior": "Draft persists; resume offered.",
         "affected_flow_nodes": ["funding_setup"]},
        {"id": "EC-4", "category": "boundary_condition", "title": "Deposit at the limit",
         "scenario": "Initial deposit equals the limit exactly.",
         "expected_behavior": "Treated as within limit.",
         "affected_flow_nodes": ["review_confirm"]},
        {"id": "EC-5", "category": "offline", "title": "Connection lost",
         "scenario": "Network drops on the welcome screen.",
         "expected_behavior": "Non-destructive retry.",
         "affected_flow_nodes": ["welcome"]},
    ],
}


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO design_systems (id, name) VALUES (%s, %s)",
                    (design_system_id, "verify_v2_phaseB2 design system"))
        cur.execute("INSERT INTO projects (id, name, design_system_id) "
                    "VALUES (%s, %s, %s)",
                    (pid, "verify_v2_phaseB2 fixture", design_system_id))
    return pid


def _staged_count(conn, ds) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM artifacts WHERE design_system_id = %s "
                    "AND created_by ->> 'actor_id' = 'stage_artifact'", (ds,))
        return cur.fetchone()[0]


def _run(session_id, scripted, text=None):
    set_client_override(scripted)
    try:
        return list(agent_loop.run_turn(session_id, text=text))
    finally:
        set_client_override(None)


def _results_by_call(events) -> dict:
    return {e["payload"]["tool_call_id"]: e["payload"]
            for e in events if e["type"] == "tool.finished"}


def check_registry():
    print("\n— 0. stage_artifact is registered; everything else intact —")
    reg = agent_loop.TOOL_REGISTRY
    check("stage_artifact joined the registry without dropping the B1-era "
          "14 (later slices may add more)",
          "stage_artifact" in reg and len(reg) >= 14, str(sorted(reg)))
    check("stage_artifact is a write tool (writes_artifact=True)",
          reg["stage_artifact"].writes_artifact)


def check_validator_feedback_and_honesty(conn, ds, project_id):
    print("\n— 1+2. Validator errors are a feedback loop; depends_on honesty "
          "is enforced —")
    persona = store.insert_artifact(
        design_system_id=ds, type="persona", content=PERSONA_JSON,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture")
    persona = store.approve(persona["row_id"])
    flow = store.insert_artifact(
        design_system_id=ds, type="user_flow", content=FLOW8_JSON,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture")
    flow = store.approve(flow["row_id"])
    persona_pin = {"lineage_id": str(persona["lineage_id"]),
                   "version": persona["version"]}

    def staged_flow_pin(messages):
        """Read the staged flow v2's identity from the recorded results —
        exactly what the live model does when pinning its own work."""
        import json as _json
        for m in reversed(messages):
            if m.get("role") == "tool":
                r = _json.loads(m["content"])
                if r.get("artifact_type") == "user_flow":
                    return {"lineage_id": r["lineage_id"], "version": r["version"]}
        raise AssertionError("no staged flow in transcript")

    scripted = ScriptedToolLLM([
        {"content": "Staging the revised flow.",
         "tool_calls": [{"id": "c_bad", "name": "stage_artifact",
                         "arguments": {"type": "user_flow",
                                       "content": INVALID_FLOW,
                                       "lineage_id": str(flow["lineage_id"]),
                                       "reasoning": "condensed registration"}}]},
        {"content": "Fixing the flow; pinning the persona it serves.",
         "tool_calls": [{"id": "c_unread", "name": "stage_artifact",
                         "arguments": {"type": "user_flow",
                                       "content": FLOW5_JSON,
                                       "depends_on": [persona_pin],
                                       "lineage_id": str(flow["lineage_id"]),
                                       "reasoning": "condensed registration"}}]},
        {"content": "Reading the persona first, then.",
         "tool_calls": [{"id": "c_read", "name": "read_artifact",
                         "arguments": {"artifact_id": str(persona["row_id"])}}]},
        {"content": "Staging with an honest pin.",
         "tool_calls": [{"id": "c_good", "name": "stage_artifact",
                         "arguments": {"type": "user_flow",
                                       "content": FLOW5_JSON,
                                       "depends_on": [persona_pin],
                                       "lineage_id": str(flow["lineage_id"]),
                                       "reasoning": "condensed registration"}}]},
        lambda messages: {
            "content": "Edge cases for the new flow, pinned to what I "
                       "staged and read.",
            "tool_calls": [{"id": "c_edge", "name": "stage_artifact",
                            "arguments": {"type": "edge_case",
                                          "content": EDGE_CASES_V5,
                                          "depends_on": [staged_flow_pin(messages),
                                                         persona_pin],
                                          "reasoning": "states for the cut flow"}}]},
        {"content": "Done — revised flow and its edge cases staged as drafts.",
         "tool_calls": []},
    ], {})

    session_id = workspace.create_session(project_id)["id"]
    events = _run(session_id, scripted,
                  text="Cut the registration flow to 5 screens with edge cases")
    res = _results_by_call(events)

    check("invalid flow: the validator's error IS the tool result",
          res["c_bad"]["status"] == "error"
          and "cancel or back edge" in res["c_bad"]["result"]["error"],
          str(res["c_bad"]["result"]))
    check("no row was written for the invalid staging",
          _staged_count(conn, ds) == 2, str(_staged_count(conn, ds)))
    check("unread depends_on pin is rejected, naming the unread row",
          res["c_unread"]["status"] == "error"
          and "not read this session" in res["c_unread"]["result"]["error"]
          and persona_pin["lineage_id"] in res["c_unread"]["result"]["error"],
          str(res["c_unread"]["result"]))
    check("after read_artifact, the same staging succeeds (model corrected "
          "across turns)", res["c_good"]["status"] == "success")

    staged = store.get_row(uuid.UUID(res["c_good"]["result"]["row_id"]))
    check("the staged flow is draft v2 of the existing lineage with the "
          "honest pin recorded",
          staged["status"] == "draft" and staged["version"] == 2
          and str(staged["lineage_id"]) == str(flow["lineage_id"])
          and staged["depends_on"] == [persona_pin],
          str((staged["status"], staged["version"], staged["depends_on"])))
    check("created_by carries the harness idempotency key for the call",
          staged["created_by"]["actor_id"] == "stage_artifact"
          and staged["created_by"]["idempotency_key"]
          == f"{session_id}:c_good", str(staged["created_by"]))

    check("rows staged this session count as read (edge cases pin the "
          "staged draft)", res["c_edge"]["status"] == "success",
          str(res["c_edge"]["result"]))
    edge_row = store.get_row(uuid.UUID(res["c_edge"]["result"]["row_id"]))
    check("the edge-case validator ran against the PINNED draft flow's nodes",
          edge_row["type"] == "edge_case"
          and {"lineage_id": str(staged["lineage_id"]), "version": 2}
          in edge_row["depends_on"])
    check("exactly two rows written across the whole session (bad + unread "
          "stagings wrote nothing)", _staged_count(conn, ds) == 2)
    check("the turn completed normally",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events))
    return flow


def check_replay_idempotency(conn, ds, project_id):
    print("\n— 3. Replaying a staging turn writes no duplicate —")

    scripted = ScriptedToolLLM([
        {"content": "Staging the persona.",
         "tool_calls": [{"id": "c_replay", "name": "stage_artifact",
                         "arguments": {"type": "persona",
                                       "content": PERSONA_JSON,
                                       "reasoning": "crafted from the brief"}}]},
        {"content": "Done — persona staged.", "tool_calls": []},
    ], {})
    session_id = workspace.create_session(project_id)["id"]
    before = _staged_count(conn, ds)
    events = _run(session_id, scripted, text="Create a persona")
    first = _results_by_call(events)["c_replay"]
    check("the staging turn completed and wrote one row",
          first["status"] == "success" and _staged_count(conn, ds) == before + 1)

    # Simulate the crash the idempotency key exists for: the row landed but
    # the tool result never did. Erase every event after tool.started and
    # replay — the dangling call re-executes with the SAME call id.
    started_seq = next(e["seq"] for e in control.list_events(session_id)
                       if e["type"] == "tool.started")
    with database.get_connection() as c:
        with c.cursor() as cur:
            cur.execute("DELETE FROM events WHERE session_id = %s AND seq > %s",
                        (session_id, started_seq))
    control.update_agent_session(session_id, status="running")

    replay_events = _run(session_id,
                         ScriptedToolLLM([{"content": "Persona staged.",
                                           "tool_calls": []}], {}))
    replay = _results_by_call(replay_events)["c_replay"]
    check("replay completed the turn",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in replay_events))
    check("NO duplicate: the re-executed call re-observed the existing row",
          _staged_count(conn, ds) == before + 1,
          f"+{_staged_count(conn, ds) - before}")
    check("the replay's result carries the SAME row_id as the original write",
          replay["status"] == "success"
          and replay["result"]["row_id"] == first["result"]["row_id"],
          str((first["result"].get("row_id"), replay["result"].get("row_id"))))

    # The mechanism itself, at tool level: same key twice → one row.
    ctx = ToolContext(llm=None, usage=UsageTracker(), design_system_id=ds,
                      idempotency_key="verify-b2:tool-level")
    tool = StageArtifactTool()
    args = {"type": "persona", "content": PERSONA_JSON, "reasoning": "direct"}
    r1 = tool.execute(args, ctx)
    r2 = tool.execute(args, ctx)
    check("direct double-execute with one key yields one row, returned twice",
          r1["row_id"] == r2["row_id"]
          and _staged_count(conn, ds) == before + 2)


def check_type_guards(ds):
    print("\n— 4. Type guards —")
    ctx = ToolContext(llm=None, usage=UsageTracker(), design_system_id=ds)
    tool = StageArtifactTool()

    def rejects(label, args, needle):
        try:
            tool.execute(args, ctx)
            check(label, False, "no error raised")
        except ValueError as exc:
            check(label, needle in str(exc), str(exc))

    rejects("impact_analysis cannot be staged by the model",
            {"type": "impact_analysis", "content": {"x": 1}, "reasoning": "r"},
            "run_diff_analysis")
    rejects("unknown artifact types are rejected with the valid list",
            {"type": "mood_board", "content": {"x": 1}, "reasoning": "r"},
            "valid types")
    rejects("empty content is rejected",
            {"type": "persona", "content": {}, "reasoning": "r"},
            "non-empty")
    rejects("blank reasoning is rejected (audit trail is mandatory)",
            {"type": "business_rule", "content": {"rule": "x"},
             "reasoning": "  "}, "audit trail")


def main():
    print("Phase B slice B2 verification — stage_artifact "
          "(scripted LLM, rolled back)")
    check_registry()

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                ds = uuid.uuid4()
                project_id = _make_project(conn, ds)
                check_validator_feedback_and_honesty(conn, ds, project_id)
                check_replay_idempotency(conn, ds, project_id)
                check_type_guards(ds)
        finally:
            conn.rollback()
            conn.close()
            set_transcript_store(None)
            print("\n(transaction rolled back — store left untouched)")

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
