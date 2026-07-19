# Progress 20: Phase B7 — Guidance Docs

**Date:** 2026-07-19
**Slice:** B7
**Status:** Complete

## What we did
We implemented the final slice of Phase B (B7), which introduces persistent guidance docs for the model. This allows the model to remember standing preferences and rules for future tasks across sessions.

1. **Database Schema:**
   - Added `guidance` table as an append-only log, tracked by `project_id` and `level`.
2. **Control Plane:**
   - Added `control.get_guidance` to fetch the latest text and `control.append_guidance` to record updates.
3. **Tooling:**
   - Created `propose_guidance_update` tool (`UXTool`) that parks the session and emits a `guidance.proposed` event, leveraging the existing `parked_on_user` state.
4. **Context Injection:**
   - Modified `assemble_messages` to fetch project guidance and inject it into the system prompt.
5. **Frontend Support:**
   - Added `GuidanceCard.tsx` component and `PendingGuidanceProposal` type to `types.ts`.
   - Updated `ChatPanel.tsx` and `App.tsx` to handle `guidance.proposed` events and allow the designer to click "Confirm Update" (which resumes the session with "confirmed" message).
6. **Verification Gate:**
   - Wrote `verify_v2_phaseB7.py` to ensure tool registration, DB writing, and context injection works under a rolled-back transaction.
   - Wrote `verify_v2_phaseB.py` (Phase B Exit Gate) which successfully executes all Phase B checks in sequence.

Phase B is fully green and we are ready to move on.
