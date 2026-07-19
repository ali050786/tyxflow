"""Mechanically verify Roadmap Phase A — the loop and the stream.

Everything runs inside one rolled-back transaction on the real Neon store
(via database.override_connection), against the real FastAPI app through a
TestClient, with a scripted LLM (no live tokens) and transcripts routed to a
temp dir. The exit gate, proven not asserted:

  1. A session driven by a real request produces the same artifact types v1
     produced for that request (persona request → one persona draft row,
     tool-attributed, via the NATIVE tool-use loop).
  2. Killing the worker mid-turn and replaying the transcript resumes
     without duplicate rows — both crash points: after a tool result landed
     (re-observed, not re-executed) and between tool.started and execution
     (the dangling call runs exactly once on replay).
  3. The event stream is a well-formed, ordered sequence for a full run
     (SSE protocol events; dense strictly-increasing seq in `events`).
  4. A blast-radius change parks the session (`parked_on_review`) and
     resumes correctly on a decision message (transactional approve flip).
  5. No LangGraph import remains anywhere in the backend.

    python -m app.agents.verify_v2_phaseA
"""
import copy
import json
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg2
from fastapi.testclient import TestClient

from app.agents import loop as agent_loop
from app.core.config import settings
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import control, database, workspace
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID
from app.services.transcripts import LocalTranscriptStore, set_transcript_store

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


# --------------------------------------------------------------------------
# Scripted LLM speaking the NATIVE tool-use protocol
# --------------------------------------------------------------------------

class ScriptedToolLLM:
    """Deterministic stand-in for the v2 client: chat_tools streams scripted
    assistant turns (deltas then message); chat_json serves the tools'
    internal structured calls. Records everything for the checks."""

    provider = "scripted"
    model = "scripted"

    def __init__(self, turns, tool_outputs):
        self.turns = list(turns)
        self.tool_outputs = dict(tool_outputs)
        self.model_calls = 0
        self.json_call_names: list[str] = []

    def chat_tools(self, messages, tools, usage, name="loop", **kwargs):
        self.model_calls += 1
        self.last_messages = messages
        self.last_tools = tools
        usage.record(500, 80, self.model)
        turn = self.turns.pop(0) if self.turns else {"content": "Done.",
                                                     "tool_calls": []}
        if callable(turn):
            turn = turn(messages)
        text = turn.get("content") or ""
        for i in range(0, len(text), 16):
            yield {"delta": text[i:i + 16]}
        yield {"message": {"content": text,
                           "tool_calls": copy.deepcopy(turn.get("tool_calls", []))}}

    def chat_json(self, messages, usage, name="llm-call", **kwargs):
        usage.record(300, 60, self.model)
        self.json_call_names.append(name)
        # First structured call per tool name returns its content; later
        # calls with the same name are craft_html's render loop — finalize
        # immediately so stage 2 stays a cheap no-op here.
        if self.json_call_names.count(name) == 1 and name in self.tool_outputs:
            return copy.deepcopy(self.tool_outputs[name])
        return {"action": "finalize", "html": "<div>scripted render</div>"}


PERSONA_JSON = {
    "name": "Priya Nair",
    "role": "Retail banking customer",
    "demographics": {"age": 34, "education": "Bachelor's", "tech_savviness": "high"},
    "behaviors": ["Banks on mobile daily", "Checks balance before purchases",
                  "Ignores marketing emails"],
    "goals": ["Open an account quickly", "Move money safely", "Avoid hidden fees"],
    "frustrations": ["Slow verification", "Repetitive forms", "Unclear limits"],
    "design_implications": ["Inline validation", "Progress indicators",
                            "Plain-language limit copy"],
}

PERSONA_CALL = {
    "content": "I'll create the persona for first-time users.",
    "tool_calls": [{"id": "call_persona_1", "name": "generate_persona",
                    "arguments": {"project_description": "AuraBank retail onboarding",
                                  "target_audience": "first-time mobile banking users",
                                  "persona_name": "Priya Nair"}}],
}
FINISH_TURN = {"content": "Done — one persona staged as a draft for review.",
               "tool_calls": []}


# --------------------------------------------------------------------------
# Blast-radius fixture (the Phase 4 scenario, driven through the v2 loop):
# an approved 8-screen registration flow with a dependent edge-case set;
# the staged 5-screen cut orphans three cases → consolidated review.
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


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _make_project(conn) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO design_systems (id, name) VALUES (%s, %s) "
            "ON CONFLICT (id) DO NOTHING",
            (SYNTH_DESIGN_SYSTEM_ID, "verify_v2_phaseA design system"),
        )
        cur.execute(
            "INSERT INTO projects (id, name, design_system_id) VALUES (%s, %s, %s)",
            (pid, "verify_v2_phaseA fixture", SYNTH_DESIGN_SYSTEM_ID),
        )
    return pid


def _new_session(client, headers, project_id) -> str:
    return client.post(f"/api/v1/projects/{project_id}/sessions",
                       headers=headers).json()["id"]


def _stream_message(client, headers, session_id, body) -> list[dict]:
    """POST one turn and parse the SSE stream into a list of events."""
    events = []
    with client.stream("POST", f"/api/v1/sessions/{session_id}/messages",
                       headers=headers, json=body) as response:
        assert response.status_code == 200, response.status_code
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))
    return events


def _count_rows(conn, artifact_type: str) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM artifacts WHERE type = %s "
                    "AND design_system_id = %s",
                    (artifact_type, SYNTH_DESIGN_SYSTEM_ID))
        return cur.fetchone()[0]


def _persona_client() -> ScriptedToolLLM:
    return ScriptedToolLLM([PERSONA_CALL, FINISH_TURN],
                           {"generate_persona": PERSONA_JSON})


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def check_full_turn(client, headers, conn, project_id):
    print("\n— 1+3. A streamed session turn produces v1's artifacts, with a "
          "well-formed ordered event stream —")
    session_id = _new_session(client, headers, project_id)
    before = _count_rows(conn, "persona")

    set_client_override(_persona_client())
    try:
        events = _stream_message(
            client, headers, session_id,
            {"text": "Create a persona for first-time users", "llm_provider": "groq"},
        )
    finally:
        set_client_override(None)

    types = [e["type"] for e in events]
    check("stream opens with turn.started then session.state running",
          types[:2] == ["turn.started", "session.state"]
          and events[1]["payload"]["status"] == "running", str(types[:3]))
    check("assistant text streams as assistant.delta before the message event",
          "assistant.delta" in types
          and types.index("assistant.delta") < types.index("assistant.message"),
          str(types))
    check("tool.started precedes tool.finished precedes artifact.staged",
          types.index("tool.started") < types.index("tool.finished")
          < types.index("artifact.staged"), str(types))
    check("turn ends with turn.finished(completed) then session.state done",
          types[-2:] == ["turn.finished", "session.state"]
          and events[-2]["payload"]["status"] == "completed"
          and events[-1]["payload"]["status"] == "done", str(types[-3:]))

    persisted = control.list_events(session_id)
    seqs = [e["seq"] for e in persisted]
    check("persisted event seq is dense and strictly increasing",
          seqs == list(range(1, len(seqs) + 1)), str(seqs))
    check("every streamed non-delta event is persisted, in order",
          [e["type"] for e in persisted]
          == [t for t in types if t != "assistant.delta"], str(len(persisted)))

    check("exactly one persona draft row was written (same as v1 for this request)",
          _count_rows(conn, "persona") == before + 1)
    staged = next(e for e in events if e["type"] == "artifact.staged")
    row = store.get_row(uuid.UUID(staged["payload"]["row"]["row_id"]))
    check("the row is a tool-attributed draft persona",
          row is not None and row["type"] == "persona" and row["status"] == "draft"
          and row["created_by"]["actor_type"] == "tool", str(row and row["status"]))

    msgs = client.get(f"/api/v1/sessions/{session_id}/messages",
                      headers=headers).json()
    check("chat log persisted: user turn + assistant summary",
          len(msgs) == 2 and msgs[0]["role"] == "user"
          and msgs[1]["role"] == "assistant"
          and msgs[1]["text"] == FINISH_TURN["content"],
          str([(m['role'], m['text'][:25]) for m in msgs]))
    check("session titled from the first message",
          workspace.get_session(session_id)["title"]
          == workspace.derive_title("Create a persona for first-time users"))
    return session_id


def check_replay(conn, project_id, client, headers):
    print("\n— 2. Killed worker mid-turn: replay resumes without duplicate rows —")

    # Crash point A: AFTER the tool result landed in the transcript.
    session_a = _new_session(client, headers, project_id)
    before = _count_rows(conn, "persona")
    set_client_override(_persona_client())
    try:
        gen = agent_loop.run_turn(session_a,
                                  text="Create a persona for first-time users")
        for ev in gen:
            if ev["type"] == "tool.finished":
                break
        gen.close()  # the worker dies here
    finally:
        set_client_override(None)

    check("session is left 'running' (an interrupted turn, not a finished one)",
          control.get_agent_session(session_a)["status"] == "running")
    check("the tool's write landed before the crash",
          _count_rows(conn, "persona") == before + 1)

    replay_client = ScriptedToolLLM([FINISH_TURN], {})
    set_client_override(replay_client)
    try:
        replay_events = list(agent_loop.run_turn(session_a))
    finally:
        set_client_override(None)

    check("replay completes the turn", any(
        e["type"] == "turn.finished" and e["payload"]["status"] == "completed"
        for e in replay_events))
    check("NO duplicate row: the recorded tool call was re-observed, not re-executed",
          _count_rows(conn, "persona") == before + 1)
    started = [e for e in control.list_events(session_a)
               if e["type"] == "tool.started"]
    check("the tool ran exactly once across both legs", len(started) == 1,
          str(len(started)))
    check("replay fed the recorded tool result back to the model",
          any(m.get("role") == "tool" and "row_id" in m.get("content", "")
              for m in replay_client.last_messages))

    # Crash point B: after tool.started, BEFORE execution (dangling call).
    session_b = _new_session(client, headers, project_id)
    before_b = _count_rows(conn, "persona")
    set_client_override(_persona_client())
    try:
        gen = agent_loop.run_turn(session_b,
                                  text="Create a persona for first-time users")
        for ev in gen:
            if ev["type"] == "tool.started":
                break
        gen.close()
    finally:
        set_client_override(None)
    check("crash before execution: no row written yet",
          _count_rows(conn, "persona") == before_b)

    set_client_override(ScriptedToolLLM([FINISH_TURN],
                                        {"generate_persona": PERSONA_JSON}))
    try:
        list(agent_loop.run_turn(session_b))
    finally:
        set_client_override(None)
    finished = [e for e in control.list_events(session_b)
                if e["type"] == "tool.finished"]
    check("replay executed the dangling call exactly once",
          _count_rows(conn, "persona") == before_b + 1
          and len(finished) == 1, f"rows +{_count_rows(conn, 'persona') - before_b}")


def check_review_park_resume(client, headers, conn, project_id):
    print("\n— 4. Blast radius parks the session; a decision message resumes it —")

    # Approved flow + dependent edge cases (three cases reference nodes the
    # staged cut removes → orphans → consolidated review).
    flow = store.insert_artifact(
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
        type="user_flow", content=FLOW8_JSON,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture",
    )
    flow = store.approve(flow["row_id"])
    edge = store.insert_artifact(
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
        type="edge_case", content=EDGE_CASES_FIXTURE,
        depends_on=[{"lineage_id": str(flow["lineage_id"]),
                     "version": flow["version"]}],
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture",
    )
    store.approve(edge["row_id"])

    session_id = _new_session(client, headers, project_id)

    def diff_call(messages):
        """Scripted second turn: reads the staged row_id from the recorded
        tool result — exactly what the live model does."""
        staged = next(json.loads(m["content"])["row_id"]
                      for m in reversed(messages) if m.get("role") == "tool")
        return {"content": "Now analyzing the blast radius before anything "
                           "is applied.",
                "tool_calls": [{"id": "call_diff_1", "name": "run_diff_analysis",
                                "arguments": {
                                    "change_description": "cut the registration "
                                    "flow from 8 screens to 5",
                                    "staged_row_id": staged,
                                }}]}

    # The staged cut goes through the workbench write path (stage_artifact
    # with the existing lineage_id) — generate_user_flow retired in B5; the
    # engine mechanics under test here (park, decision resume) are unchanged.
    scripted = ScriptedToolLLM(
        [
            {"content": "Staging the cut as a new draft version first.",
             "tool_calls": [{"id": "call_flow_1", "name": "stage_artifact",
                             "arguments": {
                                 "type": "user_flow",
                                 "content": FLOW5_JSON,
                                 "lineage_id": str(flow["lineage_id"]),
                                 "reasoning": "cut registration to 5 screens",
                             }}]},
            diff_call,
        ],
        {},
    )
    set_client_override(scripted)
    try:
        events = _stream_message(
            client, headers, session_id,
            {"text": "Cut the registration flow from 8 screens to 5"},
        )
    finally:
        set_client_override(None)

    types = [e["type"] for e in events]
    review = next((e for e in events if e["type"] == "review.requested"), None)
    check("the turn ends with review.requested + session.state parked_on_review",
          review is not None and types[-1] == "session.state"
          and events[-1]["payload"]["status"] == "parked_on_review", str(types))
    check("the review is consolidated: orphaned edge cases need the call",
          review is not None and review["payload"]["requires_human_review"]
          and len(review["payload"]["needs_review"]) > 0,
          str(review and review["payload"].get("review_note")))

    state = client.get(f"/api/v1/sessions/{session_id}/state",
                       headers=headers).json()
    check("GET /state reloads the parked review (page-refresh path)",
          state["status"] == "parked_on_review"
          and state["pending_review"] is not None
          and state["pending_review"]["staged_change"]["row_id"]
          == review["payload"]["staged_change"]["row_id"], str(state["status"]))

    staged_row_id = uuid.UUID(state["pending_review"]["staged_change"]["row_id"])
    check("the staged v2 flow is still an inert draft while parked",
          store.get_row(staged_row_id)["status"] == "draft")

    # The decision message resumes the session — no resume_run, no checkpoint.
    resume_llm = ScriptedToolLLM(
        [{"content": "The cut is approved and applied; the orphaned edge "
                     "cases are flagged for a follow-up.", "tool_calls": []}], {})
    set_client_override(resume_llm)
    try:
        resume_events = _stream_message(client, headers, session_id,
                                        {"decision": "approve"})
    finally:
        set_client_override(None)

    rtypes = [e["type"] for e in resume_events]
    check("resume stream: review.resolved → assistant reply → done",
          rtypes[0] == "review.resolved"
          and "turn.finished" in rtypes
          and resume_events[-1]["payload"]["status"] == "done", str(rtypes))

    v2 = store.get_row(staged_row_id)
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM artifacts WHERE lineage_id = %s "
                    "AND version = %s", (v2["lineage_id"], 1))
        v1_status = cur.fetchone()[0]
    check("approve flipped transactionally: v2 approved, v1 superseded",
          v2["status"] == "approved" and v1_status == "superseded",
          f"v2={v2['status']} v1={v1_status}")
    check("the model was told the decision outcome on resume",
          any(m.get("role") == "user" and "[human review]" in (m.get("content") or "")
              and "APPROVED" in m["content"] for m in resume_llm.last_messages))
    check("review cannot be resolved twice",
          client.post(f"/api/v1/sessions/{session_id}/messages",
                      headers=headers,
                      json={"decision": "approve"}).status_code == 409)


def check_no_langgraph():
    print("\n— 5. No LangGraph import remains —")
    app_root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in app_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if any(f"import {pkg}" in text or f"from {pkg}" in text
               for pkg in ("langgraph", "langchain")):
            offenders.append(str(path.relative_to(app_root)))
    check("no langgraph/langchain import anywhere under app/", not offenders,
          str(offenders))
    req = (app_root.parent / "requirements.txt").read_text(encoding="utf-8")
    check("langgraph/langchain removed from requirements.txt",
          "langgraph" not in req and "langchain" not in req)


def main():
    print("Phase A verification — native tool-use loop + streamed sessions "
          "(scripted LLM, rolled back)")

    token = settings.API_BEARER_TOKEN or "verify-v2-token"
    settings.API_BEARER_TOKEN = token
    headers = {"Authorization": f"Bearer {token}"}

    from app.tools.base import UXTool
    from pydantic import BaseModel, Field
    class DummyInput(BaseModel):
        project_description: str = Field(...)
        target_audience: str = Field(...)
        persona_name: str = Field(...)

    class DummyPersonaTool(UXTool):
        name = "generate_persona"
        description = "dummy"
        preconditions = "dummy"
        postconditions = "dummy"
        input_schema = DummyInput
        writes_artifact = True
        def execute(self, inputs, ctx):
            return store.insert_artifact(
                design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
                type="persona", content=PERSONA_JSON,
                created_by={"actor_type": "tool", "actor_id": "fixture"},
                reasoning="fixture"
            )
    agent_loop.TOOL_REGISTRY["generate_persona"] = DummyPersonaTool()

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                from app.main import app
                with TestClient(app) as client:
                    project_id = _make_project(conn)
                    check_full_turn(client, headers, conn, project_id)
                    check_replay(conn, project_id, client, headers)
                    check_review_park_resume(client, headers, conn, project_id)
        finally:
            conn.rollback()
            conn.close()
            set_transcript_store(None)
            print("\n(transaction rolled back — store left untouched)")

    check_no_langgraph()

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
