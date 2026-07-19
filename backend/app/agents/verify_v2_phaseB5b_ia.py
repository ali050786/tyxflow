"""Mechanically verify Roadmap Phase B slice B5b — retire the IA decision
generator.

Everything runs inside one rolled-back transaction on the real store with a
scripted LLM (no live tokens) and transcripts in a temp dir. The green
checkpoint, proven not asserted:

  1. An IA decision built via the WORKBENCH PATH (read → use_skill →
     stage_artifact) validates and pins depends_on — parity with what the
     generator enforced: navigation tree + rationale, draft row, honest pins.
  2. The old tool is GONE: not in the registry, no module on disk, no
     import anywhere under app/.
  3. The contract survived the tool: validate_ia lives in validators.py,
     stage_artifact holds IA decisions to it, and a bad IA still comes back
     as an actionable error.

    python -m app.agents.verify_v2_phaseB5b_ia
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

GOOD_FLOW = {
    "name": "Registration", "description": "Sign up",
    "nodes": [
        {"id": "start", "kind": "start", "label": "Start"},
        {"id": "form", "kind": "screen", "label": "Details"},
        {"id": "done", "kind": "end", "label": "Done"},
        {"id": "cancelled", "kind": "end", "label": "Cancelled"},
    ],
    "edges": [
        {"from": "start", "to": "form", "label": "open", "kind": "primary"},
        {"from": "form", "to": "done", "label": "submit", "kind": "primary"},
        {"from": "form", "to": "cancelled", "label": "cancel", "kind": "cancel"},
        {"from": "form", "to": "form", "label": "invalid", "kind": "error"},
    ],
}

# A valid IA set.
GOOD_IA = {
    "name": "Onboarding IA", "description": "Nav",
    "navigation": [{"id": "onboarding", "label": "Onboarding", "children": [
        {"id": "registration", "label": "Registration", "children": []},
    ]}],
    "rationale": "Task-based grouping; flat structure rejected as unscannable.",
}

# An IA missing rationale — the validator should reject it.
BAD_IA_MISSING_RATIONALE = {
    "name": "Onboarding IA", "description": "Nav",
    "navigation": [{"id": "onboarding", "label": "Onboarding", "children": []}]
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
    check("generate_ia is not in the loop's registry",
          "generate_ia" not in reg, str(sorted(reg)))
    check("the workbench replacements are registered "
          "(read_artifact, use_skill, stage_artifact)",
          all(n in reg for n in ("read_artifact", "use_skill",
                                  "stage_artifact")))

    app_root = Path(agent_loop.__file__).resolve().parents[1]
    check("generate_ia.py no longer exists",
          not (app_root / "tools" / "generate_ia.py").exists())
    offenders = [
        str(p.relative_to(app_root)) for p in app_root.rglob("*.py")
        if p.resolve() != Path(__file__).resolve()
        and "generate_ia import" in p.read_text(encoding="utf-8")
    ]
    check("no import of the retired module anywhere under app/",
          not offenders, str(offenders))


def check_contract_survived():
    print("\n— 3. The contract survived the tool —")
    from app.tools import stage_artifact as stage_module
    check("validate_ia's home is validators.py, and stage_artifact "
          "uses that one function",
          stage_module.validate_ia is validators.validate_ia)
    check("the ia_decision expertise doc still loads (the skill outlives "
          "the tool)",
          "organising principle" in load_expertise("ia_decision"))
    check("the expertise doc is procedural (house method as ordered steps)",
          "house method" in load_expertise("ia_decision").lower())


def check_workbench_ia(conn, ds, project_id):
    print("\n— 1. An IA decision built via the workbench validates and "
          "pins depends_on —")
    # Seed an approved flow to ground the IA.
    flow = store.insert_artifact(
        design_system_id=ds, type="user_flow", content=GOOD_FLOW,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="fixture flow")
    flow = store.approve(flow["row_id"])
    flow_pin = {"lineage_id": str(flow["lineage_id"]),
                "version": flow["version"]}

    scripted = ScriptedToolLLM([
        # Turn 1: read the flow this IA structure serves.
        {"content": "Reading the flow this IA structures.",
         "tool_calls": [{"id": "c_read", "name": "read_artifact",
                         "arguments": {"artifact_id": str(flow["row_id"])}}]},
        # Turn 2: load the IA-crafting skill.
        {"content": "Loading the IA craft.",
         "tool_calls": [{"id": "c_skill", "name": "use_skill",
                         "arguments": {"name": "ia_decision"}}]},
        # Turn 3: stage a bad draft first (missing rationale).
        {"content": "Staging a draft with missing rationale.",
         "tool_calls": [{"id": "c_bad", "name": "stage_artifact",
                         "arguments": {"type": "ia_decision",
                                       "content": BAD_IA_MISSING_RATIONALE,
                                       "depends_on": [flow_pin],
                                       "reasoning": "first draft"}}]},
        # Turn 4: fix and stage a valid IA.
        {"content": "The validator wants a rationale — fixing.",
         "tool_calls": [{"id": "c_good", "name": "stage_artifact",
                         "arguments": {"type": "ia_decision",
                                       "content": GOOD_IA,
                                       "depends_on": [flow_pin],
                                       "reasoning": "IA structure for flow"}}]},
        # Turn 5: done.
        {"content": "Done — one IA staged as a draft.",
         "tool_calls": []},
    ], {})

    session_id = workspace.create_session(project_id)["id"]
    set_client_override(scripted)
    try:
        events = list(agent_loop.run_turn(
            session_id, text="Write an IA for onboarding registration"))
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
    check("the draft with missing rationale was rejected with the "
          "IA contract's error (validator enforced, post-retirement)",
          finished["c_bad"]["status"] == "error"
          and "rationale" in finished["c_bad"]["result"]["error"],
          str(finished["c_bad"]["result"]))
    check("the corrected IA staged successfully",
          finished["c_good"]["status"] == "success",
          str(finished["c_good"]["result"]))

    row = store.get_row(uuid.UUID(finished["c_good"]["result"]["row_id"]))
    check("the row is a draft ia_decision with the read flow pinned "
          "(honest depends_on)",
          row["type"] == "ia_decision" and row["status"] == "draft"
          and row["depends_on"] == [flow_pin],
          str((row["type"], row["status"], row["depends_on"])))
    check("parity with the generator's quality bar: navigation tree + rationale",
          row["content"].get("rationale")
          and len(row["content"].get("navigation", [])) >= 1,
          str(row["content"]))
    check("exactly one ia_decision row was written (the rejected draft "
          "wrote nothing)",
          sum(1 for r in store.list_artifacts(ds)
              if r["type"] == "ia_decision") == 1)
    check("the turn completed normally",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events))


def main():
    print("Phase B slice B5b verification — retire the IA generator "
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
                check_workbench_ia(conn, ds, project_id)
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
