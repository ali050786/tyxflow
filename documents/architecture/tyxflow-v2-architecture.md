# TyxFlow v2 — Target Architecture

**Status:** proposal. Supersedes the agent layer described in `agentic-architecture.md`; the artifact store contract it describes survives intact.
**Inputs:** source-level analysis of Claude Code (Dive-into-Claude-Code, v2.1.88), the Cowork service protocol (claude-cowork-service), and everything learned building TyxFlow v1 (progress_01–07).
**Decision already made:** the runtime is our own loop, Claude Code style — not the Claude Agent SDK. Provider-agnostic, fully controlled harness.

---

## The whole thing in one minute

TyxFlow v1's dead end had two root causes: the planner fights the model (hand-rolled JSON actions, no conversation, one shot per artifact), and a run is a blocking HTTP request (no streaming, no steering, no scale). v2 fixes both by copying Claude Code's ratio — a tiny loop where the model decides, surrounded by deterministic infrastructure.

What changes: LangGraph and the monolithic `generate_*` tools go. In their place, a durable streamed session runs a plain while-loop with native tool calling, and the model works a workbench — search and read the store, load expertise skills, dispatch subagents for heavy craft, ask the designer questions, and stage validated drafts. Quality now comes from iteration and dialogue instead of bigger one-shot prompts.

What stays: the entire Neon artifact store (immutable versions, `depends_on`, staleness, human-only approval) — it is the codebase-plus-git of this system and the deepest safety layer. New guidance docs (org → project) fill the CLAUDE.md slot: intent, house style, standing preferences.

Reading guide: skim §3 (what survives), the §4 diagram, and §13 (build order). Everything else is reference for when a subsystem gets built — §5 loop, §6 tools, §7 context, §8 safety, §9–10 persistence and cloud, §14 decisions taken, §15 the layer map against Claude Code.

---

## 1. Why v1 hit a dead end

The four pains reported are symptoms of two root causes.

**Root cause A — the planner fights the model.** v1 hand-rolls tool calling: the planner emits `{"action": "call_tool", ...}` JSON in text, one tool per turn, and the prompt compensates with brittle rules ("count them", "never skip a deliverable"). Native tool-use APIs already do this better — free reasoning text, multiple parallel tool calls, streaming. The planner/executor split in LangGraph adds a second problem: the model never *converses*. It cannot ask the designer a question mid-run, cannot take "make her more skeptical" as a follow-up, and cannot see chat history at all (v1 deliberately never feeds it back). That single rule — runs ground only on the store — is the biggest quality ceiling in v1: every run is a cold start, and every artifact is a one-shot generation with no iteration and no dialogue.

**Root cause B — the run is an HTTP request.** `POST /runs` blocks until the loop finishes. That caps run length at a timeout, makes streaming impossible, makes steering impossible, forces the single hard-coded `interrupt()` pause to be the only human touchpoint, and cannot scale past one user on one droplet.

Everything else — monolithic expert tools, context dumped rather than retrieved, `rendered_html` frozen into immutable rows — follows from these two.

The lesson from Claude Code's source is blunt: **~1.6% of the codebase is AI decision logic; 98.4% is deterministic harness** — context assembly, permission gates, streaming, recovery, persistence. v1 inverted this: it spent its complexity budget on scaffolding the model's decisions (planner rules, fixed one-tool-one-artifact shape) and almost none on the harness around them. v2 flips it back.

---

## 2. Design principles (adopted and adapted)

1. **Model judgment inside a deterministic harness.** The model decides what to do next, in what order, and when it's done. The harness enforces budgets, schema validity, permissions, and persistence. No planner rules that second-guess sequencing.
2. **One loop for every surface.** Chat, background jobs (staleness sweeps, bulk regeneration), and future API access all drive the same session engine. No mode-specific engines.
3. **Deny-first, human-approval invariants stay deterministic.** `approve` is a human act, enforced by the database, never by prompt. The model can only ever stage drafts.
4. **Append-only everything.** Artifact rows stay immutable (v1 got this right). Session transcripts become append-only event logs too — auditable, replayable, resumable.
5. **Context is the binding constraint.** Retrieval over dumping, skills over baked-in prompts, subagent summaries over inline sub-work, graduated compaction before every model call.
6. **Graduated layering over monoliths.** Safety, context, and extensibility each get stacked small mechanisms, not one big one.

---

## 3. What survives, what goes

| v1 piece | Verdict | Why |
|---|---|---|
| Artifact store schema (immutable versions, lineage, pinned `depends_on`, one-approved-per-lineage, `approve_artifact()`, staleness view, impact walk) | **Keep, unchanged** | This is the crown jewel; it is exactly the append-only, DB-enforced substrate the new agent layer needs. Nothing about it assumes the old loop. |
| Draft → review → approve lifecycle | **Keep** | Deterministic human authority — the invariant v2 builds its permission system around. |
| Expertise docs (`expertise/*.md`) | **Keep content, change delivery** | They become *skills* loaded on demand instead of prompts baked into monolithic tools. |
| Per-type output validators (flow/IA/spec schemas) | **Keep, relocate** | They move into the single write tool (`stage_artifact`) and become feedback the model can iterate against. |
| Subagent dispatch idea | **Keep, generalize** | v1 had the right instinct (isolated context, summary return); v2 makes it a first-class mechanism with sidechain transcripts. |
| Two-stage AI-crafted HTML process | **Keep process, move storage** | The craft loop survives as a subagent; the render moves out of the immutable row into a re-derivable `renders` table. |
| Deterministic renderers, React Flow canvases, human-edit-as-new-version | **Keep** | Display layer is orthogonal to the agent rebuild. |
| LangGraph planner/executor/review graph | **Replace** | Native tool-use while-loop; the graph, the JSON-action protocol, and the checkpointer all go. |
| Monolithic `generate_*` tools | **Replace** | Re-cut into a workbench (read tools + one validated write tool) + skills + subagents. See §6. |
| Synchronous `POST /runs` | **Replace** | Durable sessions with a streamed event protocol. |
| "Chat history is never fed to the agent" | **Reverse** | Conversation *is* working memory (with compaction). The artifact store remains ground truth across sessions. |
| Single-droplet deployment, static bearer token | **Replace** | Multi-tenant control plane + worker pool. See §10. |

Answer to "which gives better output for UX designers": keep the store, rebuild the agent layer. Output quality comes from iteration, dialogue, and context the model chooses — all agent-layer properties. Nothing about quality is gated on the schema, and rebuilding it would only burn time on a solved problem.

---

## 4. The shape, in one paragraph

A designer's chat session is a **durable, resumable agent session** running in a cloud worker. Inside it, a single while-loop calls the model with native tool use and streams every event (text deltas, tool calls, staged artifacts, review requests) over one protocol to the React client. The model works a **workbench** of small tools — search/read the artifact store, load expertise skills, dispatch specialist subagents, stage validated draft versions — instead of firing monolithic generators. A deny-first policy gate decides which actions run freely (reads, draft writes), which pause for the designer (approvals, big blast radius), and which are impossible by construction (the model can never set `approved`). The artifact store is unchanged and remains the cross-session ground truth; the session transcript is the working memory, compacted as it grows and replayable as the checkpoint.

**The one diagram** (the five layers of §15, with the actual flow between them):

```mermaid
flowchart TB
    subgraph Surface["SURFACE — entry points & rendering"]
        S1["React workspace\n(chat / timeline / inspector)"]
        S2["Background jobs (headless)"]
        GW["Gateway: auth + event stream (SSE/WS)"]
        S1 & S2 --> GW
    end

    subgraph Core["CORE — session engine (one disposable worker per active session)"]
        LOOP["Agent loop: assemble → model → gate → execute → append → repeat"]
        ASM["Context assembler + compaction + recovery"]
        ASM --> LOOP
    end

    subgraph Action["SAFETY / ACTION — every model action passes through"]
        GATE["Policy gate (deny-first) + hooks (lints, webhooks)"]
        WB["Workbench: search / read / stage_artifact / ask_designer"]
        SKL["Skills (expertise on demand)"]
        SUB["Subagents (isolated, summary-only return)"]
        GATE --> WB & SKL & SUB
    end

    subgraph State["STATE — one home per kind of state"]
        ST1["Artifact store (ground truth, immutable)"]
        ST2["Guidance docs (intent — the CLAUDE.md slot)"]
        ST3["Transcripts (append-only; resume = replay)"]
        ST4["Control plane + derived (renders, events tail)"]
    end

    subgraph Backend["BACKEND — two real connections"]
        B1["Postgres + object storage"]
        B2["LLM: OpenRouter / DeepSeek v4 flash"]
    end

    GW <--> LOOP
    LOOP --> GATE
    SUB -. summary only .-> LOOP
    State --> ASM
    WB --> ST1
    LOOP --> ST3
    State --> B1
    LOOP --> B2
```

---

## 5. The loop

The engine is deliberately small — the Claude Code `queryLoop` shape:

```
while True:
    context  = assemble(session)            # §7: ordered sources + compaction
    stream   = model.call(context, tools)   # native tool use, streamed
    forward text deltas to client as they arrive
    calls    = collect_tool_calls(stream)
    if none: break                          # model chose to stop and reply
    for call in calls (parallel when independent):
        decision = policy.gate(call)        # §8: allow / pause-for-human / deny
        result   = execute or park
        append(transcript, call, result)    # append-only, the audit log
    check rails (tokens, wall-clock, step count) → graceful stop with summary
```

What this removes from v1: the planner/executor node split, the JSON-action protocol, the "one tool call produces exactly one artifact" rule, the count-your-deliverables prompt engineering, and the single hard-coded interrupt point. What it adds: streaming, parallel tool calls, mid-run conversation (the model can simply reply with a question — the session parks on user input exactly like it parks on review), and arbitrary pause points via the policy gate.

The model *is* the planner. The system prompt carries TyxFlow's identity, values, and the store's rules of engagement (drafts only, pin what you use, revise-don't-regenerate for existing state); tool descriptions carry the rest. When models improve, this loop gets better for free — scaffolding would have to be dismantled.

**Rails** survive from v1 (token ceiling, wall-clock, step limit) but terminate by injecting a "wrap up now" turn rather than truncating mid-action, and the budget is per-session-leg (a designer replying resets the leg, as v1's review node already did).

**Recovery** is harness work, per CC: retry with backoff on provider errors, fallback model switching, reactive compaction on prompt-too-long, and max-output escalation. v1 had none of this; it is cheap and pays for itself immediately.

---

## 6. The tool surface, re-cut

v1's tools each did four jobs — fetch context, call the LLM once, validate, persist. That bundling is why output feels generic: the model can't look around, can't iterate against the validator, can't be talked to mid-artifact. v2 unbundles into three graduated mechanisms (cheapest context cost first):

### 6.1 Workbench tools (always available, small schemas)

- `search_artifacts(query, type?, status?)` — index-level results: id, type, name, status, staleness flag. Never full content.
- `read_artifact(id | lineage_id, version?)` — full content of specific rows, model's choice. Retrieval replaces v1's pre-dumped `latest_approved` context blocks.
- `get_design_system_brief(brand?)` — the compact token/component brief renderers and the HTML crafter share.
- `walk_impact(lineage_id)` / `get_staleness(id)` — the existing recursive CTE and view, exposed read-only.
- `run_diff(staged_row_id)` — the deterministic diff engine, unchanged.
- `stage_artifact(type, content, depends_on, lineage_id?, reasoning)` — **the only write path.** Runs the per-type validator; on failure returns the errors as the tool result so the model fixes and retries — the validator becomes a feedback loop instead of a hard stop. On success writes an immutable draft row exactly as today. `depends_on` pinning is checked here (referenced rows must have been read this session — an honesty check the harness can enforce mechanically). The harness attaches an **idempotency key** (the transcript event id) to every call, so a crash-replayed turn re-observes the existing row instead of inserting a twin — required because v2 workers are disposable (§9).
- `propose_guidance_update(level, text, reason)` — when the designer states a durable preference ("stop making personas so corporate"), the model offers to record it in the project or org guidance doc (§7). Designer confirms via a card; nothing is written silently. This is how corrections survive the session instead of dying with the transcript.
- `ask_designer(question, options?)` — first-class clarification. The session parks; the answer lands as the next user turn. This is the single biggest quality lever v1 lacked: underspecified briefs currently produce guessed personas. **Decided posture: ask.** When a request is underspecified, the default behavior (set in the system prompt) is a short, batched, brief-style set of questions *before* generation — not a guess-then-refine cycle, and never a drip of one-off interruptions.

### 6.2 Skills (expertise on demand)

Each `expertise/*.md` becomes a skill with a one-line description in the system prompt and full content loaded only when the model invokes it (`use_skill("persona")`). Cost: near-zero until needed, then the *whole* doc — same "never RAG a tool's expertise" rule as v1, but paid only when relevant. New expertise (accessibility review, UX-writing tone, research synthesis) is added by dropping a file, no code.

### 6.3 Subagents (isolated depth)

A `dispatch_specialist(name, task)` tool with named definitions (markdown + frontmatter: prompt, allowed tools, model, budget). Each runs its own mini-loop in an isolated context, writes a **sidechain transcript**, and returns only a summary + staged row ids to the parent. Tokens count against the session budget (v1 got this right).

Initial roster: `html_crafter` (the v1 draft→lint→critique loop, now producing rows in the renders table), `edge_case_analyst` (v1's flow_state_analysis, generalized), `flow_architect` (multi-flow consistency work), `researcher` (later: ingest uploads into draft artifacts). The ~7× token cost of subagents is real, so the system prompt steers: inline for small work, dispatch for deep work.

**Why this beats expert tools for quality:** an artifact is now produced by *a conversation the model has with the store* — search what exists, read the two personas and the approved IA, load the flow expertise, draft, hit the validator, fix, run the diff, ask the designer about the ambiguous branch, stage. Ten cheap steps instead of one monolithic shot.

---

## 7. Context management

Ordered sources, assembled fresh each model call (CC's 9-source pattern, trimmed to ours):

1. System prompt (identity, store rules, safety posture) — static, cacheable.
2. Environment brief — project name, design system summary, brand list. Small, from control plane. (The analogue of Claude Code's env block — facts, not intent.)
3. **Guidance docs — the CLAUDE.md analogue, layered org → project.** Human-editable markdown holding *direction and intent*, never artifacts: what the product is and who it serves, design principles and constraints ("regulated finance — WCAG AA, no dark patterns"), voice and tone, naming conventions, standing designer preferences. The org doc is house style across every project; the project doc is this product's intent. Written by humans in the workspace UI, or via agent-proposed updates the designer confirms (`propose_guidance_update`, §6.1). Always injected — cheap, and it is the difference between an agent that knows the store and one that knows the *client*. This replaces v1's vague "feedback memory, later": no vectors, fully inspectable, exactly CC's file-based-memory bet.
4. Artifact index — one line per current lineage (type, name, status, stale?). This replaces dumping content; the model reads what it needs.
5. Skill descriptions (one-liners) + tool schemas.
6. Conversation history + tool results — the working memory.
7. Compaction summaries, when present.

The full mapping to Claude Code's state layer, for orientation: artifact rows ↔ the codebase (and the workbench ↔ file tools: `search_artifacts`≈Glob, `read_artifact`≈Read, `stage_artifact`≈Edit-with-validation); lineage/versions ↔ git history; guidance docs ↔ CLAUDE.md; transcripts ↔ session JSONL; sidechains ↔ sidechains. `depends_on` + staleness has no CC equivalent — it is TyxFlow's structural advantage over free-text work products.

**Graduated compaction**, cheapest first, before every call: per-tool-result caps (a `read_artifact` of a giant flow gets truncated with a "re-read for full content" note) → trim oldest tool results (keep the model's own text) → full summarization of the oldest span into a summary block (last resort, at ~threshold of window). Artifacts never need to survive in context — they're in the store; the transcript only needs *decisions*, which is what summaries preserve. This is why long design sessions become possible at all.

**Cross-session memory lives in two places, by kind:** the artifact store for *what has been decided* (the work product), and the guidance docs for *how to work* (intent, constraints, preferences). A new session cold-starts from guidance + index. No embeddings, no vector DB — the v1 non-goal holds.

---

## 8. Permissions and review

Generalize v1's single interrupt into a deny-first policy gate evaluated on every tool call:

| Action class | Policy |
|---|---|
| Reads (search, read, walk, brief) | Always allowed, never surfaced for approval. |
| Draft writes (`stage_artifact`, renders) | Allowed — drafts are inert by design; the store's status machine is the safety boundary. Surfaced in the timeline as they happen. |
| `approve` / `reject` | **Not tools.** Human-only, via the workspace UI or a review card. The model cannot express the action; the DB would refuse it anyway. Two independent layers, per defense-in-depth. |
| High blast radius (staged change whose `walk_impact` exceeds threshold) | Gate injects a pause: consolidated review card streams to the client, session parks durably, resumes on decision. v1's flow, now policy-driven instead of hard-coded to one node. |
| Budget threshold crossings | Warning event to client; designer can grant more or wrap up. |
| Future (real design-system imports, external MCP tools) | Default deny; per-project allowlists. The gate is where third-party surface area lands safely. |

Session resume never restores elevated grants (CC's non-restoration rule): anything the designer approved in-flight ("yes, go ahead with the big change") applies to that leg only.

**Hook pipeline (Phase C/D).** Alongside the gate, a deterministic, zero-context interception layer at lifecycle events — Claude Code's hook idea, cut for this domain. Hooks never touch the model or the context window; they run harness-side on typed events: *pre-write hooks* on `stage_artifact` (accessibility lint, PII scan, naming-convention check — failures return to the model as tool errors, becoming one more iteration loop), and *post-event webhooks* on `artifact.staged` / `approved` / `session.done` (Slack, Jira, design-ops tooling, exports). This is the enterprise-integration story: per-org/per-project hook configs in the control plane, no plugin system needed.

---

## 9. Persistence

Three channels, mirroring CC but cloud-shaped:

1. **Artifact store** — unchanged. Plus one new table: `renders(artifact_row_id, design_system_version, html, created_at)`. Renders leave the immutable artifact row (drop `rendered_html`) because presentation is *derived*: a design-system change can re-render every approved artifact without touching content, versions, or diffs. The two-stage craft process is unchanged; only where stage 2 lands changes.
2. **Session transcripts** — append-only JSONL per session in object storage; every model turn, tool call, result, policy decision, and human reply. This *is* the checkpoint: resume = replay. It is also the why-trail, generalized — v1's per-row `reasoning` column stays as the summary line, but the full decision trail now exists for every artifact for free. Subagent sidechains are separate files, linked from the parent event.
3. **Control plane (Postgres)** — orgs, users, projects, design-system links, sessions, and an `events` table (the recent tail of each transcript) for fast UI replay and the timeline panel. The chat-messages/runs tables of v1 collapse into this: a "run" is no longer an entity, just a span of events in a session. Guidance docs (§7) live here too — one current text per (org|project), with prior versions kept append-only so an edit is never destructive and "who changed the house style, when" is always answerable.

---

## 10. Cloud topology and multi-tenancy

- **Gateway** (stateless, N replicas): authn/z (orgs → projects → sessions; JWT sessions, API keys later), REST for CRUD, SSE or WebSocket per open session for the event stream. Rate limiting and per-org token budgets live here.
- **Agent workers**: a pool of containers; one active session = one lightweight worker slot (the loop is I/O-bound — mostly awaiting the model — so a small pool serves many sessions; parked sessions cost nothing). A queue (Postgres-backed `SELECT ... FOR UPDATE SKIP LOCKED` is enough for v2.0; Redis/SQS when scale demands) dispatches session legs and background jobs.
- **Background jobs use the same engine**: staleness sweep ("nightly: find stale artifacts, stage refreshed drafts, leave review cards"), bulk re-render after a design-system change, future ingestion of uploads. A job is a session with no human attached and a stricter budget — one engine, per principle 2.
- **Sandboxing posture**: TyxFlow's tools are all first-party (Postgres + LLM calls). There is no arbitrary code execution, so no VM/container-per-session isolation is needed — dramatically simpler than Cowork's problem. **Keep it that way**: if arbitrary execution ever enters (user plugins, code export), it gets a Cowork-style isolated runtime, not a hole in the worker.
- **Event fan-out**: worker publishes to a per-session channel (Redis pub/sub); gateway subscribes and forwards. Client reconnect = replay from `events` table + subscribe.
- **LLM layer**: keep v1's provider abstraction, extended to streaming + native tool calling — but **one hardened implementation for now: OpenRouter, running DeepSeek v4 flash**. OpenRouter is itself an aggregator, so model swaps are a config change, not a new integration; the conformance suite (streaming format, parallel tool calls, argument validity) runs against the *chosen model*, and any model change must pass it before going live. Per-org keys/budgets and fallback chains stay in the harness.

---

## 11. Event protocol (frontend contract)

One stream, typed events; the three panels are three projections of it:

`session.state` (running / parked_on_user / parked_on_review / done) · `assistant.delta` (streamed text) · `tool.started` / `tool.finished` (timeline rows — the visible working) · `artifact.staged` (inspector refreshes, chip appears) · `review.requested` (consolidated review card) · `question.asked` (ask_designer card) · `budget.warning` · `subagent.started/finished` (collapsible timeline group).

The chat panel renders deltas and cards; the planning timeline renders tool/subagent events live (replacing v1's fake post-hoc drip of `reasoning_log`); the inspector reacts to `artifact.staged` and store refreshes. Canvas editing, approve buttons, and renderers are untouched.

---

## 12. How this resolves each pain

| Pain | Resolution |
|---|---|
| Rigid planner | Native tool-use loop; model plans, converses, parallelizes; policy gate replaces hard-coded control flow; no per-deliverable prompt rules. |
| No streaming / interactivity | Durable sessions + event stream; `ask_designer`; park/resume anywhere; budgets per leg. |
| Output quality | Iteration against validators; retrieval-driven context; conversation as memory (follow-up refinement works); skills for depth; subagents for heavy craft; clarifying questions instead of guessing. |
| Scale & multi-tenancy | Control plane with real auth; stateless gateway; worker pool + queue; per-org budgets; background jobs on the same engine. |

---

## 13. Migration path

Each phase ships something usable; the store never migrates destructively.

- **Phase A — the loop.** Replace LangGraph planner/executor with the native tool-use while-loop *keeping the existing seven tools as-is*. Add the event stream (sessions/events tables, SSE) and rip out synchronous `POST /runs`. Frontend swaps the fake reasoning-drip for live events. Biggest single de-risking step; artifacts produced are identical.
- **Phase B — the workbench.** Add read tools + `stage_artifact` (with idempotency keys) + `ask_designer`; convert expertise docs to skills; delete the monolithic generators one type at a time (flow first — it benefits most from iteration). Reverse the chat-history rule; add per-tool-result caps and trim-based compaction. **Guidance docs land here too** — project-level first with `propose_guidance_update`, org-level with Phase D's org model — because they are pure quality leverage at near-zero infrastructure cost.
- **Phase C — subagents + renders table.** Generalize dispatch with sidechains; move `html_crafter` to the renders table; drop `rendered_html` from new rows (backfill view for old ones). Policy gate replaces the hard-coded review node; blast-radius pause becomes policy. First pre-write hooks land here (accessibility lint on staged wireframes is the natural pilot); webhooks follow in Phase D with the org model.
- **Phase D — cloud.** Control plane auth (orgs/users), worker pool + queue, Redis fan-out, per-org budgets, background staleness sweep as the first headless job. Full summarization compaction lands here (long sessions are now real). **Session fork** lands here as well: replay-based resume makes forking a transcript at any point nearly free, and "branch this exploration in two directions" fits design work even better than it fits coding.

Rough shape: A and B are where the quality and interactivity live — do them first and the product transforms before any infrastructure is built. C and D are independent tracks after B.

---

## 14. Resolved decisions (were open questions)

1. **Multi-designer concurrency** — *Decided: single-designer-per-project for the first year.* No roles, no approval-rights model, no review-card collision handling in v2.0. The store's immutability already makes concurrent access safe at the data level, so nothing needs to be pre-built; when teams arrive, the work is product rules (who approves) layered on the existing gate, not schema change.
2. **Compaction quality** — *Decided: Phase B concern, purpose-built compaction prompt.* Summaries must preserve decisions, constraints, and stated preferences ("rejected the modal pattern") as must-keep material. Not over-engineered before Phase B; no visible decisions-panel UI committed.
3. **`ask_designer` posture** — *Decided: ask.* Underspecified requests get a short batched clarification (a mini creative brief) before generation. Guardrail against fatigue stays: questions must be batched and decision-worthy, never a drip.
4. **Renders backfill** — *Decided: none.* Existing store content is development data — wipe or ignore it. `rendered_html` is dropped cleanly with no legacy fallback path; the renders table starts fresh in Phase C.
5. **Provider** — *Decided: OpenRouter + DeepSeek v4 flash, single hardened implementation.* The abstraction layer stays so this is swappable, but only one conformance-tested path ships. See §10.
6. **Distillation / fine-tuning** — *Decided: dropped.* It was exploratory thinking, not a requirement; it no longer constrains any design decision. Consequence: sidechain transcripts can be pruned on a retention schedule instead of kept forever as training data.

---

## 15. Appendix — TyxFlow v2 in five layers

The same five-layer decomposition Claude Code uses, defined in TyxFlow's own terms. The diagram for this map is the single diagram in §4 — every subsystem in this document belongs to exactly one of its layers, and anything new that comes up should be placeable there before it gets built.

| Layer | TyxFlow v2 subsystems | Claude Code counterpart | Deliberate difference |
|---|---|---|---|
| **Surface** | React workspace, background job runner, future API — all through one gateway, one event protocol (§11) | Interactive CLI, IDE/desktop, headless CLI, Agent SDK | Same convergence rule (one engine for every surface); fewer surfaces, and the gateway is multi-tenant from day one. |
| **Core** | Agent loop, context assembler, compaction pipeline, recovery — packaged as a disposable cloud worker | `queryLoop`, 5 pre-model shapers, recovery mechanisms | Same loop shape. Three compaction stages instead of five (grow only if needed). Worker is killable at any moment — runtime state is untrusted by design, which CC (long-lived local process) never had to assume. |
| **Safety / Action** | Policy gate (deny-first), hook pipeline, workbench tools, skills, subagent dispatch | Permission system + auto-classifier, hook pipeline, built-in tools, MCP, plugins, shell sandbox | **No auto-classifier** — our action space is typed (read / draft-write / approve), so risk is known statically; CC needs ML because bash is open-ended. **No shell sandbox** — no arbitrary execution exists. **No plugins** — skills + hooks cover extensibility. Deepest safety layer is the DB status machine, which CC has no equivalent of. |
| **State** | Artifact store (ground truth), guidance docs (intent), transcripts + sidechains (working memory / checkpoint / audit), control plane (coordination), derived tier (renders, summaries, events tail) | Context assembly, runtime state, session persistence, CLAUDE.md + memory, sidechains | Full mapping in §7. The work product lives in the state layer itself (structured, versioned, dependency-linked) rather than out in a filesystem — `depends_on` + staleness is the capability CC's free-text world cannot have. |
| **Backend** | Postgres, object storage, LLM provider, Redis | Shell, filesystem, web fetch, MCP transports, local/cloud/remote execution backends | Radically narrower on purpose: two real connections (DB, LLM). This narrowness is the security posture — it is *why* the sandbox, the classifier, and most of CC's seven safety layers can be skipped without losing safety. |

Placement rule, for anything new: if it renders or receives events → Surface. If it shapes what the model sees or when it runs → Core. If it is an action the model can take, or a check on one → Safety/Action. If it persists → State (and name which of the five homes). If it is an external system → Backend, and it enters only through a gated tool or a hook — never directly into the loop.
