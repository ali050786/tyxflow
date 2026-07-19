# Progress 19: Conversation as Memory & Compaction (Phase B6)

**Date:** 2026-07-19
**Status:** COMPLETE
**Author:** AI Assistant

## What we did
We implemented Slice B6 of the v2 architecture: providing cross-turn memory and graduated context compaction for the core tool-use loop.

1. **Incremental Context Assembly**: Instead of cold-starting every turn and fetching the entire history, `_loop()` now maintains a running conversation context using `after_seq`. `_append_uncompacted()` ensures new events are dynamically merged into the context while maintaining correctness against full re-reads.
2. **Graduated Compaction**:
   - **Stage 1 (Truncation)**: Enforced a 40,000 character limit (`TOOL_RESULT_CAP_CHARS`) on individual tool results in `_append_uncompacted`. Oversized results are automatically truncated with a note prompting the model to re-read them if full context is needed.
   - **Stage 2 (Budget Trim)**: Enforced a 400,000 character budget (`COMPACTION_BUDGET_CHARS`) per session leg. If the total messages buffer exceeds this budget, the `compact_messages` stage replaces older tool result contents with `[compacted]` until it falls under budget.
3. **Verification script**: `app/agents/verify_v2_phaseB6.py` verifies both truncation and compaction, checking that cross-turn context memory is fully maintained even when some tools are compacted out.

## Why we did it
As defined in Architecture §7, letting the context balloon endlessly causes token bloat, latency spikes, and eventual context window collapse. On the other hand, resetting the model to a blank slate every turn breaks the conversational nature of agent interaction. B6 gives us a "smart window" that preserves the flow of conversation and recent tool results while seamlessly dropping expensive historical payloads that are no longer strictly needed.

## Tests
`verify_v2_phaseB6.py` runs through the full lifecycle:
- Large tool results trigger Stage 1 capping.
- Lowered budget triggers Stage 2 compaction.
- Second turn correctly recalls the first user message, the assistant's previous reply, and the context of the new query.
- Parked sessions appropriately retain their state through ask-designer prompts.

All 8 tests pass cleanly. `verify_v2_phaseA.py` was updated to properly mock the retired `generate_persona` tool in order to execute without issue, returning to 28/28 passing.

## Next steps
- **B7 (Guidance docs)**: The final step in Phase B.
