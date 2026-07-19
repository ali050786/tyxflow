# Requirement: Artifact Display Format (per type, not generic JSON)

**Status:** draft — captures a discussion, not yet built.
**Companion docs:** `tyxflow-technical-document.md` (architecture/schema), `tyxflow-roadmap.md` (build sequence).

---

## 1. Problem

Every artifact type — persona, user story set, user flow, IA, edge cases, impact analysis — is currently stored as JSONB (correct, and not being changed) but is also **displayed** as a raw `JSON.stringify` dump in the artifact workspace (`ArtifactWorkspace.tsx`). A persona doesn't look like a persona. A flow doesn't look like a flow. This is a designer-facing product, not a developer tool — the display layer needs to match that.

This requirement is about the **display layer only**. The underlying artifact schema (content shape per type, versioning, `depends_on`) is unchanged — that's what keeps the diff/impact engine working, and nothing here should threaten it.

---

## 2. Core principle: three separate layers

Any fix has to keep these three layers distinct, because collapsing them is what causes problems (loses diffability, or locks users into one fixed look):

1. **Data schema** — the structured JSON fields per artifact type (e.g. a persona's name/goals/frustrations/quote; a story's text + acceptance criteria; a flow's nodes/edges). Fixed per type. Not user-customizable. This is what the AI writes, what gets diffed, and what `depends_on` pins.
2. **Render format** — the medium the data is displayed through (HTML document, canvas/graph, Markdown report). Decided per artifact type (§4). Not user-customizable per artifact — it's a property of the type.
3. **Presentation / template** — the actual visual layout within that render format (spacing, field order, card style vs one-pager, etc). **This is where user choice lives.** Multiple swappable templates (or a theme layer) can read the same underlying JSON without the JSON ever changing shape.

**The AI only ever produces layer 1 (structured JSON).** It never generates HTML, canvas layout, or Markdown directly. A separate, deterministic (non-AI) rendering step turns layer 1 into layers 2 and 3. This preserves diffability and means the model is never asked to be simultaneously correct on content and correct on layout.

**Superseded, for three types only:** see `requirement/ai-crafted-html-rendering.md`. For `persona`, `user_story`, and the new `wireframe` type, the render step (layer 2) is now AI-crafted HTML, not a deterministic template — real visual craft was judged worth the trade-off for these specifically. Layer 1 (structured JSON stays the source of truth, still what gets diffed) is unchanged. Flow/IA (canvas) and edge cases/impact analysis (Markdown) are unaffected — the deterministic rule in this section still fully applies to them.

---

## 3. Why not a single fixed template

Users must be able to decide how they want their personas and stories to look. A single hardcoded template per type is rejected. Instead: a small set of interchangeable templates/views per type (or a theming layer on top of one structural template), all reading from the same JSON — the same pattern Notion uses for database views (table/board/gallery, same data) and Word/Canva use for document themes. What ships first (curated set of 2-3 templates vs. open customization) is an open decision — see §6.

---

## 4. Format decision per artifact type

| Type | Render format | Rationale |
|---|---|---|
| `persona` | HTML document/card | Designer-facing document; template-swappable per §3 |
| `user_story_set` | HTML, card/board layout | One scannable card per story (text + acceptance-criteria checklist), Jira/Linear-style; template-swappable per §3 |
| `user_flow` | Canvas graph — **React Flow**, replacing Mermaid | Mermaid is text-based and too limited for real branch/error/decision complexity. React Flow consumes the same nodes/edges graph already stored — no schema change to the core data, only additions noted in §5. MIT-licensed, free for commercial use (core library); paid tier is optional pro examples/support only. |
| `edge_cases` | Markdown document | Reads as a spec: grouped by category or flow node, each entry a short block (title / scenario / expected behavior). Closer to a document than a card or diagram. |
| `impact_analysis` | Markdown document | Already a diff/audit record (what changed, what's affected, what's orphaned, what needs review) — a changelog-style report is the natural fit. |
| `information_architecture` | Canvas graph — **React Flow**, tree layout | IA is already a strictly hierarchical parent-child tree (`navigation: [{id, label, children}]`, recursive, per `generate_ia`'s existing output contract — no schema change needed). Same canvas primitive as `user_flow`, differentiated only by layout algorithm (dagre/elkjs top-down tree instead of free-form flow layout) and node styling. Chosen over a separate sitemap-specific library so the stack has one canvas library, not two, given the underlying node/edge shape is already common to both types. |

---

## 5. Implications / follow-on work (not decided yet, flagged for later)

- **React Flow needs node positions.** Mermaid auto-lays-out from a text string; React Flow needs either stored `x`/`y` per node or an auto-layout pass (e.g. dagre/elkjs) run at render time. Decision needed: does the flow-generating tool propose positions, or is layout computed purely at render time from the graph? (Raised, not resolved.) For IA specifically, layout is simpler — a strict tree, so a straightforward top-down/left-right dagre pass is enough; no branch/condition layout logic needed the way flow may eventually want.
- **React Flow needs richer node typing** for visual distinction (screen node vs decision/branch vs error/cancel node for flow; section vs leaf page for IA) — likely an additive field, not a breaking schema change.
- **One shared canvas component, not two.** Since `user_flow` and `information_architecture` both render through React Flow on the same underlying nodes/edges shape, the renderer should be built as one shared "canvas artifact" component parameterized by layout algorithm + node style, not duplicated per type.
- **React Flow is editable, not just a viewer** — nodes can be dragged/repositioned, edges added/removed, node content edited in place (nodes are just React components). This applies to both `user_flow` and `information_architecture` canvases. Per the technical document's existing rule ("a human editing an artifact in the right panel creates a new version with `created_by.actor_type = 'human'`, exactly as a tool call would"), a canvas edit must serialize back into the same nodes/edges JSON and go through the normal versioning path — a new row, same lineage, human-attributed — never an in-place mutation. The interaction itself (drag, rename, rewire) is free from the library; wiring "edit finished → write new version" is product work still to be built.
- **React Flow license:** core library MIT-licensed, free for commercial use. Paid "Pro" tier is optional pre-built example templates/support only — not required to ship either canvas.
- **Persona / user story templates:** decide whether v1 ships a small curated set of swappable layouts, or open/custom styling from day one.
- **Edge cases / impact analysis as Markdown:** confirm whether Markdown is rendered read-only in the artifact panel, or whether it should be exportable/copyable as a real `.md` file (ties into the Phase 7 export layer already scoped in the roadmap).
- IA's format decision carries its own follow-on questions once made (likely tree or nested-list based, given it's a navigation structure).

---

## 6. Open questions

1. ~~IA render format~~ — resolved: React Flow, tree layout (see §4).
2. Persona/story template strategy: curated set (how many?) vs. fully open customization — v1 scope?
3. Flow node positions: tool-proposed vs. computed-at-render auto-layout?
4. Should edge cases / impact analysis be user-editable in the rendered Markdown view, or read-only (with edits only via new tool-generated versions, per the immutable-versioning rule)?
5. Canvas editing → versioning: what's the actual UX for turning a finished canvas edit (drag/rename/rewire on flow or IA) into a committed new version — autosave on every change, or an explicit "save version" action? Needs a decision before canvas editing is built, not just at build time.

---

## 7. Explicit non-goals for this requirement

- No change to the artifact schema's core fields, versioning, or `depends_on` mechanics.
- No change to how the AI generates content — it still only ever produces structured JSON per the existing per-tool output schemas.
- Not deciding *which* templates ship, only that templates (plural) must be possible per type.
