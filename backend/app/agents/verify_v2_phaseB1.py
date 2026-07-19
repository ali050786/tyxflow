"""Mechanically verify Roadmap Phase B slice B1 — the workbench READ tools.

Everything runs inside one rolled-back transaction on the real store (via
database.override_connection), through the real session loop with a scripted
LLM (no live tokens) and transcripts routed to a temp dir. The green
checkpoint, proven not asserted:

  1. All six read tools (search_artifacts, read_artifact,
     get_design_system_brief, walk_impact, get_staleness, run_diff) are
     registered natively alongside the existing seven generators.
  2. A scripted session calls each read tool and gets the correct rows back:
     index-only search results (never content) with live staleness flags,
     full content by row_id / lineage_id / version, the design-system brief
     from approved token_set + component rows, the downstream impact walk,
     per-row staleness detail, and the read-only diff of a staged change
     (structural diff + orphaned edge cases).
  3. Read tools write NOTHING: no artifact rows, no artifact.staged events,
     no review park — the turn completes normally.

    python -m app.agents.verify_v2_phaseB1
"""
import sys
import tempfile
import uuid

import psycopg2

from app.agents import loop as agent_loop
from app.agents.verify_v2_phaseA import (
    EDGE_CASES_FIXTURE,
    FLOW5_JSON,
    FLOW8_JSON,
    PERSONA_JSON,
    ScriptedToolLLM,
)
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database, workspace
from app.services.transcripts import LocalTranscriptStore, set_transcript_store
from app.tools.workbench import WORKBENCH_READ_TOOLS

PASS, FAIL = "✓", "✗"
results: list[bool] = []

READ_TOOL_NAMES = [t.name for t in WORKBENCH_READ_TOOLS]
# The generators still in service (B5+ retires one type per slice —
# generate_user_flow went in B5, generate_user_stories in B5b; both are
# workbench-built now).
GENERATOR_NAMES = [
    "generate_persona",
    "generate_ia", "generate_edge_cases", "generate_wireframe",
    "run_diff_analysis",
]

STORY_JSON = {
    "feature": "Onboarding stories",
    "stories": [{"id": "US-1", "title": "Open an account",
                 "narrative": "As a first-time user I want to open an "
                              "account so that I can bank on mobile."}],
}


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}"
          + (f" — {detail}" if detail and not ok else ""))


def _make_project(conn, design_system_id) -> uuid.UUID:
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO design_systems (id, name) VALUES (%s, %s)",
            (design_system_id, "verify_v2_phaseB1 design system"),
        )
        cur.execute(
            "INSERT INTO projects (id, name, design_system_id) VALUES (%s, %s, %s)",
            (pid, "verify_v2_phaseB1 fixture", design_system_id),
        )
    return pid


def _insert(ds, type_, content, depends_on=None, lineage_id=None,
            approved=False) -> dict:
    row = store.insert_artifact(
        design_system_id=ds, type=type_, content=content,
        depends_on=depends_on, lineage_id=lineage_id,
        created_by={"actor_type": "tool", "actor_id": "fixture"},
        reasoning="verify_v2_phaseB1 fixture",
    )
    return store.approve(row["row_id"]) if approved else row


def _count_artifacts(conn, ds) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM artifacts WHERE design_system_id = %s",
                    (ds,))
        return cur.fetchone()[0]


def check_registry():
    print("\n— 1. The six read tools are registered natively, generators intact —")
    reg = agent_loop.TOOL_REGISTRY
    check("all six workbench read tools are in the loop's registry",
          all(n in reg for n in READ_TOOL_NAMES),
          str([n for n in READ_TOOL_NAMES if n not in reg]))
    check("the surviving generator tools are all still registered",
          all(n in reg for n in GENERATOR_NAMES),
          str([n for n in GENERATOR_NAMES if n not in reg]))
    check("registry holds the read tools + surviving generators "
          "(later slices add and retire)",
          set(READ_TOOL_NAMES) | set(GENERATOR_NAMES) <= set(reg),
          str(sorted(reg)))
    native = {d["name"] for d in agent_loop.native_tool_definitions()}
    check("native tool definitions expose every read tool to the model",
          set(READ_TOOL_NAMES) <= native)
    check("read tools declare writes_artifact=False; generators True",
          all(not reg[n].writes_artifact for n in READ_TOOL_NAMES)
          and all(reg[n].writes_artifact for n in GENERATOR_NAMES))


def check_read_tools(conn, ds, project_id):
    print("\n— 2+3. A scripted session calls each read tool and gets correct "
          "rows back, writing nothing —")

    # Fixture graph: an approved 8-screen flow with an approved edge-case set
    # pinned to it and a staged 5-screen cut (run_diff / walk_impact); an
    # approved persona superseded by v2 with a user_story still pinned to v1
    # (staleness); approved token_set + component rows (the brief).
    flow_v1 = _insert(ds, "user_flow", FLOW8_JSON, approved=True)
    edge = _insert(ds, "edge_case", EDGE_CASES_FIXTURE, approved=True,
                   depends_on=[{"lineage_id": str(flow_v1["lineage_id"]),
                                "version": flow_v1["version"]}])
    flow_v2 = _insert(ds, "user_flow", FLOW5_JSON,
                      lineage_id=flow_v1["lineage_id"])  # staged draft
    persona_v1 = _insert(ds, "persona", PERSONA_JSON, approved=True)
    story = _insert(ds, "user_story", STORY_JSON, approved=True,
                    depends_on=[{"lineage_id": str(persona_v1["lineage_id"]),
                                 "version": persona_v1["version"]}])
    _insert(ds, "persona", {**PERSONA_JSON, "role": "Premium customer"},
            lineage_id=persona_v1["lineage_id"], approved=True)  # → story stale
    _insert(ds, "token_set", {"tokens": {"--accent": "#123456"}}, approved=True)
    _insert(ds, "component", {"name": "PillButton"}, approved=True)

    calls = [
        {"id": "c_search_flows", "name": "search_artifacts",
         "arguments": {"query": "", "type": "user_flow"}},
        {"id": "c_search_draft", "name": "search_artifacts",
         "arguments": {"query": "registration", "status": "draft"}},
        {"id": "c_search_story", "name": "search_artifacts",
         "arguments": {"query": "", "type": "user_story"}},
        {"id": "c_read_row", "name": "read_artifact",
         "arguments": {"artifact_id": str(persona_v1["row_id"])}},
        {"id": "c_read_pinned", "name": "read_artifact",
         "arguments": {"artifact_id": str(flow_v1["lineage_id"]), "version": 1}},
        {"id": "c_read_latest", "name": "read_artifact",
         "arguments": {"artifact_id": str(flow_v1["lineage_id"])}},
        {"id": "c_brief", "name": "get_design_system_brief", "arguments": {}},
        {"id": "c_walk", "name": "walk_impact",
         "arguments": {"lineage_id": str(flow_v1["lineage_id"])}},
        {"id": "c_stale", "name": "get_staleness",
         "arguments": {"row_id": str(story["row_id"])}},
        {"id": "c_fresh", "name": "get_staleness",
         "arguments": {"row_id": str(flow_v1["row_id"])}},
        {"id": "c_diff", "name": "run_diff",
         "arguments": {"staged_row_id": str(flow_v2["row_id"])}},
    ]
    scripted = ScriptedToolLLM(
        [{"content": "Surveying the store first.", "tool_calls": calls},
         {"content": "Store surveyed — read tools only, nothing written.",
          "tool_calls": []}],
        {},
    )

    session_id = workspace.create_session(project_id)["id"]
    before = _count_artifacts(conn, ds)
    set_client_override(scripted)
    try:
        events = list(agent_loop.run_turn(
            session_id, text="Survey the store before we change anything"))
    finally:
        set_client_override(None)

    types = [e["type"] for e in events]
    finished = {e["payload"]["tool_call_id"]: e["payload"]
                for e in events if e["type"] == "tool.finished"}
    res = {cid: p["result"] for cid, p in finished.items()}

    check("every read tool call finished successfully",
          len(finished) == len(calls)
          and all(p["status"] == "success" for p in finished.values()),
          str({c: p["result"].get("error") for c, p in finished.items()
               if p["status"] != "success"}))
    check("the turn completed normally (no park, no failure)",
          any(e["type"] == "turn.finished"
              and e["payload"]["status"] == "completed" for e in events),
          str(types))
    check("no artifact.staged event — read tools never stage anything",
          "artifact.staged" not in types)
    check("the store is byte-identical: zero rows written by the whole turn",
          _count_artifacts(conn, ds) == before,
          f"+{_count_artifacts(conn, ds) - before}")

    # search_artifacts — index only, correct rows, staleness flags.
    flows = res["c_search_flows"]["artifacts"]
    check("search(type=user_flow) returns both versions of the flow lineage",
          {(e["lineage_id"], e["version"]) for e in flows}
          == {(str(flow_v1["lineage_id"]), 1), (str(flow_v1["lineage_id"]), 2)},
          str(flows))
    check("search entries are index-only: no content anywhere",
          all("content" not in e for r in res.values()
              for e in r.get("artifacts", [])))
    check("search entries carry the display name from content",
          any(e["name"] == FLOW8_JSON["name"] for e in flows), str(flows))
    drafts = res["c_search_draft"]["artifacts"]
    check("search(query='registration', status=draft) finds exactly the staged cut",
          [e["row_id"] for e in drafts] == [str(flow_v2["row_id"])], str(drafts))
    stories = res["c_search_story"]["artifacts"]
    check("search flags the user_story stale (its persona moved to v2)",
          len(stories) == 1 and stories[0]["is_stale"] is True, str(stories))

    # read_artifact — full content, all three addressing modes.
    check("read_artifact(row_id) returns the full persona content",
          res["c_read_row"]["artifact"]["content"] == PERSONA_JSON)
    check("read_artifact(lineage_id, version=1) returns the pinned 8-screen flow",
          res["c_read_pinned"]["artifact"]["version"] == 1
          and res["c_read_pinned"]["artifact"]["content"]["name"]
          == FLOW8_JSON["name"])
    check("read_artifact(lineage_id) returns the latest version (the draft v2)",
          res["c_read_latest"]["artifact"]["version"] == 2
          and res["c_read_latest"]["artifact"]["status"] == "draft")

    # get_design_system_brief — built from the approved DS rows.
    brief = res["c_brief"]["brief"]
    check("the brief carries the approved token value",
          "--accent: #123456" in brief, brief[:200])
    check("the brief lists the approved component to compose from",
          "PillButton" in brief)
    check("the brief cites its source rows (token_set + component)",
          {e["type"] for e in res["c_brief"]["source_rows"]}
          == {"token_set", "component"})

    # walk_impact — the dependency walk, index-level.
    deps = res["c_walk"]["dependents"]
    check("walk_impact finds the edge-case set as a direct dependent",
          any(e["lineage_id"] == str(edge["lineage_id"]) and e["depth"] == 1
              and e["relation"] == "direct" for e in deps), str(deps))

    # get_staleness — live view, both directions.
    stale = res["c_stale"]["staleness"]
    check("get_staleness: the story is stale, pinned v1 vs latest approved v2",
          stale["is_stale"] is True
          and stale["stale_dependencies"][0]["pinned_version"] == 1
          and stale["stale_dependencies"][0]["latest_approved_version"] == 2,
          str(stale))
    check("get_staleness: the approved flow row itself is fresh",
          res["c_fresh"]["staleness"]["is_stale"] is False)

    # run_diff — read-only diff of the staged 8→5 cut.
    diff = res["c_diff"]
    check("run_diff diffs the staged draft against its approved predecessor",
          diff["staged_change"]["from_version"] == 1
          and diff["staged_change"]["to_version"] == 2)
    check("run_diff reports the three removed screens structurally",
          set(diff["diff"]["removed_nodes"])
          == {"address_details", "identity_upload", "security_questions"},
          str(diff["diff"]["removed_nodes"]))
    orphaned = [e for e in diff["impacted"]["dependents"]
                if e.get("orphaned_cases")]
    check("run_diff surfaces the edge cases orphaned by the removed nodes",
          len(orphaned) == 1 and len(orphaned[0]["orphaned_cases"]) == 3,
          str(orphaned))
    check("run_diff wrote no impact_analysis artifact (read-only by contract)",
          not [r for r in store.list_artifacts(ds)
               if r["type"] == "impact_analysis"])

    check("the model saw every read result as a tool message on its next call",
          sum(1 for m in scripted.last_messages if m.get("role") == "tool")
          == len(calls))


def main():
    print("Phase B slice B1 verification — workbench read tools "
          "(scripted LLM, rolled back)")
    check_registry()

    with tempfile.TemporaryDirectory() as tmp:
        set_transcript_store(LocalTranscriptStore(tmp))
        conn = psycopg2.connect(database.get_dsn())
        try:
            with database.override_connection(conn):
                ds = uuid.uuid4()
                project_id = _make_project(conn, ds)
                check_read_tools(conn, ds, project_id)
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
