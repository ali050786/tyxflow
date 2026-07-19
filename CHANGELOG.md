# Changelog

All notable changes to TyxFlow. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); one entry block per
roadmap phase under `## Unreleased` until a release is cut.

## Unreleased

### v2 Phase B — the workbench (in progress)

**Slice B1 — read tools (2026-07-19)**

The model can now look around the artifact store instead of relying on
pre-dumped context: six read-only workbench tools, registered natively in
the loop alongside the seven generators. Thin adapters over the existing
`db/artifacts.py` / `db/impact.py` / diff-engine code — no new store logic,
no schema change, no writes.

- `search_artifacts(query, type?, status?)` — index entries only (id, type,
  name, status, live staleness flag from the `artifact_staleness` view);
  never full content; capped at 50 results.
- `read_artifact(artifact_id, version?)` — full content by row_id, or by
  lineage_id (latest version or a pinned one).
- `get_design_system_brief(brand_id?)` — the same token/component brief the
  HTML renderers use, built from approved `token_set` + `component` rows.
- `walk_impact(lineage_id)` / `get_staleness(row_id)` — the recursive
  dependents CTE and the staleness view, exposed read-only.
- `run_diff(staged_row_id)` — read-only diff of a staged change (structural
  for flows, key-level otherwise) plus the downstream walk with orphaned
  edge cases; unlike `run_diff_analysis` it writes no `impact_analysis`
  artifact and never parks the session.
- `UXTool.writes_artifact` flag (`app/tools/base.py`): read tools return
  their result directly; the loop emits no `artifact.staged` and skips the
  review path for them. Generator tools are byte-identical.
- `verify_v2_phaseB1.py` — the slice's green checkpoint (28 checks,
  scripted LLM, rolled back): each read tool returns the correct rows, the
  turn writes nothing, and all seven generators stay registered.

**Slice B2 — stage_artifact (2026-07-19)**

The workbench write path: one tool stages content the model crafted itself
as an immutable draft row, with three contracts the generators never had.

- `stage_artifact(type, content, depends_on, lineage_id?, reasoning)`
  (`app/tools/stage_artifact.py`) — the single write tool. Runs the same
  per-type validators the generators enforce (persona, stories, flow, IA,
  edge cases against the pinned flow's nodes, wireframe against approved
  components); a validation failure comes back as the tool result so the
  model fixes and retries — the validator is a feedback loop, not a hard
  stop. Validator functions stay in their generator modules for now
  (imported, not duplicated); each physically relocates when its generator
  retires in B5.
- **depends_on honesty check**: every pin must have actually been put in
  front of the model this session — read via `read_artifact`, cited as a
  `get_design_system_brief` source row, or staged earlier this session —
  computed mechanically from the event log. Unread pins are rejected.
- **Idempotency on replay**: the loop stamps every tool call with its
  transcript identity (`session_id:tool_call_id`) via
  `ToolContext.idempotency_key`; `stage_artifact` stores it inside the
  `created_by` JSONB (no schema change) and a crash-replayed call
  re-observes the row it already wrote instead of inserting a twin.
- Guard rails: `impact_analysis` cannot be staged (only
  `run_diff_analysis` produces those, deterministically); unknown types,
  empty content, and blank reasoning are rejected.
- `verify_v2_phaseB2.py` — the slice's green checkpoint (21 checks,
  scripted LLM, rolled back): invalid flow → validator errors → corrected
  on a later turn; unread pin rejected then accepted after the read;
  replayed staging writes no duplicate and returns the same row_id.

**Slice B3 — ask_designer (2026-07-19)**

First-class clarification: an underspecified request now gets a short,
batched, decision-worthy question BEFORE generation (decided posture:
ask, never guess — Architecture §14.3), instead of a guessed artifact.

- `ask_designer(question, options?)` (`app/tools/ask_designer.py`) — the
  tool validates and shapes the question; the parking is harness work,
  mirroring the review pause: the loop emits `question.asked`, sets the
  session `parked_on_user` (question payload in the session's pending
  slot — the reload path), persists the question as the assistant's chat
  message, and ends the leg open (no `turn.finished`).
- Resume is just the next message on the same session: the parked leg's
  context survives, so the model sees its own question's tool result and
  the answer in one conversation — no cold start. The pending slot clears
  on resume. A review decision or replay on a question park 409s.
- System prompt: the ask-first posture — batch every open decision into
  ONE mini-brief with suggested options; never drip one-offs; don't
  re-ask after the answer; concrete requests don't need a question.
- Frontend question card (`QuestionCard.tsx`): renders on
  `question.asked` with one-click option chips; free text in the composer
  answers too (any message while a card is open marks it answered);
  a page refresh re-attaches the card from `GET /state`. Timeline labels
  fixed for non-writing tools (no more "wrote undefined").
- `verify_v2_phaseB3.py` — the slice's green checkpoint (17 checks,
  scripted LLM, rolled back, through the real API): a vague request
  parks with the question reloadable from state; the answer resumes the
  SAME session and generation proceeds with the full dialogue in
  context; a malformed ask is a tool error, not a park.

**Slice B4 — skills (2026-07-19)**

Expertise on demand: each `expertise/*.md` doc is now a skill — a one-line
description rides in the system prompt at near-zero cost, and the full
document loads into the model's context only on `use_skill(name)`. Same
"never RAG the expertise; load the whole doc" rule as v1, paid only when
relevant. This completes the workbench craft path: read the store (B1),
load the craft (B4), stage the artifact (B2).

- `app/tools/skills.py` — `list_skills()` (fresh directory scan per prompt
  assembly: new expertise = drop a file, no code, no restart),
  `skills_block()` (the catalogue injected into every assembled system
  prompt), and the `use_skill` tool (returns the full doc verbatim;
  unknown names error listing what exists). Reuses `load_expertise` — one
  loader, one cache, loud on missing docs.
- `expertise/user_flow.md` rewritten PROCEDURAL: the house method as seven
  ordered steps (grounding → step list → primary path → decision exits →
  rule-generated failure branches → human exits → audit), with the
  vocabulary and style contract kept. The generators load the same doc
  unchanged in mechanism (their internals stay untouched until B5).
- `verify_v2_phaseB4.py` — the slice's green checkpoint (16 checks): skill
  content absent from context until `use_skill` is called, then present
  verbatim in the model's next call; every doc catalogued, descriptions
  only in the prompt; drop-a-file works live; unknown skills error
  actionably.

**Slice B5 — retire the flow generator (2026-07-19)**

The first generator retirement, and the template for the rest: flows are
now built by the workbench path — search/read what the flow builds on,
`use_skill("user_flow")` for the house method, `stage_artifact` with
honest pins — instead of a monolithic one-shot tool.

**Removed**

- `generate_user_flow.py` (the tool, its module prompt, the revise
  addendum, and `flow_to_mermaid`, which had no remaining callers — the
  canvas renders flows itself). The registry drops to 15 tools. The
  system prompt's revision rule now describes the workbench path (read
  the current version → keep surviving ids verbatim → `stage_artifact`
  with the existing lineage_id → `run_diff_analysis`), and tells the
  model flows have no generator.

**Changed**

- `validate_flow` (+ its node/edge-kind vocabulary) physically moved to
  the new `app/tools/validators.py` — the contract survives the tool.
  `stage_artifact` and the canvas edit endpoint import the one shared
  function; retired types' validators accumulate here at each B5b slice.
- `verify_v2_phaseA` stages its blast-radius cut via `stage_artifact`
  (the engine mechanics under test are unchanged); `verify_expert_pattern`
  checks the retired type's expertise via its use_skill payload instead
  of a generator prompt.
- `verify_v2_phaseB5.py` — the slice's green checkpoint (13 checks): the
  workbench sequence (read → use_skill → stage) produces a validated
  draft flow with honest pins and the generator's quality bar (branch
  coverage); a happy-path-only draft is still rejected; the old tool is
  gone from registry, disk, and imports.

**Slice B5b — retire the user-story generator (2026-07-19)**

Second generator retirement, same template as B5: user stories are now
built by the workbench path — read the personas/rules they build on,
`use_skill("user_story")` for the house method, `stage_artifact` with
honest pins — instead of a monolithic one-shot tool.

**Removed**

- `generate_user_stories.py` (the tool, its module prompt, the output
  contract, and the HTML story-board render call). The registry drops to
  14 tools. The system prompt's workbench-path rule now covers both
  `user_flow` and `user_story`.

**Changed**

- `validate_stories` (+ `STORY_KEYS` vocabulary) physically moved to
  `app/tools/validators.py` — the contract survives the tool.
  `stage_artifact` imports the one shared function.
- `expertise/user_story.md` rewritten PROCEDURAL: the house method as
  five ordered steps (gather grounding → list stories per INVEST → pin
  Given/When/Then acceptance criteria → set MoSCoW priorities → audit
  for completeness), with the output shape, pitfalls, and grounding
  discipline kept. The render section dropped (renders table is C3;
  workbench-built stories fall back to the deterministic frontend
  renderer).
- `verify_expert_pattern` checks the retired type's expertise via its
  `use_skill` payload instead of a generator prompt; `validate_stories`
  imported from `validators.py`. 42/42 still green.
- `verify_v2_phaseB3` registry count loosened from `>= 15` to `>= 14`
  (same pattern earlier slices used when the count changed).
- `verify_v2_phaseB1` generator list updated to the five survivors.
- `verify_v2_phaseB5b_stories.py` — the slice's green checkpoint
  (14 checks): the workbench sequence (read → use_skill → stage)
  produces a validated draft story set with honest pins and the
  generator's quality bar (acceptance criteria); a bad draft is still
  rejected; the old tool is gone from registry, disk, and imports.

**Slice B5b — retire the IA decision generator (2026-07-19)**

Third generator retirement, same template as B5: IA decisions are now
built by the workbench path — read the flows they build on,
`use_skill("ia_decision")` for the house method, `stage_artifact` with
honest pins — instead of a monolithic one-shot tool.

**Removed**

- `generate_ia.py` (the tool, its module prompt, the output
  contract). The registry drops to 13 tools. The system prompt's
  workbench-path rule now covers `user_flow`, `user_story`, and
  `ia_decision`.

**Changed**

- `validate_ia` physically moved to `app/tools/validators.py` — the
  contract survives the tool. `stage_artifact` and `main.py` import the
  shared function.
- `expertise/ia_decision.md` rewritten PROCEDURAL: the house method as
  five ordered steps (gather grounding → choose principle → draft tree
  → record rationale → audit against style), with the output shape,
  pitfalls, and grounding discipline kept.
- `verify_expert_pattern` checks the retired type's expertise via its
  `use_skill` payload instead of a generator prompt; `validate_ia`
  imported from `validators.py`. 42/42 still green.
- `verify_v2_phaseB3` registry count loosened from `>= 14` to `>= 13`.
- `verify_v2_phaseB1` generator list updated to the four survivors.
- `verify_v2_phaseB5b_ia.py` — the slice's green checkpoint
  (13 checks): the workbench sequence (read → use_skill → stage)
  produces a validated draft IA with honest pins and the
  generator's quality bar (rationale); a bad draft is still
  rejected; the old tool is gone from registry, disk, and imports.

**Slice B5b — retire the persona generator (2026-07-19)**

Fourth generator retirement, same template as B5: personas are now
built by the workbench path — read the rules/tokens they build on,
`use_skill("persona")` for the house method, `stage_artifact` with
honest pins — instead of a monolithic one-shot tool.

**Removed**

- `generate_persona.py` (the tool, its module prompt, the output
  contract, context-building, and HTML rendering). The registry drops to
  12 tools. The system prompt's workbench-path rule now covers
  `user_flow`, `user_story`, `ia_decision`, and `persona`.

**Changed**

- `validate_persona` physically moved to `app/tools/validators.py` — the
  contract survives the tool. `stage_artifact` imports the shared function.
- `expertise/persona.md` rewritten PROCEDURAL: the house method as
  six ordered steps, retaining UX research discipline (observable behaviors,
  paired goals/frustrations). Stage 2 HTML render instructions removed
  (deferred to Phase C renders table).
- `verify_expert_pattern` checks the retired type's expertise via its
  `use_skill` payload. 42/42 still green.
- `verify_v2_phaseB3` registry count loosened from `>= 13` to `>= 12`.
- `verify_v2_phaseB1` generator list updated to the two survivors.
- `verify_v2_phaseB5b_persona.py` — the slice's green checkpoint
  (14 checks): the workbench sequence (read → use_skill → stage)
  produces a validated draft persona with honest pins and the
  generator's quality bar; a bad draft is rejected; the old tool is
  gone from registry, disk, and imports.

**Slice B5b — retire the wireframe generator (2026-07-19)**

Fifth generator retirement, same template as B5: wireframes are now
built by the workbench path — read the IA/flows they build on,
`use_skill("wireframe")` for the house method, `stage_artifact` with
honest pins.

**Removed**

- `generate_wireframe.py` (the tool, its module prompt, the output
  contract, context-building, and HTML rendering). The registry drops to
  11 tools. The system prompt's workbench-path rule now covers
  `wireframe`.

**Changed**

- `validate_wireframe`, `BUILTIN_COMPONENTS`, and
  `extract_component_names` moved to `app/tools/validators.py`.
  `stage_artifact` imports the shared functions.
- `expertise/wireframe.md` rewritten PROCEDURAL: the house method as
  five ordered steps, retaining UX design discipline (structural regions,
  archetypes). Stage 2 HTML render instructions removed (deferred to
  Phase C renders table).
- `verify_expert_pattern` checks the retired type's expertise via its
  `use_skill` payload. (The `craft_html` checks still run independently
  and pass).
- `verify_v2_phaseB3` updated to use `stage_artifact` in its scripted
  LLM test; registry count loosened from `>= 12` to `>= 11`.
- `verify_v2_phaseB1` generator list updated to the single survivor.
- `verify_v2_phaseB5b_wireframe.py` — the slice's green checkpoint
  (14 checks).

**Slice B5b — evaluate edge_cases generator retirement (2026-07-19)**

The final monolithic generator, `generate_edge_cases.py`, was evaluated
for retirement to the workbench path. It was **preserved in service**
and not retired. The workbench cannot currently replicate its analytical
depth (the `flow_state_analysis` subagent's exhaustive node-by-node
walk) without bloating the main loop. Retirement is deferred to Phase C
(slice C1), when first-class subagents are added to the workbench.
The loop registry remains at 11 tools.

**Slice B6 — conversation as memory and compaction (2026-07-19)**

The loop now retains conversation context across turns within a session leg, with a two-stage compaction strategy to bound the context window (Architecture §7).

**Added**

- `COMPACTION_BUDGET_CHARS` (400,000) and `TOOL_RESULT_CAP_CHARS` (40,000) limits in `app.core.config.py`.
- **Stage 1 (Truncation)**: Individual oversized tool results are immediately capped at `TOOL_RESULT_CAP_CHARS` when appended to the context. A `[truncated — re-read for full content]` notice is appended to prompt the model to fetch specifics if needed.
- **Stage 2 (Compaction)**: When the total context size exceeds `COMPACTION_BUDGET_CHARS`, older tool result contents are entirely replaced with `[compacted]` until the budget is met. The rest of the conversation and tool execution history is retained.
- `_append_uncompacted` and `compact_messages` logic in `app.agents.loop.py`, ensuring context is incrementally assembled in the loop from `list_events(after_seq)`.
- `verify_v2_phaseB6.py` — the slice's green checkpoint (8 checks, scripted LLM, rolled back). Verifies that the LLM sees previous turns (cross-turn memory), that large artifacts trigger stage 1 capping, and that stage 2 budget exhaustion trims the oldest tool result while retaining conversation flow. Also verifies parked-state resumes (ask_designer).

**Slice B7 — guidance docs (2026-07-19)**

The final slice of Phase B. The loop can now persist and recall standing guidance from the designer, keeping its preferences aligned across sessions without needing them restated.

**Added**

- `guidance` table in `schema.sql` — an append-only log of guidance text by project and level.
- `propose_guidance_update` tool — allows the model to propose an update when the designer asks it to remember a rule.
- `guidance.proposed` event and `PendingGuidanceProposal` — the proposal parks the session in `parked_on_user` state (similar to `ask_designer`), surfacing the `GuidanceCard` in the UI.
- Context injection — the latest guidance row for the project is fetched via `control.get_guidance()` and injected into the loop's system prompt during `assemble_messages`.
- `verify_v2_phaseB7.py` and `verify_v2_phaseB.py` — green checkpoints for the slice and the complete Phase B exit gate, respectively.

Phase B is now complete.

### v2 Phase A — the loop and the stream (2026-07-19)

The LangGraph planner/executor graph and the blocking `POST /runs` are gone;
in their place, a native tool-use while-loop runs inside durable, streamed
sessions. The seven tools and the artifact store are untouched — this phase
changed the engine, not the tools.

**Added**

- `sessions` + `events` tables (control plane): the session state machine
  (`running | parked_on_user | parked_on_review | done`), per-leg budget
  counters, and an append-only per-session event log (`app/db/control.py`).
- Append-only JSONL transcripts per session behind a storage interface
  (`app/services/transcripts.py`, local dir via `TRANSCRIPT_DIR`; object
  storage arrives in Phase D). The transcript is the checkpoint: resume =
  replay, and completed tool calls are re-observed, never re-executed.
- `app/agents/loop.py` — the v2 session engine: assemble context from the
  transcript → streamed model call with NATIVE tool schemas → execute tool
  calls → append events → check rails → repeat until the model stops.
  Rails ported from v1 (token ceiling, wall clock, step limit) but budget
  exhaustion now injects a "wrap up now" turn instead of hard-truncating;
  retry-with-backoff on provider errors; compaction/fallback stubs for B/D.
- `LLMClient.chat_tools`: streamed native tool calling on the one hardened
  path (OpenAI-compatible: OpenRouter / DeepSeek v4 flash / Groq).
  `chat_json` unchanged for the tools' internal structured calls.
- Streamed session API: `POST /sessions/{id}/messages` (SSE event protocol:
  `session.state`, `assistant.delta`, `tool.started/finished`,
  `artifact.staged`, `review.requested`, `review.resolved`,
  `budget.warning`, `turn.finished`, `error`), `POST /sessions/{id}/replay`,
  `GET /sessions/{id}/state`, `GET /sessions/{id}/events`. Each turn runs in
  a worker thread that owns it to completion — a client disconnect abandons
  the projection, never the turn.
- Frontend consumes the live stream: the activity timeline renders `tool.*`
  events as they happen (replacing the fake post-hoc `reasoning_log` drip),
  text deltas stream into the reply, staged artifacts appear as chips live,
  and a parked review card reloads from session state after a refresh.
- `verify_v2_phaseA.py` — the exit gate (28 checks, scripted LLM, rolled
  back): v1-equivalent artifacts, crash replay without duplicate rows (both
  crash points), well-formed ordered event stream, blast-radius park +
  decision-message resume, no LangGraph import anywhere.

**Changed**

- The blast-radius review pause is a session state (`parked_on_review`) and
  a `review.requested` event, not a graph node: resume is a decision message
  on the same session, applied deterministically by the harness.
- Chat persistence: the assistant message stored per turn is now the model's
  real closing reply, not a canned status line.

**Removed**

- `agents/graph.py`, `agents/checkpointer.py`, the JSON-in-text action
  protocol, synchronous `POST /runs` and `POST /runs/{id}/resume`, and the
  v1 engine verify suites (`verify_phase1..4`, `verify_projects`) that
  exercised them. Dependencies dropped: `langgraph`,
  `langgraph-checkpoint-postgres`, `langchain-*`, `psycopg[binary]`.
- Claude (Anthropic SDK) is temporarily not selectable for session turns —
  the v2 loop ships one conformance-tested tool-calling path (Architecture
  §14.5); the option is disabled in the UI until an Anthropic path is added.

**Known gaps (deliberate, later phases)**

- Cross-turn conversation memory, `ask_designer`, idempotency keys on
  `stage_artifact`, and real compaction land in Phase B; renders table and
  policy gate in C; worker pool, object storage, and reconnect fan-out in D.
