"""Phase 0 exit criteria, verified mechanically against the live database.

From the roadmap:
    "you can insert an artifact row manually and it satisfies the schema
    contract: non-null design_system_id, version-pinned depends_on reflecting
    what was actually used, valid created_by actor, and the staleness view
    returns correct results for a hand-built two-artifact chain."

Builds the chain (persona v1 -> user story pinned to it -> persona v2 approved),
asserts the staleness view flips from fresh to stale, and probes every contract
rule with writes that must be rejected. Runs inside one transaction and rolls
back by default, so the database is left untouched; pass --keep to persist the
demo chain.

Usage:
    python -m app.db.verify_phase0 [--keep]
"""
import json
import sys
import uuid

import psycopg2
import psycopg2.extras

from app.db.database import get_dsn
from app.db.seed import BRAND_AURABANK, SEED_ACTOR, SYNTH_DESIGN_SYSTEM_ID

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    RESULTS.append((ok, label))
    print(f"  {'PASS' if ok else 'FAIL'}  {label}")


def expect_rejected(cur, label: str, sql: str, params=()) -> None:
    """The contract must reject this write; savepoint keeps the transaction alive."""
    cur.execute("SAVEPOINT probe")
    try:
        cur.execute(sql, params)
        check(False, f"{label} (was NOT rejected)")
    except psycopg2.Error:
        check(True, label)
    finally:
        cur.execute("ROLLBACK TO SAVEPOINT probe")


INSERT_SQL = """
    INSERT INTO artifacts (
        lineage_id, version, parent_version_id, design_system_id, brand_id,
        forked_from, type, status, content, depends_on, created_by, reasoning
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s, %s, %s)
    RETURNING row_id
"""


def run(keep: bool = False) -> bool:
    psycopg2.extras.register_uuid()
    conn = psycopg2.connect(get_dsn())
    cur = conn.cursor()

    persona_lineage = uuid.uuid4()
    story_lineage = uuid.uuid4()
    human = json.dumps({"actor_type": "human", "actor_id": "verify:phase0"})
    tool = json.dumps({"actor_type": "tool", "actor_id": "generate_user_stories"})

    print("\n-- Hand-built two-artifact chain --")

    # Insert synthetic design system to satisfy FK constraint on artifacts.
    cur.execute(
        "INSERT INTO design_systems (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
        (SYNTH_DESIGN_SYSTEM_ID, "Synthetic Design System"),
    )

    # Persona v1: manual insert satisfying the contract, then approved.
    cur.execute(INSERT_SQL, (
        persona_lineage, 1, None, SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, None,
        "persona",
        json.dumps({"name": "Priya Raman", "role": "Branch Operations Lead",
                    "goals": ["Clear the morning exception queue in under 30 minutes"]}),
        json.dumps([]), human,
        "Hand-built for Phase 0 verification: AuraBank operations persona.",
    ))
    persona_v1_row = cur.fetchone()[0]
    cur.execute("SELECT approve_artifact(%s)", (persona_v1_row,))
    check(True, "persona v1 inserted (non-null design_system_id, valid created_by) and approved")

    # User story pinned to persona v1 — depends_on records what was actually used.
    cur.execute(INSERT_SQL, (
        story_lineage, 1, None, SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, None,
        "user_story",
        json.dumps({"story": "As a Branch Operations Lead, I want a bulk-resolve action "
                             "on the exception queue, so that routine items clear in one pass.",
                    "acceptance_criteria": [
                        "Given 10 routine exceptions, when I select bulk-resolve, all 10 close with one confirmation.",
                        "Non-routine exceptions are excluded from bulk selection and remain flagged."]}),
        json.dumps([{"lineage_id": str(persona_lineage), "version": 1}]),
        tool,
        "Derived from approved persona v1; pinned to the exact version consumed.",
    ))
    story_row = cur.fetchone()[0]
    cur.execute("SELECT approve_artifact(%s)", (story_row,))
    check(True, "user story inserted with version-pinned depends_on and approved")

    cur.execute("SELECT is_stale FROM artifact_staleness WHERE row_id = %s", (story_row,))
    check(cur.fetchone()[0] is False, "staleness view: story is fresh while persona v1 is latest approved")

    # Persona v2 supersedes v1 via the transactional approval action.
    cur.execute(INSERT_SQL, (
        persona_lineage, 2, persona_v1_row, SYNTH_DESIGN_SYSTEM_ID, BRAND_AURABANK, None,
        "persona",
        json.dumps({"name": "Priya Raman", "role": "Branch Operations Lead",
                    "goals": ["Clear the morning exception queue in under 30 minutes",
                              "Delegate low-risk approvals to senior tellers"]}),
        json.dumps([]), human,
        "Revised after synthetic stakeholder input: adds delegation goal.",
    ))
    persona_v2_row = cur.fetchone()[0]
    cur.execute("SELECT approve_artifact(%s)", (persona_v2_row,))

    cur.execute("SELECT status FROM artifacts WHERE row_id = %s", (persona_v1_row,))
    check(cur.fetchone()[0] == "superseded", "approval action transactionally flipped persona v1 to superseded")
    cur.execute("SELECT count(*) FROM artifacts WHERE lineage_id = %s AND status = 'approved'",
                (persona_lineage,))
    check(cur.fetchone()[0] == 1, "at most one approved version per lineage")

    cur.execute("SELECT is_stale, stale_dependencies FROM artifact_staleness WHERE row_id = %s",
                (story_row,))
    is_stale, detail = cur.fetchone()
    check(is_stale is True, "staleness view: story became stale when persona v2 was approved")
    check(detail and detail[0]["pinned_version"] == 1 and detail[0]["latest_approved_version"] == 2,
          "staleness detail reports pinned v1 vs latest approved v2")

    print("\n-- Contract enforcement (writes that must be rejected) --")
    expect_rejected(cur, "null design_system_id rejected", INSERT_SQL, (
        uuid.uuid4(), 1, None, None, None, None, "persona",
        json.dumps({}), json.dumps([]), human, "probe"))
    expect_rejected(cur, "invalid created_by actor_type rejected", INSERT_SQL, (
        uuid.uuid4(), 1, None, SYNTH_DESIGN_SYSTEM_ID, None, None, "persona",
        json.dumps({}), json.dumps([]), json.dumps({"actor_type": "robot", "actor_id": "x"}), "probe"))
    expect_rejected(cur, "unpinned depends_on entry rejected", INSERT_SQL, (
        uuid.uuid4(), 1, None, SYNTH_DESIGN_SYSTEM_ID, None, None, "user_story",
        json.dumps({}), json.dumps([{"lineage_id": str(persona_lineage)}]), human, "probe"))
    expect_rejected(cur, "depends_on pointing at a nonexistent version rejected", INSERT_SQL, (
        uuid.uuid4(), 1, None, SYNTH_DESIGN_SYSTEM_ID, None, None, "user_story",
        json.dumps({}), json.dumps([{"lineage_id": str(persona_lineage), "version": 99}]), human, "probe"))
    expect_rejected(cur, "version 2 with null parent_version_id rejected", INSERT_SQL, (
        uuid.uuid4(), 2, None, SYNTH_DESIGN_SYSTEM_ID, None, None, "persona",
        json.dumps({}), json.dumps([]), human, "probe"))
    expect_rejected(cur, "fork without a brand_id rejected", INSERT_SQL, (
        uuid.uuid4(), 1, None, SYNTH_DESIGN_SYSTEM_ID, None, persona_lineage, "component",
        json.dumps({}), json.dumps([]), human, "probe"))
    expect_rejected(cur, "in-place content edit rejected (rows are immutable)",
                    "UPDATE artifacts SET content = %s WHERE row_id = %s",
                    (json.dumps({"tampered": True}), story_row))
    expect_rejected(cur, "row deletion rejected",
                    "DELETE FROM artifacts WHERE row_id = %s", (story_row,))
    expect_rejected(cur, "manual status='superseded' rejected (approval action only)",
                    "UPDATE artifacts SET status = 'superseded' WHERE row_id = %s", (story_row,))
    expect_rejected(cur, "manual status='approved' rejected (approval action only)",
                    "UPDATE artifacts SET status = 'approved' WHERE lineage_id = %s AND version = 1",
                    (persona_lineage,))

    if keep:
        conn.commit()
        print("\nDemo chain committed (--keep).")
    else:
        conn.rollback()
        print("\nTransaction rolled back; database left untouched.")
    conn.close()

    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed.")
    if failed:
        for label in failed:
            print(f"  FAILED: {label}")
        return False
    print("Phase 0 exit criteria satisfied.")
    return True


if __name__ == "__main__":
    ok = run(keep="--keep" in sys.argv)
    sys.exit(0 if ok else 1)
