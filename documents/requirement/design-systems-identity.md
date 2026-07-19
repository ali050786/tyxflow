# Requirement: Design Systems as an Independent, Shareable Identity

**Status:** ready to build.
**Builds on:** `requirement/projects-and-chat-sessions.md` (already implemented — `projects`, `chat_sessions`, `runs`, `chat_messages` exist). This requirement is a follow-on schema correction discovered after that build shipped, not a rebuild of it.
**Companion docs:** `tyxflow-technical-document.md` §5 (artifact schema contract), `architecture/agentic-architecture.md`.

---

## 1. The problem

Today `design_system_id` is a bare UUID value with no row of its own — it appears as a plain column on `artifacts` and on `projects`, with no name, no independent lifecycle, and no referential integrity (neither column has a foreign key constraint pointing anywhere). `projects.design_system_id` was built assuming a 1:1 relationship (one project, one design system, forever).

That assumption is wrong for a real use case: a design system (shared components, tokens, business rules) should be able to exist as its own thing and be **deliberately shared across multiple projects** — e.g. one company design system used by several product efforts, each with its own chat history but drawing from and contributing to the same component library. A bare UUID with an assumed 1:1 relationship can't represent that.

---

## 2. The corrected model

```
design_systems (new, independent table)
 └─ referenced by many projects (many-to-one — sharing is deliberate, not a bug)
     └─ project-wide artifacts, visible to every project sharing that design system
     └─ chat sessions (per project, unchanged from the prior requirement)
```

Two projects pointing at the same `design_system_id` see the same artifacts, with **zero special-casing** — for the identical reason cross-session artifact visibility already works with zero special-casing (every tool's retrieval keys on `design_system_id` alone, never on project or session). This requirement does not touch that retrieval path at all; it only makes the container it keys on a real, well-modeled thing instead of an assumed one.

---

## 3. Schema changes

### 3.1 New table: `design_systems`

```sql
CREATE TABLE IF NOT EXISTS design_systems (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

Minimal on purpose — matches the existing `projects` table's shape. Creatable standalone; nothing requires a project to exist first.

### 3.2 `projects.design_system_id` — add FK, explicitly no `UNIQUE`

```sql
ALTER TABLE projects
    ADD CONSTRAINT projects_design_system_id_fkey
    FOREIGN KEY (design_system_id) REFERENCES design_systems (id);

CREATE INDEX IF NOT EXISTS idx_projects_design_system
    ON projects (design_system_id);
```

**Do not add a `UNIQUE` constraint on `design_system_id`.** This was considered and explicitly rejected — many project rows are allowed and expected to reference the same design system on purpose (§2).

### 3.3 `artifacts.design_system_id` — add FK, no other change

```sql
ALTER TABLE artifacts
    ADD CONSTRAINT artifacts_design_system_id_fkey
    FOREIGN KEY (design_system_id) REFERENCES design_systems (id);
```

This is the only change to the `artifacts` table. See §5 for what was deliberately *not* added here.

---

## 4. Migration impact (concrete, not just "add a table")

Both `backend/app/db/seed.py` and `POST /projects` (`backend/app/main.py`) currently insert directly into `projects` with a bare `design_system_id` value and no corresponding `design_systems` row. Once the FK constraints in §3.2/§3.3 exist, **both of these break** unless updated in the same change:

- **`seed.py`**: currently `INSERT INTO projects (id, name, design_system_id) VALUES (..., SYNTH_DESIGN_SYSTEM_ID) ON CONFLICT (id) DO NOTHING` — with no `design_systems` row for `SYNTH_DESIGN_SYSTEM_ID` ever created, this insert will now fail its FK check. Fix: insert a `design_systems` row (`id = SYNTH_DESIGN_SYSTEM_ID`, name e.g. `"AuraBank / ApexCapital Design System"`) **before** the existing projects insert, same idempotent `ON CONFLICT (id) DO NOTHING` style already used in that file. The individual artifact inserts already use `SYNTH_DESIGN_SYSTEM_ID` and need no change themselves — they'll satisfy the new FK automatically once the `design_systems` row exists.
- **`POST /projects`** (`main.py`, backed by `workspace.create_project`): currently does `design_system_id = uuid.uuid4()` and passes it straight to `workspace.create_project(name, design_system_id)`, which inserts into `projects` directly — with the FK in place, this now needs a `design_systems` row created first (or an existing one to attach to — see §4.1). `workspace.create_project`'s own signature (`create_project(name, design_system_id)`) does not need to change; it already accepts whatever id it's given.

### 4.1 `POST /projects` — support attaching to an existing design system (delivers §2's actual point)

Adding the FK alone only stops the insert from breaking; it does not deliver sharing. `ProjectCreateRequest` currently has only `name`. Extend it with an optional `design_system_id`:

- If **absent**: create a new `design_systems` row (fresh id, name can default to the project's name) and use that — today's "fresh, isolated design system per project" behavior, unchanged as the default.
- If **present**: validate it exists (`workspace.get_design_system(id)` or equivalent — 404 if not), and use it directly — the new project now deliberately shares that design system's artifacts with every other project already pointing at it.

`ProjectOut` needs no change (`design_system_id: UUID` already there).

---

## 5. Explicitly rejected — do not add these (settled in discussion, recorded so it isn't re-litigated)

**No `project_id` column on `artifacts`.** Two reasons, not one: (a) it's derivable — `artifacts.design_system_id → design_systems.id ← projects.design_system_id` already answers "which project(s)" via an indexed join; storing it again is the same category of mistake the schema already refuses to make elsewhere (staleness is "computed at query time, never stored," precisely because stored derived facts rot). (b) Once sharing (§2) is real, it's worse than redundant — it's **not even well-defined as a single value**. An artifact whose design system is shared by two projects legitimately belongs to both; a single `project_id` column could only ever be wrong about one of them.

**No `session_id` column on `artifacts`.** Would imply artifacts are session-scoped, directly contradicting the cross-session-visibility guarantee `projects-and-chat-sessions.md` §3 is built on and mechanically verifies (`verify_projects.py`).

**No `chat_message_id` column on `artifacts`.** No reason for it to exist — provenance (which run produced an artifact) is already available in the *other* direction, via `runs.result_summary.artifacts_created`, without adding any column to `artifacts` at all.

**No `UNIQUE` on `projects.design_system_id`.** Covered in §3.2 — this was the original plan (from before sharing was identified as a real requirement) and is now explicitly wrong.

**No array-of-artifact-ids column on `projects` or `chat_sessions`.** "What artifacts came from this session/project" is already answerable without storing it anywhere: walk `runs` for that project/session, read `result_summary.artifacts_created` per run. Storing it redundantly on the parent row would create a hot, ever-growing, sync-prone column for something a plain indexed query already answers correctly.

---

## 6. Checklist — what to build

1. `design_systems` table (§3.1).
2. `seed.py`: insert a `design_systems` row for `SYNTH_DESIGN_SYSTEM_ID` before the existing default-project insert (§4).
3. `projects.design_system_id`: add FK + index, confirm no `UNIQUE` exists (§3.2).
4. `artifacts.design_system_id`: add FK (§3.3) — no other change to that table.
5. `ProjectCreateRequest`: add optional `design_system_id`; `POST /projects` creates-fresh when absent, validates-and-attaches when present (§4.1).
6. Migrate/verify against the real store: `python -m app.db.migrate`, confirm `python -m app.db.seed` still runs clean (idempotent, no FK violation) on a fresh database.
7. Verify (extend `verify_projects.py` or add a new script, matching this project's rolled-back-transaction + scripted-LLM convention): two projects created with the *same* `design_system_id` both see an artifact approved via either one, with zero special-casing in the retrieval path — the direct proof of §2's claim.
8. Confirm the rejected items in §5 were **not** added — a quick schema diff against this doc before calling it done.
