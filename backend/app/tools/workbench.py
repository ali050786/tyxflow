"""Workbench READ tools (Roadmap Phase B, slice B1 — Architecture §6.1).

The first cut of the workbench: the model can now look around the store —
search the index, read specific rows, pull the design-system brief, walk the
impact graph, check staleness, and diff a staged change — instead of relying
on whatever context a monolithic generator pre-dumped. Every tool here is a
thin adapter over existing code (`db/artifacts.py`, `db/impact.py`,
`html_render.build_design_system_brief`, the diff engine's resolvers): no new
store logic, no writes (`writes_artifact = False`), fully deterministic — no
LLM calls inside.

The single write tool (`stage_artifact`) is slice B2, not here.
"""
from typing import Any, Dict, List, Optional

import psycopg2.extras
from pydantic import BaseModel, Field

from app.db import artifacts as store
from app.db.database import get_connection
from app.db.impact import (
    diff_flow,
    diff_generic,
    json_ready,
    orphaned_edge_cases,
    walk_dependents,
)
from app.tools.base import ToolContext, UXArtifactType, UXTool
from app.tools.html_render import build_design_system_brief
from app.tools.run_diff_analysis import RunDiffAnalysisTool

# Result-size guard: index listings are capped so a broad search can't blow
# the context budget — the model narrows with filters or reads specific rows.
SEARCH_LIMIT = 50


def _display_name(content: dict) -> str:
    """Best-effort human name for an index entry — content shapes vary by
    artifact type (persona/flow have `name`, story/edge-case sets have
    `feature`, impact analyses have `change_description`)."""
    for key in ("name", "title", "feature", "screen_name", "page_name",
                "change_description"):
        value = content.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _index_entry(row: dict) -> dict:
    """The index projection (§6.1): id, type, name, status — NEVER content."""
    return {
        "row_id": str(row["row_id"]),
        "lineage_id": str(row["lineage_id"]),
        "version": row["version"],
        "type": row["type"],
        "name": _display_name(row.get("content") or {}),
        "status": row["status"],
        "brand_scope": "shared" if row.get("brand_id") is None else "brand-specific",
    }


def _staleness_flags(row_ids: List[str]) -> Dict[str, bool]:
    """One query against the existing artifact_staleness view for a batch of
    rows (the view is the §5.3 source of truth; no flags are stored)."""
    if not row_ids:
        return {}
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT row_id, is_stale FROM artifact_staleness "
                "WHERE row_id = ANY(%s::uuid[])",
                ([str(r) for r in row_ids],),
            )
            return {str(r["row_id"]): r["is_stale"] for r in cur.fetchall()}


# ---------------------------------------------------------------------------
# search_artifacts
# ---------------------------------------------------------------------------

class SearchArtifactsInput(BaseModel):
    query: str = Field(
        ...,
        description="Case-insensitive substring matched against each "
                    "artifact's name and type. Pass an empty string to list "
                    "everything (subject to the filters).",
    )
    type: Optional[str] = Field(
        None, description="Filter to one artifact type, e.g. 'persona', "
                          "'user_flow', 'edge_case'.")
    status: Optional[str] = Field(
        None, description="Filter to one status: draft, in_review, approved, "
                          "superseded, or rejected.")


class SearchArtifactsTool(UXTool):
    name = "search_artifacts"
    description = (
        "Searches the project's artifact store and returns INDEX entries "
        "only — row_id, lineage_id, version, type, name, status, and a "
        "staleness flag. Never returns artifact content; follow up with "
        "read_artifact for the rows you actually need."
    )
    preconditions = (
        "Use to discover what already exists before generating or revising "
        "anything, or to find the row/lineage ids other tools take."
    )
    postconditions = (
        "Read-only; writes nothing. Results are capped at "
        f"{SEARCH_LIMIT} entries — narrow with query/type/status if truncated."
    )
    input_schema = SearchArtifactsInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        rows = store.list_artifacts(
            ctx.design_system_id,
            statuses=[validated.status] if validated.status else None,
        )
        query = validated.query.strip().lower()
        matches = [
            r for r in rows
            if (validated.type is None or r["type"] == validated.type)
            and (not query
                 or query in _display_name(r.get("content") or {}).lower()
                 or query in r["type"].lower())
        ]
        truncated = len(matches) > SEARCH_LIMIT
        matches = matches[:SEARCH_LIMIT]
        stale = _staleness_flags([r["row_id"] for r in matches])
        entries = []
        for r in matches:
            entry = _index_entry(r)
            entry["is_stale"] = stale.get(str(r["row_id"]), False)
            entries.append(entry)
        return {"total": len(entries), "truncated": truncated,
                "artifacts": entries}


# ---------------------------------------------------------------------------
# read_artifact
# ---------------------------------------------------------------------------

class ReadArtifactInput(BaseModel):
    artifact_id: str = Field(
        ...,
        description="A row_id (reads that exact row) or a lineage_id (reads "
                    "the lineage's latest version, or the version given).",
    )
    version: Optional[int] = Field(
        None,
        description="With a lineage_id: the specific version to read. "
                    "Omit for the latest.",
    )


class ReadArtifactTool(UXTool):
    name = "read_artifact"
    description = (
        "Reads the FULL content of one artifact row — by row_id, or by "
        "lineage_id (latest version, or a specific one). Includes content, "
        "depends_on pins, reasoning, and status."
    )
    preconditions = (
        "Use after search_artifacts to load the specific rows the current "
        "task actually needs — read what you build on."
    )
    postconditions = (
        "Read-only; writes nothing. Full content can be large — read "
        "selectively, not the whole store."
    )
    input_schema = ReadArtifactInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        row = None
        if validated.version is None:
            row = store.get_row(validated.artifact_id)
        if row is None:
            row = self._by_lineage(validated.artifact_id, validated.version)
        if row is None:
            raise ValueError(
                f"no artifact found for id {validated.artifact_id}"
                + (f" version {validated.version}"
                   if validated.version is not None else "")
                + " — it is neither a row_id nor a known lineage_id"
            )
        result = json_ready({k: v for k, v in row.items()
                             if k != "rendered_html"})
        result["created_at"] = str(row["created_at"])
        return {"artifact": result}

    @staticmethod
    def _by_lineage(lineage_id: str, version: Optional[int]) -> Optional[dict]:
        query = (f"SELECT {store.COLUMNS} FROM artifacts "
                 "WHERE lineage_id = %s")
        params: list = [lineage_id]
        if version is not None:
            query += " AND version = %s"
            params.append(version)
        query += " ORDER BY version DESC LIMIT 1"
        with get_connection() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(query, params)
                row = cur.fetchone()
                return dict(row) if row else None


# ---------------------------------------------------------------------------
# get_design_system_brief
# ---------------------------------------------------------------------------

class GetDesignSystemBriefInput(BaseModel):
    brand_id: Optional[str] = Field(
        None,
        description="Brand UUID to scope the brief to. Omit to use the "
                    "session's brand scope.",
    )


class GetDesignSystemBriefTool(UXTool):
    name = "get_design_system_brief"
    description = (
        "Returns the compact design-system brief: the resolved design tokens "
        "(as CSS variables) and the approved component names to compose from "
        "— the same brief the HTML renderers use, built from the project's "
        "approved token_set and component artifacts."
    )
    preconditions = (
        "Use when work must stay consistent with the project's visual "
        "identity — before reasoning about screens, wireframes, or renders."
    )
    postconditions = (
        "Read-only; writes nothing. Degrades to sensible defaults (and says "
        "so) when the project has no approved design system yet."
    )
    input_schema = GetDesignSystemBriefInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        rows = store.latest_approved(
            ctx.design_system_id,
            validated.brand_id or ctx.brand_id,
            types=[UXArtifactType.COMPONENT.value,
                   UXArtifactType.TOKEN_SET.value],
        )
        component_rows = [r for r in rows if r["type"] == "component"]
        token_set_rows = [r for r in rows if r["type"] == "token_set"]
        return {
            "brief": build_design_system_brief(component_rows, token_set_rows),
            "source_rows": [_index_entry(r) for r in rows],
        }


# ---------------------------------------------------------------------------
# walk_impact
# ---------------------------------------------------------------------------

class WalkImpactInput(BaseModel):
    lineage_id: str = Field(
        ..., description="The lineage whose downstream dependents to walk.")


class WalkImpactTool(UXTool):
    name = "walk_impact"
    description = (
        "Walks the dependency graph downstream of a lineage: every current "
        "artifact that pins it (or forks from it), direct and transitive, "
        "with each dependent's depth. Index entries only — no content."
    )
    preconditions = (
        "Use before proposing a change to existing state, to see what a "
        "change to this lineage would touch."
    )
    postconditions = (
        "Read-only; writes nothing. For the full blast-radius classification "
        "of a specific staged change, use run_diff instead."
    )
    input_schema = WalkImpactInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        impacted = walk_dependents(ctx.design_system_id, validated.lineage_id)
        dependents = []
        for row in impacted:
            entry = _index_entry(row)
            entry["depth"] = row["depth"]
            entry["relation"] = "direct" if row["depth"] == 1 else "transitive"
            dependents.append(entry)
        return {"lineage_id": validated.lineage_id,
                "total": len(dependents), "dependents": dependents}


# ---------------------------------------------------------------------------
# get_staleness
# ---------------------------------------------------------------------------

class GetStalenessInput(BaseModel):
    row_id: str = Field(..., description="The artifact row to check.")


class GetStalenessTool(UXTool):
    name = "get_staleness"
    description = (
        "Checks whether one artifact row is stale — i.e. whether any of its "
        "pinned depends_on entries has a newer approved version — and lists "
        "each stale dependency (pinned vs latest approved version)."
    )
    preconditions = (
        "Use when deciding whether an artifact can be trusted as-is or "
        "needs re-grounding against its updated dependencies."
    )
    postconditions = "Read-only; writes nothing. Staleness is computed live, never stored."
    input_schema = GetStalenessInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        row = store.staleness(validated.row_id)
        if row is None:
            raise ValueError(f"artifact row {validated.row_id} not found")
        return {"staleness": json_ready(row)}


# ---------------------------------------------------------------------------
# run_diff
# ---------------------------------------------------------------------------

class RunDiffInput(BaseModel):
    staged_row_id: str = Field(
        ...,
        description="row_id of the staged draft (the proposed new version of "
                    "an existing approved lineage) to diff.",
    )


class RunDiffTool(UXTool):
    name = "run_diff"
    description = (
        "Read-only diff of a staged change: compares the staged draft "
        "against its approved predecessor (structural diff for flows, "
        "key-level otherwise), walks every downstream dependent, and "
        "surfaces edge cases orphaned by removed flow nodes. Returns the "
        "result directly — writes no impact_analysis artifact and never "
        "pauses the session."
    )
    preconditions = (
        "Use to inspect what a staged change alters and touches while still "
        "working on it."
    )
    postconditions = (
        "Read-only; writes nothing. The formal blast-radius gate before a "
        "change is applied is still run_diff_analysis — this tool never "
        "substitutes for it."
    )
    input_schema = RunDiffInput
    writes_artifact = False

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)
        # Same resolution rules as the diff engine (staged draft only,
        # approved predecessor required) — reused, not reimplemented.
        staged = RunDiffAnalysisTool._resolve_staged_row(
            validated.staged_row_id, ctx)
        predecessor = RunDiffAnalysisTool._approved_predecessor(staged)

        if staged["type"] == "user_flow":
            diff = diff_flow(predecessor["content"], staged["content"])
            removed_nodes = set(diff["removed_nodes"])
        else:
            diff = diff_generic(predecessor["content"], staged["content"])
            removed_nodes = set()

        impacted = walk_dependents(ctx.design_system_id, staged["lineage_id"])
        dependents = []
        for row in impacted:
            entry = _index_entry(row)
            entry["depth"] = row["depth"]
            entry["relation"] = "direct" if row["depth"] == 1 else "transitive"
            if row["type"] == UXArtifactType.EDGE_CASE.value and removed_nodes:
                orphans = orphaned_edge_cases(row["content"], removed_nodes)
                if orphans:
                    entry["orphaned_cases"] = orphans
            dependents.append(entry)

        return {
            "staged_change": {
                "row_id": str(staged["row_id"]),
                "lineage_id": str(staged["lineage_id"]),
                "type": staged["type"],
                "from_version": predecessor["version"],
                "to_version": staged["version"],
            },
            "diff": json_ready(diff),
            "impacted": {"total": len(dependents), "dependents": dependents},
        }


# Registered by the loop alongside the seven generator tools (slice B1).
WORKBENCH_READ_TOOLS: List[UXTool] = [
    SearchArtifactsTool(),
    ReadArtifactTool(),
    GetDesignSystemBriefTool(),
    WalkImpactTool(),
    GetStalenessTool(),
    RunDiffTool(),
]
