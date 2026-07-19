"""Mechanically verify Roadmap Phase B slice B5b — retire the user-story
generator.

Everything runs inside one rolled-back transaction on the real store with a
scripted LLM (no live tokens) and transcripts in a temp dir. The green
checkpoint, proven not asserted:

  1. A user-story set built via the WORKBENCH PATH (read → use_skill →
     stage_artifact) validates and pins depends_on — parity with what the
     generator enforced: feature + stories with acceptance criteria, draft
     row, honest pins.
  2. The old tool is GONE: not in the registry, no module on disk, no
     import anywhere under app/.
  3. The contract survived the tool: validate_stories lives in validators.py,
     stage_artifact holds stories to it, and a bad story still comes back
     as an actionable error.

    python -m app.agents.verify_v2_phaseB5b_stories
"""
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg2

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import ScriptedToolLLM
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
from app.tools import validators
from app.tools.base import load_expertise

PASS, FAIL = "✓", "✗"
results: list[bool] = []

GOOD_PERSONA = {
    "name": "Elena Torres", "role": "Retail banking customer",
    "demographics": {"age": 34, "education": "BSc Finance", "tech_savviness": "moderate"},
    "behaviors": ["Checks balance daily", "Uses mobile deposit"],
    "goals": ["Quick account opening"],
    "frustrations": ["Multi-page forms"],
    "design_implications": ["Progressive disclosure"],
}

# A valid story set (feature + stories with acceptance criteria).
GOOD_STORIES = {
    "feature": "Account registration",
    "stories": [{
        "id": "US-1", "title": "Register for an account",
        "as_a": "first-time retail banking customer",
        "i_want": "to create an account online",
        "so_that": "I can start banking without visiting a branch",
        "acceptance_criteria": [
            "Given an email already in use, when the user submits, then an "
            "inline error names the conflict and the password field is preserved",
            "Given a weak password, when the user submits, then the strength "
            "rule is shown inline without clearing the email field",
        ],
        "priority": "must",
    }],
}

# A story set missing required fields — the validator should reject it.
BAD_STORIES_MISSING_CRITERIA = {
    "feature": "Registration",
    "stories": [{
        "id": "US-1", "title": "Register",
        "as_a": "user", "i_want": "to register",
        "so_that": "I can use the app",
        "acceptance_criteria": ["only one criterion"],
        "priority": "must",
    }],
}


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO design_systems (id, name) VALUES (%s, %s)",
                    (design_system_id, "verify_v2_phaseB5b design system"))
        cur.execute("INSERT INTO projects (id, name, design_system_id) "
                    "VALUES (%s, %s, %s)",
                    (pid, "verify_v2_phaseB5b fixture", design_system_id))
    return pid


def check_retired():
    print("\n— 2. The old tool is gone —")
    reg = agent_loop.TOOL_REGISTRY
    check("generate_user_stories is not in the loop's registry",
          "generate_user_stories" not in reg, str(sorted(reg)))
    check("the workbench replacements are registered "
          "(read_artifact, use_skill, stage_artifact)",
          all(n in reg for n in ("read_artifact", "use_skill",
                                  "stage_artifact")))

    app_root = Path(agent_loop.__file__).resolve().parents[1]
    check("generate_user_stories.py no longer exists",
          not (app_root / "tools" / "generate_user_stories.py").exists())
    offenders = [
        str(p.relative_to(app_root)) for p in app_root.rglob("*.py")
        if p.resolve() != Path(__file__).resolve()  # the needle lives here
        and "generate_user_stories import" in p.read_text(encoding="utf-8")
    ]
    check("no import of the retired module anywhere under app/",
          not offenders, str(offenders))


def check_contract_survived():
    print("\n— 3. The contract survived the tool —")
    from app.tools import stage_artifact as stage_module
    check("validate_stories's home is validators.py, and stage_artifact "
          "uses that one function",
          stage_module.validate_stories is validators.validate_stories)
    check("the user_story expertise doc still loads (the skill outlives "
          "the tool)",
          "Given / When / Then" in load_expertise("user_story"))
    check("the expertise doc is procedural (house method as ordered steps)",
          "house method" in load_expertise("user_story").lower())


def check_workbench_stories(conn, ds, project_id):
    print("\n— 1. A user-story set built via the workbench validates and "
          "pins depends_on —")
    # Seed an approved persona to ground the stories.
    persona = store.insert_artifact(
        design_system_id=ds, type="persona", content=GOOD_PERSONA,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture persona")
    persona = store.approve(persona["row_id"])
    persona_pin = {"lineage_id": str(persona["lineage_id"]),
                   "version": persona["version"]}

    scripted = ScriptedToolLLM([
        # Turn 1: read the persona this story set is grounded in.
        {"content": "Reading the persona this story set serves.",
         "tool_calls": [{"id": "c_read", "name": "read_artifact",
                         "arguments": {"artifact_id": str(persona["row_id"])}}]},
        # Turn 2: load the story-crafting skill.
        {"content": "Loading the user story craft.",
         "tool_calls": [{"id": "c_skill", "name": "use_skill",
                         "arguments": {"name": "user_story"}}]},
        # Turn 3: stage a bad draft first (too few acceptance criteria).
        {"content": "Staging a draft with insufficient criteria.",
         "tool_calls": [{"id": "c_bad", "name": "stage_artifact",
                         "arguments": {"type": "user_story",
                                       "content": BAD_STORIES_MISSING_CRITERIA,
                                       "depends_on": [persona_pin],
                                       "reasoning": "first draft"}}]},
        # Turn 4: fix and stage a valid story set.
        {"content": "The validator wants more criteria — fixing.",
         "tool_calls": [{"id": "c_good", "name": "stage_artifact",
                         "arguments": {"type": "user_story",
                                       "content": GOOD_STORIES,
                                       "depends_on": [persona_pin],
                                       "reasoning": "story set grounded in "
                                                    "Elena Torres persona"}}]},
        # Turn 5: done.
        {"content": "Done — one user-story set staged as a draft.",
         "tool_calls": []},
    ], {})

    session_id = workspace.create_session(project_id)["id"]
    set_client_override(scripted)
    try:
        events = list(agent_loop.run_turn(
            session_id, text="Write user stories for account registration"))
    finally:
        set_client_override(None)

    finished = {e["payload"]["tool_call_id"]: e["payload"]
                for e in events if e["type"] == "tool.finished"}
    order = [e["payload"]["tool"] for e in events
             if e["type"] == "tool.started"]
    check("the workbench sequence ran: read → use_skill → stage(bad) → "
          "stage(good)",
          order == ["read_artifact", "use_skill", "stage_artifact",
                    "stage_artifact"], str(order))
    check("the draft with insufficient criteria was rejected with the "
          "story contract's error (validator enforced, post-retirement)",
          finished["c_bad"]["status"] == "error"
          and "acceptance criteria" in finished["c_bad"]["result"]["error"],
          str(finished["c_bad"]["result"]))
    check("the corrected story set staged successfully",
          finished["c_good"]["status"] == "success",
          str(finished["c_good"]["result"]))

    row = store.get_row(uuid.UUID(finished["c_good"]["result"]["row_id"]))
    check("the row is a draft user_story with the read persona pinned "
          "(honest depends_on)",
          row["type"] == "user_story" and row["status"] == "draft"
          and row["depends_on"] == [persona_pin],
          str((row["type"], row["status"], row["depends_on"])))
    check("parity with the generator's quality bar: feature + stories with "
          "acceptance criteria present",
          row["content"].get("feature")
          and len(row["content"].get("stories", [])) >= 1
          and all(len(s.get("acceptance_criteria", [])) >= 2
                  for s in row["content"]["stories"]),
          str(row["content"]))
    check("exactly one user_story row was written (the rejected draft "
          "wrote nothing)",
          sum(1 for r in store.list_artifacts(ds)
              if r["type"] == "user_story") == 1)
    check("the turn completed normally",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events))


def main():
    print("Phase B slice B5b verification — retire the user-story generator "
          "(scripted LLM, rolled back)")
    check_retired()
    check_contract_survived()

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                ds = uuid.uuid4()
                project_id = _make_project(conn, ds)
                check_workbench_stories(conn, ds, project_id)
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
