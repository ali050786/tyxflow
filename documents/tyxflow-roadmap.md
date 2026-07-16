# TyxFlow — Build Roadmap

## What TyxFlow Is

TyxFlow is an AI system that helps design and maintain enterprise UX (screens, flows, personas, information architecture, design systems) as a **living, versioned body of work that stays internally consistent as requirements change**, instead of a one-time generation output.

**The problem it solves:** existing AI design tools (Magic Patterns, Figma Make, Google Stitch, UX Pilot, etc.) generate or iterate on individual screens well, but none of them reason about the *consequences* of a change across a whole product. In real enterprise UX work, a request like "reduce the registration flow from 8 screens to 5" has ripple effects (other flows that reference those screens, audit logs, business rules, brand-specific variants), and today a human designer manually tracks and resolves all of that by hand, every time, forever, as the product evolves. Nothing on the market does this well.

**What TyxFlow does differently:** it treats every UX artifact (persona, research finding, information architecture decision, wireframe, business rule, screen) as a **versioned, dependency-linked object**, not a static file. When one artifact changes, TyxFlow traces what else depends on it, flags what needs re-evaluation, and only asks a human for input when a decision is genuinely ambiguous or high-impact; otherwise it resolves automatically using the latest *approved* version of everything it depends on.

**How it works, architecturally:** a single **planning loop** (in the spirit of Claude Code / Manus-style agentic harnesses) that, given a request, decides which of its available **tools** to call, in whatever order the specific request actually requires, then reads and writes its results to a durable, versioned **external memory store** (Neon Postgres). Full architecture, schema, and stack: see `tyxflow-technical-document.md`.

**Product shape (v1):** solo-user, web-first, chat-left / artifact-workspace-right split view. Wireframes and flows are structured JSON (diffable, renderable later). See Technical Document §2.

**Who it's for / current status:** an independent personal project (Blinkwiser), built and tested against a synthetic, self-designed multi-brand enterprise design system, not built on or derived from any client or employer data or prior work. Early-stage; this document tracks build sequence and is expected to change as building teaches things planning can't.

---

## UX Artifact Taxonomy (Canonical)

The full set of deliverables a rigorous enterprise UX process produces. Every tool TyxFlow builds maps to producing, updating, or validating one of these types. **User stories with acceptance criteria** and **edge cases / system states** are first-class, not optional.

**1. Discovery / Research** — research plan · interview/survey findings · competitive analysis · stakeholder requirements & business goals · analytics review · domain/regulatory context

**2. Definition** — personas · **user stories** (*"As a [role], I want [goal], so that [benefit]"* with explicit acceptance criteria) · jobs-to-be-done · problem statements · success metrics per flow · business rules & constraints · technical constraints · accessibility requirement level

**3. User Flows & Information Architecture** — **user flows** (step-by-step task paths including branches, not just happy path) · journey maps · site maps/navigation · content inventory · alternate paths (cancel, backtrack, abandon)

**4. Edge Cases & System States** (most commonly skipped, highest source of rework) — empty states · error states (validation/system/network) · loading/pending · permission-denied · first-time vs. returning user · partial completion/save-and-resume · session timeout · concurrent edit conflicts · boundary conditions · offline/degraded connectivity

**5. Interaction Design** — wireframes (low-fi → mid-fi) · interaction pattern selection with rationale · component state diagrams (default/hover/focus/active/disabled/loading/error/success) · microcopy & UX writing · form validation logic · responsive behavior

**6. Visual & System-Level Design** — design system components/tokens · multi-brand variants · visual hierarchy

**7. Validation** — usability testing plan + findings · accessibility audits · A/B hypotheses · stakeholder sign-off record

**8. Handoff** — developer-ready specs · interactive prototype · handoff annotations explaining intent

**9. Post-Launch** — monitoring plan · feedback capture loop · iteration backlog

---

**This is a living document.** Phases are the current best guess at sequencing, not a locked plan. After each phase, add a "what we learned / what changed" note. If a phase reveals the architecture needs to change, update the docs rather than working around them silently. Resist expanding this into a bigger plan before Phase 1 starts: the roadmap gets more accurate by building.

**Architecture note:** earlier drafts framed TyxFlow as a fixed pipeline of named agents run in sequence. Current architecture is one planning loop + a shared toolset + durable external memory. The loop plans fresh per request and can skip any step; tools record what they actually used (`depends_on`, version-pinned) rather than being gated by prerequisites. Full detail: Technical Document §3 and §5.

---

## Phase 0 — Foundation Decisions

Goal: lock just enough scaffolding that Phase 1 has somewhere to live.

- [x] Confirm tech stack per Technical Document §6: FastAPI + LangGraph (chosen specifically for loop execution, `recursion_limit`, and Postgres checkpointing + `interrupt()`), Vite + React frontend, **Neon Postgres as the single store for everything persistent** (artifacts, pgvector embeddings, LangGraph checkpoints). Appwrite is dropped from the stack (see Technical Document §6 for the reasoning).
- [x] Dev/harness-testing APIs locked for Phase 0-3: **OpenRouter (free models) and Groq**. Claude API reserved for output-quality testing only. Ollama on the M3 remains a local iteration option; Together AI stays deferred for future fine-tuning.
- [x] Create the `artifacts` table in Neon exactly per **Technical Document §5** (the schema contract): `row_id`, `lineage_id`, `version`, `parent_version_id`, `design_system_id`, `brand_id` (null = shared across brands), `forked_from`, `type`, `status`, `content` (JSONB — the artifact itself), `depends_on` (version-pinned `{lineage_id, version}` pairs), `created_by` (human vs. tool actor), `created_at`, `reasoning`. Versioning rules (immutable rows, one approved per lineage, transactional supersede flip) and the staleness definition are in §5.2–5.3; implement them as written, don't improvise. → `backend/app/db/schema.sql`, applied with `python -m app.db.migrate`
- [x] Create the staleness view (§5.3): an artifact is stale iff any pinned dependency has a newer approved version. Computed at query time, never stored. → `artifact_staleness` view in `schema.sql`
- [x] Set up **one** synthetic design system (single `design_system_id`) with **two brands inside it**: shared components (`brand_id = null`), at least one brand-specific fork (`brand_id` set, `forked_from` set), and a couple of business rules. This is the test fixture for everything downstream. Multi-design-system support is schema-ready but deliberately out of scope. → `python -m app.db.seed` (AuraBank + ApexCapital; ApexCapital forks the shared Button)
- [x] Set up the droplet basics per Technical Document §9: env-var secrets + `.gitignore` from first commit, bearer-token middleware on FastAPI, Nginx + HTTPS, basic rate limiting. → middleware + slowapi in the app; Nginx/systemd/certbot configs and runbook in `deploy/`
- [x] Define the v0 request/response shape: a natural-language request in; a run result out (artifacts created/updated + the plan and reasoning that produced them), rendered as chat-left / artifact-panel-right per Technical Document §2. → `backend/app/api/schemas.py` (`RunRequest` → `RunResult`), served at `POST /api/v1/runs`

**Exit criteria:** you can insert an artifact row manually and it satisfies the schema contract: non-null `design_system_id`, version-pinned `depends_on` reflecting what was actually used, valid `created_by` actor, and the staleness view returns correct results for a hand-built two-artifact chain. → verified mechanically by `python -m app.db.verify_phase0` (17/17 checks)

### Phase 0 — what we learned / what changed

- **The schema contract is enforced by the database itself, not by convention:** immutability, the one-approved-per-lineage invariant (partial unique index), mandatory version pinning in `depends_on` (validated against existing rows), and the transactional supersede flip (`approve_artifact()` SQL function; `approved`/`superseded` cannot be set any other way). `verify_phase0` proves the exit-criteria chain *and* that every forbidden write is rejected.
- **§5.4 fork semantics fall out of the schema for free:** a fork pins the shared version it diverged from in `depends_on`, so approving a new shared version makes the fork show up in the staleness view (flag-for-review) with no extra machinery — verified.
- **Verification needs real Postgres:** PGlite (WASM Postgres) was tried as a zero-install test database and crashes its connection on any plpgsql `RAISE` — fine for toy queries, unusable for this schema. Local verification runs against a throwaway Postgres 17 instance; the same three commands run against Neon.
- **Applying to Neon is deliberately a no-thought step:** with `DATABASE_URL` set in `backend/.env`, run `python -m app.db.migrate && python -m app.db.seed && python -m app.db.verify_phase0`. Droplet provisioning follows `deploy/README.md` when deployment is actually needed; nothing in Phase 1 blocks on it.
- **The Phase-1 boundary is explicit:** the planner/tool in `app/agents/` is still the mock scaffold behind the real v0 API shape. Phase 1 replaces it with the LLM loop that writes to the artifact store — the store, its rules, and the API contract it must produce are now fixed.

---

## Phase 1 — The Loop, With One Tool

Goal: prove the planner → tool-call → memory-write → reasoning-log cycle works end to end, with safety rails and tracing from day one. Not "build a good persona generator": prove the harness, using one tool.

- [x] Decide the first tool: `generate_persona` (default) or `generate_user_stories`; pick whichever you can judge output quality on most confidently → `generate_persona` (kept the default; the Phase 0 scaffold already pointed there)
- [x] Build the planning step: given a request, the model produces a task plan → LLM planner node in `backend/app/agents/graph.py`; plans one step at a time, re-evaluated after every tool result (plan → act → observe → repeat)
- [x] Build the one tool as a structured LLM call producing structured JSON output (`content`), written to the artifact store as `status: draft` with `depends_on` and `reasoning` populated → `backend/app/tools/generate_persona.py`; reads approved business rules + brand tokens, pins them in `depends_on`
- [x] **Wire Langfuse from the first run**: every run gets a `run_id`, traced end-to-end (tokens, cost, latency, tool calls). Never debug blind → `backend/app/core/tracing.py` (run trace + step spans + langfuse.openai generation capture); keys live in `backend/.env` (JP region), first real run traced and inspected
- [x] **Build the safety rails into the loop now** (Technical Document §3): `recursion_limit` (~25), per-run token/cost ceiling, wall-clock timeout, graceful "out of budget, here's where I got to" termination → all three rails verified by forcing each limit
- [x] **Enable the LangGraph Postgres checkpointer on Neon now**, even though nothing interrupts yet: Phase 4's human-review pause is an `interrupt()` on top of this, and retrofitting checkpointing later is painful → `backend/app/agents/checkpointer.py`, `thread_id` = `run_id`, verified retrievable
- [x] Confirm the reasoning log captures *why* the planner chose the tool, not just that it did → planner must emit `reasoning` per decision ("name the alternative you rejected"); stored on the plan step and in the run log
- [x] Manually flip an artifact to `approved` via the transactional approval action (which must handle the supersede flip even when there's no predecessor) → `POST /api/v1/artifacts/{row_id}/approve`; both the no-predecessor case and the v2-supersedes-v1 flip verified

**Exit criteria:** request in → plan → correct tool called → versioned artifact written → traced in Langfuse → loop terminates correctly, including when forced past its iteration/budget limits. → **fully met**: 17/17 mechanical checks (`python -m app.agents.verify_phase1`, scripted LLM, rolled back) **plus** the real end-to-end run on Groq (`--real`, 3/3): planner reasoned, persona written grounded in approved business rules, traced in Langfuse; also exercised manually through the UI

### Phase 1 — what we learned / what changed

- **The planner plans one step at a time, not a whole task list up front.** The loop is plan → act → observe → repeat; the "plan" surfaced in the API is the accumulated why-trail of decisions actually taken. This matches §3 better than a big upfront plan the loop would then blindly execute, and Phase 2's "different decisions for different requests" test falls out naturally.
- **Budget/usage lives in checkpointable state, not in objects.** Token counts are plain ints in the LangGraph state (the checkpointer serializes every step), and each node uses a short-lived usage tracker that folds back into state. The rails read settings at check time, which also makes them trivially forceable in verification.
- **Verification can stay rollback-safe even though the loop commits.** `app.db.database.override_connection()` routes every artifact write in a run through one transaction the verify script rolls back — necessary because artifact rows are immutable and a committed test row is permanent. Checkpoint rows do persist; they're operational data, not artifacts.
- **The scripted-LLM seam is the mock boundary.** `app.core.llm.set_client_override()` swaps in a deterministic client, so loop mechanics are verifiable offline and provider flakiness (free-tier 429s) never blocks harness testing.
- **Langfuse v4 renamed its span API** (`start_as_current_span` → `start_as_current_observation`; trace attributes via `propagate_attributes`; trace I/O via `set_trace_io`). Caught on the first real run; keep the SDK's actual surface, not the docs' v2/v3 examples, as the reference.

---

## Phase 2 — Second and Third Tools, Real Planning Decisions

Goal: force the planner to make real choices between tools; first genuine test of "plan, don't pipeline." User stories and user flows come early because IA and wireframes are meaningless without testable requirements and a defined flow underneath.

- [x] Add `generate_user_stories`: reads approved personas, produces stories with explicit acceptance criteria → `backend/app/tools/generate_user_stories.py`; acceptance criteria are validated (≥2 testable criteria per story or the output is rejected)
- [x] Add `generate_user_flow`: reads approved user stories, produces the step-by-step path *including branches* (cancel, backtrack, error exit) as a JSON graph (nodes/edges, Mermaid-renderable) per Technical Document §2 → `backend/app/tools/generate_user_flow.py`; `validate_flow` enforces the graph contract (referential integrity, one start, ≥1 end, cancel/back + error branches mandatory), `flow_to_mermaid` renders it
- [x] Test the full-chain request ("design a new registration flow"): planner sequences persona → user stories → user flow → verified live on Groq (`verify_phase2 --real`): all three tools, in order, each grounding on the previous step's draft via `*_row_ids`
- [x] Test the partial request ("write acceptance criteria for this existing flow"): planner skips persona/flow generation entirely → verified live: only `generate_user_stories` called (after adding an explicit scope rule to the planner prompt — see learned note)
- [x] Confirm `depends_on` pins the exact versions actually used → mock checks assert the exact `{lineage_id, version}` pairs, including in-run draft pins; confirmed on the committed real rows too
- [x] Deliberately create staleness: approve a *new* persona version after user stories consumed the old one, and confirm the **staleness view** (Phase 0) correctly reports the user stories as stale. The loop doesn't need to *act* on staleness yet (that's Phase 4); the mechanism just has to detect it correctly → stories flip to stale with pinned-v1-vs-latest-v2 detail; the flow (whose pinned stories are still latest approved) correctly stays fresh

**Exit criteria:** the planner demonstrably makes different tool-call decisions for different request types, and the staleness view catches a real staleness case created by normal operation. → **fully met**: 18/18 mechanical checks (`python -m app.agents.verify_phase2`, scripted LLM, rolled back) plus 8/8 on real Groq runs (`--real`): the full-chain and partial requests produced demonstrably different tool sequences.

### Phase 2 — what we learned / what changed

- **Single-run chains need the §5.2.3 draft escape hatch.** Tools read latest-approved by default, but in one run the upstream persona is still a draft. The new tools take optional `*_row_ids` arguments so the planner can explicitly target drafts produced earlier in the same run ("unless a request explicitly targets a draft"); `depends_on` pins them exactly, and the staleness math works unchanged on draft pins. The live planner used the mechanism correctly without special-casing.
- **The real planner's failure mode was scope creep, not sequencing.** First live partial run correctly skipped persona generation but over-delivered a flow nobody asked for. Fixed with an explicit planner rule — "the request defines the scope; never add artifact types the user did not ask for" — and re-verified 8/8. Worth remembering for every future tool: the planner needs the boundary stated, not implied.
- **Validate structured output at the tool boundary, before the store.** `validate_flow` rejects unknown-node edges and happy-path-only graphs pre-insert, so the planner sees a tool error it can react to and no malformed artifact is ever persisted. The branch requirement (cancel/back + error) encodes the taxonomy's "alternate paths are first-class" rule as a hard contract.
- **Staleness detection needed zero new machinery**, as designed: approving persona v2 after stories consumed v1 flipped exactly the right artifacts in the Phase 0 view, with per-dependency detail, while downstream-of-fresh artifacts stayed fresh.

---

## Phase 3 — IA, Edge Cases, and Subagent Dispatch

Goal: prove on-demand subagent dispatch; bring IA and edge cases online (edge cases deliberately early: first-class taxonomy category, not polish).

- [x] Add `generate_ia`, consuming the user flow → `backend/app/tools/generate_ia.py`: validated navigation tree (unique snake_case ids) plus a mandatory rationale naming the organising principle chosen and the alternative rejected — IA is a decision record, not a sketch
- [x] Add `generate_edge_cases`: reads flow + IA, enumerates system states (empty, error, loading, permission-denied, first-time vs. returning, partial completion, timeout, concurrent-edit, boundary, offline) as its own versioned artifact type, `depends_on`-linked to the flow it covers → `backend/app/tools/generate_edge_cases.py`; the ten categories are a hard vocabulary, ≥5 distinct categories required, and every case must reference real flow nodes
- [x] Implement one on-demand subagent dispatch from within a tool call (e.g., deep research synthesis), not a pre-wired stage → `dispatch_subagent()` in `backend/app/agents/subagent.py`; `generate_edge_cases` dispatches a `flow_state_analysis` subagent (isolated LLM context, exhaustive per-node state inventory), then synthesizes the artifact from its output. Traced as its own span; tokens count against the run budget
- [x] Confirm the main loop's context stays clean when the subagent handles the heavy sub-task → proven with a marker planted in the subagent's raw output: it reached the dispatching tool's synthesis call but never appeared in any planner message or in the checkpointed run state

**Exit criteria:** five tools live (persona, user stories, user flow, IA, edge cases), planner sequences correctly per request, one subagent dispatch proven. → **fully met**: 19/19 mechanical checks (`python -m app.agents.verify_phase3`, scripted LLM, rolled back) plus 7/7 on a real Groq run (IA → edge cases sequenced, persona/stories/flow correctly skipped, all ten state categories covered live).

### Phase 3 — what we learned / what changed

- **Subagent isolation is a data-flow property, not an infrastructure one.** The minimal honest implementation is an isolated LLM context whose raw output returns only to the dispatching tool; the planner keeps seeing compact row-id observations. Budget and tracing deliberately stay shared (subagent tokens count against the run ceiling and appear as a span). No separate graph or process was needed at this scale.
- **Tool-boundary validation + the observe loop = live self-correction.** On the real run the model's first IA omitted `children` on a leaf node; validation rejected it pre-insert, the planner read the error observation, retried, and the second attempt passed. Strict contracts don't just protect the store — they give the loop something concrete to recover from. (Cost: one wasted generation; acceptable, kept strict.)
- **Making the category vocabulary closed did real work.** With the ten §4-category keys as a hard contract, the live model covered all ten unprompted, and "edge cases must span ≥5 distinct categories" turns the taxonomy's "most commonly skipped deliverable" claim into an enforced floor rather than a hope.

---

## Phase 4 — Diff / Impact as a Callable Tool  →  **Milestone: the demo**

Goal: the core differentiator. A tool the loop calls when a request implies a change to existing state.

- [x] Build `run_diff_analysis`: given a change, use the staleness view + recursive walk over `depends_on` to find everything downstream, including transitive effects → `backend/app/tools/run_diff_analysis.py` + `backend/app/db/impact.py` (one recursive CTE over the store; deliberately deterministic — no LLM call). Takes a **staged change** (a draft new version of an approved lineage, staged via `generate_user_flow` `revise=true`), diffs it structurally against the approved version, and persists a versioned `impact_analysis` artifact pinning everything it examined
- [x] Explicitly include edge-case artifacts in the walk: a flow change (8 screens → 5) must surface which edge cases tied to removed screens are now orphaned or need re-authoring, not just which flows/personas are affected. Silently orphaned edge cases are exactly the bug class that ships unnoticed → orphan detection intersects each case's `affected_flow_nodes` with the diff's removed nodes; verified to surface exactly the orphaned cases, per case, with the vanished node ids
- [x] Include brand-fork semantics (Technical Document §5.4): a shared-artifact change flags dependent brand forks for review rather than auto-propagating into them → the walk traverses `forked_from` as well as `depends_on`; forks of the changed lineage always classify needs-review
- [x] Test that the planner recognizes when a request requires this tool ("cut registration from 8 screens to 5" triggers diff analysis, not persona generation) → live run (`verify_phase4 --real`): the planner staged the revision then called `run_diff_analysis` unprompted, with no persona/story generation
- [x] Build the blast-radius heuristic: small/unambiguous changes auto-resolve; large/ambiguous ones pause the run via **LangGraph `interrupt()`** on the Phase 1 checkpointer, wait for the human decision in the artifact panel, then resume from the checkpoint → deterministic rules (orphaned edge cases or brand forks ⇒ review; impact set > `DIFF_REVIEW_IMPACT_THRESHOLD` ⇒ review; else auto-resolve); a dedicated review node calls `interrupt()`; `POST /api/v1/runs/{run_id}/resume` re-enters it with the decision (approve = the transactional §5.2.2 flip; reject = staged draft rejected)
- [x] Batch, don't drip: one consolidated review per change ("here's what auto-updated, here are the 3 things needing your call"), never one-by-one prompts → one `pending_review` payload per run, rendered as a single review card in the artifact panel with approve/reject driving the resume

**Exit criteria:** a staged change in the synthetic system correctly triggers diff analysis unprompted, surfaces everything it should (nothing it shouldn't), pauses for one consolidated human review, and resumes cleanly. → **fully met**: 28/28 mechanical checks (`python -m app.agents.verify_phase4`, scripted LLM, rolled back: direct + transitive dependents, exact orphan set, fork flagged, unrelated artifacts excluded, approve and reject paths, auto-resolve path never pauses) plus 7/7 on a real run (diff analysis unprompted, one pause, clean resume with the transactional flip).

### 🎯 Milestone: the Sudhir demo (end of Phase 4)

This is the first point where TyxFlow shows something no shipping tool does, so this is where the demo lives. The demo script, on the synthetic multi-brand system:

1. Show the artifact workspace: personas, stories, flows, IA, edge cases, all versioned and linked.
2. One request: *"Cut the registration flow from 8 screens to 5."*
3. TyxFlow runs diff analysis and pauses with one consolidated review: the flows affected, the edge cases orphaned by the removed screens, the brand fork that needs a human call.
4. Approve. Versions update transactionally; the why-trail shows the reasoning end to end.

The before/after of the artifact graph is the money shot. Everything shown is synthetic and independently built (Technical Document §11). Phases 1-3 are plumbing an audience can't see; this milestone keeps them honest about what they're building toward.

### Phase 4 — what we learned / what changed

- **The diff engine is deterministic on purpose — no LLM call.** The same staged change always yields the same blast radius: one recursive CTE over `depends_on` (+ `forked_from`) plus a structural diff. The LLM decides *when* to analyze; the store decides *what* is affected. This also made the walk cross-checkable against the staleness view: after the approve, exactly the artifacts the walk surfaced flip stale.
- **"Given a change" needed a concrete shape: the staged revision.** Diff analysis requires a draft vN+1 of an existing lineage to compare, so `generate_user_flow` gained `revise=true` — and its revise contract ("reuse surviving node ids verbatim") is what makes orphan detection meaningful: stable ids are how the engine tells a removed screen from a renamed one.
- **`interrupt()` re-runs its node from the top on resume.** So the pause lives in a dedicated review node: the executor writes the analysis (side effects before), the review node pauses (side effects strictly after the `interrupt()` call, which run exactly once on resume). The node also resets the wall-clock deadline post-resume so a human's thinking time never consumes the run's budget rail.
- **A revision must never pin its own predecessor in `depends_on`** — it would mark itself stale the moment it is approved. `parent_version_id` already carries that provenance.
- **Auto-resolve means "no pause", not "auto-approve".** A small unambiguous change completes the run but leaves the staged draft in the normal approval queue; nothing reaches `approved` except through the transactional action, human-triggered (review card or approve endpoint).
- **The impact analysis is itself a versioned artifact** (`impact_analysis`), pinning the staged draft, the approved baseline, and every impacted row — the consolidated review is a durable, staleness-tracked decision record, not a transient UI state.
- The workspace now reads the real store (`GET /api/v1/artifacts`, loaded on startup): mock artifacts and the frontend's local-only approve are retired; refresh shows Neon's truth.

---

## Phase 5 — Approval Gates UI, Conflict Detection, Feedback Memory

Goal: round out governance, all as tools/views the loop and user reach for.

- [ ] Grow the review UI out of the artifact panel (Technical Document §2): an approval-queue view of draft/in-review artifacts, with approve/reject/request-changes actions driving the transactional status flips
- [ ] `check_conflicts` tool: seed a deliberate contradiction into the synthetic system (business rule vs. stale approved artifact) and confirm the planner calls it and it surfaces the issue. Distinct from diff analysis: this catches *un-triggered drift*, not known changes
- [ ] Feedback/Outcome Memory: log every approve/edit/reject decision, embed it (pgvector, same Neon database), and have tools retrieve similar past decisions before generating
- [ ] Evaluate: does retrieval of past feedback measurably change tool output on a repeat scenario?

**Exit criteria:** the loop can explain why it's asking for a decision, and shows visible signs of using past feedback.

---

## Phase 6 — Multi-Brand Branching, Fully Exercised

Goal: the schema has carried brand semantics since Phase 0; now exercise them hard.

- [ ] Extend the synthetic system: more shared components, more forks, a brand-only artifact
- [ ] Shared-component change propagates to all non-forked brands; forked brand gets flagged for review, not auto-updated; brand-only artifacts untouched
- [ ] Stress-test the deliberately tricky scenarios: a shared component two brands diverge on, a hidden transitive dependency crossing the brand boundary

**Exit criteria:** shared changes propagate correctly, forks stay deliberately isolated, and the diff engine's brand-boundary behavior matches §5.4 exactly.

---

## Phase 7 — Remaining Tools, Evaluation Harness, Export Layer

Goal: breadth and productionization, once the hard bets (Phases 4-6) are validated.

- [ ] Build out remaining tools across the taxonomy: research synthesis (cat. 1), microcopy/component states/accessibility (cat. 5), design system tokens (cat. 6), usability test planning (cat. 7), handoff spec generation (cat. 8), monitoring/feedback setup (cat. 9). Each follows the proven pattern: plan → tool call → memory write → trace
- [ ] Standing Evaluation Harness: the tricky scenarios from Phases 4-6 become permanent regression tests run against the full loop on every change
- [ ] Export/Rendering layer: the JSON wireframe/flow specs render out to HTML preview, Figma, React, or spec docs, whatever the real delivery format needs to be. The JSON-first decision (Technical Document §2) means this layer is additive, not a rework

**Exit criteria:** a realistic synthetic enterprise UX request, planned and executed end to end by the loop, producing output you'd show a stakeholder.

---

## Explicit non-goals for early phases

- Fine-tuning / hosting on Together AI: revisit once real usage volume and logged trajectories exist (Phase 5's feedback data is what makes it worthwhile)
- Self-improvement via retraining: Phase 5's retrieval-based feedback memory is the near-term substitute
- Team features (auth system, roles, reviewers): schema slots exist; nothing is built until after solo v1 proves the core
- Polished UI beyond the split view: loop and memory logic get proven first
- Pre-defining every tool up front: the toolset grows as real requests reveal needs

---

## How to use this doc going forward

- After each phase, add a short "what we learned / what changed" note before the next phase heading
- If a phase reveals the architecture needs to change, update both documents rather than working around them silently
- The Technical Document §5 schema is the contract; this roadmap never restates it, only points to it
- Resist rewriting this into a bigger plan before starting Phase 1. The roadmap gets more accurate by building, not by more planning.
