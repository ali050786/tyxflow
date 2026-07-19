# TyxFlow Progress Log — 07

**Date:** 2026-07-18
**Covers:** Design Systems as an Independent, Shareable Identity track — promoting `design_system_id` from a bare UUID column to an independent database entity (`design_systems` table) with referential integrity constraints, and allowing multiple projects to link to and share the same design system.
**Companion docs:** [`design-systems-identity.md`](../requirement/design-systems-identity.md) · [`projects-and-chat-sessions.md`](../requirement/projects-and-chat-sessions.md) · previous: [`progress_06.md`](progress_06.md)

---

## Summary

Previously, `design_system_id` existed as a plain, unconstrained UUID column on both `projects` and `artifacts` with no referential integrity and no lifecycle of its own. It assumed a strict 1:1 relationship between projects and design systems.

We have corrected this model by promoting design systems to a first-class independent entity (`design_systems` table) and adding proper foreign keys. A design system can now be shared across multiple projects (e.g., a shared corporate component library used by several product-specific chat sessions).

All checklist items from the requirement document have been completed and verified against the database and API endpoints:

- **Independent Entity:** Created the `design_systems` table to manage design systems.
- **Referential Integrity:** Added foreign key constraints to `projects.design_system_id` and `artifacts.design_system_id` referencing `design_systems(id)`.
- **Database Migrations Backfill:** Wrote SQL backfills in the migration script to populate `design_systems` from existing legacy rows in `projects` and `artifacts` before applying constraints, preventing migration failures on active databases.
- **API & Sharing support:** Extended `ProjectCreateRequest` to accept an optional `design_system_id`. When provided, the project links to the existing design system; otherwise, a new one is created.
- **Verification Tests:** Verified all database constraints, seeding, Phase 0 exit criteria, and project checks. Extended `verify_projects.py` to assert that two projects sharing a design system both see the same approved artifacts with zero special-casing.

---

## 1. Database Schema & Migration

- **[`schema.sql`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/db/schema.sql)**:
  - Defined the `design_systems` table:
    ```sql
    CREATE TABLE IF NOT EXISTS design_systems (
        id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name        TEXT NOT NULL,
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    ```
  - Added backfill INSERT statements to resolve potential foreign key violations on migration:
    ```sql
    INSERT INTO design_systems (id, name)
    SELECT DISTINCT design_system_id, 'Design System (' || name || ')'
    FROM projects
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO design_systems (id, name)
    SELECT DISTINCT design_system_id, 'Design System (Legacy)'
    FROM artifacts
    ON CONFLICT (id) DO NOTHING;
    ```
  - Applied foreign key constraints (`ALTER TABLE projects/artifacts ADD CONSTRAINT ...`) and created a non-unique index on `projects(design_system_id)`.
- **[`migrate.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/db/migrate.py)**:
  - Running `python -m app.db.migrate` executes cleanly and applies constraints without issues on pre-existing data.

---

## 2. Seeding & Repository Layers

- **[`seed.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/db/seed.py)**:
  - Updated the synthetic seed runner to insert a `design_systems` row for `SYNTH_DESIGN_SYSTEM_ID` before the default project is created:
    ```python
    cur.execute(
        "INSERT INTO design_systems (id, name) "
        "VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
        (SYNTH_DESIGN_SYSTEM_ID, DEFAULT_PROJECT_NAME),
    )
    ```
- **[`workspace.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/db/workspace.py)**:
  - Added `get_design_system(design_system_id)` to query design system details.
  - Added `create_design_system(name, design_system_id=None)` to instantiate a new design system entity.

---

## 3. API Changes

- **[`schemas.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/api/schemas.py)**:
  - Updated `ProjectCreateRequest` with an optional `design_system_id` UUID field.
- **[`main.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/main.py)**:
  - Updated `create_project` (`POST /projects`) endpoint:
    - If `design_system_id` is supplied: validate that it exists via `workspace.get_design_system`. Return `404 Not Found` if it is missing.
    - If `design_system_id` is absent: generate a new UUID and create a new design system row.
    - Attach the new project to this design system.

---

## 4. Verification & Testing

- **[`verify_phase0.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/db/verify_phase0.py)**:
  - Seeded the `design_systems` table at the beginning of the transaction to satisfy foreign key checks for manual artifact insertions.
  - Ran `python -m app.db.verify_phase0`: `17/17 checks passed. Phase 0 exit criteria satisfied.`
- **[`verify_projects.py`](file:///Users/sikandar/Desktop/projects/tyxflow/backend/app/agents/verify_projects.py)**:
  - Seeded the `design_systems` table inside `_make_project` to keep test projects self-contained.
  - Added test scenarios asserting:
    1. Creating a design system and linking two distinct projects to it.
    2. Creating/approving an artifact in Project 1's design system and verifying it is visible to Project 2.
    3. Creating a project referencing a nonexistent design system ID, asserting it fails with `404`.
  - Ran `python -m app.agents.verify_projects`: `Result: 23/23 checks passed` (all tests passed successfully).

---

## What We Verified

1. **Rejected Items Check (§5):** Confirming that rejected items were **not** introduced:
   - No `project_id` column added to `artifacts` table.
   - No `session_id` column added to `artifacts` table.
   - No `chat_message_id` column added to `artifacts` table.
   - No `UNIQUE` constraint added on `projects.design_system_id`.
   - No array-of-artifact-ids columns added to projects/sessions.
2. **Referential Integrity:** Existing project and artifact tables successfully link to a validated `design_systems` row.
3. **Sharing Works:** Multiple projects correctly link to the same design system and retrieve the same set of approved artifacts through `latest_approved` without any project or session special-casing.
