"""Mechanically verify the Projects / Chat Sessions / Run History requirement
(documents/requirement/projects-and-chat-sessions.md).

Everything runs inside one rolled-back transaction on the real Neon store
(via database.override_connection) and against the real FastAPI app through a
TestClient, with a scripted LLM (no live tokens). The four things the
requirement's §7 asks to *prove, not assert*:

  1. Cross-session grounding (§3): a run configured from session 2 reads an
     artifact approved in session 1 with ZERO session special-casing — the
     retrieval path (latest_approved) takes design_system_id + brand only, no
     session anywhere.
  2. Durable persistence: user + assistant messages land with correct roles,
     the assistant message links to its run, and the runs record transitions
     running → terminal with a redisplayable result_summary.
  3. First-message-only titling: the session title derives from the first
     message and never changes on later ones.
  4. Parked-review read path (§4.4, closes progress_05's reload gap): a run
     left awaiting_review is returned by GET .../runs?status=awaiting_review
     with its review payload in result_summary.

Also checks the design-system-override guard: when a session is attached, the
payload's design_system_id is ignored and the project's is used.

    python -m app.agents.verify_projects
"""
import sys
import uuid

import psycopg2
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.llm import set_client_override
from app.db import artifacts as store
from app.db import database
from app.db import workspace
from app.db.seed import BRAND_AURABANK, SYNTH_DESIGN_SYSTEM_ID

PASS, FAIL = "✓", "✗"
results: list[bool] = []


def check(label: str, ok: bool, detail: str = ""):
    results.append(bool(ok))
    print(f"  {PASS if ok else FAIL} {label}" + (f" — {detail}" if detail and not ok else ""))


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


def _persona_step(name: str):
    return {
        "action": "call_tool", "tool": "generate_persona",
        "args": {"project_description": "AuraBank retail onboarding",
                 "target_audience": "first-time mobile banking users",
                 "persona_name": name},
        "reasoning": "The request asks for a persona for a new segment; "
                     "generate one grounded in approved brand/business context.",
    }


_FINISH = {
    "action": "finish",
    "reasoning": "The requested deliverable exists; nothing more to do.",
    "summary": "Persona generated.",
}


def _scripted(name: str):
    """A fresh ScriptedLLM that generates one persona then finishes."""
    from app.agents.verify_phase3 import ScriptedLLM
    return ScriptedLLM([_persona_step(name), _FINISH],
                       tool_outputs={"generate_persona": PERSONA_JSON})


def _make_project(conn, design_system_id=SYNTH_DESIGN_SYSTEM_ID) -> uuid.UUID:
    """A self-contained project row inside the rolled-back transaction, so the
    script doesn't depend on the seed having run."""
    pid = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO design_systems (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
            (design_system_id, "verify_projects design system"),
        )
        cur.execute(
            "INSERT INTO projects (id, name, design_system_id) VALUES (%s, %s, %s)",
            (pid, "verify_projects fixture", design_system_id),
        )
    return pid


def run_checks(client: TestClient, headers: dict, conn):
    # ---------------- Titling helper (pure) --------------------------------
    print("\n— Deterministic title derivation (§6) —")
    check("short message kept verbatim",
          workspace.derive_title("Cut the flow to 5 screens") == "Cut the flow to 5 screens")
    long = "Please generate a comprehensive set of user personas covering every segment we serve"
    title = workspace.derive_title(long)
    check("long message truncated with ellipsis",
          len(title) <= workspace.TITLE_MAX_CHARS and title.endswith("…")
          and title[:10] == long[:10], title)
    check("empty message falls back to 'New chat'",
          workspace.derive_title("   \n  ") == "New chat")

    # ---------------- Projects / sessions endpoints ------------------------
    print("\n— Projects, sessions, first-message titling —")
    project_id = _make_project(conn)

    projects = client.get("/api/v1/projects", headers=headers).json()
    check("GET /projects lists the project",
          any(p["id"] == str(project_id) for p in projects), str(len(projects)))

    s1 = client.post(f"/api/v1/projects/{project_id}/sessions", headers=headers).json()
    check("POST /sessions creates an untitled session", s1.get("title") is None, str(s1))
    session1 = s1["id"]

    # First run in session 1 → persists + titles.
    set_client_override(_scripted("Priya Nair"))
    try:
        r1 = client.post("/api/v1/runs", headers=headers,
                         json={"request": "Create a persona for first-time users",
                               "session_id": session1}).json()
    finally:
        set_client_override(None)

    check("run completed and echoes its session/project",
          r1.get("status") == "completed" and r1.get("session_id") == session1
          and r1.get("project_id") == str(project_id), str(r1.get("status")))

    sess1_row = workspace.get_session(session1)
    check("session titled from the FIRST message",
          sess1_row["title"] == workspace.derive_title("Create a persona for first-time users"),
          str(sess1_row["title"]))

    msgs = client.get(f"/api/v1/sessions/{session1}/messages", headers=headers).json()
    check("user + assistant messages persisted in order",
          len(msgs) == 2 and msgs[0]["role"] == "user" and msgs[1]["role"] == "assistant"
          and msgs[0]["text"] == "Create a persona for first-time users",
          str([(m["role"], m["text"][:20]) for m in msgs]))
    check("assistant message links to its run",
          msgs[1]["run_id"] == r1["run_id"] and msgs[0]["run_id"] is None,
          str(msgs[1]["run_id"]))

    run_rec = workspace.get_run(uuid.UUID(r1["run_id"]))
    persona_ids = r1["artifacts_created"]
    check("runs record is completed with a redisplayable result_summary",
          run_rec["status"] == "completed" and run_rec["finished_at"] is not None
          and run_rec["result_summary"]["artifacts_created"]
          == [a["row_id"] for a in persona_ids]
          and run_rec["result_summary"]["reasoning_log"],
          str(run_rec["status"]))

    # Second message must NOT re-title.
    set_client_override(_scripted("Second Persona"))
    try:
        client.post("/api/v1/runs", headers=headers,
                    json={"request": "A totally different second request",
                          "session_id": session1})
    finally:
        set_client_override(None)
    check("second message does NOT re-title the session (§6)",
          workspace.get_session(session1)["title"] == sess1_row["title"])

    # ---------------- Design-system override guard -------------------------
    print("\n— Design system is resolved from the project, not the payload —")
    bogus_ds = uuid.uuid4()
    set_client_override(_scripted("Guarded Persona"))
    try:
        rg = client.post("/api/v1/runs", headers=headers,
                         json={"request": "Persona ignoring my bogus design system",
                               "session_id": session1,
                               "design_system_id": str(bogus_ds)}).json()
    finally:
        set_client_override(None)
    made = rg.get("artifacts_created", [])
    check("run wrote against the project's design system, ignoring the payload override",
          bool(made) and all(a["design_system_id"] == str(SYNTH_DESIGN_SYSTEM_ID)
                             and a["design_system_id"] != str(bogus_ds) for a in made),
          str([a["design_system_id"] for a in made]))

    # ---------------- Cross-session grounding (§3 / §7.1) ------------------
    print("\n— A session-2 run reads a session-1 artifact with zero special-casing —")
    approved = store.approve(uuid.UUID(persona_ids[0]["row_id"]))
    check("session-1 persona approved", approved["status"] == "approved")

    session2 = client.post(f"/api/v1/projects/{project_id}/sessions",
                           headers=headers).json()["id"]
    check("session 2 is a distinct session in the same project", session2 != session1)

    # The retrieval every tool uses in ANY session — no session parameter exists.
    ds_of_session2 = workspace.get_project(
        workspace.get_session(session2)["project_id"])["design_system_id"]
    visible = store.latest_approved(ds_of_session2, BRAND_AURABANK, types=["persona"])
    check("the session-1 approved persona is visible to a session-2 run's retrieval",
          any(str(r["row_id"]) == persona_ids[0]["row_id"] for r in visible),
          f"{len(visible)} approved personas visible")

    # ---------------- Parked-review read path (§4.4) -----------------------
    print("\n— Parked awaiting_review run is reloadable (closes progress_05) —")
    parked_id = uuid.uuid4()
    workspace.create_run(parked_id, project_id, session2, "Cut the registration flow")
    review_payload = {"review_note": "orphaned edge cases + brand fork",
                      "needs_review": [{"type": "edge_case"}],
                      "auto_resolved": [{"type": "ia_decision"}]}
    workspace.finish_run(parked_id, "awaiting_review",
                         {"status": "awaiting_review", "review": review_payload,
                          "reasoning_log": ["run paused: consolidated review"]})

    parked = client.get(f"/api/v1/projects/{project_id}/runs",
                        headers=headers, params={"status": "awaiting_review"}).json()
    match = next((r for r in parked if r["id"] == str(parked_id)), None)
    check("GET /runs?status=awaiting_review returns the parked run",
          match is not None, f"{len(parked)} awaiting_review runs")
    check("parked run carries its review payload for redisplay",
          match is not None
          and match["result_summary"]["review"]["review_note"] == review_payload["review_note"],
          str(match and match.get("status")))
    check("the completed run is NOT in the awaiting_review filter",
          all(r["id"] != r1["run_id"] for r in parked))

    all_runs = client.get(f"/api/v1/projects/{project_id}/runs", headers=headers).json()
    check("unfiltered /runs returns every run in the project",
          {r["id"] for r in all_runs} >= {r1["run_id"], str(parked_id)},
          str(len(all_runs)))

    # ---------------- Shareable Design System Identity (§2 / §7.1) ---------
    print("\n— Design system sharing across multiple projects —")
    shared_ds = uuid.uuid4()

    # 1. Create a design system explicitly
    workspace.create_design_system("Shared Enterprise DS", shared_ds)

    # 2. Create two projects referencing this design system
    p1 = client.post("/api/v1/projects", headers=headers,
                     json={"name": "Division A Project", "design_system_id": str(shared_ds)}).json()
    p2 = client.post("/api/v1/projects", headers=headers,
                     json={"name": "Division B Project", "design_system_id": str(shared_ds)}).json()

    check("project 1 references shared design system", p1["design_system_id"] == str(shared_ds))
    check("project 2 references shared design system", p2["design_system_id"] == str(shared_ds))

    # 3. Create an artifact under project 1 (linked to shared_ds)
    art_row = store.insert_artifact(
        design_system_id=shared_ds,
        type="persona",
        content=PERSONA_JSON,
        created_by={"actor_type": "human", "actor_id": "verify_sharing"},
        reasoning="Shared persona test artifact",
    )
    # Approve it so it shows up in latest_approved
    store.approve(art_row["row_id"])

    # 4. Query artifacts for project 2's design system
    p2_ds = workspace.get_project(uuid.UUID(p2["id"]))["design_system_id"]
    visible_p2 = store.latest_approved(p2_ds, types=["persona"])

    check("artifact created in project 1's design system is visible to project 2",
          any(r["row_id"] == art_row["row_id"] for r in visible_p2),
          f"{len(visible_p2)} approved personas visible to project 2")

    # 5. Create a project with design_system_id pointing to a nonexistent UUID -> must fail 404
    fake_ds = uuid.uuid4()
    resp_fake = client.post("/api/v1/projects", headers=headers,
                            json={"name": "Orphan Project", "design_system_id": str(fake_ds)})
    check("nonexistent design_system_id returns 404", resp_fake.status_code == 404, str(resp_fake.status_code))


def main():
    print("Projects / Chat Sessions / Run History verification (mock LLM, rolled back)")

    # The middleware requires a bearer token; use whatever is configured, or a
    # temporary one just for this in-process run.
    token = settings.API_BEARER_TOKEN or "verify-projects-token"
    settings.API_BEARER_TOKEN = token
    headers = {"Authorization": f"Bearer {token}"}

    conn = psycopg2.connect(database.get_dsn())
    try:
        with database.override_connection(conn):
            from app.main import app
            with TestClient(app) as client:
                run_checks(client, headers, conn)
    finally:
        conn.rollback()
        conn.close()
        print("\n(transaction rolled back — store left untouched)")

    passed = sum(results)
    print(f"\nResult: {passed}/{len(results)} checks passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
