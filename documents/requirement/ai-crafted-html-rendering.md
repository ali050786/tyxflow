# Requirement: AI-Crafted HTML Rendering for Persona, User Stories, and Screens (Wireframes)

**Status:** ready to build.
**Supersedes:** `artifact-display-requirements.md` §2's rule "the AI only ever produces structured JSON; a deterministic, non-AI rendering step turns that into a view" — **for persona, user_story, and the new `wireframe` type only.** Everything else in that doc (edge cases and impact analysis as Markdown, flow/IA as an editable canvas, the three-layer separation of schema/format/template) still holds. Read that doc first; this one narrows one of its rules for three specific types, for a specific, deliberate reason recorded below.
**Reference implementation to adapt (process, not output format):** `/Users/sikandar/Desktop/projects/agenticux` — a prior, working AI screen-generation product. Specifically: `data/Prompt.tsx` (`GENERATE_SCREEN_PROMPT`, `EXTRACT_THEME_PROMPT`), `lib/agentTools.ts` (the 3-tool loop), `lib/lintArtifact.ts` (deterministic lint), `lib/extractStructuralTemplate.ts` (frozen header/nav), `data/layoutTemplates.ts` (starter skeletons), `lib/designSystemBrief.ts` (token-brief injection). **Do not adopt their output format** (raw HTML as the only source of truth, no structured layer underneath) — that directly conflicts with Technical Document §2's decision that wireframes must be JSON-first and diffable. Adopt their *process*.
**Companion docs:** `requirement/artifact-display-requirements.md`, `requirement/expert-tool-pattern.md`, `requirement/design-systems-identity.md`, `tyxflow-technical-document.md` §2 (wireframe JSON-first decision), §5 (schema, immutability).

---

## 1. The corrected model

A deterministic code template caps visual quality at "however good the one template is." Real craft requires the model to actually design the markup, the way agenticux's screen generation does. But the reason JSON-first was chosen for wireframes — diffability, dependency pinning, structured consumption by other tools — still matters and does not go away.

**Resolution: two-stage generation within one tool call, for persona / user_story / wireframe only.**

1. **Stage 1 — structured content**, exactly as today: the tool drafts the type's structured JSON (`content`). This remains the source of truth — what gets diffed, what `depends_on` pins, what other tools read as context.
2. **Stage 2 — AI-crafted HTML**, new: the *same tool call*, immediately after, crafts the actual HTML/Tailwind rendering of that content — not a code template, a model-authored design, following the process in §4/§5 below.
3. **One atomic insert.** Both `content` and the new `rendered_html` field are written in the **same** `insert_artifact` call. This is not a style choice — `artifacts` rows are immutable (the DB trigger blocks any post-insert update except `status`), so the render must be finished *before* the row exists. There is no "render later" path. Each version of a persona/story/wireframe therefore carries its own point-in-time crafted rendering, permanently in sync with its own data, never able to drift.

**Unchanged, explicitly:** flow and IA stay the editable React Flow canvas (their value is structure and direct manipulation, not visual polish). Edge cases and impact analysis stay Markdown (they're meant to function as spec/export documents, portable as plain text, not visual cards). Do not extend AI-crafted HTML to these four without a separate, deliberate decision — it was considered and rejected for them in discussion.

---

## 2. Schema change

```sql
ALTER TABLE artifacts ADD COLUMN rendered_html TEXT;
```

Nullable — `NULL` for every type that doesn't use this (flow, ia_decision, edge_case, impact_analysis, business_rule, component, token_set, etc.). Populated exactly once, at insert time, for `persona`, `user_story`, and `wireframe`. Never updated afterward — a new version is a new row, same as everything else in this schema.

Optional, worth considering (flag for discussion, not mandatory — note that `type` itself has no DB-level `CHECK` today, only application-level enforcement via the `UXArtifactType` enum, so this would be introducing slightly more rigor than the current pattern, not matching an existing one):

```sql
-- Optional: DB-enforce that only the three eligible types ever carry a render.
ALTER TABLE artifacts ADD CONSTRAINT rendered_html_only_for_eligible_types
    CHECK (rendered_html IS NULL OR type IN ('persona', 'user_story', 'wireframe'));
```

---

## 3. General mechanism (applies to all three types, detail per type in §5)

**This is an instance of Expert Tool Pattern §2.3(b) — an internal tool-calling loop, not a subagent dispatch and not a single LLM call.** Say this precisely because it determines how it's actually built: `generate_wireframe` (and the stage-2 addition to `generate_persona`/`generate_user_stories`) runs its **own** small tool-calling conversation inside its own `execute()` — a fixed toolset it defines and interprets itself, never registered with the planner, never visible to it. The planner sees one tool call in, one artifact out, exactly as with any other tool; everything below happens *inside* that one call.

The internal toolset, adapted directly from agenticux's real, working `lib/agentTools.ts` (three functions, same names, same shape — copy the mechanism, not the JSON-skipping output):

- **`get_layout_template(archetype)`** — returns a real starter HTML skeleton for the given archetype, not an invented-from-scratch page. For wireframes: dashboard/list/detail/form/onboarding/settings/other (agenticux's actual set, reusable as-is). For persona: one archetype (a card has one shape). For user stories: one archetype (a board of cards). The model is told, same as agenticux's tool description verbatim: use this as your literal starting point, don't discard its structure.
- **`submit_draft(html)`** — runs the deterministic lint (§3, item 3 below) synchronously, no LLM call, and returns violations as plain text for the model to react to and revise. Mirrors agenticux's `submit_draft` exactly: "runs an instant deterministic lint and returns any violations immediately."
- **`finalize(content, html)`** — the terminal call. **This is the one place TyxFlow's version diverges from agenticux's**: their `finalize` only takes `html`, because HTML is their only output. TyxFlow's `finalize` takes **both** the structured `content` (stage 1, §1.1) and the crafted `html` (stage 2) — this is the single call where both halves come together and get written atomically via `insert_artifact` (§1.3). The loop is capped the same way agenticux caps it: at most 2 revision passes after the first `submit_draft`, then finalize regardless — "don't loop forever chasing a perfect score."

Design-system grounding (the brief) and the self-critique checklist are **not** separate tools — same as agenticux, they're injected into the system prompt directly (design-system brief, §3 item 2) or instructed as a self-review step the model performs silently before calling `finalize` (self-critique, §3 item 4), costing no extra tool call or API round-trip.

Full sequence:

1. **Starter skeleton, not a blank page** — `get_layout_template`, above. Prevents structural drift between artifacts of the same type across a project.
2. **Design-system grounding, injected as a brief.** The same pattern as `buildDesignSystemBrief()` — render the project's approved `component`/`token_set` artifacts (once `design-systems-identity.md`'s tools exist; see §4.2) into a text block, in the system prompt, always present. If no design system artifacts are approved yet, degrade gracefully — generate from sensible defaults and note the gap in `reasoning`, the same way every other tool already handles missing context (Technical Document §5.2.4). Do not block generation on a design system existing.
3. **Deterministic lint via `submit_draft`.** A cheap, regex-level pass — no LLM call — modeled on `lintArtifactHtml`: theme CSS variables used instead of hardcoded hex, no `<script>`/`<canvas>`, no stray markdown fences, every `<img>` has `alt`. Adapt the specific rule set per type; the mechanism (instant, deterministic, zero-cost, returned as tool output the model reacts to) is what to copy, not agenticux's exact regexes.
4. **Self-critique, silent, before `finalize`.** agenticux's own recorded lesson (`OPEN_DESIGN_PARITY.md`): critique used to be a dedicated API call and got folded into the generation prompt instead, because the same model reviewing its own draft in the same context costs nothing extra and works as well. Same discipline as this project's own "deterministic beats generative, and a second LLM call beats none only when the first can't self-correct" pattern from the diff engine. Checklist content: content realism (no invented precise stats presented as fact, no filler/lorem), AI-slop visual tropes (gratuitous gradients, generic left-border-stripe cards), layout hierarchy, accessibility baseline (alt text, tap target size ~40px, label-input association, heading order), state coverage (hover/focus/disabled/error where contextually real) — start from agenticux's actual checklist text in `GENERATE_SCREEN_PROMPT`, trim to what applies per type.
5. **`finalize` → one insert.** The tool writes `content` and `rendered_html` together, per §1.3.

This resolves Expert Tool Pattern §2.1/§2.4's usual split cleanly too: the **expertise document** (`expertise/wireframe.md`, and additions to `expertise/persona.md` / `expertise/user_story.md`) carries the craft knowledge that drives the self-critique checklist and the design-quality bar — adapted from agenticux's `GENERATE_SCREEN_PROMPT` body (visual style guidelines, state coverage, accessibility baseline, chart-appropriateness rules for wireframes specifically). The **output contract + validator** (§2.4) stays about `content` only, per Expert Tool Pattern's original split — `validate_wireframe` never inspects `rendered_html`; the lint+self-critique loop above is what guards render quality, a genuinely separate concern from structural validity.

---

## 4. Wireframes / screens — new artifact type, closest to agenticux's actual process

This is the new `wireframe` tool (`generate_wireframe`), following the full Expert Tool Pattern (six pieces, per `expert-tool-pattern.md`) plus this requirement's two-stage rendering.

### 4.1 Stage 1 content shape — unchanged from Technical Document §2's original decision

A JSON layout spec: `screen → regions → components`, each component referencing a real design-system component name (from approved `component` artifacts once they exist) with props and hierarchy — no pixel positioning, structure and composition only. This is what gets diffed by `run_diff_analysis` and what IA/edge-case tools can reference.

### 4.2 Stage 2 — the render, modeled closely on `GENERATE_SCREEN_PROMPT`

- **Layout skeleton by archetype** — port the spirit of `get_layout_template` / `data/layoutTemplates.ts`: starter HTML per screen archetype (dashboard/list/detail/form/onboarding/settings/other), the tool told to use it as a literal starting point.
- **Design-system brief** — per §3.2, sourced from the project's real approved `component`/`token_set` artifacts, not a hardcoded theme file (agenticux hardcodes named themes in `data/Themes.tsx`; TyxFlow's version is live, project-specific, and generated by its own users through the design-systems-identity tools — this is the actual upgrade over the reference implementation, not a downgrade).
- **Frozen navigation, stronger than agenticux's version.** agenticux extracts `<header>`/`<nav>` *after* generating the first screen (`extractStructuralTemplate.ts`) because it has no earlier structured source of truth. TyxFlow does: once a project has an approved `information_architecture` artifact, every wireframe's navigation rendering must be pinned against it directly — read the real nav tree, don't extract it from a sibling screen's markup after the fact. If no IA is approved yet, fall back to agenticux's extract-from-first-screen approach as an interim measure within the same flow.
- **Deterministic lint + in-context self-critique** — per §3.3/§3.4, adapting `lintArtifactHtml` and the `SELF-CRITIQUE CHECKLIST` section of `GENERATE_SCREEN_PROMPT` (content realism, AI-slop tropes, hierarchy, accessibility baseline, state coverage — all copyable near-verbatim, they're general UI-quality rules, not agenticux-specific).
- **Charts/data-realism rules** — agenticux's chart-appropriateness logic (SVG only, never decorative, matched to the screen's actual analytical purpose) and its realistic-sample-data rule ("$12.99" not "amount") are both worth porting directly; they're general design-quality rules, unrelated to its JSON-skipping architecture.

### 4.3 Validator (`validate_wireframe`)

Per the Expert Tool Pattern, §2.4: structural checks on the JSON layout spec (regions non-empty, every component reference resolves to a known design-system component or a small builtin set, no orphaned hierarchy) — independent of whether the HTML render is "good," which is what §3.3/§3.4 handle. The validator guards the diffable structure; lint+self-critique guard the render.

### 4.4 Context contract (Expert Tool Pattern §2.2 — spelled out explicitly, not left implicit)

`generate_wireframe` reads, via structured SQL (`store.latest_approved`), all optional (degrade gracefully per §3 item 2 if any are missing — never block generation):

- **`user_flow`** — which screen this wireframe is for; grounds the JSON layout in a real step of a real flow rather than a screen invented in isolation.
- **`information_architecture`** — the navigation tree, per §4.2's "frozen navigation" — the actual source the render's nav/header must be pinned against, not agenticux's after-the-fact extraction.
- **`component`, `token_set`** — the design-system brief (§3 item 2).
- **`business_rule`** — same as every other generation tool already does, for constraints that shape what a screen must show (limits, verification steps, etc.).

Everything read is pinned in `depends_on`, same as every other tool — nothing here is exempt from the standard versioning contract just because part of the output is a render rather than pure structured data.

---

## 5. Persona and user stories — the same mechanism, lighter weight

No new artifact type, no new tool structure beyond what `generate_persona`/`generate_user_stories` already are — just add stage 2 (§3) to each:

- **Persona:** starter HTML card skeleton (one archetype, not seven — a persona card has one shape) → design-system brief → lint → self-critique → one HTML block for the whole card.
- **User stories:** since `user_story` holds a *set* of stories in one artifact, craft all cards in the same call so they share one consistent visual style across the set (the same "establish once, reuse" discipline as agenticux's frozen header/nav, applied within one board instead of across a project) → one HTML block for the whole board, not per-card fragments assembled separately.

Both are meaningfully smaller prompts than the wireframe one — port the *shape* of the process (skeleton → brief → lint → self-critique → finalize), not the screen-specific rules (charts, navigation, device-responsive layout) that don't apply to a data card.

---

## 6. Checklist — what to build

1. `ALTER TABLE artifacts ADD COLUMN rendered_html TEXT` (+ optional CHECK, §2).
2. `generate_persona`: add stage 2 (card skeleton, design-system brief, lint, self-critique, atomic insert with `rendered_html`).
3. `generate_user_stories`: add stage 2 (board of cards, same-call consistency, atomic insert).
4. New `wireframe` artifact type + `generate_wireframe` tool, full Expert Tool Pattern (expertise doc, context contract, `validate_wireframe`, versioned write, render slot) + the two-stage mechanism in §4.
5. A shared lint helper (adapt `lintArtifactHtml`'s rules) reusable across all three tools, not copy-pasted per tool.
6. Frontend: `renderers/index.ts` for `persona`/`user_story`/`wireframe` now displays `rendered_html` directly (still behind the existing Formatted/JSON toggle from `progress_06` — JSON view unchanged, still shows raw `content`).
7. Verify: two artifacts of the same type in the same design system produce visually consistent renders (same skeleton, same design-system brief honored) but are not byte-identical (real per-artifact craft, not a template); a wireframe generated after an approved IA correctly reuses that IA's real navigation structure, not an invented one; lint violations are caught and cause a revision pass before finalize, mirroring agenticux's verified live behavior.
