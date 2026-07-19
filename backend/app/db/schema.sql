-- ============================================================================
-- TyxFlow artifact store — schema contract (Technical Document §5)
--
-- Single source of truth for all TyxFlow memory. One `artifacts` table:
-- schema-flexible where it matters (JSONB content), relational where it
-- matters (identity, versions, dependencies).
--
-- Versioning rules (§5.2) are enforced here, not left to application code:
--   1. Rows are immutable — any change is a new row (trigger).
--   2. At most one approved version per lineage (partial unique index),
--      flipped transactionally by approve_artifact(); `approved` and
--      `superseded` can only be set through that action (trigger guard).
--   3. Latest-approved resolution: WHERE lineage_id = ? AND status = 'approved'.
--   4. depends_on is a version-pinned audit trail, never a prerequisite gate.
--
-- Staleness (§5.3) is computed at query time by the artifact_staleness view,
-- never stored as a flag.
-- ============================================================================

CREATE TABLE IF NOT EXISTS artifacts (
    row_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    lineage_id        UUID NOT NULL,
    version           INT  NOT NULL CHECK (version >= 1),
    parent_version_id UUID REFERENCES artifacts (row_id),
    design_system_id  UUID NOT NULL,
    -- NULL = shared across all brands; set = brand fork or brand-only artifact.
    brand_id          UUID,
    -- lineage_id of the shared artifact this brand fork diverged from.
    forked_from       UUID,
    type              TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'in_review', 'approved', 'superseded', 'rejected')),
    -- The artifact itself; shape varies by type, defined by each tool's output schema.
    content           JSONB NOT NULL,
    -- Array of {lineage_id, version} pairs actually used. Pinning is mandatory.
    depends_on        JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(depends_on) = 'array'),
    created_by        JSONB NOT NULL
        CHECK (
            created_by ->> 'actor_type' IN ('human', 'tool')
            AND created_by ? 'actor_id'
        ),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    reasoning         TEXT,
    -- Model-authored HTML render (requirement: ai-crafted-html-rendering §2).
    -- NULL for every type that renders deterministically (flow/IA canvas,
    -- edge_case/impact_analysis Markdown, etc.); populated once at insert time
    -- for persona/user_story/wireframe. Never updated — a new version is a new
    -- row, same as the rest of this schema. The eligible-type CHECK is added
    -- idempotently below so existing databases pick it up too.
    rendered_html     TEXT,

    UNIQUE (lineage_id, version),
    -- parent_version_id is null iff this is version 1 of its lineage.
    CHECK ((version = 1) = (parent_version_id IS NULL)),
    -- A fork must belong to a brand; a shared artifact cannot be a fork (§5.4).
    CHECK (forked_from IS NULL OR brand_id IS NOT NULL)
);

-- rendered_html: add the column and its eligible-type CHECK idempotently so
-- databases created before this requirement pick both up on the next migrate
-- (CREATE TABLE IF NOT EXISTS above only covers fresh databases).
ALTER TABLE artifacts ADD COLUMN IF NOT EXISTS rendered_html TEXT;
DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'rendered_html_only_for_eligible_types'
    ) THEN
        ALTER TABLE artifacts
            ADD CONSTRAINT rendered_html_only_for_eligible_types
            CHECK (rendered_html IS NULL
                   OR type IN ('persona', 'user_story', 'wireframe'));
    END IF;
END $$;

-- Rule 2: at most one approved version per lineage, guaranteed by the database.
CREATE UNIQUE INDEX IF NOT EXISTS one_approved_per_lineage
    ON artifacts (lineage_id) WHERE status = 'approved';

CREATE INDEX IF NOT EXISTS idx_artifacts_lineage ON artifacts (lineage_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_system_type ON artifacts (design_system_id, type);
-- The dependency walk (the impact engine's core query) filters into depends_on.
CREATE INDEX IF NOT EXISTS idx_artifacts_depends_on
    ON artifacts USING GIN (depends_on jsonb_path_ops);

-- ----------------------------------------------------------------------------
-- depends_on entries must be pinned {lineage_id, version} pairs referencing
-- rows that exist. "depends on persona-123" without a version is invalid.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION validate_artifact_depends_on() RETURNS trigger AS $$
DECLARE
    dep JSONB;
BEGIN
    FOR dep IN SELECT * FROM jsonb_array_elements(NEW.depends_on) LOOP
        IF jsonb_typeof(dep) <> 'object'
           OR NOT (dep ? 'lineage_id')
           OR NOT (dep ? 'version')
           OR jsonb_typeof(dep -> 'version') <> 'number' THEN
            RAISE EXCEPTION
                'depends_on entries must be version-pinned {lineage_id, version} pairs, got: %',
                dep;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM artifacts a
            WHERE a.lineage_id = (dep ->> 'lineage_id')::uuid
              AND a.version = (dep ->> 'version')::int
        ) THEN
            RAISE EXCEPTION
                'depends_on references a version that does not exist: %', dep;
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS artifacts_validate_depends_on ON artifacts;
CREATE TRIGGER artifacts_validate_depends_on
    BEFORE INSERT ON artifacts
    FOR EACH ROW EXECUTE FUNCTION validate_artifact_depends_on();

-- ----------------------------------------------------------------------------
-- Rule 1: rows are immutable. Only status may change, along the allowed
-- transitions, and `approved` / `superseded` only via approve_artifact().
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION enforce_artifact_immutability() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION
            'artifact rows are immutable and cannot be deleted (row_id: %)', OLD.row_id;
    END IF;

    IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status') THEN
        RAISE EXCEPTION
            'artifact rows are immutable; create a new version instead (row_id: %)', OLD.row_id;
    END IF;

    IF OLD.status IN ('superseded', 'rejected') THEN
        RAISE EXCEPTION
            'status "%" is terminal; create a new version instead (row_id: %)',
            OLD.status, OLD.row_id;
    END IF;

    IF NEW.status IN ('approved', 'superseded')
       AND current_setting('tyxflow.in_approval', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION
            'status "%" may only be set by the approve_artifact() action', NEW.status;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS artifacts_enforce_immutability ON artifacts;
CREATE TRIGGER artifacts_enforce_immutability
    BEFORE UPDATE OR DELETE ON artifacts
    FOR EACH ROW EXECUTE FUNCTION enforce_artifact_immutability();

-- ----------------------------------------------------------------------------
-- Rule 2: the transactional approval action. Approving vN flips the currently
-- approved version (if any) to superseded in the same transaction. Handles the
-- no-predecessor case (nothing to flip). The system performs the flip; no
-- human or tool ever sets `superseded` manually.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION approve_artifact(p_row_id UUID) RETURNS void AS $$
DECLARE
    v_lineage UUID;
    v_status  TEXT;
BEGIN
    SELECT lineage_id, status INTO v_lineage, v_status
    FROM artifacts WHERE row_id = p_row_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'artifact % not found', p_row_id;
    END IF;
    IF v_status NOT IN ('draft', 'in_review') THEN
        RAISE EXCEPTION 'cannot approve artifact in status "%"', v_status;
    END IF;

    PERFORM set_config('tyxflow.in_approval', 'on', true);

    UPDATE artifacts SET status = 'superseded'
    WHERE lineage_id = v_lineage AND status = 'approved';

    UPDATE artifacts SET status = 'approved' WHERE row_id = p_row_id;

    PERFORM set_config('tyxflow.in_approval', 'off', true);
END;
$$ LANGUAGE plpgsql;

-- ----------------------------------------------------------------------------
-- Staleness (§5.3): artifact A is stale iff any entry d in A.depends_on has
-- latest_approved_version(d.lineage_id) > d.version. Computed at query time,
-- never stored — stored flags rot the moment the next approval happens.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW artifact_staleness AS
SELECT
    a.row_id,
    a.lineage_id,
    a.version,
    a.design_system_id,
    a.brand_id,
    a.type,
    a.status,
    EXISTS (
        SELECT 1
        FROM jsonb_array_elements(a.depends_on) dep
        JOIN artifacts la
          ON la.lineage_id = (dep ->> 'lineage_id')::uuid
         AND la.status = 'approved'
        WHERE la.version > (dep ->> 'version')::int
    ) AS is_stale,
    (
        SELECT COALESCE(jsonb_agg(jsonb_build_object(
            'lineage_id', dep ->> 'lineage_id',
            'pinned_version', (dep ->> 'version')::int,
            'latest_approved_version', la.version
        )), '[]'::jsonb)
        FROM jsonb_array_elements(a.depends_on) dep
        JOIN artifacts la
          ON la.lineage_id = (dep ->> 'lineage_id')::uuid
         AND la.status = 'approved'
        WHERE la.version > (dep ->> 'version')::int
    ) AS stale_dependencies
FROM artifacts a;

-- ============================================================================
-- Projects, chat sessions, run history (Requirement: projects-and-chat-sessions)
--
-- A project is the container: one design system (1:1 for now), project-wide
-- artifacts (never session-scoped), and many chat sessions. Chat history is a
-- durable log for the human to browse — it is NEVER a context source for the
-- planner (§3). Cross-session continuity falls out of the artifact store for
-- free, because artifacts are keyed by design_system_id, not by session.
--
-- FK order below is load-bearing: projects → chat_sessions → runs →
-- chat_messages (a message references both its session and, optionally, the
-- run it triggered).
-- ============================================================================

CREATE TABLE IF NOT EXISTS design_systems (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS projects (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name              TEXT NOT NULL,
    -- The design system this project belongs to (many projects can share one design system).
    design_system_id  UUID NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Backfill design systems from existing projects before adding constraints
INSERT INTO design_systems (id, name)
SELECT DISTINCT design_system_id, 'Design System (' || name || ')'
FROM projects
ON CONFLICT (id) DO NOTHING;

-- Backfill design systems from existing artifacts as well, just in case
INSERT INTO design_systems (id, name)
SELECT DISTINCT design_system_id, 'Design System (Legacy)'
FROM artifacts
ON CONFLICT (id) DO NOTHING;

ALTER TABLE projects
    DROP CONSTRAINT IF EXISTS projects_design_system_id_fkey,
    ADD CONSTRAINT projects_design_system_id_fkey
    FOREIGN KEY (design_system_id) REFERENCES design_systems (id);

CREATE INDEX IF NOT EXISTS idx_projects_design_system
    ON projects (design_system_id);

ALTER TABLE artifacts
    DROP CONSTRAINT IF EXISTS artifacts_design_system_id_fkey,
    ADD CONSTRAINT artifacts_design_system_id_fkey
    FOREIGN KEY (design_system_id) REFERENCES design_systems (id);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects (id),
    -- Auto-generated from the first user message (deterministic truncate),
    -- set once and never re-titled. NULL until the first message lands.
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Bumps on every new message, for sidebar sort order.
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_project ON chat_sessions (project_id);

-- ----------------------------------------------------------------------------
-- runs: the durable, queryable run record that today does not exist (run_id
-- lives only as a LangGraph checkpoint key + a Langfuse trace id, neither
-- meant for product-facing reload). `id` is that exact checkpoint key — it is
-- supplied by the app, NOT defaulted here. Also the parked-review read path:
-- GET .../runs?status=awaiting_review reloads a review card lost on refresh.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS runs (
    id              UUID PRIMARY KEY,   -- = LangGraph run-checkpoint id (app-supplied)
    project_id      UUID NOT NULL REFERENCES projects (id),
    session_id      UUID NOT NULL REFERENCES chat_sessions (id),
    request_text    TEXT NOT NULL,
    status          TEXT NOT NULL
        CHECK (status IN ('running', 'completed', 'awaiting_review',
                          'out_of_budget', 'failed')),
    -- artifacts_created/updated ids, reasoning log, the review payload if
    -- paused — enough to redisplay the finished/paused state without
    -- re-deriving it.
    result_summary  JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_runs_project_status ON runs (project_id, status);

CREATE TABLE IF NOT EXISTS chat_messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id  UUID NOT NULL REFERENCES chat_sessions (id),
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text        TEXT NOT NULL,
    -- Set when this message triggered (or reports) a run; NULL otherwise.
    run_id      UUID REFERENCES runs (id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages (session_id, created_at);

-- ============================================================================
-- v2 control plane: agent sessions + events (Roadmap Phase A).
--
-- A chat session becomes a durable *agent session* the moment its first v2
-- turn opens: `sessions.id` is the same UUID as `chat_sessions.id` (1:1,
-- created lazily). The row holds the session state machine and the current
-- leg's budget counters; the full history is the append-only `events` table
-- (the recent tail of the JSONL transcript, for fast UI replay) — a "run" is
-- no longer an entity, just a span of events in a session.
-- ============================================================================

CREATE TABLE IF NOT EXISTS sessions (
    id                 UUID PRIMARY KEY REFERENCES chat_sessions (id),
    project_id         UUID NOT NULL REFERENCES projects (id),
    status             TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'parked_on_user', 'parked_on_review', 'done')),
    -- Budget counters for the CURRENT leg (a designer replying resets the leg).
    prompt_tokens      INT NOT NULL DEFAULT 0,
    completion_tokens  INT NOT NULL DEFAULT 0,
    steps              INT NOT NULL DEFAULT 0,
    -- The consolidated review payload while status = 'parked_on_review'.
    pending_review     JSONB,
    llm_provider       TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_sessions_project_status
    ON sessions (project_id, status);

-- Append-only event log per session; seq is dense and strictly increasing
-- (single writer per session — the one worker holding the session's turn).
CREATE TABLE IF NOT EXISTS events (
    session_id  UUID NOT NULL REFERENCES sessions (id),
    seq         BIGINT NOT NULL CHECK (seq >= 1),
    type        TEXT NOT NULL,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, seq)
);

-- ============================================================================
-- Guidance docs (Phase B7)
-- ============================================================================
CREATE TABLE IF NOT EXISTS guidance (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id),
    level       TEXT NOT NULL DEFAULT 'project',
    text        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_guidance_project_level
    ON guidance (project_id, level, created_at DESC);
