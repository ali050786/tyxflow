# TyxFlow Progress Log — 10

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B2 — `stage_artifact`**: the workbench's single write tool (Architecture §6.1) — per-type validators as a tool-result feedback loop, the `depends_on`-must-have-been-read honesty check, and harness-attached idempotency keys so a crash-replayed staging re-observes instead of re-inserting. No schema change; generators untouched.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · [`tyxflow-v2-architecture.md`](../architecture/tyxflow-v2-architecture.md) §6.1 · previous: [`progress_09.md`](progress_09.md)

---

## Summary

The workbench is now read *and* write: after grounding itself with B1's read tools, the model can stage content it crafted itself as one immutable draft row via `stage_artifact` — the "conversation with the store" path (search → read → draft → validator feedback → fix → stage) that B5 will use to retire the monolithic generators. Three contracts distinguish it from a generator write: validation failures return as the tool result (iteration, not a hard stop), every `depends_on` pin is checked against what the model actually read this session (mechanical, from the event log — the model cannot vouch for itself), and every call carries a harness-stamped idempotency key so disposable workers can replay a staging turn without writing twins.

Exit gate: **`python -m app.agents.verify_v2_phaseB2` — 21/21 checks passed** (scripted LLM, one rolled-back transaction). Existing gates all re-run green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, `verify_v2_phaseB1` 28/28.

---

## 1. The tool — [`stage_artifact.py`](../../backend/app/tools/stage_artifact.py) (new)

`stage_artifact(type, content, depends_on, lineage_id?, reasoning)`, registered as the loop's 14th tool (`writes_artifact = True` — the existing write path in `_execute_call` handles it exactly like a generator: `artifact.staged` event, row identity in the result).

Execution order, each contract on its own layer:

1. **Type guards** — `type` must be a `UXArtifactType`; `impact_analysis` is refused outright (the blast radius is computed by `run_diff_analysis` from the store, never authored — pre-empting a fabricated "nothing needs review" analysis); content must be a non-empty object; reasoning is mandatory (it is the audit trail).
2. **Idempotency re-observe** — if a row already exists whose `created_by ->> 'idempotency_key'` equals this call's key, return it; insert nothing (see §2).
3. **The honesty check** — `_session_read_pins(session_id)` scans the session's event log for what the model has actually seen: `read_artifact` results, `get_design_system_brief` source rows, and every `artifact.staged` row (its own products count). Every pin must match on exact `(lineage_id, version)`; violations raise, naming the unread pins.
4. **Per-type validators** — the same functions the generators enforce, imported (not duplicated): `validate_persona`, `validate_stories`, `validate_flow`, `validate_ia`; `validate_edge_cases` gets `known_flow_nodes` from the **pinned** `user_flow` rows (so edge cases staged against a draft flow validate against that draft's nodes); `validate_wireframe` gets approved component names exactly as `generate_wireframe` resolves them. Types without a dedicated contract yet (`business_rule`, `token_set`, …) pass the generic guards only. **Deliberate deviation from the roadmap's "move the validators":** the functions stay in their generator modules and are imported — moving them now would churn files B5 deletes anyway; each validator physically relocates in its type's retirement slice (additive first, rule 5).
5. **Insert** — `store.insert_artifact` with `created_by = {actor_type: "tool", actor_id: "stage_artifact", idempotency_key: …}` (`actor_type` must be `human|tool` per the schema CHECK — found the hard way; the extra key passes because the CHECK tests membership only). `lineage_id` given → next version of that lineage; omitted → new lineage at v1.

A raise at any layer becomes the tool's error result via the loop's existing error path — the model reads it and corrects on the next turn.

## 2. Harness plumbing — [`base.py`](../../backend/app/tools/base.py) · [`loop.py`](../../backend/app/agents/loop.py)

- **`ToolContext` gains `session_id` and `idempotency_key`** (both default `None`; generators and direct callers ignore them). The loop sets `session_id` once per leg and stamps `idempotency_key = f"{session_id}:{tool_call_id}"` before every `execute()` — the transcript identity of the call, stable across replays because a dangling call re-executes under the same recorded call id.
- This closes the replay gap Phase A documented: a worker killed **between the DB insert and the `tool.finished` persist** used to be indistinguishable from a never-run call; now the re-executed call finds its row by key and re-observes. (Phase A's other two crash points were already safe.)
- **System prompt**: one added passage — `stage_artifact` writes ONE draft from self-crafted content, read-then-pin honestly, validator failures mean fix-and-retry, and prefer a generator when one directly matches the request (scope discipline unchanged until B5 retires them).

## 3. Exit gate — [`verify_v2_phaseB2.py`](../../backend/app/agents/verify_v2_phaseB2.py)

21 checks, same harness as B1 (scripted native-tool-calling LLM, fresh design-system id, one rolled-back transaction, driven through `run_turn`):

1. **Validator feedback loop** — a staged flow stripped to happy-path edges returns "must include a cancel or back edge" as the tool result; no row written; the scripted model corrects on a later turn and the fixed staging succeeds as draft v2 of the existing lineage.
2. **Honesty check, both directions** — pinning an approved persona *before* reading it is rejected (error names the unread lineage); after `read_artifact` the identical staging succeeds with the pin recorded; a follow-up edge-case staging pins the flow draft staged earlier in the same session (own products count as read) and its validator runs against that pinned draft's nodes.
3. **Replay idempotency, end-to-end** — a completed staging turn has every event after `tool.started` deleted (simulating the result-never-landed crash) and is replayed: the dangling call re-executes under the same call id, re-observes, writes **no duplicate**, and returns the **same row_id**; plus a direct double-execute with one key at tool level.
4. **Type guards** — `impact_analysis`, unknown types, empty content, blank reasoning all rejected with actionable messages.

One check in `verify_v2_phaseB1` was loosened from "exactly 13 tools" to "all 13 B1-era tools present" — the count assertion couldn't anticipate B2's addition; the no-tool-dropped intent is preserved.

## Follow-ons carried forward

- **B3 next**: `ask_designer` — the clarification tool, `parked_on_user` session state, frontend question card, resume-on-answer.
- Validators physically relocate out of the generator modules at each B5 retirement slice (tracked deviation, see §1 item 4).
- The honesty check trusts `artifact.staged`/`tool.finished` events; when B6 feeds cross-turn history it should be re-checked against compacted transcripts (pins from a trimmed read may need re-reading).
- Carried from progress_09: Anthropic native tool-use path, SSE reconnect UX, canvas code-split.
