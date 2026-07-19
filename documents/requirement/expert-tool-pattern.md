# Requirement: The Expert Tool Pattern

**Status:** base architecture decision — applies to every artifact-type tool built from now on, existing or new.
**Companion docs:** `architecture/agentic-architecture.md` (the overall shape), `tyxflow-technical-document.md` §3-§5 (loop, schema, versioning rules this pattern sits on top of).

---

## 1. Why this exists

More artifact types are coming. Each one needs real domain depth — a "persona agent," and whatever comes after it, has to be genuinely expert, not a generic prompt. Without a fixed pattern, each new tool gets built slightly differently by whoever builds it, and the planner-vs-agent question (already settled — see `agentic-architecture.md`) gets silently re-litigated every time. This document is the recipe: filling it in is the whole job of adding a new artifact type. Nothing here changes the planner, which stays flat and only ever sees name/description/preconditions/postconditions per tool, regardless of how deep any individual tool is inside.

---

## 2. The six required pieces, per tool

Every tool for a new (or existing) artifact type must have all six. None are optional; a tool missing one of these is incomplete, not "a simpler version."

### 2.1 An expertise document, separate from code

The domain knowledge that makes the output expert-level — not "what fields to fill in" (that's the output schema, §2.4) but "what separates a defensible output from a generic one": frameworks, pitfalls to avoid, grounding discipline, house style.

- Lives as its own file, not an inline Python string, so it can be revised without touching code and reviewed on its own.
- Convention: `backend/app/tools/expertise/<artifact_type>.md` (e.g. `expertise/persona.md`, `expertise/user_flow.md`).
- Loaded at call time and injected into the tool's system prompt (a small loader alongside the existing `context_block()` / `pin()` helpers in `app/tools/base.py` is the natural home).
- This is also, deliberately, the seed for the future distillation path (`agentic-architecture.md`, Future tier): a well-maintained expertise doc plus a growing set of human-approved outputs is what a fine-tuned small model would eventually be trained to reproduce.

### 2.2 A context contract

Which approved artifact types this tool reads before generating, via structured SQL (`store.latest_approved(...)`) — not vector search, not full-context dumping (see the context-strategy discussion; structured retrieval is the default, RAG is reserved for feedback memory and unstructured ingestion only). State it explicitly in the tool's docstring/description, the way `generate_edge_cases` already documents "reads the flow and IA."

### 2.3 An internal process — shallow by default, deep on purpose

Most tools are one LLM call: system prompt (§2.1) + context (§2.2) → structured output. That's the default and should not be over-engineered.

Beyond the default, there are **two different kinds of depth** — they solve different problems and must not be conflated:

**(a) Subagent dispatch** — for heavy, *isolated* sub-work (deep research, exhaustive per-node analysis) that would bloat the main tool call's context if it ran inline. Proven in `generate_edge_cases` → `flow_state_analysis`:

- The subagent runs in a genuinely separate context; only its synthesized result returns to the dispatching tool.
- The planner never sees the subagent's raw output or even that it happened — it only sees the finished artifact.
- Tokens/tracing still count against the run's shared budget and appear as their own span.

**(b) An internal tool-calling loop** — for a *draft → check → revise → finalize* cycle that needs to stay in one continuous context (the model reasoning about its own draft turn over turn), not isolated from it. This is a real second LLM tool-calling loop, but it is **scoped entirely inside the dispatching tool's own `execute()`** — a small, fixed toolset the tool itself defines and interprets (not registered with the planner, not visible to it), used for exactly one tool call's duration. Proven in `requirement/ai-crafted-html-rendering.md`'s wireframe/persona/user-story generation, adapted from a real working reference implementation (agenticux's `lib/agentTools.ts`): a `get_layout_template`-style tool returning a real starting skeleton, a `submit_draft`-style tool running a deterministic lint and returning violations for the model to react to, and a `finalize`-style terminal call. The loop runs until `finalize`; the planner sees only the one artifact that results, same as (a).

The difference that matters: (a) isolates *context* the main call shouldn't see (a big raw research dump). (b) isolates *iteration* — a bounded, self-correcting draft cycle — while staying in the same context throughout, because the model needs to remember what it tried and why on the next pass, not receive a synthesized summary of someone else's isolated work.

Whether a given tool needs (a), (b), neither, or (rarely) both is a per-tool decision made when that tool is built, not a default every tool gets.

### 2.4 An output contract + validator

A strict schema (documented in the tool's system prompt, §2.1's neighbor, not the expertise doc itself) and a `validate_<type>()` function that rejects malformed output before it is ever persisted — the same discipline `validate_flow`, `validate_ia`, and `validate_edge_cases` already enforce. No new artifact type ships without one. This validator is also what any future human-edit endpoint for that type must reuse (as `edit_artifact` already does for flow/IA) — one contract, never a second drifting one for human edits.

### 2.5 A versioned write

Through the one shared `insert_artifact` path only. `depends_on` pinned to exact versions actually used (§2.2's output); `reasoning` populated with why-trail (what was used, what was missing, why this tool was the right call). Never a bespoke write path per tool.

### 2.6 A render slot

The moment a new artifact type exists, it gets an entry in the frontend renderer registry (`renderers/index.ts`) — even a minimal one. Tool creation and display creation are one unit of work, not two efforts that can drift apart; the last display-track session's biggest bug (silent fallback to JSON) was exactly this gap. Format decision (HTML doc / canvas graph / Markdown) follows the reasoning already laid out in `requirement/artifact-display-requirements.md` §4 — extend that table when a new type is added.

---

## 3. Checklist — adding a new artifact type

1. Add the type to the backend `UXArtifactType` enum (`app/tools/base.py`) — this is the single source of truth for the type string (see progress_06's "type-name discovery" lesson: doc names are aspirational, the enum is real).
2. Write `expertise/<type>.md` — the domain knowledge.
3. Write the tool: system prompt referencing the expertise doc, context contract (§2.2), input schema (Pydantic), `execute()`.
4. Decide and document whether it needs subagent dispatch, an internal tool-calling loop, both, or neither (§2.3). Default: neither.
5. Write `validate_<type>()` and call it before `insert_artifact`.
6. Wire the write via `insert_artifact`, pinning `depends_on` and populating `reasoning`.
7. Register the tool with the planner (name, description, preconditions, postconditions — the existing `UXTool` base contract).
8. Add a renderer registry entry — even a placeholder — before considering the type "done." Decide its display format per the reasoning in the display requirements doc.
9. Add a verification script entry (the project's existing `verify_phaseN.py` pattern: mechanical checks, scripted LLM, rolled back) covering the validator's rejection cases and a real-run check that the planner reaches for the new tool appropriately.

---

## 4. Explicit non-goals

- This is not a new agent per artifact type. The planner remains the only thing that sequences across types (`agentic-architecture.md`); this pattern describes what happens *inside* one tool call, however deep that gets.
- Expertise documents are not a RAG corpus. They're loaded whole into the relevant tool's prompt, not retrieved by similarity — the tool always needs its own full expertise, not a fuzzy-matched subset of it.
- This does not mandate subagent dispatch for every tool. Most tools should stay single-call; depth is earned by the artifact type's actual needs, not applied uniformly.
- This does not change how the planner selects tools, how versioning works, or how staleness/diff react to a new type — those mechanisms already handle any conforming tool with zero special-casing, which is exactly why conforming to this pattern matters.
