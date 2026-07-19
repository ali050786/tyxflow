# Requirement: Projects, Chat Sessions, and Run History

**Status:** ready to build.
**Scope:** one user (solo, per Technical Document §2 — unchanged). "Many documents" means many uploads/artifacts accumulating in a project, not multiple human users. Multi-user/collaboration is explicitly out of scope here, same as it already is project-wide.
**Companion docs:** `tyxflow-technical-document.md` §2-§5 (product model, schema), `architecture/agentic-architecture.md`, `requirement/expert-tool-pattern.md`.

**Revision note (post-build discussion):** the original version of this doc treated `design_system_id` as a bare 1:1 attribute of a project. That's superseded by §4.0/§4.1 below: a design system is now its own independent, first-class entity (`design_systems` table), and multiple projects may deliberately share one — many-to-one, not one-to-one. Do not add `UNIQUE` on `projects.design_system_id`; that was considered and explicitly rejected once sharing became a real requirement. This also settles a related question raised in the same discussion: `artifacts` never gets a direct `project_id`, `session_id`, or `chat_message_id` — see §4.5.

---

## 1. The problem

Today there is no `project` concept at all — one hardcoded `design_system_id` is the only container (Technical Document §2: "v1 uses one value"). There is also no persisted chat/conversation history: the frontend's message list is client-side only and is lost on refresh; only the artifact store survives. This requirement adds both: a project container, and multiple named chat sessions per project with durable history.

---

## 2. The container hierarchy

```
Design system (independent identity — §4.0)
 └─ referenced by one or more Projects (many-to-one, sharing is deliberate)

Project
 ├─ design_system_id → design_systems (many-to-one; NOT unique)
 ├─ Artifacts — shared across every project that references the same design system,
 │              not scoped to any project's session
 └─ Chat sessions (many)
     └─ Chat messages (many) — each may reference the run it triggered
```

**Artifacts are project-wide (really: design-system-wide), never session-scoped.** A persona created in session 1 is fully visible to session 2 — same `design_system_id`, same structured-SQL retrieval every tool already uses (`store.latest_approved(...)`). No new plumbing is needed for cross-session continuity; it falls out of the existing architecture for free, because sessions don't hold any memory the artifact store doesn't already hold. The same mechanism is what makes design-system sharing across projects work for free too: two projects pointing at the same `design_system_id` see the same artifacts, with zero special-casing, for exactly the reason cross-session visibility does.

Folders (organizing artifacts within a project) remain a separate, still-open question (`artifact-display-requirements.md` §6) — not resolved by this requirement, not blocking it.

---

## 3. The core rule this whole requirement sits on

**Chat history is for the human to browse and return to. It is not a context source for the planner.** The technical document already establishes this for the artifact store ("the loop never relies on conversation history to know what is true") — this requirement extends the same discipline to sessions: a run in session 2 grounds itself by querying the current artifact store, exactly like a run in session 1 would, never by reading prior chat text. This holds **within** a session too — run 2 in a session doesn't "remember" run 1's message, it reads whatever run 1 actually wrote to the store (using the existing draft-row-id escape hatch, §5.2.3, when a same-session draft hasn't been approved yet).

Do not implement a shortcut where recent chat messages get stuffed into a tool's prompt "for context." That quietly reintroduces exactly what the architecture was built to avoid.

---

## 4. Schema additions

### 4.0 `design_systems` — new, independent identity

Today "a design system" is a bare UUID value with no row of its own, no name, no referential integrity — it just happens to appear as a column value in other tables. This table makes it real, and is what makes deliberate sharing across projects (§2) possible and correctly modeled instead of assumed by convention.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID, PK | |
| `name` | TEXT | |
| `created_at` | TIMESTAMPTZ | |

Creatable standalone (no project required to exist) — a design system can be built up before any project references it, per the discussion's "create a design system within a project, or outside one" framing.

### 4.1 `projects`

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID, PK | |
| `name` | TEXT | |
| `design_system_id` | UUID, **FK → design_systems(id)** | The design system this project works with. **Many-to-one, not unique** — multiple projects may deliberately reference the same design system to share its artifacts. Index: `idx_projects_design_system`. |
| `created_at` | TIMESTAMPTZ | |

Migration: the existing single `design_system_id` (seed fixture) gets (a) a real `design_systems` row inserted for it, then (b) wrapped into one `Project` row referencing it, so nothing currently working breaks.

**Follow-on, not a schema item:** `POST /projects` currently always mints a brand-new, empty `design_system_id`. Delivering actual sharing needs that endpoint to also accept an existing `design_system_id` to attach to, instead of only ever creating a fresh one. Logic change, not a table change — do in the same pass as convenient, doesn't block the schema migration above.

### 4.5 `artifacts` — one additive constraint, no new columns

`artifacts.design_system_id` gets `REFERENCES design_systems(id)` added — it has no referential integrity today (a bare `UUID NOT NULL`). This is the only change to the `artifacts` table.

**Explicitly rejected, settled in discussion:** no `project_id`, no `session_id`, no `chat_message_id` on `artifacts`, ever. Reasoning, for the record: `project_id` is either redundant (derivable via `design_system_id → design_systems ← projects`) or, once sharing is real, not even well-defined as a single value — an artifact whose design system is shared by two projects legitimately belongs to both, so a single `project_id` column could only ever be wrong about one of them. `session_id` would imply artifacts are session-scoped, which directly contradicts the cross-session-visibility guarantee this whole requirement is built on and verifies. `chat_message_id` has no reason to exist — provenance (which run produced an artifact) is already available via `runs.result_summary.artifacts_created`, the reverse direction, without adding any column at all.

### 4.2 `chat_sessions`

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID, PK | |
| `project_id` | UUID, FK → projects | |
| `title` | TEXT, nullable | Auto-generated from the first message (§5). Never "Session 1". |
| `created_at` / `updated_at` | TIMESTAMPTZ | `updated_at` bumps on every new message, for sidebar sort order. |

### 4.3 `chat_messages`

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID, PK | |
| `session_id` | UUID, FK → chat_sessions | |
| `role` | TEXT | `user` / `assistant` |
| `text` | TEXT | The message content. |
| `run_id` | UUID, nullable, FK → runs (§4.4) | Set when this message triggered (or reports) a run. Null for messages that didn't (if that ever exists). |
| `created_at` | TIMESTAMPTZ | |

### 4.4 `runs` — new, minimal, and closes an existing gap

There is currently **no durable, queryable run record** — `run_id` only exists as the LangGraph checkpoint key and a Langfuse trace id, neither of which is meant for product-facing reload. This also happens to close the open item flagged in `progress_05.md`: *"a page refresh loses a pending review card even though the run stays parked on the checkpointer... needs a parked runs read path."* One small table solves both.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID, PK | Same value used as the LangGraph `thread_id` (§5). |
| `project_id` | UUID, FK → projects | |
| `session_id` | UUID, FK → chat_sessions | |
| `request_text` | TEXT | What the user asked. |
| `status` | TEXT | `running` / `completed` / `awaiting_review` / `out_of_budget` / `failed` |
| `result_summary` | JSONB, nullable | `artifacts_created` / `artifacts_updated` ids, the reasoning log, the review payload if paused — enough to redisplay the finished/paused state without re-deriving it. |
| `created_at` / `finished_at` | TIMESTAMPTZ | |

`GET /api/v1/projects/{id}/runs?status=awaiting_review` becomes the parked-review read path progress_05 needed — a straightforward query, not new machinery.

---

## 5. Run checkpoints stay per-run, not per-session (naming fix)

LangGraph's `thread_id` (its pause/resume mechanism, used today for the diff-analysis review interrupt) **stays keyed to `run_id`**, one per single request/response cycle — unchanged from today. It does **not** become one thread per chat session. Its only job is letting a single run pause mid-execution and resume without losing its place; it was never meant to carry meaning across separate user messages, and making it session-wide would blur two unrelated mechanisms together for no benefit, since cross-message memory is already the artifact store's job (§3).

Naming, to avoid confusion going forward (this exact confusion came up in discussion): call this mechanism a **run checkpoint**, never a "thread," in code, docs, and conversation. "Session" is reserved for the product-level container (§4.2).

---

## 6. Session titling

Auto-generate `chat_sessions.title` from the first user message in that session (same pattern as Claude/ChatGPT) — truncate/summarize, don't just copy the raw text verbatim if it's long. Update it once, on the first message only; don't re-title as the conversation continues.

---

## 7. Explicitly deferred (noted, not built here)

**Session-level summarization/preference memory** — later, not now. The idea: capture things said in a session that never became a formal artifact version (critique, preferences — e.g. "this journey looks too basic for a 20-year-old") so they aren't lost once the log scrolls past them. This is **not a new memory system** — it belongs to the roadmap's existing Phase 5 feedback/outcome memory work (log decisions, embed them, retrieve similar past feedback via pgvector), not a third concept alongside the artifact store and chat history. When built: if a session summary is ever fed back into a tool's prompt, it must remain a *hint*, never a grounding source — the tool still confirms anything that matters against the actual artifact store. Do not implement this as part of the current build.

**Folders** — still open (`artifact-display-requirements.md` §6), not part of this requirement.

**Multi-user / collaboration** — explicitly out of scope, unchanged from Technical Document §2 (solo v1; schema slots like `created_by.actor_type` exist but no auth/role system is built).

---

## 8. Checklist — what to build

0. `design_systems` table; migration inserts a row for the existing synthetic design system before the default project is created (§4.0).
1. `projects` table + FK to `design_systems` (many-to-one, no `UNIQUE`) + migration wrapping the existing seed design system into one project row referencing it.
1a. `artifacts.design_system_id` gets `REFERENCES design_systems(id)` added (§4.5) — the one change to that table.
1b. (Follow-on, not blocking) `POST /projects` accepts an optional existing `design_system_id` to enable deliberate sharing, instead of always minting a fresh one.
2. `chat_sessions` table; `POST /projects/{id}/sessions` (create, auto-titled on first message), `GET /projects/{id}/sessions` (list, sorted by `updated_at`).
3. `chat_messages` table; persisted on every user message and every assistant reply; `run_id` linked when applicable.
4. `runs` table; written at run start (`running`) and updated at run end (`completed` / `awaiting_review` / `out_of_budget` / `failed`) with `result_summary`. `run_id` continues to equal the LangGraph checkpoint key — no change to existing run execution, only a durable record added alongside it.
5. `GET /projects/{id}/runs?status=awaiting_review` — the parked-review read path (closes progress_05's open item).
6. Frontend: project switcher (even if only one exists today), session sidebar within a project (title, created/updated time), chat view scoped to the selected session, loading persisted messages on session open instead of starting blank.
7. Verify: a run in session 2 correctly reads an artifact approved in session 1 with zero special-casing (proves §3's claim, not just asserts it); a page reload shows a parked `awaiting_review` run correctly via the new read path; session titles auto-generate correctly from the first message only.
