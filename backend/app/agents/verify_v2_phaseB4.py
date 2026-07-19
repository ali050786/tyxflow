"""Mechanically verify Roadmap Phase B slice B4 — skills.

Everything runs inside one rolled-back transaction on the real store with a
scripted LLM (no live tokens) and transcripts in a temp dir. The green
checkpoint, proven not asserted:

  1. Skill content is ABSENT from context until `use_skill` is called: the
     system prompt carries only the one-line catalogue (every expertise doc
     listed, no doc body present).
  2. After `use_skill(name)`, the full document is PRESENT: the tool result
     carries it verbatim, and the model's next call sees it in context.
  3. Drop-a-file: a new expertise doc appears in the catalogue and loads as
     a skill with no code change or restart.
  4. An unknown skill name is an actionable tool error listing what exists;
     the turn continues.

    python -m app.agents.verify_v2_phaseB4
"""
import json
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg2

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import ScriptedToolLLM
from app.core.llm import set_client_override
from app.db import database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
from app.tools.base import load_expertise
from app.tools.skills import SKILLS_DIR, list_skills, skills_block

PASS, FAIL = "✓", "✗"
results: list[bool] = []

# A distinctive phrase from each doc's BODY — present in the loaded skill,
# never in the system prompt's catalogue.
BODY_PHRASES = {
    "persona": "Jobs-to-be-Done",
    "user_flow": "Edge kinds tell the story",
    "user_story": "Given / When / Then",
}
EXPECTED_SKILLS = ["edge_case", "ia_decision", "persona", "user_flow",
                   "user_story", "wireframe"]


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO design_systems (id, name) VALUES (%s, %s)",
                    (design_system_id, "verify_v2_phaseB4 design system"))
        cur.execute("INSERT INTO projects (id, name, design_system_id) "
                    "VALUES (%s, %s, %s)",
                    (pid, "verify_v2_phaseB4 fixture", design_system_id))
    return pid


def check_catalogue():
    print("\n— 1. Descriptions in the prompt; content absent until loaded —")
    reg = agent_loop.TOOL_REGISTRY
    check("use_skill is in the loop's registry and writes nothing",
          "use_skill" in reg and not reg["use_skill"].writes_artifact)

    names = [s["name"] for s in list_skills()]
    check("every expertise doc is catalogued as a skill",
          names == EXPECTED_SKILLS, str(names))
    check("every description is one line",
          all("\n" not in s["description"] for s in list_skills()))

    messages, _ = agent_loop.assemble_messages([], "Environment: test")
    prompt = messages[0]["content"]
    check("the system prompt lists every skill's one-liner",
          all(f"- {n}:" in prompt for n in names), prompt[-400:])
    check("NO doc body is in the system prompt (descriptions only)",
          not any(phrase in prompt for phrase in BODY_PHRASES.values()))
    check("the catalogue tells the model to load a skill before "
          "self-crafting with stage_artifact",
          "use_skill" in prompt and "stage_artifact" in prompt)


def check_use_skill_flow(conn, project_id):
    print("\n— 2+4. use_skill loads the full doc into context; unknown "
          "names error usefully —")
    scripted = ScriptedToolLLM([
        {"content": "Loading the flow craft first.",
         "tool_calls": [{"id": "c_skill", "name": "use_skill",
                         "arguments": {"name": "user_flow"}},
                        {"id": "c_unknown", "name": "use_skill",
                         "arguments": {"name": "growth_hacking"}}]},
        {"content": "Skill loaded; the unknown one was rejected.",
         "tool_calls": []},
    ], {})

    session_id = workspace.create_session(project_id)["id"]
    set_client_override(scripted)
    try:
        events = list(agent_loop.run_turn(session_id,
                                          text="Design a checkout flow"))
    finally:
        set_client_override(None)

    finished = {e["payload"]["tool_call_id"]: e["payload"]
                for e in events if e["type"] == "tool.finished"}

    doc = load_expertise("user_flow")
    check("use_skill returns the FULL expertise document verbatim",
          finished["c_skill"]["status"] == "success"
          and finished["c_skill"]["result"]["expertise"] == doc)
    check("the loaded doc is procedural (the house method, as steps)",
          "house method" in doc and "1. **Gather the grounding.**" in doc)

    def _tool_payload(msg):
        try:
            return json.loads(msg.get("content") or "")
        except ValueError:
            return {}

    check("the model's NEXT call sees the doc in context (as the tool result)",
          any(m.get("role") == "tool"
              and _tool_payload(m).get("expertise") == doc
              for m in scripted.last_messages))
    check("before the load, context had the catalogue but not the doc "
          "(absent-until-called)",
          BODY_PHRASES["user_flow"] not in scripted.last_messages[0]["content"]
          and "- user_flow:" in scripted.last_messages[0]["content"])

    check("unknown skill: actionable error listing the available skills",
          finished["c_unknown"]["status"] == "error"
          and "growth_hacking" in finished["c_unknown"]["result"]["error"]
          and "user_flow" in finished["c_unknown"]["result"]["error"],
          str(finished["c_unknown"]["result"]))
    check("the turn completed normally after the error",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events))


def check_drop_a_file():
    print("\n— 3. New expertise = drop a file, no code —")
    dropped = SKILLS_DIR / "verify_b4_dropped.md"
    try:
        dropped.write_text("# Expertise: Dropped\nA verify-only skill doc.",
                           encoding="utf-8")
        names = [s["name"] for s in list_skills()]
        check("a dropped file appears in the catalogue without a restart",
              "verify_b4_dropped" in names, str(names))
        messages, _ = agent_loop.assemble_messages([], "Environment: test")
        check("…and in the system prompt, with the generic description",
              "- verify_b4_dropped: working expertise" in messages[0]["content"])
        from app.tools.skills import UseSkillTool
        result = UseSkillTool().execute({"name": "verify_b4_dropped"}, None)
        check("…and loads as a skill",
              "A verify-only skill doc." in result["expertise"])
    finally:
        dropped.unlink(missing_ok=True)
        load_expertise.cache_clear()  # the dropped doc was cached by name
    check("after removal the catalogue is clean again",
          "verify_b4_dropped" not in [s["name"] for s in list_skills()])


def main():
    print("Phase B slice B4 verification — skills (scripted LLM, rolled back)")
    check_catalogue()

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                ds = uuid.uuid4()
                project_id = _make_project(conn, ds)
                check_use_skill_flow(conn, project_id)
        finally:
            conn.rollback()
            conn.close()
            set_transcript_store(None)
            print("\n(transaction rolled back — store left untouched)")

    check_drop_a_file()

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
