"""run_diff_analysis — Phase 4's core differentiator (roadmap Phase 4).

Given a staged change (a draft new version of an existing approved lineage),
find everything downstream before the change is approved: the recursive
`depends_on` walk for direct and transitive dependents, edge-case artifacts
first-class in the walk (cases tied to removed flow nodes surface as
orphaned, never silently), and §5.4 brand-fork semantics (a shared-artifact
change flags dependent forks for review rather than auto-propagating).

Deliberately NOT an LLM call: the impact set is computed from the store
(recursive CTE + structural diff), so the same staged change always yields
the same blast radius. The LLM plans when to run the analysis; the store
decides what is affected.

The blast-radius heuristic decides whether the run may proceed on its own:
small and unambiguous (every impacted artifact mechanically re-resolvable,
impact set under the threshold) auto-resolves; anything ambiguous — orphaned
edge cases, brand forks, or a large impact set — requires ONE consolidated
human review (batch, don't drip), which the session engine enforces by
parking the session (`parked_on_review`) until a decision message arrives.
"""
from typing import Any, Dict, Optional

import psycopg2.extras
from pydantic import BaseModel, Field

from app.core.config import settings
from app.db import artifacts as store
from app.db.database import get_connection
from app.db.impact import (
    diff_flow,
    diff_generic,
    json_ready,
    orphaned_edge_cases,
    walk_dependents,
)
from app.tools.base import ToolContext, UXArtifactType, UXTool, pin


class RunDiffAnalysisInput(BaseModel):
    change_description: str = Field(
        ..., description="What is changing and why, e.g. 'cut the registration flow from 8 screens to 5'."
    )
    staged_row_id: Optional[str] = Field(
        None,
        description="row_id of the staged draft (the proposed new version of "
                    "an existing lineage), e.g. produced earlier in THIS run "
                    "by a revision. Leave empty to auto-detect the most "
                    "recent staged draft in the store.",
    )


class RunDiffAnalysisTool(UXTool):
    name = "run_diff_analysis"
    description = (
        "Analyzes the blast radius of a staged change: diffs the draft "
        "against the approved version, recursively walks depends_on for "
        "every downstream artifact (transitive included), surfaces edge "
        "cases orphaned by removed flow nodes, and flags brand forks for "
        "review (§5.4). Decides whether the change can auto-resolve or "
        "needs one consolidated human review."
    )
    preconditions = (
        "Use whenever a request implies CHANGING existing approved state "
        "(cut/reduce/modify/redesign/remove something that already exists) — "
        "after the change has been staged as a draft new version of the "
        "existing lineage. Never approve or propagate a change to existing "
        "state without running this first."
    )
    postconditions = (
        "Do not use for brand-new artifacts with no approved predecessor. "
        "Produces one impact_analysis artifact (draft) with the full impact "
        "set and classification; if it requires human review, the run will "
        "pause for one consolidated decision."
    )
    input_schema = RunDiffAnalysisInput

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)

        staged = self._resolve_staged_row(validated.staged_row_id, ctx)
        predecessor = self._approved_predecessor(staged)

        # Structural diff: what the staged version changes.
        if staged["type"] == "user_flow":
            diff = diff_flow(predecessor["content"], staged["content"])
            removed_nodes = set(diff["removed_nodes"])
        else:
            diff = diff_generic(predecessor["content"], staged["content"])
            removed_nodes = set()

        # The recursive walk: everything downstream of the changed lineage.
        impacted_rows = walk_dependents(ctx.design_system_id, staged["lineage_id"])

        auto_resolved, needs_review = [], []
        for row in impacted_rows:
            entry = {
                "row_id": str(row["row_id"]),
                "lineage_id": str(row["lineage_id"]),
                "version": row["version"],
                "type": row["type"],
                "status": row["status"],
                "brand_id": str(row["brand_id"]) if row["brand_id"] else None,
                "depth": row["depth"],
                "relation": "direct" if row["depth"] == 1 else "transitive",
            }
            if row["forked_from"] == staged["lineage_id"]:
                entry["review_reason"] = (
                    "brand fork of the changed lineage — the brand diverged "
                    "deliberately, so the shared change is flagged for review, "
                    "never auto-propagated (§5.4)"
                )
                needs_review.append(entry)
                continue
            if row["type"] == UXArtifactType.EDGE_CASE.value and removed_nodes:
                orphans = orphaned_edge_cases(row["content"], removed_nodes)
                if orphans:
                    entry["orphaned_cases"] = orphans
                    entry["review_reason"] = (
                        f"{len(orphans)} edge case(s) reference flow nodes the "
                        "change removes — they need re-authoring or retiring, "
                        "a human call"
                    )
                    needs_review.append(entry)
                    continue
            entry["auto_action"] = (
                f"re-evaluate against {staged['type']} "
                f"v{staged['version']} once approved (dependency is "
                f"structurally unaffected by the diff)"
            )
            auto_resolved.append(entry)

        threshold = settings.DIFF_REVIEW_IMPACT_THRESHOLD
        large = len(impacted_rows) > threshold
        requires_review = bool(needs_review) or large
        if large and not needs_review:
            review_note = (
                f"impact set of {len(impacted_rows)} exceeds the "
                f"auto-resolve threshold ({threshold}) — large blast radius "
                "needs a human look even though each item is mechanically resolvable"
            )
        elif needs_review:
            review_note = (
                f"{len(needs_review)} artifact(s) need a human decision; "
                f"{len(auto_resolved)} can update automatically"
            )
        else:
            review_note = (
                f"all {len(auto_resolved)} impacted artifact(s) are "
                "mechanically re-resolvable — change auto-resolves"
            )

        content = {
            "change_description": validated.change_description,
            "staged_change": {
                "row_id": str(staged["row_id"]),
                "lineage_id": str(staged["lineage_id"]),
                "type": staged["type"],
                "from_version": predecessor["version"],
                "to_version": staged["version"],
            },
            "diff": json_ready(diff),
            "impact_summary": {
                "total_impacted": len(impacted_rows),
                "direct": sum(1 for r in impacted_rows if r["depth"] == 1),
                "transitive": sum(1 for r in impacted_rows if r["depth"] > 1),
                "review_threshold": threshold,
            },
            "auto_resolved": auto_resolved,
            "needs_review": needs_review,
            "requires_human_review": requires_review,
            "review_note": review_note,
        }

        reasoning = (
            f"Diff analysis for '{validated.change_description}': staged "
            f"{staged['type']} v{staged['version']} vs approved "
            f"v{predecessor['version']}. Recursive depends_on walk found "
            f"{len(impacted_rows)} downstream artifact(s) "
            f"({content['impact_summary']['direct']} direct, "
            f"{content['impact_summary']['transitive']} transitive). "
            f"{review_note}. All examined versions pinned in depends_on."
        )

        return store.insert_artifact(
            design_system_id=ctx.design_system_id,
            brand_id=ctx.brand_id,
            type=UXArtifactType.IMPACT_ANALYSIS.value,
            content=content,
            # The analysis pins exactly what it looked at: the staged draft,
            # the approved baseline, and every impacted row — so the analysis
            # itself goes stale if any of them moves on.
            depends_on=pin([staged, predecessor] + impacted_rows),
            created_by={"actor_type": "tool", "actor_id": self.name},
            reasoning=reasoning,
        )

    @staticmethod
    def _resolve_staged_row(staged_row_id: Optional[str], ctx: ToolContext) -> dict:
        if staged_row_id:
            row = store.get_rows([staged_row_id])[0]
            if row["status"] not in ("draft", "in_review"):
                raise ValueError(
                    f"staged row {staged_row_id} has status "
                    f"'{row['status']}' — diff analysis takes a staged draft, "
                    "not an already-decided version"
                )
            return row
        # Auto-detect: the newest draft that revises an approved lineage.
        with get_connection() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    f"""
                    SELECT {store.COLUMNS} FROM artifacts d
                    WHERE d.design_system_id = %s
                      AND (d.brand_id IS NULL OR d.brand_id = %s)
                      AND d.status IN ('draft', 'in_review')
                      AND EXISTS (
                          SELECT 1 FROM artifacts p
                          WHERE p.lineage_id = d.lineage_id
                            AND p.status = 'approved'
                            AND p.version < d.version
                      )
                    ORDER BY d.created_at DESC LIMIT 1
                    """,
                    (ctx.design_system_id, ctx.brand_id),
                )
                row = cur.fetchone()
        if row is None:
            raise ValueError(
                "no staged change found: there is no draft that revises an "
                "approved lineage. Stage the change first (read the current "
                "version, then stage_artifact with its lineage_id), then "
                "run diff analysis."
            )
        return dict(row)

    @staticmethod
    def _approved_predecessor(staged: dict) -> dict:
        with get_connection() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    f"SELECT {store.COLUMNS} FROM artifacts "
                    "WHERE lineage_id = %s AND status = 'approved' "
                    "AND version < %s",
                    (staged["lineage_id"], staged["version"]),
                )
                row = cur.fetchone()
        if row is None:
            raise ValueError(
                f"lineage {staged['lineage_id']} has no approved version "
                f"below v{staged['version']} — diff analysis applies to "
                "changes of existing approved state, not brand-new work"
            )
        return dict(row)
