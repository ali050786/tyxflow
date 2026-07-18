# TyxFlow Progress Log — 06

**Date:** 2026-07-18
**Covers:** Artifact Display track — per-type rendering of every artifact (replacing the raw `JSON.stringify` dump), built in three phases: **A** HTML renderers (persona, user stories), **B** Markdown documents (edge cases, impact analysis), **C** editable React Flow canvas (user flow, IA) with a human-edit → new-version write path. Display-layer only: **no change to the artifact schema, versioning, or `depends_on`** — the diff/impact engine is untouched.
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) · [`artifact-display-requirements.md`](../requirement/artifact-display-requirements.md) · previous: [`progress_05.md`](progress_05.md)

---

## Summary

The artifact workspace used to render every type as `JSON.stringify(content, null, 2)`. It now dispatches through a **renderer registry keyed by artifact type**, giving each type a designer-appropriate view while the stored JSONB stays byte-for-byte unchanged. A **Formatted / JSON toggle** on every renderable type preserves the raw dump for debugging.

The requirement's three-layer separation (§2) is the spine of the implementation: **layer 1** is the stored JSON (what the AI writes, what gets diffed — never touched here); **layer 2/3** is a *deterministic, non-AI* rendering step that turns layer 1 into a view. No renderer asks the model for anything; every transform is a pure function or a React component over existing content.

All six real types render:

| Type (stored) | Render format | Where |
|---|---|---|
| `persona` | HTML one-pager | `PersonaCard.tsx` |
| `user_story` | HTML story board + AC checklists | `UserStorySet.tsx` |
| `edge_case` | Markdown, grouped by category | `EdgeCasesDoc.tsx` → `toMarkdown.ts` |
| `impact_analysis` | Markdown changelog | `ImpactAnalysisDoc.tsx` → `toMarkdown.ts` |
| `user_flow` | React Flow canvas (free-form, dagre TB) | `FlowCanvas.tsx` → shared `CanvasArtifact` |
| `ia_decision` | React Flow canvas (tree, dagre TB) | `IACanvas.tsx` → shared `CanvasArtifact` |

The canvas is **editable and versioned** (the §6-Q4/Q5 decision was "editable + versioning now"): a human drag/rename/add/delete/rewire on a flow or IA commits a **new human-attributed version of the same lineage** through a new backend endpoint — a new row, never an in-place mutation, exactly as the immutable-versioning rule demands.

Verified live against the real Neon store (79 → 81 rows during testing); `tsc`, production build, and backend import all green.

---

## 0. The type-name discovery (load-bearing, non-obvious)

The requirement doc names types aspirationally (`user_story_set`, `information_architecture`, `edge_cases`). **The store uses different strings.** Source of truth is the backend enum `UXArtifactType` (`app/tools/base.py`):

- `user_story` (not `user_story_set`)
- `ia_decision` (not `information_architecture`)
- `edge_case` (not `edge_cases`)
- `persona`, `user_flow`, `impact_analysis` match.

First implementation keyed the registry on the doc names → the user-story renderer silently fell back to JSON. Caught it because the tree group header read "User Story", not "User Story Set". Corrected the registry, **and** the pre-existing same-mistake leak in `ArtifactWorkspace`'s `TYPE_ICONS` / `TYPE_ORDER` (which had been giving IA and edge-case groups the fallback `FileText` icon and wrong ordering). All keys are now the canonical enum strings. Any future renderer must key on these.

---

## 1. Rendering infrastructure (registry + dispatch)

- **`renderers/index.ts`** — `getRenderer(type): FC<RendererProps> | null`. A `Record<type, component>`; unknown types return `null` and the workspace falls back to the JSON `<pre>`. This is the single extension point — adding a type is one import + one map entry.
- **`renderers/types.ts`** — `RendererProps = { content, template?, rowId?, onEdited? }`. `content` is the raw JSON. `template` is the layer-3 hook (§3): v1 ships one look per type, but every renderer accepts the prop so alternates drop in without touching call sites. `rowId` + `onEdited` exist only for the editable canvas (write a version, then ask the workspace to refresh).
- **`ArtifactWorkspace.tsx`** — the Content section now holds a `rawView` state and a `ViewToggleButton` pair (Formatted / JSON). When a renderer exists and `!rawView`, it renders `<Renderer content={selected.content} rowId={selected.id} onEdited={onRefresh} />`; otherwise the JSON `<pre>`. The toggle only shows when the type has a renderer.

**Defensiveness is a contract, not a nicety.** Content shape can drift or arrive partial, and `artifacts.ts` already documents "never assume a field exists." Every renderer guards each field (typeof checks, `Array.isArray`, fallbacks) so a malformed row degrades to a readable partial view rather than crashing the whole workspace.

---

## 2. Phase A — HTML renderers (zero new dependencies)

Pure Tailwind, using the existing warm-dark tokens (`ink-*`, `accent-*`) and `lucide-react`.

- **`PersonaCard.tsx`** — reads `name / role / demographics{age,education,tech_savviness} / behaviors[] / goals[] / frustrations[] / design_implications[]` (confirmed against `generate_persona.py`'s output contract — note there is **no** `quote` field, despite the requirement doc's example). Monogram avatar, demographics strip, two-column Goals/Frustrations, Behaviors, and an emphasized Design-implications block (the actionable payoff).
- **`UserStorySet.tsx`** — reads `feature + stories[]{id,title,as_a,i_want,so_that,acceptance_criteria[],priority}`. One Jira/Linear-style card per story: id · title · priority pill (high/medium/low → red/amber/sky, unknown → neutral), the "As a … I want … so that …" line, and an acceptance-criteria checklist.

Shipped first on purpose: no deps, lowest risk, immediate value; proved the registry + toggle plumbing before the heavy libraries arrived.

---

## 3. Phase B — Markdown documents

Added `react-markdown@^10` + `remark-gfm@^4`.

- **`toMarkdown.ts`** — the deterministic layer-2 transforms, **pure functions, no AI**:
  - `edgeCasesToMarkdown(content)` — groups `edge_cases[]` by `category` (first-seen order preserved), humanizes the category key, and emits each case as a titled block (`### {id} — {title}` + bold **Scenario** / **Expected** + affected-node code chips). Reads as a spec (§4).
  - `impactAnalysisToMarkdown(content)` — changelog over the diff/audit record: change description as a blockquote, staged-change header (`{type} v{from} → v{to}`), a **Diff** section that handles *both* the flow-shaped diff (`removed_nodes/added_nodes/removed_edges/added_edges`) and the generic key-level diff (`removed_fields/added_fields/changed_fields`), an **Impact summary** (`total_impacted`, direct/transitive split, threshold, requires-review), then **Needs your call** (with orphaned edge cases nested) and **Auto-updates**.
  - Producing a real Markdown *string* (not bespoke JSX) is deliberate: it is export-ready for the Phase 7 `.md` export layer (§5) with zero rework.
- **`MarkdownDoc.tsx`** — shared renderer. There is **no Tailwind typography plugin** in this project, so every element is styled explicitly via react-markdown's `components` map (h1–h3, ul/ol/li with bullet glyphs, blockquote, code, tables via remark-gfm, hr, links) for the dark theme — not a `prose` class.
- **`EdgeCasesDoc.tsx` / `ImpactAnalysisDoc.tsx`** — thin wrappers; `useMemo(transform, [content])` → `<MarkdownDoc>`. Read-only (§6 Q4).

Both `impact_analysis` diff shapes were confirmed against real store rows before writing the transform (flow diffs carry `removed_nodes`; generic diffs carry `removed_fields`).

---

## 4. Phase C — editable React Flow canvas + versioning

Added `@xyflow/react@^12` + `@dagrejs/dagre@^3`. The largest phase; the only one that touches the backend.

### 4.1 One shared canvas (§5), parameterized

`user_flow` and `ia_decision` render through **one** `CanvasArtifact` — the requirement's "one shared canvas component, not two." The types differ only in three injected pieces: node component, layout options, and the serializer the parent hands to `onSave`.

- **`canvas/layout.ts`** — `layoutGraph(nodes, edges, {rankdir, ranksep, nodesep, …})` runs dagre and returns nodes with positions (dagre centers; converted to React Flow's top-left origin). **Positions are computed at render time, never stored** — they are presentation, not data (§5, resolving open-question Q3 in favor of render-time auto-layout, no schema/tool change). Flow uses default spacing; IA uses tighter ranks (`ranksep 56 / nodesep 30`) for a strict hierarchy.
- **`canvas/adapters.ts`** — content ↔ graph, both directions:
  - `flowToGraph` — `nodes[]{id,kind,label}` → RF nodes (`type:'flowNode'`); `edges[]{from,to,label,kind}` → RF edges styled by `kind` (primary solid coral; branch/cancel/back/error dashed in distinct hues), arrow markers.
  - `iaToGraph` — recursive `navigation[]{id,label,children}` walk → flat nodes + parent→child edges; `isSection = children.length > 0`.
  - `graphToFlow` / `graphToIa` — serialize an edited graph **back to the exact stored shape**. Positions are dropped. `graphToIa` rebuilds the recursive tree from the edge set (edges define parenthood; roots = nodes with no incoming edge) and is **cycle-guarded** so a bad edit can't infinite-loop.
- **`canvas/FlowNode.tsx` / `IANode.tsx`** — nodes as React components (that's how React Flow types work). `FlowNode` styled by `kind` (start=emerald, screen=neutral, decision=amber, system=sky, end=red) with a kind tag; `IANode` folder/section vs file/leaf. Both carry an inline `contentEditable` label that commits via `data.onLabelChange(id, text)` on blur/Enter — active only when `data.editable`.

### 4.2 CanvasArtifact — the interaction + save model

`useNodesState` / `useEdgesState` seeded from the laid-out graph; the renderer passes `key={rowId}` so selecting a different artifact remounts cleanly (initial state re-seeds).

The dirty/save model encodes the "positions aren't data" rule precisely:

- **Drag / select / dimension changes do NOT dirty the graph.** Only structural changes count: node/edge *removal* (detected on `change.type === 'remove'`), a new edge (`onConnect`), a new node (the `+ Node` button), or an inline label commit. So a user can rearrange the layout freely without ever creating a version — only a real graph change enables **Save version**.
- Edit affordances (`editable` + `onLabelChange`) are injected into node `data` at render time via `renderNodes = useMemo(...)`, so the **stored** node data stays clean — no callbacks leak into serialization.
- **Explicit save**, not autosave (resolving §6 Q5): the toolbar's "Save version" is disabled until dirty; on click it calls `onSave(nodes, edges)`, and on success shows "Saved as new version" and clears dirty. Save errors surface inline.
- Read-only-safe: `nodesConnectable` / `nodesDraggable` / `onConnect` are all gated on `editable`; pan/zoom + `fitView` + Controls always on; `colorMode="dark"`, attribution hidden.

The renderers (`FlowCanvas` / `IACanvas`) own the type-specific glue: adapt + layout in `useMemo([content])`, and an `onSave` that serializes (`graphToFlow` / `graphToIa`) and calls `postArtifactEdit(rowId, content, 'Canvas edit')` then `onEdited()`.

### 4.3 Backend — the human-edit version endpoint

`POST /api/v1/artifacts/{row_id}/edit` (`app/main.py`), body `ArtifactEditRequest{content, note?}` (`app/api/schemas.py`):

1. `get_row` → 404 if missing.
2. Type must be canvas-editable (`user_flow` / `ia_decision`) → else **400**.
3. **Content validated against the type's own contract** by reusing the tool validators `validate_flow` / `validate_ia` (module-level, raise `ValueError`) → **422** on failure. A human edit is held to exactly the contract a tool-generated version is; e.g. a flow that loses its error/branch edge is rejected.
4. `insert_artifact(lineage_id=row.lineage_id, type=row.type, content=…, created_by={actor_type:'human', actor_id:'canvas'}, reasoning=note or 'Human canvas edit.', depends_on=row.depends_on, brand_id/forked_from carried forward)` — the store's existing "next version of this lineage, parented on latest" path (`app/db/artifacts.py`). Returns the new `ArtifactOut`.

**Design choices worth recording:** the new version *carries the parent's `depends_on` forward* (keeps the edit in the dependency web so staleness/diff keep tracking it), and *does not* pin its own predecessor (same reasoning as the tool's revise path — it would self-stale). Because the write is a normal new draft row on the lineage, the Phase 4 staleness view and diff engine react to a human canvas edit identically to a tool edit — no special-casing.

---

## 5. Verification

**Static:** `tsc --noEmit` clean after every phase; `npm run build` succeeds (bundle 609 kB / 191 kB gzip — React Flow + dagre; a lazy-import code-split is the obvious future trim, size-warning only). `python -c import app.main` clean.

**Phase A/B (live, real store):** persona card, story board (US-1… with AC checklists), edge-case doc (10 cases / 10 categories, grouped), impact-analysis doc (the "remove two-step verification" record — removed nodes/edges, impact summary, 1 needs-review + 4 auto-updates). Formatted/JSON toggle confirmed switching. Zero console errors.

**Phase C viewer:** flow canvas = 12 nodes / 14 edges (matches the artifact), dagre top-down, kind-colored nodes, branch/cancel/error edge styling, zoom controls. IA canvas = 12 nodes / 8 edges (= 12 − 4 roots), tree layout, section vs leaf.

**Phase C edit → version, backend contract (direct curl):**
- Rename edit → new row, **same lineage, v6, status `draft`, `created_by {actor_type:'human', actor_id:'canvas'}`**, `depends_on` preserved (2), reasoning from note. Edited label persisted.
- Malformed content (edges stripped) → **422** `invalid edit: flow output missing required key: edges`.
- Non-editable type (persona) → **400** `artifact type 'persona' is not canvas-editable`.

**Phase C edit → version, full UI path:** opened `Registration Flow` (lineage `1fd449d6…`, only v1 tool) → `+ Node` (12→13, Save enabled) → **Save version** → `POST /edit` 200 → UI "Saved as new version" → store now has **v2 `draft`, `actor_type:'human'`, 13 nodes, reasoning "Canvas edit"**. Header count 79→81 (this edit + the curl edit). No console errors.

---

## What we learned (highlights)

1. **The store enum is the only source of truth for type strings.** The requirement doc's names were aspirational and silently broke a registry key; verify types against `UXArtifactType`, not prose.
2. **"Positions are presentation, not data" is enforceable in the dirty model.** Ignoring position/select/dimension changes when deciding *dirty* is what lets users rearrange a canvas freely without minting versions — the rule from §5 becomes one predicate.
3. **Reusing the tool validators for human edits keeps one contract.** No second, drifting notion of "valid flow" — `validate_flow` / `validate_ia` guard both the AI and the human.
4. **A human edit is just another version.** Routing canvas saves through the same `insert_artifact` lineage path means staleness/diff need zero new code to react to human edits — the Phase 1–4 machinery already handles it.
5. **Emit Markdown strings, not JSX, for document types.** Slightly more work now, but the artifacts are export-ready for Phase 7 with no rework.
6. **Ship the zero-dep phase first.** Persona/story renderers proved the registry + toggle before React Flow/dagre/markdown weight landed, so each heavy phase built on a known-good base.

---

## Open items carried forward

- **Everything is uncommitted.** Phase 4 was never committed (progress_05 flagged this); the entire artifact-display track sits on top of it in the working tree on `main`. New files: `frontend/src/components/renderers/**` (12 files inc. `canvas/`), `frontend/src/{api,artifacts,types}.ts`, `frontend/src/components/{ArtifactWorkspace,ChatPanel,ReviewCard}.tsx`; modified `backend/app/{main.py,api/schemas.py}`; new deps in `frontend/package.json`. **Commit before the next code session.**
- **Two test-leftover drafts** from Phase C verification: v6 on the "AuraBank…Revised" flow lineage (`effaf8bc…`, renamed start node) and v2 on the "Registration Flow" lineage (`1fd449d6…`, a stray disconnected "New node"). Harmless drafts; reject or ignore at leisure. There is no HTTP reject route for arbitrary drafts yet (only via run resume) — worth one if draft cleanup becomes common.
- **Bundle size** 609 kB — code-split the canvas (`React.lazy` on `FlowCanvas`/`IACanvas`) so React Flow + dagre load only when a graph is opened.
- **Layer-3 templates** are prop-ready but only one look per type ships (§6 Q2 = "one template, prop-ready"). Adding a second persona/story template is now a component + a `template` switch, no plumbing.
- **Canvas editing depth:** inline rename, add/delete/rewire, and single-node add are wired; node *kind* isn't yet changeable from the canvas (a new flow node defaults to `screen`; a new IA node to leaf). A kind picker on selected nodes is the natural next affordance.
- Backend was restarted this session with `--reload` (background, `nohup … > /tmp/tyxflow-backend.log`) to pick up the new route; restart your own way next session.

## Next

Per the roadmap, Phase 5 (approval-queue view, `check_conflicts`, feedback/outcome memory) remains the main track — unchanged by this display work. The parked-review read path (progress_05's open item) still belongs there. Display follow-ons above (templates #2, kind picker, code-split) are independent and can slot in opportunistically.
