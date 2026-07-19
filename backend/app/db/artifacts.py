"""Repository over the Phase 0 artifact store (Technical Document §5).

Thin, deliberately: the schema contract (immutability, one-approved-per-
lineage, pinned depends_on, transactional supersede flip) is enforced by the
database itself. This module only composes the allowed operations — insert a
new version row, read latest-approved context, call approve_artifact().
"""
import json
import uuid

import psycopg2.extras

from app.db.database import get_connection

COLUMNS = (
    "row_id, lineage_id, version, parent_version_id, design_system_id, "
    "brand_id, forked_from, type, status, content, depends_on, created_by, "
    "created_at, reasoning, rendered_html"
)


def insert_artifact(
    *,
    design_system_id,
    type: str,
    content: dict,
    created_by: dict,
    reasoning: str,
    depends_on: list[dict] | None = None,
    brand_id=None,
    forked_from=None,
    lineage_id=None,
    rendered_html: str | None = None,
) -> dict:
    """Insert one artifact row as `draft`.

    No lineage_id → a new lineage at version 1. With lineage_id → the next
    version of that lineage, parented on its latest row (rule §5.2.1).

    `rendered_html` is the model-authored render written atomically alongside
    `content` for persona/user_story/wireframe (requirement: ai-crafted-html-
    rendering §1.3) — the rows are immutable, so the render must exist before
    the row does; there is no render-later path. NULL for every other type.
    """
    depends_on = depends_on or []
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if lineage_id is None:
                lineage_id, version, parent_version_id = uuid.uuid4(), 1, None
            else:
                cur.execute(
                    "SELECT row_id, version FROM artifacts "
                    "WHERE lineage_id = %s ORDER BY version DESC LIMIT 1",
                    (lineage_id,),
                )
                latest = cur.fetchone()
                if latest is None:
                    raise ValueError(f"lineage {lineage_id} does not exist")
                version = latest["version"] + 1
                parent_version_id = latest["row_id"]

            cur.execute(
                f"""
                INSERT INTO artifacts
                    (lineage_id, version, parent_version_id, design_system_id,
                     brand_id, forked_from, type, status, content, depends_on,
                     created_by, reasoning, rendered_html)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s, %s, %s, %s)
                RETURNING {COLUMNS}
                """,
                (
                    lineage_id, version, parent_version_id, design_system_id,
                    brand_id, forked_from, type,
                    json.dumps(content), json.dumps(depends_on),
                    json.dumps(created_by), reasoning, rendered_html,
                ),
            )
            return dict(cur.fetchone())


def latest_approved(design_system_id, brand_id=None, types: list[str] | None = None) -> list[dict]:
    """Latest-approved context for a brand: shared artifacts (brand_id null)
    plus that brand's own. 0-or-1 approved per lineage is guaranteed by the
    schema, so no dedup is needed (§5.2.3)."""
    query = (
        f"SELECT {COLUMNS} FROM artifacts "
        "WHERE design_system_id = %s AND status = 'approved' "
        "AND (brand_id IS NULL OR brand_id = %s)"
    )
    params: list = [design_system_id, brand_id]
    if types:
        query += " AND type = ANY(%s)"
        params.append(types)
    query += " ORDER BY type, created_at"
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(r) for r in cur.fetchall()]


def list_artifacts(design_system_id, statuses: list[str] | None = None,
                   limit: int = 500) -> list[dict]:
    """All rows for a design system (every brand — the workspace shows the
    whole artifact tree), newest first. Optional status filter."""
    query = f"SELECT {COLUMNS} FROM artifacts WHERE design_system_id = %s"
    params: list = [design_system_id]
    if statuses:
        query += " AND status = ANY(%s)"
        params.append(statuses)
    query += " ORDER BY created_at DESC LIMIT %s"
    params.append(limit)
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(r) for r in cur.fetchall()]


def get_rows(row_ids: list) -> list[dict]:
    """Fetch specific rows by row_id, any status — the §5.2.3 escape hatch
    ("unless a request explicitly targets a draft"), used when the planner
    passes drafts produced earlier in the same run to a later tool. Raises
    if any id is unknown, preserves the caller's order."""
    if not row_ids:
        return []
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {COLUMNS} FROM artifacts WHERE row_id = ANY(%s::uuid[])",
                ([str(r) for r in row_ids],),
            )
            found = {str(r["row_id"]): dict(r) for r in cur.fetchall()}
    missing = [str(r) for r in row_ids if str(r) not in found]
    if missing:
        raise ValueError(f"artifact rows not found: {missing}")
    return [found[str(r)] for r in row_ids]


def staleness(row_id) -> dict | None:
    """One row from the artifact_staleness view (§5.3): is_stale plus the
    pinned-vs-latest-approved detail per stale dependency."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM artifact_staleness WHERE row_id = %s", (row_id,)
            )
            row = cur.fetchone()
            return dict(row) if row else None


def get_row(row_id) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(f"SELECT {COLUMNS} FROM artifacts WHERE row_id = %s", (row_id,))
            row = cur.fetchone()
            return dict(row) if row else None


def reject(row_id) -> dict:
    """Flip a draft/in_review row to rejected (terminal). Allowed as a plain
    status transition by the immutability trigger — unlike approved/
    superseded, which only approve_artifact() may set."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"UPDATE artifacts SET status = 'rejected' WHERE row_id = %s "
                f"RETURNING {COLUMNS}",
                (row_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"artifact {row_id} not found")
            return dict(row)


def approve(row_id) -> dict:
    """The transactional approval action (§5.2.2): flips the current approved
    version (if any) to superseded in the same transaction, via the SQL
    function that is the only path allowed to set those statuses."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT approve_artifact(%s)", (row_id,))
            cur.execute(f"SELECT {COLUMNS} FROM artifacts WHERE row_id = %s", (row_id,))
            return dict(cur.fetchone())
