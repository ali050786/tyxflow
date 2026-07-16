"""The dependency impact walk — the query core of Phase 4's diff engine.

Staleness (§5.3) answers "which artifacts became stale after an approval?".
The impact walk answers the *prospective* form of the same question: given a
staged change to one lineage, which artifacts WOULD become stale if it were
approved — including transitive effects, discovered by recursively following
`depends_on` backwards (dependents of dependents), plus §5.4 brand forks via
`forked_from`.

The walk runs over the "current body of work": for each lineage, its approved
row if one exists, else its latest draft/in-review row. Superseded and
rejected rows are history, not impact surface.
"""
import uuid

import psycopg2.extras

from app.db.database import get_connection

# One recursive CTE, not N+1 queries — the reason the artifact store is
# relational (Technical Document §6). The cycle guard is the lineage path.
IMPACT_WALK_SQL = """
WITH RECURSIVE current_rows AS (
    SELECT DISTINCT ON (lineage_id) *
    FROM artifacts
    WHERE design_system_id = %(design_system_id)s
      AND status IN ('approved', 'draft', 'in_review')
    ORDER BY lineage_id, (status = 'approved') DESC, version DESC
),
impact AS (
    SELECT cr.row_id, cr.lineage_id, 1 AS depth,
           ARRAY[%(changed_lineage_id)s::uuid, cr.lineage_id] AS path
    FROM current_rows cr
    WHERE cr.lineage_id <> %(changed_lineage_id)s
      AND (
        cr.depends_on @> jsonb_build_array(
            jsonb_build_object('lineage_id', %(changed_lineage_id)s::text))
        OR cr.forked_from = %(changed_lineage_id)s::uuid
      )
    UNION ALL
    SELECT cr.row_id, cr.lineage_id, i.depth + 1, i.path || cr.lineage_id
    FROM current_rows cr
    JOIN impact i ON (
        cr.depends_on @> jsonb_build_array(
            jsonb_build_object('lineage_id', i.lineage_id::text))
        OR cr.forked_from = i.lineage_id
    )
    WHERE cr.lineage_id <> ALL (i.path)
)
SELECT a.row_id, a.lineage_id, a.version, a.brand_id, a.forked_from,
       a.type, a.status, a.content, a.depends_on,
       MIN(i.depth) AS depth
FROM impact i
JOIN artifacts a ON a.row_id = i.row_id
GROUP BY a.row_id
ORDER BY MIN(i.depth), a.type, a.created_at
"""


def walk_dependents(design_system_id, changed_lineage_id) -> list[dict]:
    """Every current artifact downstream of `changed_lineage_id`, direct and
    transitive, each with its minimum dependency depth (1 = pins the changed
    lineage or forks it directly)."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(IMPACT_WALK_SQL, {
                "design_system_id": design_system_id,
                "changed_lineage_id": changed_lineage_id,
            })
            return [dict(r) for r in cur.fetchall()]


def diff_flow(old: dict, new: dict) -> dict:
    """Structural diff of two user_flow graphs (§2: JSON-first so the impact
    engine compares structures, not screenshots)."""
    old_nodes = {n["id"] for n in old.get("nodes", [])}
    new_nodes = {n["id"] for n in new.get("nodes", [])}
    edge_key = lambda e: (e.get("from"), e.get("to"))  # noqa: E731
    old_edges = {edge_key(e) for e in old.get("edges", [])}
    new_edges = {edge_key(e) for e in new.get("edges", [])}
    return {
        "removed_nodes": sorted(old_nodes - new_nodes),
        "added_nodes": sorted(new_nodes - old_nodes),
        "removed_edges": sorted(f"{a}->{b}" for a, b in old_edges - new_edges),
        "added_edges": sorted(f"{a}->{b}" for a, b in new_edges - old_edges),
        "node_count": {"before": len(old_nodes), "after": len(new_nodes)},
    }


def diff_generic(old: dict, new: dict) -> dict:
    """Key-level diff for non-flow content: which top-level fields were
    added, removed, or changed."""
    old_keys, new_keys = set(old), set(new)
    return {
        "removed_fields": sorted(old_keys - new_keys),
        "added_fields": sorted(new_keys - old_keys),
        "changed_fields": sorted(
            k for k in old_keys & new_keys if old[k] != new[k]
        ),
    }


def orphaned_edge_cases(edge_case_content: dict, removed_nodes: set) -> list[dict]:
    """Edge cases tied to flow nodes the staged change removes — exactly the
    silently-shipped bug class the roadmap calls out. Each orphan reports
    which of its nodes vanished."""
    orphans = []
    for case in edge_case_content.get("edge_cases", []):
        gone = sorted(set(case.get("affected_flow_nodes", [])) & removed_nodes)
        if gone:
            orphans.append({
                "case_id": case.get("id"),
                "title": case.get("title"),
                "category": case.get("category"),
                "orphaned_nodes": gone,
            })
    return orphans


def json_ready(value):
    """UUIDs → str, recursively, so walk results embed cleanly in JSONB."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: json_ready(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_ready(v) for v in value]
    return value
