"""stage_artifact — the workbench's single write tool (Roadmap Phase B,
slice B2 — Architecture §6.1).

The write half of the workbench: the model reads what exists (B1's read
tools), crafts content itself, and stages it here as one immutable draft row
— exactly the row a generator would write, but produced by a conversation
with the store instead of a monolithic one-shot. Three contracts make it
safe:

1. **Validators as a feedback loop.** The same per-type validators the
   generators enforce run here; a failure raises, the loop returns it as the
   tool result, and the model fixes and retries — iteration instead of a
   hard stop. (The validator functions still live in their generator modules
   and are imported; each physically relocates when its generator retires in
   B5 — additive first.)

2. **The depends_on honesty check.** Every pinned {lineage_id, version} must
   have actually been put in front of the model THIS session: read via
   read_artifact, cited as a get_design_system_brief source row, or staged
   by an earlier call this session. Computed mechanically from the session's
   event log — the model cannot pin what it never saw.

3. **Idempotency.** The harness stamps every call with an idempotency key
   (the transcript identity of the tool call: session id + tool_call id,
   stored inside the created_by JSONB — no schema change). A crash-replayed
   staging call finds the row it already wrote and re-observes it instead of
   inserting a twin — required because v2 workers are disposable (§9).
"""
from typing import Any, Dict, List, Optional

import psycopg2.extras
from pydantic import BaseModel, Field

from app.db import artifacts as store
from app.db import control
from app.db.database import get_connection
from app.tools.base import ToolContext, UXArtifactType, UXTool
from app.tools.generate_edge_cases import validate_edge_cases
from app.tools.generate_ia import validate_ia
from app.tools.generate_persona import validate_persona
from app.tools.generate_user_flow import validate_flow
from app.tools.generate_user_stories import validate_stories
from app.tools.generate_wireframe import GenerateWireframeTool, validate_wireframe


class DependsOnPin(BaseModel):
    lineage_id: str = Field(..., description="lineage_id of the row this artifact builds on")
    version: int = Field(..., description="the exact version that was read")


class StageArtifactInput(BaseModel):
    type: str = Field(
        ..., description="Artifact type to stage, e.g. 'persona', "
                         "'user_story', 'user_flow', 'ia_decision', "
                         "'edge_case', 'wireframe'.")
    content: Dict[str, Any] = Field(
        ..., description="The complete artifact content, in the same JSON "
                         "shape the store already holds for this type.")
    depends_on: List[DependsOnPin] = Field(
        default_factory=list,
        description="Version-pinned rows this artifact was actually built "
                    "from. Every pin MUST be a row you read this session "
                    "(read_artifact / get_design_system_brief) or staged "
                    "earlier this session — pinning unread rows is rejected.")
    lineage_id: Optional[str] = Field(
        None,
        description="To stage a new version of an EXISTING lineage (a "
                    "revision), its lineage_id. Omit to start a new lineage "
                    "at version 1.")
    reasoning: str = Field(
        ..., description="Why this artifact is shaped the way it is — the "
                         "audit-trail entry stored on the row.")


# Per-type validators (Expert-Tool Pattern §2.4), the same functions the
# generators run. Context-hungry ones (edge_case, wireframe) are wrapped in
# execute() where the pinned rows / approved components are at hand.
_SIMPLE_VALIDATORS = {
    UXArtifactType.PERSONA.value: validate_persona,
    UXArtifactType.USER_STORY.value: validate_stories,
    UXArtifactType.USER_FLOW.value: validate_flow,
    UXArtifactType.IA_DECISION.value: validate_ia,
}

_VALID_TYPES = {t.value for t in UXArtifactType}


def _session_read_pins(session_id) -> set:
    """The (lineage_id, version) pairs the model has actually seen this
    session, from the event log: full reads via read_artifact, brief source
    rows, and every artifact staged this session. Mechanical — the model
    cannot vouch for itself."""
    pins: set = set()
    for ev in control.list_events(session_id):
        etype, p = ev["type"], ev["payload"]
        if etype == "artifact.staged":
            row = p["row"]
            pins.add((str(row["lineage_id"]), int(row["version"])))
        elif etype == "tool.finished" and p.get("status") == "success":
            result = p.get("result") or {}
            if p.get("tool") == "read_artifact":
                artifact = result.get("artifact") or {}
                if artifact.get("lineage_id") is not None:
                    pins.add((str(artifact["lineage_id"]),
                              int(artifact["version"])))
            elif p.get("tool") == "get_design_system_brief":
                for entry in result.get("source_rows") or []:
                    pins.add((str(entry["lineage_id"]), int(entry["version"])))
    return pins


def _find_by_idempotency_key(design_system_id, key: str) -> Optional[dict]:
    """The replay re-observe path: the row a previous execution of this exact
    tool call already wrote, if any."""
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                f"SELECT {store.COLUMNS} FROM artifacts "
                "WHERE design_system_id = %s "
                "AND created_by ->> 'idempotency_key' = %s "
                "ORDER BY created_at LIMIT 1",
                (design_system_id, key),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def _rows_for_pins(pins: List[DependsOnPin]) -> List[dict]:
    """Fetch the exact pinned rows (lineage + version) — for validators that
    need dependency content, e.g. edge cases checked against flow nodes."""
    rows: List[dict] = []
    with get_connection() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            for pin in pins:
                cur.execute(
                    f"SELECT {store.COLUMNS} FROM artifacts "
                    "WHERE lineage_id = %s AND version = %s",
                    (pin.lineage_id, pin.version),
                )
                row = cur.fetchone()
                if row:
                    rows.append(dict(row))
    return rows


class StageArtifactTool(UXTool):
    name = "stage_artifact"
    description = (
        "Stages content YOU crafted as one immutable draft artifact row — "
        "the workbench write path. Runs the per-type validator first: on "
        "failure you get the errors back as this tool's result; fix the "
        "content and call again. depends_on pins are checked against what "
        "you actually read this session. With lineage_id it stages the next "
        "version of that lineage (a revision); without, a new lineage at v1."
    )
    preconditions = (
        "Use after grounding the work with the read tools: search what "
        "exists, read the rows you build on, then stage — pinning exactly "
        "those rows in depends_on."
    )
    postconditions = (
        "Writes exactly ONE draft row per call; humans approve drafts, never "
        "you. Cannot stage impact_analysis (only run_diff_analysis produces "
        "those, deterministically). Not a substitute for a generator tool "
        "when one directly matches the request."
    )
    input_schema = StageArtifactInput

    def execute(self, inputs: Dict[str, Any], ctx: ToolContext) -> dict:
        validated = self.input_schema(**inputs)

        if validated.type not in _VALID_TYPES:
            raise ValueError(
                f"unknown artifact type {validated.type!r}; valid types: "
                f"{sorted(_VALID_TYPES)}"
            )
        if validated.type == UXArtifactType.IMPACT_ANALYSIS.value:
            raise ValueError(
                "impact_analysis artifacts are produced only by "
                "run_diff_analysis — the blast radius is computed from the "
                "store, never authored"
            )
        if not isinstance(validated.content, dict) or not validated.content:
            raise ValueError("content must be a non-empty object")
        if not validated.reasoning.strip():
            raise ValueError("reasoning is required — it is the audit trail")

        # Replay re-observe (idempotency): this exact call already wrote its
        # row in a previous leg → return it, insert nothing.
        if ctx.idempotency_key:
            existing = _find_by_idempotency_key(ctx.design_system_id,
                                                str(ctx.idempotency_key))
            if existing is not None:
                return existing

        # The honesty check: every pin must have been seen this session.
        if validated.depends_on and ctx.session_id is not None:
            seen = _session_read_pins(ctx.session_id)
            unread = [(p.lineage_id, p.version) for p in validated.depends_on
                      if (p.lineage_id, p.version) not in seen]
            if unread:
                raise ValueError(
                    f"depends_on pins rows you have not read this session: "
                    f"{unread}. Read them first (read_artifact) — pin only "
                    f"what you actually used."
                )

        pin_rows = _rows_for_pins(validated.depends_on)

        # Per-type contract, same functions the generators enforce.
        if validated.type in _SIMPLE_VALIDATORS:
            _SIMPLE_VALIDATORS[validated.type](validated.content)
        elif validated.type == UXArtifactType.EDGE_CASE.value:
            known_flow_nodes = {
                n.get("id")
                for row in pin_rows if row["type"] == UXArtifactType.USER_FLOW.value
                for n in (row["content"].get("nodes") or [])
            }
            validate_edge_cases(validated.content, known_flow_nodes)
        elif validated.type == UXArtifactType.WIREFRAME.value:
            component_rows = store.latest_approved(
                ctx.design_system_id, ctx.brand_id,
                types=[UXArtifactType.COMPONENT.value])
            validate_wireframe(
                validated.content,
                GenerateWireframeTool._component_names(component_rows))
        # Remaining types (research_*, business_rule, component, token_set,
        # …) have no dedicated contract yet — the generic checks above hold.

        # actor_type must be 'human' or 'tool' (schema CHECK); stage_artifact
        # IS a tool — the model authored the content, the tool wrote the row.
        created_by = {"actor_type": "tool", "actor_id": self.name}
        if ctx.idempotency_key:
            created_by["idempotency_key"] = str(ctx.idempotency_key)

        return store.insert_artifact(
            design_system_id=ctx.design_system_id,
            brand_id=ctx.brand_id,
            type=validated.type,
            content=validated.content,
            depends_on=[{"lineage_id": p.lineage_id, "version": p.version}
                        for p in validated.depends_on],
            lineage_id=validated.lineage_id,
            created_by=created_by,
            reasoning=validated.reasoning,
        )
