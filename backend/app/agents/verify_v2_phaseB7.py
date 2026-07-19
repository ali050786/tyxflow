"""Verification for Phase B7: Guidance docs and propose_guidance_update.

Runs via rolled-back transaction. Checks:
(a) propose_guidance_update is in TOOL_REGISTRY with writes_artifact=False and parks_on_user=True;
(b) calling it parks the session (guidance.proposed event, parked_on_user status, text in pending_review slot);
(c) confirming (next text message) writes a guidance row to DB and the session reaches done;
(d) the assembled context for the SAME session's next leg includes the written guidance text (call assemble_messages
    directly against the event log and assert the guidance system message is present and contains the text).
"""

import sys

import psycopg2
from fastapi.testclient import TestClient
from app.db import database, control
from app.agents.loop import TOOL_REGISTRY, assemble_messages
from app.agents.verify_v2_phaseA import _make_project, _new_session, _stream_message
from app.core.config import settings
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
import tempfile
import json

class ScriptedToolLLM:
    def __init__(self, script):
        self.script = script
        self.turn = 0
        self.last_messages = []

    def chat_tools(self, messages, tools, usage=None, name=""):
        self.last_messages = messages
        if self.turn < len(self.script):
            action = self.script[self.turn]
            self.turn += 1
            if action.get("tools"):
                yield {"message": {"content": action.get("text", ""), "tool_calls": action["tools"]}}
            else:
                yield {"message": {"content": action.get("text", ""), "tool_calls": []}}
        else:
            yield {"message": {"content": "Done", "tool_calls": []}}


def main():
    print("Verifying Phase B7: Guidance docs...")
    
    # Check (a)
    tool = TOOL_REGISTRY.get("propose_guidance_update")
    assert tool is not None, "propose_guidance_update tool is missing"
    assert not tool.writes_artifact, "writes_artifact should be False"
    assert tool.parks_on_user, "parks_on_user should be True"
    print("✓ Tool registry checks passed")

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
                    session_id = _new_session(client, headers, project_id)
                    
                    llm = ScriptedToolLLM([
                        {
                            "text": "I will propose an update.",
                            "tools": [{
                                "id": "call_guidance",
                                "name": "propose_guidance_update",
                                "arguments": {
                                    "level": "project",
                                    "text": "Never use corporate speak.",
                                    "reason": "Designer requested a friendlier tone."
                                }
                            }]
                        },
                        {
                            "text": "I see you confirmed it. Done."
                        }
                    ])
                    
                    import app.agents.loop as loop
                    from app.core.llm import set_client_override
                    
                    set_client_override(llm)
                    try:
                        events = _stream_message(client, headers, session_id, {"text": "Make it friendly."})
                        
                        # Check (b)
                        assert any(e["type"] == "guidance.proposed" and e["payload"]["text"] == "Never use corporate speak." for e in events)
                        
                        sess = control.get_agent_session(session_id)
                        assert sess["status"] == "parked_on_user"
                        assert sess["pending_review"] is not None
                        assert "guidance_proposal" in sess["pending_review"]
                        assert sess["pending_review"]["guidance_proposal"]["text"] == "Never use corporate speak."
                        print("✓ Propose guidance parks session on user with correct payload")
                        
                        # Check (c)
                        events2 = _stream_message(client, headers, session_id, {"text": "confirmed"})
                        sess2 = control.get_agent_session(session_id)
                        assert sess2["status"] == "done"
                        assert sess2["pending_review"] is None
                        
                        guidance_text = control.get_guidance(project_id, "project")
                        assert guidance_text == "Never use corporate speak.", "Guidance text not written to DB"
                        print("✓ Confirmation writes guidance row to DB")
                        
                        # Check (d)
                        all_events = control.list_events(session_id)
                        env_block = "Environment: project 'test' — design_system_id test."
                        messages, _ = assemble_messages(all_events, env_block, guidance_text)
                        
                        sys_msgs = [m for m in messages if m["role"] == "system"]
                        assert any("Never use corporate speak." in m["content"] for m in sys_msgs), "Guidance not injected into context"
                        print("✓ Context assembly includes written guidance text")
                        
                    finally:
                        set_client_override(None)
                    
                    print("All B7 checks passed!")
            
        finally:
            conn.rollback()
            conn.close()
            set_transcript_store(None)

if __name__ == "__main__":
    main()
