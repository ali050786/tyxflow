"""Mechanically verify Roadmap Phase B slice B3 — ask_designer.

Everything runs inside one rolled-back transaction on the real store (via
database.override_connection), against the real FastAPI app through a
TestClient, with a scripted LLM (no live tokens) and transcripts in a temp
dir. The green checkpoint, proven not asserted:

  1. A vague request triggers ask_designer: the session parks
     `parked_on_user` with a `question.asked` event, the question payload
     rides in the session's pending slot (GET /state — the reload path),
     the question is the assistant's chat message, and nothing is written.
  2. The answer — a plain message on the SAME session — resumes it:
     generation proceeds in the same conversation (the model sees its own
     question's tool result AND the original request; no cold start), the
     pending slot clears, and the artifact lands.
  3. Guards hold while parked: a review decision 409s, replay 409s; a
     malformed ask (empty question) is a tool error, not a park.

    python -m app.agents.verify_v2_phaseB3
"""
import json
import sys
import tempfile
import uuid

import psycopg2
from fastapi.testclient import TestClient

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import PERSONA_JSON, ScriptedToolLLM
from app.core.config import settings
from app.core.llm import set_client_override
from app.db import control, database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store

PASS, FAIL = "✓", "✗"
results: list[bool] = []

QUESTION = ("Quick brief before I generate: who is this persona for — "
            "which audience segment and platform?")
OPTIONS = ["First-time retail users on mobile",
           "Small-business owners on web",
           "Premium clients, cross-platform"]
ANSWER = OPTIONS[0]

ASK_TURN = {
    "content": "The request is underspecified — asking before generating.",
    "tool_calls": [{"id": "call_ask_1", "name": "ask_designer",
                    "arguments": {"question": QUESTION, "options": OPTIONS}}],
}
GENERATE_TURN = {
    "content": "Thanks — creating the persona for first-time mobile users.",
    "tool_calls": [{"id": "call_persona_1", "name": "generate_persona",
                    "arguments": {"project_description": "AuraBank onboarding",
                                  "target_audience": ANSWER,
                                  "persona_name": "Priya Nair"}}],
}
FINISH_TURN = {"content": "Done — one persona staged as a draft.",
               "tool_calls": []}


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO design_systems (id, name) VALUES (%s, %s)",
                    (design_system_id, "verify_v2_phaseB3 design system"))
        cur.execute("INSERT INTO projects (id, name, design_system_id) "
                    "VALUES (%s, %s, %s)",
                    (pid, "verify_v2_phaseB3 fixture", design_system_id))
    return pid


def _stream(client, headers, session_id, body) -> list[dict]:
    events = []
    with client.stream("POST", f"/api/v1/sessions/{session_id}/messages",
                       headers=headers, json=body) as response:
        assert response.status_code == 200, response.status_code
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))
    return events


def _artifact_count(conn, ds) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM artifacts WHERE design_system_id = %s",
                    (ds,))
        return cur.fetchone()[0]


def check_registry():
    print("\n— 0. ask_designer is registered; everything else intact —")
    reg = agent_loop.TOOL_REGISTRY
    tool = reg.get("ask_designer")
    check("ask_designer joined the registry without dropping the B2-era "
          "tools (later slices add and retire)",
          tool is not None and len(reg) >= 13, str(sorted(reg)))
    check("ask_designer writes nothing and parks on user",
          tool is not None and not tool.writes_artifact
          and getattr(tool, "parks_on_user", False))


def check_park_and_resume(client, headers, conn, ds, project_id):
    print("\n— 1. A vague request parks the session on the designer —")
    session_id = client.post(f"/api/v1/projects/{project_id}/sessions",
                             headers=headers).json()["id"]
    before = _artifact_count(conn, ds)

    set_client_override(ScriptedToolLLM([ASK_TURN], {}))
    try:
        events = _stream(client, headers, session_id,
                         {"text": "Create a persona"})
    finally:
        set_client_override(None)

    types = [e["type"] for e in events]
    check("the ask's tool result precedes question.asked, and the stream "
          "ends parked_on_user",
          "question.asked" in types
          and types.index("tool.finished") < types.index("question.asked")
          and types[-1] == "session.state"
          and events[-1]["payload"]["status"] == "parked_on_user", str(types))
    check("a parked leg has no turn.finished (the turn is open, not over)",
          "turn.finished" not in types, str(types))
    question_ev = next(e for e in events if e["type"] == "question.asked")
    check("question.asked carries the batched question and its options",
          question_ev["payload"]["question"] == QUESTION
          and question_ev["payload"]["options"] == OPTIONS,
          str(question_ev["payload"]))
    check("nothing was written to the store", _artifact_count(conn, ds) == before)

    msgs = client.get(f"/api/v1/sessions/{session_id}/messages",
                      headers=headers).json()
    check("the question IS the assistant's chat message (reload-readable)",
          msgs[-1]["role"] == "assistant" and msgs[-1]["text"] == QUESTION,
          str(msgs[-1]))

    state = client.get(f"/api/v1/sessions/{session_id}/state",
                       headers=headers).json()
    check("GET /state reloads the pending question (page-refresh path)",
          state["status"] == "parked_on_user"
          and state["pending_review"]["question"] == QUESTION
          and state["pending_review"]["options"] == OPTIONS, str(state))

    check("a review decision on a question park is rejected (409)",
          client.post(f"/api/v1/sessions/{session_id}/messages",
                      headers=headers,
                      json={"decision": "approve"}).status_code == 409)
    check("replay on a question park is rejected (409 — nothing crashed)",
          client.post(f"/api/v1/sessions/{session_id}/replay",
                      headers=headers).status_code == 409)

    print("\n— 2. The answer resumes the SAME session and generation proceeds —")
    resume_llm = ScriptedToolLLM([GENERATE_TURN, FINISH_TURN],
                                 {"generate_persona": PERSONA_JSON})
    set_client_override(resume_llm)
    try:
        resume_events = _stream(client, headers, session_id, {"text": ANSWER})
    finally:
        set_client_override(None)

    rtypes = [e["type"] for e in resume_events]
    check("the answer turn runs to completion",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed"
              for e in resume_events), str(rtypes))
    check("exactly one persona draft was written after the answer",
          _artifact_count(conn, ds) == before + 1)

    # No cold start: the model resumed the same conversation — original
    # request, its own question (call + result), then the answer, in order.
    m = resume_llm.last_messages
    roles = [(x.get("role"), x.get("content") or "") for x in m]
    i_request = next(i for i, (r, c) in enumerate(roles)
                     if r == "user" and c == "Create a persona")
    def _is_ask_result(role, content):
        if role != "tool":
            return False
        try:  # json.dumps escapes non-ASCII, so compare parsed, not raw
            return json.loads(content).get("question") == QUESTION
        except (ValueError, AttributeError):
            return False

    i_ask_result = next(i for i, (r, c) in enumerate(roles)
                        if _is_ask_result(r, c))
    i_answer = next(i for i, (r, c) in enumerate(roles)
                    if r == "user" and c == ANSWER)
    check("the resumed context holds request → question result → answer, "
          "in order (no cold start)",
          i_request < i_ask_result < i_answer, str(roles))

    state = client.get(f"/api/v1/sessions/{session_id}/state",
                       headers=headers).json()
    check("the pending question cleared on resume; session is done",
          state["status"] == "done" and state["pending_review"] is None,
          str(state))
    msgs = client.get(f"/api/v1/sessions/{session_id}/messages",
                      headers=headers).json()
    check("the chat log reads as one dialogue: request, question, answer, "
          "summary",
          [x["text"] for x in msgs]
          == ["Create a persona", QUESTION, ANSWER, FINISH_TURN["content"]],
          str([x["text"] for x in msgs]))


def check_malformed_ask(client, headers, conn, ds, project_id):
    print("\n— 3. A malformed ask is a tool error, not a park —")
    session_id = client.post(f"/api/v1/projects/{project_id}/sessions",
                             headers=headers).json()["id"]
    bad_ask = {"content": "Asking badly.",
               "tool_calls": [{"id": "call_bad_ask", "name": "ask_designer",
                               "arguments": {"question": "   "}}]}
    set_client_override(ScriptedToolLLM([bad_ask, FINISH_TURN], {}))
    try:
        events = _stream(client, headers, session_id, {"text": "Make a thing"})
    finally:
        set_client_override(None)

    finished = next(e for e in events if e["type"] == "tool.finished")
    check("the empty question comes back as an actionable tool error",
          finished["payload"]["status"] == "error"
          and "non-empty" in finished["payload"]["result"]["error"],
          str(finished["payload"]))
    check("the session did not park — the turn completed",
          events[-1]["payload"]["status"] == "done"
          and control.get_agent_session(session_id)["status"] == "done")


def main():
    print("Phase B slice B3 verification — ask_designer "
          "(scripted LLM, rolled back)")
    check_registry()

    token = settings.API_BEARER_TOKEN or "verify-v2-token"
    settings.API_BEARER_TOKEN = token
    headers = {"Authorization": f"Bearer {token}"}

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                from app.main import app
                with TestClient(app) as client:
                    ds = uuid.uuid4()
                    project_id = _make_project(conn, ds)
                    check_park_and_resume(client, headers, conn, ds, project_id)
                    check_malformed_ask(client, headers, conn, ds, project_id)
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
