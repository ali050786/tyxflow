# TyxFlow — Technical Document

**This is a living document**, companion to `tyxflow-roadmap.md` (which tracks build sequence and phases). This document captures product, architecture, and infrastructure decisions: what is being built and on what stack, not the order it is built in. Update it whenever a decision changes. It is written to be handed cold to a coding agent or collaborator with no prior context.

---

## 1. What TyxFlow Is

TyxFlow is an AI system that helps design and maintain enterprise UX (screens, flows, personas, information architecture, design systems) as a **living, versioned body of work that stays internally consistent as requirements change**, instead of a one-time generation output.

**The problem it solves:** existing AI design tools (Magic Patterns, Figma Make, Google Stitch, UX Pilot) generate or iterate on individual screens well, but none reason about the *consequences* of a change across a whole product. A request like "reduce registration from 8 screens to 5" has ripple effects: other flows, audit logs, business rules, brand variants. Today a human designer tracks and resolves all of that by hand, every time, forever, as the product evolves.

**What TyxFlow does differently:** it treats every UX artifact (persona, research finding, IA decision, wireframe, business rule, screen) as a **versioned, dependency-linked object**. When one artifact changes, TyxFlow traces what else depends on it, flags what needs re-evaluation, and only asks a human when a decision is genuinely ambiguous or high-impact. Otherwise it resolves automatically using the latest *approved* version of everything it depends on.

**Status:** independent personal project (Blinkwiser), built and tested against a synthetic, self-designed multi-brand enterprise design system. Not derived from any client or employer data or prior work.

---

## 2. Product Definition (v1)

**User model: solo.** v1 is a single-user product. The designer generates, reviews, and approves their own artifacts. Team features (roles, reviewers, shared workspaces) are a designed-for future, not a v1 feature: the schema reserves the slots (`created_by`, and a future `workspace_id`), but no auth system, role model, or multi-user UI is built in v1. The backend is protected by a simple bearer token (see §9). When team support arrives, an auth layer is added then (candidates: Neon's auth offering, or a dedicated auth provider; evaluate maturity at that time).

**Interface metaphor: chat left, artifact workspace right** (Claude-style split view).

- Left panel: the conversation with the planning loop. The user makes requests in natural language; the loop's plan, tool calls, and reasoning surface here as it works.
- Right panel: the artifact workspace. Shows the artifact tree for the current design system (grouped by type: personas, user stories, flows, IA, edge cases, wireframes...), the currently open artifact rendered and editable, its version history, and its review actions (approve / reject / request changes). The Phase 5 review UI is this panel's approval queue view, not a separate application.
- Direct manipulation counts: a human editing an artifact in the right panel creates a new version with `created_by.actor_type = "human"`, exactly as a tool call would with `"tool"`.

**Wireframe and flow representation (v0 decision):** structured JSON, not rendered images.

- **Screens/wireframes:** a JSON layout spec: screen → regions → components, each component referencing design-system component names with props and hierarchy. No pixel positioning in v0; structure and composition only.
- **User flows:** a JSON graph: nodes (steps/screens) and edges (transitions, including branch conditions like cancel/error/timeout paths). Rendered to Mermaid for display in the artifact panel.
- **Why JSON-first:** it is diffable (the impact engine compares structures, not screenshots), versionable, and renderable later. HTML preview rendering of the JSON spec is a Phase 5+ enhancement; Figma/React export is the Phase 7 export layer's job. This ordering means the core engine never depends on a rendering format.

---

## 3. Core Architecture: Planner + Tools + Memory

Not a fixed pipeline of named agents (Persona Agent → IA Agent → ...). An agentic harness in the spirit of Claude Code / Manus:

**The Loop:** `plan → act (call a tool) → observe result → update plan → repeat` until done. The plan is generated fresh per request; "cut registration from 8 to 5 screens" might skip persona/research entirely and go straight to diff analysis.

**Tools, not named agents:** `generate_persona`, `generate_user_stories`, `generate_user_flow`, `generate_ia`, `generate_edge_cases`, `generate_wireframe`, `query_design_system`, `check_compliance`, `check_accessibility`, `run_diff_analysis`, `check_conflicts`. Each tool has a full definition: name, description including *when to use it*, input schema, output schema, and preconditions / when NOT to use it (the same shape as tool definitions in modern LLM tool-calling APIs). Tools map to the UX Artifact Taxonomy (§4).

**Memory lives outside the context window:** the versioned artifact store (§5), read and written by every tool call. The loop never relies on conversation history to know what is true.

**Why-trail:** every planning step and tool call logs its reasoning inline (the `reasoning` field on artifacts, plus the run trace in Langfuse). Intrinsic to the loop, not a separate agent.

**Subagents:** dispatched on-demand for isolated, heavy sub-work (e.g., deep research synthesis), not pre-wired stages.

**Loop safety rails (built in Phase 1, not retrofitted):**
- **Max iterations per run:** LangGraph `recursion_limit`, starting at 25. A run that hits the limit stops, persists its state via the checkpointer, and surfaces "ran out of budget, here is where I got to" rather than silently spinning.
- **Per-run token/cost budget:** cumulative token usage tracked per run (visible in Langfuse); the loop aborts gracefully past a configurable ceiling. Protects both the paid Claude budget and free-tier rate limits.
- **Wall-clock timeout per run.**
- **Every run has a `run_id`**, traced end-to-end in Langfuse from day one.

**Pause/resume and human-in-the-loop (mechanism, decided):** LangGraph's **Postgres checkpointer** (state saved to Neon, same database as everything else) is wired in Phase 1, even though nothing interrupts yet. This is deliberate: checkpointing from day one means Phase 4's consolidated review is an `interrupt()` call before high-blast-radius actions, and the loop resumes from the checkpoint after the human decides. Retrofitting checkpointing after the loop exists is painful; enabling it before it is needed costs almost nothing. UX checkpoints (pausing for human approval) are a core product behavior, not an edge case.

---

## 4. UX Artifact Taxonomy (Canonical)

Every tool maps to producing, updating, or validating one of these. `generate_user_stories` and `generate_edge_cases` are first-class, not deferred: user stories make requirements testable; edge cases are the most common source of real-world rework.

1. **Discovery/Research:** research plan, interview/survey findings, competitive analysis, stakeholder requirements, analytics review, domain/regulatory context
2. **Definition:** personas, **user stories** (with acceptance criteria), jobs-to-be-done, problem statements, success metrics, business rules, technical constraints, accessibility requirement level
3. **User Flows & IA:** **user flows** (including branches, not just happy path), journey maps, site maps, content inventory, alternate paths
4. **Edge Cases & System States:** empty/error/loading/permission-denied states, first-time vs. returning user, partial completion, session timeout, concurrent edit conflicts, boundary conditions, offline behavior
5. **Interaction Design:** wireframes, interaction pattern selection, component state diagrams, microcopy, form validation logic, responsive behavior
6. **Visual & System-Level Design:** design system components/tokens, multi-brand variants, visual hierarchy
7. **Validation:** usability testing, accessibility audits, A/B hypotheses, stakeholder sign-off
8. **Handoff:** developer specs, interactive prototype, handoff annotations
9. **Post-Launch:** monitoring plan, feedback capture, iteration backlog

---

## 5. Artifact Store: Schema and Versioning Rules

Single source of truth for all TyxFlow memory. Lives in **Neon Postgres** (see §6 for why). One `artifacts` table; content is JSONB, so the store is schema-flexible where it matters (inside `content`) and relational where it matters (identity, versions, dependencies).

### 5.1 The `artifacts` table

| Field | Type | Meaning |
|---|---|---|
| `row_id` | UUID, primary key | Unique per version row. Immutable. |
| `lineage_id` | UUID | Stable identity of the artifact across all its versions. "The registration flow" is one lineage; its v1, v2, v3 are rows sharing it. |
| `version` | INT | 1, 2, 3... per lineage. `UNIQUE (lineage_id, version)`. |
| `parent_version_id` | UUID, nullable | `row_id` of the version this one was derived from. Null only for version 1. |
| `design_system_id` | UUID | Container: which design system this belongs to. A user can eventually own multiple, fully separate design systems; v1 uses one value. |
| `brand_id` | UUID, nullable | **Null = shared across all brands** in the design system. **Set = specific to that brand** (a brand-level fork or brand-only artifact). |
| `forked_from` | UUID, nullable | `lineage_id` of the shared artifact this brand-specific artifact diverged from, if it is a fork. Lets the diff engine answer "Brand A forked this; does the shared change still apply to them?" |
| `type` | TEXT | Drawn from the taxonomy (§4): `persona`, `user_story`, `user_flow`, `edge_case`, `ia_decision`, `wireframe`, `business_rule`, `research_finding`, `component`, `token_set`, etc. All taxonomy types are valid from day one even though only a few have tools at first. Phase 4 added `impact_analysis`: the diff engine's consolidated blast-radius report is itself a versioned artifact, pinning the staged change and every impacted row it examined. |
| `status` | TEXT | `draft` / `in_review` / `approved` / `superseded` / `rejected`. |
| `content` | JSONB | **The artifact itself.** The persona object, the flow graph, the wireframe layout spec, the business rule. Shape varies by `type`; each tool's output schema defines its content shape. |
| `depends_on` | JSONB | Array of `{lineage_id, version}` pairs: the **exact pinned versions** this artifact was actually built from. Version pinning is mandatory; "depends on persona-123" without a version is invalid. |
| `created_by` | JSONB | `{actor_type: "human" \| "tool", actor_id: "<tool name or user id>"}`. Human edits and tool generations are different actors and the why-trail must distinguish them. |
| `created_at` | TIMESTAMPTZ, default now() | Explicit column (do not rely on any platform's implicit metadata; the store must be self-contained and portable). |
| `reasoning` | TEXT | Why-trail entry: why this was generated/changed, what context was used, what was missing (e.g., "no approved user_flow found; generated directly from IA"). |

### 5.2 Versioning rules (immutable, git-like)

1. **Rows are immutable.** Nothing edits a row in place. Any change (by tool or human) creates a new row: same `lineage_id`, `version = max(version) + 1`, `parent_version_id` = the predecessor's `row_id`.
2. **At most one `approved` version per lineage.** The approval action is transactional: approving vN flips the currently approved version (if any) to `superseded` in the same transaction. The *system* performs the flip as part of the approval action; no human or tool ever sets `superseded` manually.
3. **"Latest approved" resolution:** `WHERE lineage_id = ? AND status = 'approved'` (guaranteed 0 or 1 row by rule 2). This is the default version every tool reads unless a request explicitly targets a draft.
4. **`depends_on` is a write-after-generation audit trail, not a prerequisite gate.** A tool is never blocked because an upstream artifact type does not exist. Each tool decides at execution time what context to look for (via `query_design_system`), proceeds regardless, records what it *actually used* (with pinned versions) in `depends_on`, and notes any gap in `reasoning`. The planner stays free to route dynamically; `depends_on` exists so the diff engine can walk backward through it. It is a record, not a rule.

### 5.3 Staleness (defined)

> An artifact A is **stale** iff any entry `d` in `A.depends_on` satisfies: `latest_approved_version(d.lineage_id) > d.version`.

In words: something A was built from has since gotten a newer approved version. Staleness is **computed at query time** (a SQL view over the artifacts table), never stored as a flag (stored flags rot the moment the next approval happens). The Phase 4 impact engine is, at its core, the query "given this newly approved version, which artifacts just became stale?" plus a recursive walk for transitive effects.

### 5.4 Multi-brand semantics (used from Phase 0's fixture, exercised fully in Phase 6)

- A **shared** artifact (`brand_id = null`) applies to every brand in the design system.
- A **brand fork** (`brand_id` set, `forked_from` set) shadows the shared artifact for that brand. Changes to the shared lineage make the fork *potentially* stale; the diff engine flags it for review rather than auto-propagating, because a fork exists precisely because that brand diverged deliberately.
- A **brand-only** artifact (`brand_id` set, `forked_from` null) has no shared counterpart and is untouched by shared-lineage changes.

---

## 6. Technology Stack

| Layer | Choice | Rationale |
|---|---|---|
| Frontend | Vite + React (SPA), chat-left / artifact-panel-right layout (§2) | No SSR/SEO need for a logged-in app. Next.js deferred unless a separate marketing site is built later. |
| Backend | FastAPI + LangGraph (Python) | LangGraph is purpose-built for loop-based agent execution, has the most mature Python implementation, and provides the two mechanisms TyxFlow's design depends on: `recursion_limit` (safety rails) and Postgres checkpointing + `interrupt()` (pause/resume for human review). |
| **All persistent memory** | **Neon (Postgres), free tier: one database** | Artifacts table (§5, JSONB content), pgvector embeddings for feedback memory, and LangGraph checkpoints all in one database. The dependency graph walk (TyxFlow's most important query) is one recursive CTE instead of N+1 REST calls against a document store. Scale-to-zero with instant resume; no pause-and-manually-reactivate behavior. |
| ~~Appwrite~~ | **Dropped from the stack** | Previously held the artifact store + auth. Superseded by the Neon consolidation: solo v1 needs no auth system (bearer token suffices, §9), no file storage yet, no realtime yet. Removing it eliminates a vendor, the 7-day console-activity pause gotcha, and the awkward split of "graph data in a document store." If/when needed later: object storage (S3/R2) for files, a dedicated auth layer for teams. |
| Monitoring / LLM observability | Langfuse Cloud (free tier, 50K observations/month) | Wired in Phase 1, day one; every run traced end-to-end with tokens/cost/latency. Self-hosting is free in principle but needs a ~4 vCPU/16GB box (six containers incl. ClickHouse); revisit only past ~100K traces/month, likely on AWS (§7). |
| LLM: quality bar / production | Claude API, direct | The only genuinely variable cost in the stack. Used for output-quality evaluation and eventual production, not routine harness testing. |
| LLM: harness/plumbing testing (Phase 0-3, locked) | OpenRouter (free models) + Groq, direct | Validates loop, tool-calling, memory writes, orchestration; output quality is not the point. Gemini (AI Studio) and Cerebras are backups if rate limits bite. No routing/proxy layer (§8). |

**Deployment model: web-first.** Electron/desktop deferred (§10). No Ollama, no local model bundling, no offline sync at this stage.

---

## 7. Infrastructure & Hosting

### Current setup

| Component | Host | Cost |
|---|---|---|
| Frontend | Vercel/Netlify free tier | $0 |
| Backend (FastAPI + LangGraph) | DigitalOcean droplet `ubuntu-s-1vcpu-1gb-sgp1` (1 vCPU / 1GB / 25GB), always-on | Already owned |
| All persistent memory | Neon free tier (Postgres + pgvector + LangGraph checkpoints) | $0 |
| Monitoring | Langfuse Cloud free tier | $0 |
| LLM (quality) | Claude API | Variable (~$5-10 test budget) |
| LLM (harness) | OpenRouter free + Groq | $0 |

**Total fixed monthly cost: $0.** Claude API spend is the only variable line item.

### Droplet capacity (1GB RAM)

- Fine for: the FastAPI + LangGraph backend (calls out to Claude/Groq/OpenRouter; no local inference), a lightweight reverse proxy (Nginx + SSL).
- Not enough for: self-hosted Langfuse (~16GB class), any local LLM inference (no GPU, insufficient RAM), self-hosted Postgres at real load (Neon does this better for free).
- The droplet's only job is running TyxFlow's backend. Everything stateful is a managed free tier it talks to.

### Free-tier gotchas that remain

- **Neon free tier** scales to zero after idle but resumes instantly on the next query; no manual reactivation. (The Appwrite 7-day pause gotcha is gone with Appwrite.)
- **Groq / OpenRouter free** are rate-limited; harness tests that hammer the loop should expect and handle 429s gracefully (backoff, or switch to the backup provider manually).

### AWS consolidation (future reference, not current action)

Trigger: outgrowing free tiers, needing infra control, or Langfuse trace volume passing ~100K/month. The plan is a single consolidated move, not piecemeal: EC2/Fargate (backend + self-hosted Langfuse), RDS Postgres w/ pgvector (or keep Neon), S3+CloudFront (frontend), and Claude via **AWS Bedrock or Claude Platform on AWS** (per-token price parity with the direct API; Bedrock lags new-model availability by weeks, Claude Platform on AWS tracks day-one features; both land on the single AWS bill). Lean single-AZ estimate ~$60-100/month; Multi-AZ production posture ~$150-250/month; self-hosted Langfuse adds a ~$100-140/month box. None of this applies until real usage demands it.

---

## 8. LLM Provider Strategy

- **Quality/production:** Claude API, direct.
- **Harness testing (Phase 0-3, locked):** OpenRouter free models + Groq, direct. Gemini/Cerebras as backups.
- **OmniRoute** (self-hosted multi-provider router; legitimate MIT-licensed OSS) was evaluated and **explicitly dropped**: unnecessary infrastructure at this stage. Revisit only if manually juggling free-tier rate limits becomes a real bottleneck.
- **Explicitly avoided regardless of tooling:** any access method based on scraping web-session cookies from consumer chat products or reusing coding-tool subscription OAuth outside its intended tool. ToS-violating, fragile, ban-risking, and not a foundation for a serious independent product.

---

## 9. Security Practices (from first commit, not retrofitted)

Lessons already paid for once (the committed API key found in Carousel Builder) get encoded here before line one of TyxFlow code:

- **No secrets in the repository, ever.** All keys (Claude, Groq, OpenRouter, Neon connection string, Langfuse keys) live in environment variables on the droplet / a local `.env`. `.gitignore` covers `.env` and any secrets files in the very first commit. If a key is ever exposed, rotate it immediately; do not just delete the commit.
- **The backend requires a bearer token even in solo v1.** The FastAPI service on the droplet is public internet; a static token in an env var (checked by middleware) keeps it from being an open LLM-spend proxy. Real auth arrives with team features.
- **Rate limiting on the public endpoint** (Nginx or slowapi), protecting both the droplet and the LLM budget from abuse or accidents.
- **Prompt-injection posture:** artifact `content` and `reasoning` get injected into later prompts by design (that is what memory is). Treat stored artifact text as **data, not instructions**: delimit it clearly in prompt templates, and never execute imperative text found inside artifact content. Low risk while solo; becomes a real surface the day multi-user or imported content exists, so the habit starts now.
- **HTTPS on the droplet** (Let's Encrypt via Nginx) before the frontend ever talks to it from a deployed origin.

---

## 10. Deployment Path

**Current: web-first.** Vite SPA (Vercel/Netlify) + FastAPI/LangGraph on the droplet + Neon + Langfuse Cloud.

**Later: desktop wrapper.** Electron with an embedded webview pointing at the same hosted backend (the standard pattern; no core rebuild). Optional local-model support after that: Ollama bundled as an invisible sidecar process, never a user-facing install, gated behind the paid-tier concept (local download tier / cloud API tier / hosted fine-tuned model subscription tier). The sync/backup architecture (local-first with tier-gated cloud sync, conflict resolution reusing the latest-approved-wins rule) is designed only when this phase actually starts.

**Fine-tuning (Together AI): deferred.** Revisit once real usage volume exists and logged tool-call trajectories have accumulated into a training set. Near-term substitute for "self-improvement": retrieval-based feedback memory (roadmap Phase 5), not model retraining.

---

## 11. IP & Data Boundaries

- No client data (Aptia, Keenan, Bywater) is used anywhere in TyxFlow's design, training data, demos, or synthetic system.
- No workflow or IP derived from Sudhir's prior internal work: TyxFlow's architecture and UX process were independently designed from scratch.
- All testing/demo data runs against a self-designed synthetic multi-brand enterprise design system that mirrors the *structural* complexity of real enterprise UX (multi-brand theming, shared component primitives, business-rule variation) without replicating any real client's screens or content.
- The name **TyxFlow** was independently selected and domain-checked, unconnected to any prior naming (Neo XEN) associated with Sudhir's work.

---

## 12. Open Decisions / Explicit Non-Goals (current stage)

- Fine-tuning / dedicated hosting on Together AI: not yet; revisit with real usage data.
- Desktop/offline support: deferred; not blocking the web-first build.
- Multi-provider routing (OmniRoute or similar): explicitly dropped for now.
- Team features (auth system, roles, reviewers, shared workspaces): designed-for (schema slots exist) but not built in v1.
- File/blob storage and realtime updates: not needed by v1; add object storage and/or an auth+realtime provider when a concrete need appears.
- Polished UI beyond the split view + artifact panel basics: the loop and memory logic get proven first.
- Pre-defining every possible tool up front: the toolset grows as real requests reveal needs.

---

## How to use this document going forward

- Update whenever a decision changes; this must always reflect current reality, not a stale plan.
- Pairs with `tyxflow-roadmap.md`: this document is the "what and on what stack," the roadmap is the "in what order."
- §5 (schema) is the contract a coding agent builds against; change it deliberately and version the change in a "what we learned" note, never silently.
