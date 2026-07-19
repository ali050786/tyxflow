# TyxFlow v2 — Implementation Roadmap

**For:** the coding agent implementing the v2 architecture.
**Read first:** `tyxflow-v2-architecture.md` (the target design). This roadmap turns that design into an ordered, verifiable build. **Do not implement it all at once.** Ship one phase, pass its exit gate, stop. Each phase leaves the product working.

---

## Rules of engagement (apply to every phase)

1. **The artifact store schema is load-bearing and stays intact.** Immutable rows, lineage, pinned `depends_on`, one-approved-per-lineage, `approve_artifact()`, the staleness view, the impact walk — never alter these unless a phase explicitly says so. When in doubt, treat the store as read-only contract.
2. **Every phase ends with a `verify_v2_phase<N>.py` script** in the style of the existing `verify_phase0..4.py`: independent checks, rolls back test writes, prints `N/N checks passed`. A phase is not done until its script is green. This is the exit gate.
3. **One phase per PR/branch.** Do not start the next phase's work in the current one, even if it looks easy. The point of phasing is a working product at every step.
4. **Additive over destructive.** Prefer new tables/modules alongside old ones; delete v1 code only in the step that replaces it, and only after the replacement's verify script is green.
5. **No secrets in the repo, ever.** Env vars only (existing rule).
6. **Update `CHANGELOG.md` under `## Unreleased` and add a `progress_NN.md`** for each phase, matching the existing progress-log format.
7. **If a step is ambiguous, stop and ask** — do not guess at a schema or protocol change.

---

## Phase map (what each phase delivers)

| Phase | Delivers | Product is usable after? | Depends on |
|---|---|---|---|
| **A** | Native tool-use loop + streamed sessions, replacing LangGraph | Yes — same artifacts, now live-streamed | — |
| **B** | The workbench (read tools + validated write + `ask_designer`), skills, conversation-as-memory | Yes — quality + interactivity jump | A |
| **C** | Subagents + sidechains, renders table, policy gate + first hooks | Yes — heavy craft + governance | B |
| **D** | Cloud: auth, worker pool, fan-out, background jobs, session fork | Yes — multi-tenant product | C |
| **E** | UX-native capabilities (divergence, critique, consistency, traceability) | Yes — the differentiators | C (D optional) |

A and B are where the product transforms. Do them first and well; C–E are independent tracks after B.

---

## Phase A — The loop and the stream

**Goal:** replace the LangGraph planner/executor/review graph with a single native tool-use while-loop, and replace synchronous `POST /runs` with durable, streamed sessions. **Keep the existing seven tools exactly as they are** — this phase changes the engine, not the tools, so the artifacts produced must be byte-for-byte plausible against v1.

**Build**

1. **Session + event tables** (control plane): `sessions` (id, project_id, status: `running|parked_on_user|parked_on_review|done`, budget counters) and `events` (append-only: session_id, seq, type, payload, created_at). Transcripts as append-only JSONL in object storage (local dir behind an interface for now; real object storage in D).
2. **The loop** (`agents/loop.py`, replacing `graph.py`): assemble context → call model with native tool schemas (streamed) → collect tool calls → execute each → append events → check rails → repeat until the model stops. Wrap the existing seven tools as native tool definitions (reuse `to_llm_tool_definition`, but as real tool-use, not JSON-in-text).
3. **LLM client**: extend the provider abstraction for streaming + native tool calling against **OpenRouter / DeepSeek v4 flash** (the one hardened path). Keep `chat_json` for internal loops that still need it.
4. **Rails, ported**: token ceiling, wall-clock, step limit — but on budget exhaustion inject a "wrap up now" turn instead of hard-truncating.
5. **Recovery, new**: retry-with-backoff on provider errors; reactive compaction stub (real compaction in B); fallback is a no-op for now (single model).
6. **Streaming endpoint**: `POST /sessions/{id}/messages` opens the turn; SSE stream emits the event protocol (§11 of the architecture): `session.state`, `assistant.delta`, `tool.started/finished`, `artifact.staged`, `review.requested`, `question.asked`.
7. **Frontend**: swap the fake post-hoc `reasoning_log` drip for live event consumption. Timeline renders `tool.*` events as they arrive. Review card now streams from `review.requested`.
8. **Review as an event, not a graph node**: the blast-radius pause becomes a `parked_on_review` session state; resume is a new message, not `resume_run`.

**Delete:** `agents/graph.py`, `agents/checkpointer.py`, the synchronous `POST /runs` and `resume_run` handlers, LangGraph dependency.

**Do NOT touch:** the seven tools' internals, the artifact store, renderers, canvas editing.

**Exit gate (`verify_v2_phaseA.py`):**
- A session driven by a real request produces the same artifact types v1 produced for that request.
- Killing the worker mid-turn and replaying the transcript resumes without duplicate rows (idempotency key on writes — see B if not yet needed, but the replay must not double-write).
- The event stream emits a well-formed, ordered event sequence for a full run.
- A blast-radius change parks the session and resumes correctly on a decision message.
- No LangGraph import remains.

---

## Phase B — The workbench

**Goal:** unbundle the monolithic `generate_*` tools into a workbench the model drives, convert expertise docs to on-demand skills, and reverse the "chat is never seen" rule so conversation becomes working memory. This is the quality phase.

**Build**

1. **Read tools**: `search_artifacts(query, type?, status?)` (index rows only, never full content), `read_artifact(id|lineage_id, version?)`, `get_design_system_brief(brand?)`, `walk_impact(lineage_id)`, `get_staleness(id)`, `run_diff(staged_row_id)`. These wrap existing `db/artifacts.py` and `db/impact.py` functions — thin adapters, no new store logic.
2. **The write path**: `stage_artifact(type, content, depends_on, lineage_id?, reasoning)` — the single write tool. Move the per-type validators (`validate_flow`, `validate_ia`, and the rest) into it; on validation failure, return errors as the tool result so the model iterates. Attach an **idempotency key** (transcript event id) so replay re-observes instead of re-inserting. Enforce the `depends_on` honesty check (referenced rows must have been read this session).
3. **`ask_designer(question, options?)`**: parks the session `parked_on_user`; the answer arrives as the next user message. System prompt: batched, decision-worthy questions only, as a pre-generation mini-brief.
4. **Skills**: give each `expertise/*.md` a one-line description surfaced in the system prompt; load full content only on `use_skill(name)`. Make `user_flow.md` (and others as you go) more *procedural* — encode the house method (steps), not just knowledge.
5. **Retire the monolithic generators one type at a time**, flow first (it gains most from iteration). Each retirement: prove the workbench produces an equal-or-better flow, then delete `generate_user_flow.py`. Repeat per type.
6. **Conversation as memory**: feed transcript history into context assembly. Add graduated compaction stages 1–2: per-tool-result caps (truncate a huge `read_artifact` with a "re-read for full" note) and oldest-tool-result trimming. Full summarization deferred to D.
7. **Guidance docs (project level)**: a `guidance` table (one current text per project, prior versions kept append-only); inject at context position 3; `propose_guidance_update(level, text, reason)` writes only after a designer confirms via a card.

**Do NOT touch:** the store schema, canvas editing, the loop from A (only extend its tool list and context assembler).

**Exit gate (`verify_v2_phaseB.py`):**
- A vague request triggers `ask_designer` before generating (no silent guessing).
- A deliberately invalid staged flow returns validator errors and the model corrects on a later turn.
- `stage_artifact` with a `depends_on` referencing an unread row is rejected.
- Replaying a turn that staged an artifact produces no duplicate (idempotency verified).
- A follow-up ("make her more skeptical") refines the prior artifact rather than cold-starting.
- At least the flow generator is fully replaced by the workbench and deleted; artifacts still validate.
- A confirmed `propose_guidance_update` appears in later context assembly.

---

## Phase C — Subagents, renders, governance

**Goal:** first-class isolated subagents, move rendering out of immutable rows, and generalize the review pause into a policy gate with the first deterministic hooks.

**Build**

1. **Subagent dispatch**: `dispatch_specialist(name, task)` reading definitions (markdown + frontmatter: prompt, allowed tools, model, budget). Each runs an isolated mini-loop, writes a **sidechain transcript** (separate file, linked from a parent event), returns only summary + staged row ids. Tokens count against the session budget.
2. **Port `html_crafter`**: move the v1 two-stage draft→lint→critique HTML loop into a subagent.
3. **Renders table**: `renders(artifact_row_id, design_system_version, html, created_at)`. Stage-2 HTML lands here, not in the row. **Drop `rendered_html` from new rows.** Existing store is dev data — no backfill (per decision §14.4); inspector reads renders table only, live-re-renders if absent.
4. **Policy gate** (`policy.py`): deny-first evaluation on every tool call — reads always allow, draft writes allow (surfaced), `approve/reject` are impossible (not tools), high blast radius injects the review pause, budget crossings warn. Replaces A's hard-coded review handling.
5. **First pre-write hooks**: hook interface firing on `stage_artifact`; pilot with an accessibility lint on staged wireframes (failure returns to the model as a tool error → another iteration). Webhooks deferred to D.

**Do NOT touch:** store schema beyond adding `renders` and dropping `rendered_html` from the write path; the loop's core.

**Exit gate (`verify_v2_phaseC.py`):**
- A subagent runs, writes a sidechain, and returns only a summary — its raw output never enters the parent transcript.
- A crafted HTML render lands in `renders`, keyed to the design-system version; the row has no `rendered_html`.
- The policy gate blocks any attempt to set `approved` via a tool; approval works only through the human endpoint.
- A staged wireframe failing the accessibility lint returns an error the model can act on.
- A high-blast-radius change still parks for consolidated review.

---

## Phase D — Cloud and scale

**Goal:** make it a real multi-tenant product.

**Build**

1. **Control-plane auth**: orgs → users → projects → sessions; JWT sessions (API keys later); per-org token budgets and rate limits at the gateway.
2. **Stateless gateway** (N replicas): REST for CRUD, SSE/WS per open session, event fan-out.
3. **Worker pool + queue**: Postgres-backed `SELECT ... FOR UPDATE SKIP LOCKED` dispatch (Redis/SQS only if scale demands). One active session = one worker slot; parked sessions cost nothing.
4. **Object storage** for transcripts/sidechains (replacing the local-dir interface from A); **Redis pub/sub** for fan-out; client reconnect replays from `events` + subscribes.
5. **Background jobs = headless sessions**: first job is the nightly **staleness sweep** (find stale artifacts, stage refreshed drafts, leave review cards). Same engine, no human attached, stricter budget.
6. **Full summarization compaction** (stage 3) — long sessions are now real. Use a purpose-built prompt that preserves decisions/constraints/preferences, not a generic summarizer.
7. **Org-level guidance docs** + **post-event webhooks** (Slack/Jira/export on `artifact.staged|approved|session.done`).
8. **Session fork**: branch a transcript at any point (replay makes this cheap).

**Exit gate (`verify_v2_phaseD.py`):**
- Two orgs cannot see each other's projects/artifacts/sessions.
- Concurrent sessions run on the worker pool without cross-talk; a killed worker's session is re-picked from the queue and replayed.
- The staleness sweep runs headless and leaves review cards.
- A forked session diverges without mutating its parent.
- Per-org budget enforcement triggers a warning and a graceful stop.

---

## Phase E — UX-native capabilities (the differentiators)

**Goal:** the behaviors no other platform has. Independent of D; needs C's subagents + hooks. Ship these one at a time — each is a product feature on its own.

1. **Divergence as a native move**: fork a lineage into N parallel candidates from one brief, held side-by-side in the canvas; converge by approving one, losers kept superseded (answerable "why not that direction" forever).
2. **Standing critique**: a `design_critic` subagent (or hook) evaluating staged artifacts against Nielsen heuristics, WCAG, and the project guidance doc — severity + specific fixes, before the designer sees it.
3. **Consistency enforcement**: on stage, walk approved artifacts of the surface and flag contradictions (naming, pattern, interaction), enabled by the dependency graph.
4. **Traceability walk**: first-class "why does this exist" (forward: element → story → persona → research) and "what's now suspect" (reverse from a changed upstream) queries over `depends_on`.
5. **Decaying decisions**: artifacts carry an evidence basis + freshness signal; contradicting research flags a persona *challenged* and walks the graph to everything downstream.

Each: define exit checks in a `verify_v2_phaseE_<feature>.py` before building. Pick the order by product priority — divergence and consistency are the two most likely to make a designer say "nothing else does this."

---

## What to build first, in one line

Phase A, then Phase B. Everything the product needs to feel transformed — live streaming, iteration, dialogue, memory — is done by the end of B, before any cloud or UX-native work begins. Do not skip ahead; the gates exist so each phase is a place you can safely stop.
