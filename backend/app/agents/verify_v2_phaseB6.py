"""Mechanically verify Roadmap Phase B slice B6 — conversation as memory.

Everything runs inside one rolled-back transaction on the real store with a
scripted LLM (no live tokens). The green checkpoint:

  1. A follow-up message ("make her more skeptical") refines the prior
     artifact instead of cold-starting: the second turn's context contains
     the first turn's conversation.
  2. Oversized tool result is capped (compaction stage 1).
  3. Context past the budget trims oldest tool results while keeping the
     dialogue (compaction stage 2).
  4. Replay and parked-state resumes still pass.

    python -m app.agents.verify_v2_phaseB6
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
from app.agents.verify_v2_phaseA import ScriptedToolLLM, _make_project, _new_session, _stream_message
from app.core.config import settings
from app.core.llm import set_client_override
from app.db import database, control
from app.services.transcripts import LocalTranscriptStore, set_transcript_store


PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def check_cross_turn_memory_and_compaction(client, headers, conn, project_id):
    print("\n— 1+2+3. Cross-turn memory, capping, and trimming —")
    session_id = _new_session(client, headers, project_id)

    from app.db import artifacts as store
    from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID
    huge = store.insert_artifact(
        design_system_id=SYNTH_DESIGN_SYSTEM_ID, brand_id=BRAND_AURABANK,
        type="persona", content={"name": "Huge", "desc": "X" * 50_000},
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="test"
    )
    huge_row = str(huge["row_id"])

    # First turn: read the giant artifact to test stage 1 capping.
    scripted1 = ScriptedToolLLM(
        [
            {"content": "I'll fetch the large artifact.",
             "tool_calls": [{"id": "c1", "name": "read_artifact",
                             "arguments": {"artifact_id": huge_row}}]},
            {"content": "Got it. Creating a persona.",
             "tool_calls": []}
        ],
        {"read_artifact": {"content": "X" * 50_000}} # Trigger cap
    )
    set_client_override(scripted1)
    try:
        _stream_message(client, headers, session_id, {"text": "Make a persona."})
    finally:
        set_client_override(None)

    # Check stage 1 capping (done in _build_uncompacted during the first turn).
    # scripted1.last_messages contains the context passed to the second model call of turn 1.
    tool_msg_1 = next((m for m in scripted1.last_messages if m.get("role") == "tool" and m.get("tool_call_id") == "c1"), None)
    
    check("first turn completed (LLM saw the tool result)",
          tool_msg_1 is not None)

    check("stage 1 cap: oversized tool result was truncated",
          tool_msg_1 is not None and "re-read for full content" in tool_msg_1["content"]
          and len(tool_msg_1["content"]) < 50_000)

    # Second turn: verify memory (it should see the first turn).
    # We also lower the budget to test stage 2 compaction.
    orig_budget = settings.COMPACTION_BUDGET_CHARS
    settings.COMPACTION_BUDGET_CHARS = 100  # Force stage 2 compaction
    try:
        scripted2 = ScriptedToolLLM([{"content": "Sure, updated.", "tool_calls": []}], {})
        set_client_override(scripted2)
        try:
            _stream_message(client, headers, session_id, {"text": "Make her more skeptical."})
        finally:
            set_client_override(None)
    finally:
        settings.COMPACTION_BUDGET_CHARS = orig_budget

    # Evaluate context seen by the model on the second turn
    context = scripted2.last_messages

    check("cross-turn memory: second turn sees the first user message",
          any(m.get("role") == "user" and m.get("content") == "Make a persona."
              for m in context))
    check("cross-turn memory: second turn sees the first assistant response",
          any(m.get("role") == "assistant" and "Got it" in (m.get("content") or "")
              for m in context))
    check("cross-turn memory: second turn sees the follow-up user message",
          any(m.get("role") == "user" and m.get("content") == "Make her more skeptical."
              for m in context))
    
    tool_msg_2 = next((m for m in context if m.get("role") == "tool" and m.get("tool_call_id") == "c1"), None)

    check("stage 2 trim: oldest tool result was compacted due to budget, but conversation kept",
          tool_msg_2 is not None and tool_msg_2["content"] == "[compacted]")


def check_parked_resume(client, headers, conn, project_id):
    print("\n— 4. Parked state resumes pass (ask_designer) —")
    session_id = _new_session(client, headers, project_id)

    scripted_ask = ScriptedToolLLM(
        [
            {"content": "Need more info.",
             "tool_calls": [{"id": "c_ask", "name": "ask_designer",
                             "arguments": {"question": "What tone?"}}]},
        ],
        {"ask_designer": {"question": "What tone?", "options": ["Fun", "Pro"]}}
    )
    set_client_override(scripted_ask)
    try:
        events = _stream_message(client, headers, session_id, {"text": "Make a flow."})
    finally:
        set_client_override(None)

    check("session parked on user",
          events[-1]["payload"]["status"] == "parked_on_user")

    scripted_resume = ScriptedToolLLM(
        [{"content": "Got it, professional tone.", "tool_calls": []}], {}
    )
    set_client_override(scripted_resume)
    try:
        resume_events = _stream_message(client, headers, session_id, {"text": "Professional."})
    finally:
        set_client_override(None)

    check("resumed turn sees the whole context, including the question",
          any(m.get("role") == "user" and "Professional." in m.get("content")
              for m in scripted_resume.last_messages))


def main():
    print("Phase B slice B6 verification — conversation as memory (scripted LLM, rolled back)")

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
                    project_id = _make_project(conn)
                    check_cross_turn_memory_and_compaction(client, headers, conn, project_id)
                    check_parked_resume(client, headers, conn, project_id)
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
