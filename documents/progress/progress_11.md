# TyxFlow Progress Log — 11

**Date:** 2026-07-19
**Covers:** v2 Roadmap **Phase B, slice B3 — `ask_designer`**: first-class clarification (Architecture §6.1, decided posture §14.3 — ask, never guess). The tool, the `parked_on_user` session state, the frontend question card, and resume-on-answer.
**Companion docs:** [`tyxflow-v2-roadmap-sessions.md`](../architecture/tyxflow-v2-roadmap-sessions.md) · [`tyxflow-v2-roadmap.md`](../architecture/tyxflow-v2-roadmap.md) · [`tyxflow-v2-architecture.md`](../architecture/tyxflow-v2-architecture.md) §6.1/§14.3 · previous: [`progress_10.md`](progress_10.md)

---

## Summary

An underspecified request now produces a question instead of a guessed artifact. The model calls `ask_designer` with one batched, decision-worthy mini-brief (suggested options included); the harness parks the session `parked_on_user` exactly like the review pause; the designer answers with a normal message — an option click or free text — and the same session resumes with the model's own question and the answer both in context. No cold start, no new mechanism: the parked leg simply never emitted `turn.finished`, so Phase A's context assembly carries the whole dialogue forward on its own.

Exit gate: **`python -m app.agents.verify_v2_phaseB3` — 17/17 checks passed** (scripted LLM, rolled back, through the real API). All prior gates green: `verify_phase0` 17/17, `verify_expert_pattern` 42/42, `verify_v2_phaseA` 28/28, `verify_v2_phaseB1` 28/28, `verify_v2_phaseB2` 21/21. **Live-verified end-to-end on DeepSeek v4 flash** (see notes below).

---

## 1. The tool — [`ask_designer.py`](../../backend/app/tools/ask_designer.py) (new)

`ask_designer(question, options?)`, the loop's 16th tool (`writes_artifact = False`, plus a new `parks_on_user = True` marker). The tool only validates and shapes (non-empty question, ≤6 options — decision-worthy choices, not a menu); **the parking is harness work**, mirroring how the review pause is a session state rather than tool behavior. Its result text tells the model the session parks and the answer arrives as the next user message.

## 2. Harness — [`loop.py`](../../backend/app/agents/loop.py)

- In the non-writing branch of `_execute_call`: after a successful `parks_on_user` call, the loop emits **`question.asked`** (the §11 protocol name), sets the session **`parked_on_user`** with the question payload in the session's pending slot (the same JSONB column the review park uses — status disambiguates; no schema change), persists the question as the assistant's chat message, and ends the leg **open** — no `turn.finished`, so the turn's context survives the park.
- **Resume** is `run_turn(text=answer)` — the path that already existed. One addition: arriving text on a `parked_on_user` session clears the pending slot. Everything else falls out of Phase A mechanics: the answer's `turn.started` lands after the ask's tool result in the same assembly window.
- Guards: a review `decision` on a question park 409s (decision requires `parked_on_review`); `/replay` 409s (status isn't `running`); a malformed ask (empty question) is a plain tool error — the model recovers, the session never parks.
- System prompt: the ask-first posture as the FIRST rule of engagement — underspecified on a decision-worthy point → one batched mini-brief with options before generating; never a drip; never re-ask after the answer; a concrete request needs no question.

## 3. Frontend — question card + resume

- **[`QuestionCard.tsx`](../../frontend/src/components/QuestionCard.tsx)** (new, sibling of ReviewCard): "Waiting on you — quick brief before generating", the question, one-click option chips, and the hint that free text works. Flips to "Answer sent — continuing on this session." once answered.
- **[`App.tsx`](../../frontend/src/App.tsx):** `question.asked` in the stream attaches the card to the running message; an option click routes through the normal `send()` (the answer IS a message); any free-text send while a card is open marks it answered; `openSession` re-attaches the card from `GET /state` when the session is `parked_on_user` (page-refresh path, same pattern as the review card). Timeline label fixed for non-writing tools (read tools/ask showed "wrote undefined vundefined" — found live).
- **[`types.ts`](../../frontend/src/types.ts):** `PendingQuestion`; `ChatMessage.question`/`questionAnswered`. No api.ts changes — state and messages endpoints already carry everything.

## 4. Exit gate — [`verify_v2_phaseB3.py`](../../backend/app/agents/verify_v2_phaseB3.py)

17 checks through the real FastAPI app (TestClient, scripted LLM, one rolled-back transaction):

1. **Park** — a vague request triggers the ask: tool result → `question.asked` → `parked_on_user`, in order; no `turn.finished`; nothing written; the question is the assistant's persisted chat message; `GET /state` reloads the question+options; decision and replay both 409 while parked.
2. **Resume** — the answer (a plain message on the same session) runs to completion, writes exactly one persona, and the resumed context holds request → question result → answer **in order** (asserted against the scripted client's received messages — no cold start); the pending slot clears; the chat log reads as one dialogue.
3. **Malformed ask** — an empty question returns an actionable tool error and the turn completes normally.

## Live verification notes (DeepSeek v4 flash)

"Create a persona" (deliberately vague): the model first surveyed the store with B1's read tools (search_artifacts, get_design_system_brief — 5 steps), then asked one batched mini-brief (audience? feature area? demographics?) with four option chips. The card rendered live; clicking **Retail banking customer** flipped it to answered, the same session resumed, and `generate_persona` produced "Elena Torres" v1 (draft) — why-trail explicitly grounded in the answer ("for audience 'Retail banking customer focused on everyday banking, transfers, and bill pay'"). Store went 110 → 111 versions. Two cosmetic observations for later: the model wrote its options into the question text as well as the options array (markdown `**` shows raw in the card), and the card could render light markdown.

## Follow-ons carried forward

- **B4 next**: skills — one-line descriptions in the system prompt, full `expertise/*.md` loaded only on `use_skill(name)`; make `user_flow.md` procedural.
- Question card: render light markdown; steer the model (prompt or tool description) to keep options out of the question text. Cosmetic, not blocking.
- Carried: validators relocate at B5 retirements; honesty check vs B6 compaction; Anthropic tool-use path; SSE reconnect UX; canvas code-split.
