# TyxFlow Progress Log — 09

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B1 — workbench read tools**: the six read-only tools from Architecture §6.1 (`search_artifacts`, `read_artifact`, `get_design_system_brief`, `walk_impact`, `get_staleness`, `run_diff`), registered natively in the Phase A loop as thin adapters over existing store code. No new store logic, no schema change, no writes — the write tool (`stage_artifact`) is slice B2.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · [`tyxflow-v2-architecture.md`](../architecture/tyxflow-v2-architecture.md) §6.1 · previous: [`progress_08.md`](progress_08.md)

---

## Summary

The model can now *look around the store* instead of relying on whatever context a monolithic generator pre-dumps: search the index, read specific rows (by row_id, or lineage_id + optional version), pull the design-system brief, walk the impact graph, check staleness, and diff a staged change — all read-only, all deterministic (no LLM calls inside), all registered in the loop's native tool registry alongside the untouched seven generators. This is the first workbench capability from Phase B; iteration quality starts here and compounds as B2–B7 land.

Exit gate: **`python -m app.agents.verify_v2_phaseB1` — 28/28 checks passed** (scripted LLM, one rolled-back transaction). Existing gates stay green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28.

---

## 1. The tools — [`workbench.py`](../../backend/app/tools/workbench.py) (new)

All six are `UXTool` subclasses with `writes_artifact = False` (see §2), thin adapters per the slice's rule — every data path already existed:

- **`search_artifacts(query, type?, status?)`** — wraps `artifacts.list_artifacts`, filters in the adapter, and returns **index entries only**: row_id, lineage_id, version, type, display name (best-effort from content: `name`/`title`/`feature`/…), status, brand scope, and a live `is_stale` flag (one batched query against the existing `artifact_staleness` view). Never content; capped at 50 entries with a `truncated` marker so a broad search can't blow the context budget.
- **`read_artifact(artifact_id, version?)`** — full content of specific rows. `artifact_id` is a row_id (exact row, via `artifacts.get_row`) or a lineage_id (latest version, or the given `version`). Returns everything except `rendered_html` (multi-KB HTML is render plumbing, not model context).
- **`get_design_system_brief(brand_id?)`** — wraps `artifacts.latest_approved(types=[component, token_set])` + the existing `html_render.build_design_system_brief` (the same brief the renderers inject), plus index entries for the source rows. Degrades to the defaults note when no design system is approved yet, as the brief already did.
- **`walk_impact(lineage_id)`** — the Phase 4 recursive CTE (`impact.walk_dependents`) exposed read-only: every current downstream artifact with depth and direct/transitive relation, index-level (content stripped).
- **`get_staleness(row_id)`** — `artifacts.staleness` (the §5.3 view): `is_stale` plus pinned-vs-latest-approved detail per stale dependency.
- **`run_diff(staged_row_id)`** — the deterministic diff engine, read-only: reuses `RunDiffAnalysisTool._resolve_staged_row` / `_approved_predecessor` (same rules: staged draft only, approved predecessor required), `diff_flow`/`diff_generic`, the dependents walk, and `orphaned_edge_cases`. Returns the result directly — **no `impact_analysis` row, no review park**. The formal blast-radius gate before applying a change is still `run_diff_analysis`; both tool descriptions say so.

## 2. Loop integration — [`loop.py`](../../backend/app/agents/loop.py) · [`base.py`](../../backend/app/tools/base.py)

- **`UXTool.writes_artifact` (new class attr, default `True`)** — the one contract extension. Generators keep the v1 contract (execute → persisted draft row); read tools return a plain JSON-able result.
- **`TOOL_REGISTRY`** now holds 13 tools (seven generators + `WORKBENCH_READ_TOOLS`); `native_tool_definitions()` picks them up unchanged.
- **`_execute_call`**: one added branch — when `writes_artifact` is False, the tool's output *is* the `tool.finished` result; no `artifact.staged` event, no review path, budget counters still update. A read-tool exception falls through the existing error path (tool error → the model reacts). Core control flow untouched.
- **System prompt**: minimal amendment — the store paragraph now says *generator* tools write one draft row each, names the six read tools as write-nothing look-around tools the model should use freely, and notes they never count as producing an artifact (so the scope rule from progress_08 stays intact).

## 3. Exit gate — [`verify_v2_phaseB1.py`](../../backend/app/agents/verify_v2_phaseB1.py)

28 checks, same harness pattern as Phase A (scripted native-tool-calling LLM, one rolled-back transaction on a fresh design-system id, transcripts in a temp dir, driven through `run_turn`):

1. **Registry** — all six read tools registered natively; all seven generators intact; exactly 13 tools; `writes_artifact` flags correct on both sides.
2. **Correct rows back, per tool** — a scripted session issues all eleven calls in one turn against a seeded fixture graph (approved 8-screen flow + pinned edge cases + staged 5-screen cut; persona v1→v2 with a story pinned to v1; approved token_set + component): search returns exactly the right index entries (both flow versions, the staged draft by query+status, the stale story flagged) and never content; read_artifact resolves all three addressing modes; the brief carries the seeded token value and component name; walk_impact finds the edge-case set at depth 1; get_staleness reports pinned-v1-vs-latest-v2 (and fresh as fresh); run_diff reports the three removed screens and the three orphaned edge cases.
3. **Nothing written** — zero artifact rows across the whole turn, no `artifact.staged` event, no `impact_analysis` row from `run_diff`, turn completes normally, and every result reached the model as a tool message.

`verify_phase0` 17/17, `verify_expert_pattern` 42/42, and `verify_v2_phaseA` 28/28 all re-run green after the change.

## Follow-ons carried forward

- **B2 next**: `stage_artifact` — the single write tool with per-type validators as tool-result feedback, idempotency keys (transcript event id), and the `depends_on`-must-have-been-read-this-session honesty check (the read tools now make that check meaningful).
- The read tools currently return results uncapped per-result (only search is capped); per-tool-result truncation is B6's compaction stage 1, as planned.
- Carried from progress_08: Anthropic native tool-use path (conformance suite first), SSE reconnect UX, canvas code-split.
