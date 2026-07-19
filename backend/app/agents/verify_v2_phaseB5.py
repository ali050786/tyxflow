"""Mechanically verify Roadmap Phase B slice B5 — retire the flow generator.

Everything runs inside one rolled-back transaction on the real store with a
scripted LLM (no live tokens) and transcripts in a temp dir. The green
checkpoint, proven not asserted:

  1. A flow built via the WORKBENCH PATH (read → use_skill → stage_artifact)
     validates and pins depends_on — parity with what the generator
     enforced: branch coverage (cancel/back + error edges), draft row,
     honest pins.
  2. The old tool is GONE: not in the registry, no module on disk, no
     import anywhere under app/.
  3. The contract survived the tool: validate_flow lives in validators.py,
     stage_artifact and the canvas edit endpoint both hold flows to it, and
     a happy-path-only flow still comes back as an actionable error.

    python -m app.agents.verify_v2_phaseB5
"""
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg2

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import FLOW5_JSON, ScriptedToolLLM
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
from app.tools import validators
from app.tools.base import load_expertise

PASS, FAIL = "✓", "✗"
results: list[bool] = []

STORY_JSON = {
    "feature": "Condensed registration",
    "stories": [{"id": "US-1", "title": "Register in five screens",
                 "narrative": "As a first-time user I want a short "
                              "registration so that I can start banking "
                              "quickly."}],
}
HAPPY_PATH_ONLY = {**FLOW5_JSON,
                   "edges": [e for e in FLOW5_JSON["edges"]
                             if e["kind"] == "primary"]}


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO design_systems (id, name) VALUES (%s, %s)",
                    (design_system_id, "verify_v2_phaseB5 design system"))
        cur.execute("INSERT INTO projects (id, name, design_system_id) "
                    "VALUES (%s, %s, %s)",
                    (pid, "verify_v2_phaseB5 fixture", design_system_id))
    return pid


def check_retired():
    print("\n— 2. The old tool is gone —")
    reg = agent_loop.TOOL_REGISTRY
    check("generate_user_flow is not in the loop's registry",
          "generate_user_flow" not in reg, str(sorted(reg)))
    check("the workbench replacements are registered "
          "(read_artifact, use_skill, stage_artifact)",
          all(n in reg for n in ("read_artifact", "use_skill",
                                 "stage_artifact")))

    app_root = Path(agent_loop.__file__).resolve().parents[1]
    check("generate_user_flow.py no longer exists",
          not (app_root / "tools" / "generate_user_flow.py").exists())
    offenders = [
        str(p.relative_to(app_root)) for p in app_root.rglob("*.py")
        if p.resolve() != Path(__file__).resolve()  # the needle lives here
        and "generate_user_flow import" in p.read_text(encoding="utf-8")
    ]
    check("no import of the retired module anywhere under app/",
          not offenders, str(offenders))


def check_contract_survived():
    print("\n— 3. The contract survived the tool —")
    import app.main as main_module
    from app.tools import stage_artifact as stage_module
    check("validate_flow's home is validators.py, and stage_artifact + the "
          "canvas edit endpoint use that one function",
          main_module.validate_flow is validators.validate_flow
          and stage_module.validate_flow is validators.validate_flow)
    check("the flow expertise doc still loads (the skill outlives the tool)",
          "Edge kinds tell the story" in load_expertise("user_flow"))


def check_workbench_flow(conn, ds, project_id):
    print("\n— 1. A flow built via the workbench validates and pins "
          "depends_on —")
    story = store.insert_artifact(
        design_system_id=ds, type="user_story", content=STORY_JSON,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture")
    story = store.approve(story["row_id"])
    story_pin = {"lineage_id": str(story["lineage_id"]),
                 "version": story["version"]}

    scripted = ScriptedToolLLM([
        {"content": "Reading the story this flow serves.",
         "tool_calls": [{"id": "c_read", "name": "read_artifact",
                         "arguments": {"artifact_id": str(story["row_id"])}}]},
        {"content": "Loading the flow craft.",
         "tool_calls": [{"id": "c_skill", "name": "use_skill",
                         "arguments": {"name": "user_flow"}}]},
        {"content": "Staging a happy-path-only draft first (deliberately).",
         "tool_calls": [{"id": "c_bad", "name": "stage_artifact",
                         "arguments": {"type": "user_flow",
                                       "content": HAPPY_PATH_ONLY,
                                       "depends_on": [story_pin],
                                       "reasoning": "first draft"}}]},
        {"content": "The validator wants the unhappy paths — fixing.",
         "tool_calls": [{"id": "c_good", "name": "stage_artifact",
                         "arguments": {"type": "user_flow",
                                       "content": FLOW5_JSON,
                                       "depends_on": [story_pin],
                                       "reasoning": "flow per the house "
                                                    "method, grounded in "
                                                    "US-1"}}]},
        {"content": "Done — one flow staged as a draft.", "tool_calls": []},
    ], {})

    session_id = workspace.create_session(project_id)["id"]
    set_client_override(scripted)
    try:
        events = list(agent_loop.run_turn(
            session_id, text="Design the condensed registration flow"))
    finally:
        set_client_override(None)

    finished = {e["payload"]["tool_call_id"]: e["payload"]
                for e in events if e["type"] == "tool.finished"}
    order = [e["payload"]["tool"] for e in events if e["type"] == "tool.started"]
    check("the workbench sequence ran: read → use_skill → stage",
          order == ["read_artifact", "use_skill", "stage_artifact",
                    "stage_artifact"], str(order))
    check("the happy-path-only draft was rejected with the flow contract's "
          "error (validator enforced, post-retirement)",
          finished["c_bad"]["status"] == "error"
          and "cancel or back edge" in finished["c_bad"]["result"]["error"],
          str(finished["c_bad"]["result"]))
    check("the corrected flow staged successfully",
          finished["c_good"]["status"] == "success",
          str(finished["c_good"]["result"]))

    row = store.get_row(uuid.UUID(finished["c_good"]["result"]["row_id"]))
    check("the row is a draft user_flow with the read story pinned "
          "(honest depends_on)",
          row["type"] == "user_flow" and row["status"] == "draft"
          and row["depends_on"] == [story_pin],
          str((row["type"], row["status"], row["depends_on"])))
    edge_kinds = {e["kind"] for e in row["content"]["edges"]}
    check("parity with the generator's quality bar: branches beyond the "
          "happy path (cancel/back + error edges present)",
          edge_kinds & {"cancel", "back"} and "error" in edge_kinds,
          str(sorted(edge_kinds)))
    check("exactly one flow row was written (the rejected draft wrote "
          "nothing)",
          sum(1 for r in store.list_artifacts(ds) if r["type"] == "user_flow")
          == 1)
    check("the turn completed normally",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events))


def main():
    print("Phase B slice B5 verification — retire the flow generator "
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
                check_workbench_flow(conn, ds, project_id)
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
