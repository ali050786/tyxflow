# TyxFlow Progress Log — 01

**Date:** 2026-07-15
**Covers:** Phase 0 — Foundation Decisions (complete)
**Companion docs:** [`tyxflow-technical-document.md`](../tyxflow-technical-document.md) (what and on what stack) · [`tyxflow-roadmap.md`](../tyxflow-roadmap.md) (in what order)

---

## Summary

Phase 0 is fully complete and verified. The artifact-store schema contract is live in Neon Postgres, the synthetic two-brand design system fixture is seeded and approved, the security baseline is in place from the first commit, and the v0 API contract is defined and smoke-tested. The exit criteria were verified mechanically — **17/17 checks passed against Neon** (and previously against a local Postgres 17).

---

## 1. Tech stack confirmed (Technical Document §6)

- **Backend:** FastAPI + LangGraph (Python 3.13). LangGraph chosen for `recursion_limit`, Postgres checkpointing, and `interrupt()` — the mechanisms Phases 1 and 4 depend on.
- **Frontend:** Vite + React SPA, chat-left / artifact-workspace-right split view.
- **All persistent memory:** Neon Postgres (free tier) — one database for artifacts, future pgvector embeddings (Phase 5), and future LangGraph checkpoints (Phase 1).
- **Appwrite fully removed:** service client deleted, dropped from `requirements.txt`, `config.py`, both `.env.example` files, and the venv.
- **LLM providers locked for Phase 0–3:** OpenRouter (free models) + Groq for harness testing; Claude API reserved for output-quality testing; Gemini as backup. Config slots wired in `backend/app/core/config.py`.

## 2. The artifacts table — schema contract live in Neon (§5)

`backend/app/db/schema.sql`, applied with `python -m app.db.migrate` (13 statements, idempotent).

All §5.1 columns exactly as specified: `row_id`, `lineage_id`, `version`, `parent_version_id`, `design_system_id`, `brand_id` (null = shared), `forked_from`, `type`, `status`, `content` (JSONB), `depends_on` (version-pinned pairs), `created_by` (human/tool actor), `created_at`, `reasoning`.

**The versioning rules (§5.2) are enforced by the database itself, not by convention:**

| Rule | Enforcement |
|---|---|
| Rows are immutable | Trigger rejects any non-status `UPDATE` and all `DELETE`s |
| At most one `approved` per lineage | Partial unique index |
| Transactional supersede flip | `approve_artifact()` SQL function; flips predecessor to `superseded` in the same transaction, handles the no-predecessor case |
| `approved`/`superseded` never set manually | Trigger guard — only the approval action can set them |
| `depends_on` must be version-pinned | Trigger validates `{lineage_id, version}` shape **and** that the referenced version exists |
| Terminal statuses | `superseded` and `rejected` cannot transition further |

**Staleness view (§5.3):** `artifact_staleness` — an artifact is stale iff any pinned dependency has a newer approved version. Computed at query time, never stored. Includes a `stale_dependencies` detail column (pinned version vs. latest approved).

## 3. Synthetic design system fixture seeded (§5.4 semantics)

`python -m app.db.seed` — deterministic UUIDs, idempotent, all artifacts approved via the transactional action. Now live in Neon:

- **Design system:** `82d06ba7-8499-5eb6-8e17-a4d9056a55a5`
- **Two brands:** AuraBank (consumer retail, comfortable/rounded) and ApexCapital (institutional trading, dense/monospaced)
- **Shared components** (`brand_id = null`): Button, Input, Card
- **Brand fork:** ApexCapital's Button (`forked_from` set, `depends_on` pinned to shared Button v1) — adds a `danger` variant, hotkeys, trading-desk density
- **Brand-only token sets:** one per brand
- **Business rules:** shared session-timeout rule (SEC-001); AuraBank $10k deposit limit with two-step verification (AUR-101); ApexCapital $5M limit with hardware MFA (APX-101)

**Fork semantics proven live:** approving a new version of the shared Button made the ApexCapital fork show up in the staleness view (flag-for-review with exact version detail) — it was *not* auto-updated. This is the §5.4 behavior the Phase 4 diff engine builds on, falling out of the schema for free.

## 4. Security baseline (§9) — from the first commit

- **Bearer-token middleware** on FastAPI (`app/core/security.py`): constant-time comparison, `/health` exempt, hard-fails (503) if the token is unconfigured. Token generated and shared between `backend/.env` and `frontend/.env`.
- **Rate limiting** at two layers: slowapi in the app (10/min on runs, 60/min default) + Nginx `limit_req` in the deploy config.
- **CORS** restricted to configured origins (no more `allow_origins=["*"]`).
- **No secrets in the repo:** `.gitignore` covered `.env` in the very first commit; both `.env` files confirmed untracked.
- **Droplet runbook prepared** (`deploy/`): Nginx reverse proxy + certbot HTTPS + systemd unit + smoke tests. The droplet itself is not yet provisioned — nothing in Phase 1 blocks on it.

## 5. v0 request/response shape defined (§2)

`backend/app/api/schemas.py`, served at `POST /api/v1/runs`:

- **In:** `RunRequest` — natural-language request, optional `design_system_id` / `brand_id` (defaults to the synthetic fixture).
- **Out:** `RunResult` — `run_id`, status, `plan` (tool + args + reasoning per step), `artifacts_created` / `artifacts_updated` (mirroring §5.1 rows), `reasoning_log`.

Smoke-tested end-to-end: `/health` open; 401 on missing/wrong token; valid token returns the full contract. Frontend updated to call the new endpoint with the bearer header and map the v0 shape into the artifact panel.

**Phase-1 boundary is explicit:** the planner/tool in `app/agents/` is still the mock scaffold behind the real API shape. Phase 1 replaces it with the LLM loop that writes to the artifact store.

## 6. Verification — the exit criteria, mechanically

`python -m app.db.verify_phase0` (runs in a transaction, rolls back, leaves the DB untouched):

- **Positive chain (7 checks):** persona v1 inserted manually satisfying the contract → approved; user story pinned to persona v1 → approved; staleness view reports *fresh*; persona v2 approved → v1 transactionally superseded, one-approved invariant holds; staleness view flips the story to *stale* with correct pinned-vs-latest detail.
- **Contract enforcement (10 checks):** null `design_system_id`, invalid `created_by`, unpinned `depends_on`, nonexistent pinned version, v2-with-null-parent, fork-without-brand, in-place content edit, row delete, manual `superseded`, manual `approved` — all rejected by the database.

**Result: 17/17 passed against Neon** (2026-07-15), identical result on local Postgres 17.

## 7. Repository state

- Git initialized (`main`), first commit `06eb291` — "Phase 0: schema contract, staleness view, synthetic fixture, security baseline" (44 files, no secrets staged).
- New structure: `backend/app/{api,core,db,agents,tools}`, `deploy/`, `documents/`.
- Roadmap updated: all Phase 0 boxes ticked + "what we learned / what changed" note added.

## What we learned (highlights)

1. **Enforce the contract in the database, not in app code** — every forbidden write is rejected by Postgres itself, so no future tool or human path can corrupt the store.
2. **PGlite is unusable for verifying this schema** — it crashes its connection on any plpgsql `RAISE`; real Postgres is required for trustworthy verification.
3. **Fork staleness needs no special machinery** — pinning the forked-from version in `depends_on` makes §5.4 behavior emerge from the ordinary staleness definition.

## Open items carried forward

- Droplet provisioning per `deploy/README.md` (when deployment is actually needed).
- Neon password passed through a chat once — rotate at leisure (Neon console → Roles → reset), then update `backend/.env`.
- **Next: Phase 1** — the real planning loop with one tool (`generate_persona`), Langfuse tracing from run one, safety rails (`recursion_limit` ~25, token/cost ceiling, wall-clock timeout), and the LangGraph Postgres checkpointer on the same Neon database.
