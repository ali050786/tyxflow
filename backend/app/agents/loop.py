"""The v2 session engine (Roadmap Phase A): a native tool-use while-loop
over durable, streamed sessions — replacing the LangGraph planner/executor
graph and its JSON-in-text action protocol.

The shape (Architecture §5): assemble context from the transcript → call the
model with native tool schemas, streamed → execute the tool calls it chose →
append everything as events → check rails → repeat until the model stops by
replying in plain text. The model IS the planner; the harness owns budgets,
recovery, persistence, and the review pause.

Durability: every step is appended to the `events` table and the JSONL
transcript BEFORE the next step runs, so a killed worker resumes by replay —
completed tool calls are re-observed from the transcript, never re-executed
(`run_turn` with no message continues an interrupted turn). The blast-radius
pause is a session state (`parked_on_review`), not a graph node: resume is a
decision message, applied deterministically by the harness (the model never
approves anything — Design Principle 3).

Rails survive from v1 (token ceiling, wall clock, step limit), but budget
exhaustion injects a "wrap up now" turn instead of hard-truncating. Budgets
are per-session-leg: a designer replying resets the leg.
"""
import json
import logging
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.core.config import settings
from app.core.llm import UsageTracker, get_client
from app.core.tracing import step_span
from app.db import artifacts as artifact_store
from app.db import control, workspace
from app.services.transcripts import get_transcript_store
from app.tools.base import ToolContext, UXTool
from app.tools.generate_edge_cases import GenerateEdgeCasesTool
from app.tools.ask_designer import AskDesignerTool
from app.tools.run_diff_analysis import RunDiffAnalysisTool
from app.tools.skills import UseSkillTool, skills_block
from app.tools.stage_artifact import StageArtifactTool
from app.tools.workbench import WORKBENCH_READ_TOOLS
from app.tools.propose_guidance import ProposeGuidanceUpdateTool

logger = logging.getLogger(__name__)

# The Phase B workbench (read tools B1, stage_artifact B2, ask_designer B3,
# use_skill B4) plus the surviving generator tools. Generators retire one
# type per slice as the workbench proves parity (B5+): user_flow retired in
# B5, user_story in B5b — both are now built by the workbench path
# (search → read → use_skill → stage_artifact), which is the retirement
# template for the remaining types.
TOOL_REGISTRY: Dict[str, UXTool] = {
    tool.name: tool for tool in [
        GenerateEdgeCasesTool(),
        RunDiffAnalysisTool(),
        *WORKBENCH_READ_TOOLS,
        StageArtifactTool(),
        AskDesignerTool(),
        UseSkillTool(),
        ProposeGuidanceUpdateTool(),
    ]
}

SYSTEM_PROMPT = """You are TyxFlow, an agentic system for enterprise UX \
work. You work against a versioned, dependency-linked artifact store: every \
generator tool call writes ONE draft artifact row; humans approve drafts — \
you never do. The workbench read tools (search_artifacts, read_artifact, \
get_design_system_brief, walk_impact, get_staleness, run_diff) only look \
around the store and never write anything — use them freely to ground your \
work in what already exists; they never count as producing an artifact. \
stage_artifact writes ONE draft row from content you crafted yourself: read \
what it builds on first and pin exactly those rows in depends_on (unread \
pins are rejected); if its validator fails, fix the content and call it \
again. When a generator tool directly matches the request, prefer the \
generator. Decide which tools to call, in what order, using their schemas \
natively.

Rules of engagement:
- WHEN THE REQUEST IS UNDERSPECIFIED ON A DECISION-WORTHY POINT (who it is \
for, which platform, what tone, which variant), call ask_designer BEFORE \
generating — asking beats guessing. Batch every open decision into ONE \
short mini-brief question with suggested options; never drip one-off \
questions. When the answer arrives, proceed with it — do not re-ask. A \
request that names its subject concretely does not need a question.
- THE REQUEST DEFINES THE SCOPE — this is the rule weak plans break most. \
Before EVERY tool call, re-read the user's message and list the artifact \
types it explicitly asked for; if an artifact of every requested type \
already exists in this turn's tool results, do NOT call another tool — \
reply with the summary instead. Producing an artifact type the user did not \
name is an error, not initiative. ("Create a persona" means ONE persona and \
nothing else — no user stories, no flow, no IA, no wireframe built on top \
of it.)
- The converse also holds: never SKIP a deliverable the request explicitly \
named, and never substitute a different artifact type for it. If the request \
named a screen / wireframe / mockup / UI and no wireframe was produced yet, \
call generate_wireframe; a flow, IA, or edge cases never stand in for a \
screen.
- One tool call produces exactly ONE artifact. If the request asks for \
several of a kind ("two personas", "screens for login and the dashboard"), \
call that tool once per item with distinct arguments, and do not stop until \
every requested item exists.
- Tool results include the row_id of every artifact written this session. \
When a tool should build on an artifact produced earlier in THIS turn (still \
a draft), pass its row_id in that tool's *_row_ids argument; otherwise leave \
those arguments empty — tools find the latest approved artifacts themselves.
- user_flow, user_story, ia_decision, persona, and wireframe artifacts have NO \
generator: build them with the workbench path — read what they build on \
(read_artifact), load the craft (use_skill with name user_flow, user_story, \
ia_decision, persona, or wireframe) and follow its house method, then stage_artifact \
with the matching type, pinning what you read in depends_on.
- When the request implies CHANGING existing approved state (cut, reduce, \
modify, redesign, remove), never treat it as fresh generation: first stage \
the change as a draft new version — read the current version with \
read_artifact, keep every surviving node/section id verbatim, and \
stage_artifact with the existing lineage_id — then call run_diff_analysis \
with the staged row_id. If the blast radius requires it, the session \
pauses for one consolidated human review on its own; when the decision \
arrives, act on it (normally: summarize the outcome and stop).
- If a tool failed twice with the same error, stop and report it honestly. \
If no available tool applies, say so plainly instead of forcing a call.
- To finish, reply with a short plain-text summary of what was produced (for \
the designer) and make NO tool calls in that reply.
"""

WRAP_UP_MESSAGE = (
    "[harness] The session's budget for this leg is exhausted ({reason}). "
    "Wrap up NOW: reply with a short plain-text summary of what was produced "
    "and what remains undone. Do not call any more tools."
)

# Event types persisted per §11 of the architecture. `assistant.delta` is
# stream-only (never persisted); everything else lands in `events` + the
# transcript in order.
MESSAGE_BEARING_EVENTS = {
    "turn.started", "assistant.message", "tool.finished",
    "review.resolved", "budget.warning",
}


def _json_safe(value):
    """UUID/datetime → str so events and tool results serialize cleanly."""
    return json.loads(json.dumps(value, default=str))


def native_tool_definitions() -> List[dict]:
    return [t.to_llm_tool_definition() for t in TOOL_REGISTRY.values()]


def compact_messages(messages: List[dict]) -> List[dict]:
    """Compaction Stage 2: Trim oldest tool results when budget is exceeded."""
    total_chars = sum(
        len(m.get("content") or "") +
        (len(json.dumps(m["tool_calls"])) if m.get("tool_calls") else 0)
        for m in messages
    )
    if total_chars <= settings.COMPACTION_BUDGET_CHARS:
        return messages

    compacted = list(messages)
    for i in range(1, len(compacted)):
        if total_chars <= settings.COMPACTION_BUDGET_CHARS:
            break
        msg = compacted[i]
        if msg["role"] == "tool" and msg.get("content") != "[compacted]":
            saved = len(msg.get("content") or "") - len("[compacted]")
            if saved > 0:
                compacted[i] = {**msg, "content": "[compacted]"}
                total_chars -= saved
    return compacted


def _append_uncompacted(messages: List[dict], pending: Dict[str, dict], new_events: List[dict]) -> None:
    for ev in new_events:
        etype, p = ev["type"], ev["payload"]
        if etype == "turn.started":
            messages.append({"role": "user", "content": p["text"]})
        elif etype == "assistant.message":
            msg: dict = {"role": "assistant", "content": p.get("text") or None}
            if p.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"],
                                  "arguments": json.dumps(c["arguments"])}}
                    for c in p["tool_calls"]
                ]
                for c in p["tool_calls"]:
                    pending[c["id"]] = c
            messages.append(msg)
        elif etype == "tool.finished":
            result_str = json.dumps(p["result"])
            if len(result_str) > settings.TOOL_RESULT_CAP_CHARS:
                result_str = result_str[:settings.TOOL_RESULT_CAP_CHARS] + "\n\n[truncated — re-read for full content]"
            messages.append({
                "role": "tool",
                "tool_call_id": p["tool_call_id"],
                "content": result_str,
            })
            pending.pop(p["tool_call_id"], None)
        elif etype == "review.resolved":
            messages.append({
                "role": "user",
                "content": f"[human review] {p['outcome']}"
                           + (f" Notes: {p['notes']}" if p.get("notes") else ""),
            })
        elif etype == "budget.warning":
            messages.append({"role": "user", "content": p["message"]})


def _build_uncompacted(events: List[dict], env_block: str, guidance_text: Optional[str] = None) -> Tuple[List[dict], Dict[str, dict]]:
    messages: List[dict] = [
        {"role": "system",
         "content": SYSTEM_PROMPT + "\n" + skills_block() + "\n\n" + env_block}
    ]
    if guidance_text:
        messages.append({"role": "system", "content": f"Project guidance:\n{guidance_text}"})

    pending: Dict[str, dict] = {}
    _append_uncompacted(messages, pending, events)
    return messages, pending


def assemble_messages(events: List[dict], env_block: str, guidance_text: Optional[str] = None
                      ) -> Tuple[List[dict], List[dict]]:
    """Rebuild the model-facing message list from the event log (Phase B
    context assembly: cross-turn memory + compaction).

    Events across the whole session are processed.
    Compaction is applied to limit context size.

    Also returns the DANGLING tool calls: calls the model issued whose
    results never landed (worker died mid-batch). Replay executes those
    exactly once before calling the model again.
    """
    messages, pending = _build_uncompacted(events, env_block, guidance_text)
    return compact_messages(messages), list(pending.values())


class TurnRunner:
    """One leg of one session: opened by a designer message (or review
    decision, or a replay after a crash), run to done / parked / failed.
    Yields protocol events as they happen — the SSE stream is this generator.
    """

    def __init__(self, session_id, project, *, llm_provider: Optional[str] = None):
        self.session_id = session_id
        self.project = project
        self.provider = llm_provider
        self.usage = UsageTracker()
        self.deadline = time.monotonic() + settings.RUN_TIMEOUT_SECONDS
        self.steps = 0
        self.staged_this_leg = 0
        self.transcripts = get_transcript_store()
        self.env_block = (
            f"Environment: project '{project['name']}' — design_system_id "
            f"{project['design_system_id']}. Artifacts you write are scoped "
            f"to this design system."
        )
        self.guidance_text = control.get_guidance(project["id"], "project")

    # ---- event plumbing ---------------------------------------------------

    def _emit(self, etype: str, payload: dict) -> dict:
        """Append to the events table + transcript, return the stream event.
        Persist-before-yield is the durability contract: whatever the client
        saw is on disk."""
        row = control.append_event(self.session_id, etype, _json_safe(payload))
        ev = {"type": etype, "seq": row["seq"], "payload": row["payload"],
              "created_at": str(row["created_at"])}
        self.transcripts.append(self.session_id, ev)
        return ev

    def _set_state(self, status: str, pending_review=...) -> Iterator[dict]:
        control.update_agent_session(
            self.session_id, status=status, pending_review=pending_review,
            prompt_tokens=self.usage.prompt_tokens,
            completion_tokens=self.usage.completion_tokens,
            steps=self.steps, llm_provider=self.provider or "auto",
        )
        yield self._emit("session.state", {"status": status})

    def _persist_assistant_text(self, text: str) -> None:
        try:
            workspace.add_message(self.session_id, "assistant", text)
            workspace.touch_session(self.session_id)
        except Exception:
            logger.exception("persisting assistant message for session %s failed",
                             self.session_id)

    # ---- the loop ---------------------------------------------------------

    def run(self) -> Iterator[dict]:
        # No trace span is held across yields: the generator is consumed from
        # a threadpool, and a contextvar-based span crossing threads corrupts
        # the OTel context. LLM generations are still traced individually by
        # the langfuse.openai drop-in; tool spans wrap synchronous execution.
        try:
            yield from self._loop()
        except GeneratorExit:
            # Worker killed / client gone mid-turn: leave the session
            # 'running' — the transcript is the checkpoint; replay resumes.
            raise
        except Exception as exc:
            logger.exception("session %s turn failed", self.session_id)
            yield self._emit("error", {"message": str(exc)})
            yield self._emit("turn.finished",
                             {"status": "failed",
                              "summary": f"Turn failed: {exc}"})
            yield from self._set_state("done")
            self._persist_assistant_text(
                "Run failed. Check the backend logs for details.")

    def _loop(self):
        llm = get_client(self.provider)
        ctx = ToolContext(
            llm=llm, usage=self.usage,
            design_system_id=self.project["design_system_id"],
            brand_id=self.brand_id,
            session_id=self.session_id,
        )
        wrap_up_reason: Optional[str] = None

        after_seq = 0
        uncompacted_messages = []
        pending_dict = {}

        while True:
            new_events = control.list_events(self.session_id, after_seq=after_seq)
            if not uncompacted_messages:
                uncompacted_messages, pending_dict = _build_uncompacted(new_events, self.env_block, self.guidance_text)
            else:
                _append_uncompacted(uncompacted_messages, pending_dict, new_events)
            
            if new_events:
                after_seq = new_events[-1]["seq"]

            # Assertion to prove correctness of incremental assembly
            all_events = control.list_events(self.session_id)
            canon_msgs, canon_dangling = assemble_messages(all_events, self.env_block, self.guidance_text)
            messages = compact_messages(uncompacted_messages)
            dangling = list(pending_dict.values())

            assert messages == canon_msgs, "Incremental context assembly diverged!"
            assert dangling == canon_dangling, "Incremental dangling diverged!"

            # Crash replay: finish the calls whose results never landed
            # before consulting the model again. Completed calls are already
            # tool messages above — re-observed, not re-executed.
            if dangling:
                for call in dangling:
                    parked = yield from self._execute_call(ctx, call)
                    if parked:
                        return {"status": "parked_on_review"}
                continue

            if wrap_up_reason is None:
                reason = self._check_rails()
                if reason:
                    wrap_up_reason = reason
                    yield self._emit("budget.warning", {
                        "reason": reason,
                        "message": WRAP_UP_MESSAGE.format(reason=reason),
                    })
                    continue  # reassemble so the model sees the wrap-up turn

            tools = None if wrap_up_reason else native_tool_definitions()
            reply = yield from self._call_model(llm, messages, tools)
            yield self._emit("assistant.message", {
                "text": reply["content"], "tool_calls": reply["tool_calls"],
            })

            if wrap_up_reason or not reply["tool_calls"]:
                status = "out_of_budget" if wrap_up_reason else "completed"
                summary = reply["content"] or self._default_summary(status)
                yield self._emit("turn.finished",
                                 {"status": status, "summary": summary})
                yield from self._set_state("done")
                self._persist_assistant_text(summary)
                return {"status": status, "steps": self.steps,
                        "total_tokens": self.usage.total_tokens}

            for call in reply["tool_calls"]:
                parked = yield from self._execute_call(ctx, call)
                if parked:
                    return {"status": "parked_on_review"}

    def _call_model(self, llm, messages, tools):
        reply = None
        for item in llm.chat_tools(messages, tools, usage=self.usage,
                                   name="loop"):
            if "delta" in item:
                # Stream-only; not persisted (assistant.message is).
                yield {"type": "assistant.delta",
                       "payload": {"text": item["delta"]}}
            else:
                reply = item["message"]
        return reply

    def _check_rails(self) -> Optional[str]:
        if time.monotonic() > self.deadline:
            return f"wall-clock timeout ({settings.RUN_TIMEOUT_SECONDS:.0f}s) reached"
        if self.usage.total_tokens >= settings.RUN_MAX_TOKENS:
            return (f"token budget reached ({self.usage.total_tokens} >= "
                    f"{settings.RUN_MAX_TOKENS})")
        if self.steps >= settings.RUN_RECURSION_LIMIT:
            return f"step limit reached ({settings.RUN_RECURSION_LIMIT} tool calls)"
        return None

    def _default_summary(self, status: str) -> str:
        if status == "out_of_budget":
            return ("Stopped early: out of budget. Partial progress is saved "
                    "in the store as drafts.")
        if self.staged_this_leg:
            return (f"Done — {self.staged_this_leg} artifact"
                    f"{'s' if self.staged_this_leg > 1 else ''} staged as drafts.")
        return "Done — no artifacts needed changes."

    # ---- tool execution ---------------------------------------------------

    def _execute_call(self, ctx: ToolContext, call: dict):
        """Execute one native tool call; emits tool.started / tool.finished
        (+ artifact.staged, review.requested). Returns True when the call
        parked the session for consolidated review."""
        self.steps += 1
        yield self._emit("tool.started", {
            "tool_call_id": call["id"], "tool": call["name"],
            "args": call["arguments"],
        })

        tool = TOOL_REGISTRY.get(call["name"])
        if tool is None:
            result = {"tool": call["name"], "status": "error",
                      "error": f"unknown tool '{call['name']}'; available: "
                               f"{sorted(TOOL_REGISTRY)}"}
            yield self._emit("tool.finished", {
                "tool_call_id": call["id"], "tool": call["name"],
                "status": "error", "result": result,
            })
            return False
        if "__malformed_arguments__" in call["arguments"]:
            result = {"tool": tool.name, "status": "error",
                      "error": "tool arguments were not valid JSON; re-issue "
                               "the call with well-formed arguments"}
            yield self._emit("tool.finished", {
                "tool_call_id": call["id"], "tool": tool.name,
                "status": "error", "result": result,
            })
            return False

        row = None
        pending_review = None
        # The harness stamps every call with its transcript identity — the
        # idempotency key stage_artifact uses so a crash-replayed write
        # re-observes its row instead of inserting a twin (Architecture
        # §6.1). Same call id on replay → same key.
        ctx.idempotency_key = f"{self.session_id}:{call['id']}"
        try:
            with step_span(f"tool:{tool.name}", input=call["arguments"]):
                out = tool.execute(call["arguments"], ctx)
            if not tool.writes_artifact:
                # Workbench read tool (B1): the output IS the result — no
                # artifact row, no artifact.staged, no review path.
                yield self._emit("tool.finished", {
                    "tool_call_id": call["id"], "tool": tool.name,
                    "status": "success",
                    "result": {"tool": tool.name, "status": "success",
                               **_json_safe(out)},
                })
                if getattr(tool, "parks_on_user", False):
                    if tool.name == "propose_guidance_update":
                        pending = {"tool_call_id": call["id"],
                                   "guidance_proposal": out["guidance_proposal"]}
                        yield self._emit("guidance.proposed", out["guidance_proposal"])
                        yield from self._set_state("parked_on_user",
                                                   pending_review=pending)
                        self._persist_assistant_text("Guidance update proposed.")
                        return True

                    # ask_designer (B3): park exactly like the review pause.
                    # The question payload rides in the session's pending
                    # slot (the reload path); the answer arrives as the next
                    # user message and the parked leg's context survives.
                    pending = {"tool_call_id": call["id"],
                               "question": out["question"],
                               "options": out["options"]}
                    yield self._emit("question.asked", pending)
                    yield from self._set_state("parked_on_user",
                                               pending_review=pending)
                    self._persist_assistant_text(out["question"])
                    return True
                control.update_agent_session(
                    self.session_id, steps=self.steps,
                    prompt_tokens=self.usage.prompt_tokens,
                    completion_tokens=self.usage.completion_tokens)
                return False
            row = out
            result = {
                "tool": tool.name, "status": "success",
                "row_id": str(row["row_id"]),
                "lineage_id": str(row["lineage_id"]),
                "version": row["version"],
                "artifact_type": row["type"],
                "artifact_status": row["status"],
            }
            if row["type"] == "impact_analysis":
                content = row["content"]
                result["requires_human_review"] = content["requires_human_review"]
                result["review_note"] = content["review_note"]
                if content["requires_human_review"]:
                    pending_review = {
                        "impact_analysis_row_id": str(row["row_id"]),
                        **_json_safe(content),
                    }
        except Exception as exc:
            logger.exception("tool %s failed", tool.name)
            result = {"tool": tool.name, "status": "error", "error": str(exc)}

        yield self._emit("tool.finished", {
            "tool_call_id": call["id"], "tool": tool.name,
            "status": result["status"], "result": result,
        })
        if row is not None:
            self.staged_this_leg += 1
            yield self._emit("artifact.staged", {"row": _json_safe(row)})

        if pending_review is not None:
            yield self._emit("review.requested", pending_review)
            yield from self._set_state("parked_on_review",
                                       pending_review=pending_review)
            self._persist_assistant_text(
                "This change needs your call before anything is applied.")
            return True

        control.update_agent_session(self.session_id, steps=self.steps,
                                     prompt_tokens=self.usage.prompt_tokens,
                                     completion_tokens=self.usage.completion_tokens)
        return False

    # ---- brand scope ------------------------------------------------------

    @property
    def brand_id(self):
        # v1 defaulted every run to the AuraBank brand fixture; kept for
        # byte-for-byte-plausible artifacts (real brand selection is later).
        from app.db.seed import BRAND_AURABANK
        return BRAND_AURABANK


# ---- turn entry points ------------------------------------------------------

def run_turn(session_id, *, text: Optional[str] = None,
             decision: Optional[str] = None, notes: Optional[str] = None,
             llm_provider: Optional[str] = None) -> Iterator[dict]:
    """Open (or continue) one session leg and yield its event stream.

    Three ways in, one loop (Design Principle 2):
    - `text`      — a designer message: a new turn.
    - `decision`  — approve/reject on a parked consolidated review: the
                    harness applies it deterministically, then the loop
                    continues from the park point.
    - neither     — replay: continue a turn interrupted by a killed worker.
    """
    chat_session = workspace.get_session(session_id)
    if chat_session is None:
        raise ValueError(f"session {session_id} not found")
    project = workspace.get_project(chat_session["project_id"])
    if project is None:
        raise ValueError(f"project {chat_session['project_id']} not found")

    sess = control.get_or_create_agent_session(session_id, project["id"])
    if llm_provider is None and sess.get("llm_provider") not in (None, "auto"):
        # Replays and review decisions continue on the provider the leg that
        # parked/crashed was using, unless the designer picked a new one.
        llm_provider = sess["llm_provider"]
    runner = TurnRunner(session_id, project, llm_provider=llm_provider)

    if decision is not None:
        if sess["status"] != "parked_on_review" or not sess["pending_review"]:
            raise ValueError(f"session {session_id} is not awaiting review")
        yield from _resolve_review(runner, sess["pending_review"],
                                   decision, notes)
    elif text:
        if sess["status"] == "parked_on_user":
            if sess["pending_review"] and "guidance_proposal" in sess["pending_review"]:
                if text.lower().strip() == "confirmed":
                    prop = sess["pending_review"]["guidance_proposal"]
                    control.append_guidance(project["id"], prop["level"], prop["text"])

            # The designer's answer to ask_designer: the question is no
            # longer pending. The parked leg's events carry no turn.finished,
            # so assembly naturally resumes the same conversation — the
            # model sees its question's tool result, then this answer.
            control.update_agent_session(session_id, pending_review=None)
        try:
            workspace.add_message(session_id, "user", text)
            if chat_session.get("title") is None:
                workspace.set_session_title(session_id,
                                            workspace.derive_title(text))
        except Exception:
            logger.exception("persisting user message for session %s failed",
                             session_id)
        yield runner._emit("turn.started",
                           {"text": text, "llm_provider": llm_provider})
    else:
        if sess["status"] != "running":
            raise ValueError(
                f"session {session_id} has no interrupted turn to replay "
                f"(status: {sess['status']})"
            )

    yield from runner._set_state("running")
    yield from runner.run()


def _resolve_review(runner: TurnRunner, payload: dict, decision: str,
                    notes: Optional[str]) -> Iterator[dict]:
    """The human's batched call on the consolidated review — a deterministic
    harness act (the model cannot express approve/reject; the DB would refuse
    it anyway — two independent layers)."""
    if decision not in ("approve", "reject"):
        raise ValueError(
            f"review decision must be 'approve' or 'reject', got {decision!r}"
        )
    staged_row_id = payload["staged_change"]["row_id"]
    if decision == "approve":
        updated = artifact_store.approve(staged_row_id)
        outcome = (f"The human APPROVED the staged change: {updated['type']} "
                   f"v{updated['version']} is now approved (previous version "
                   f"superseded transactionally).")
    else:
        updated = artifact_store.reject(staged_row_id)
        outcome = (f"The human REJECTED the staged change: {updated['type']} "
                   f"v{updated['version']} is marked rejected.")

    try:
        workspace.add_message(
            runner.session_id, "user",
            "Approve the staged change" if decision == "approve"
            else "Reject the staged change",
        )
    except Exception:
        logger.exception("persisting review decision for session %s failed",
                         runner.session_id)

    yield runner._emit("review.resolved", {
        "decision": decision, "notes": notes, "outcome": outcome,
        "staged_row_id": str(staged_row_id),
        "staged_status": updated["status"],
    })
    control.update_agent_session(runner.session_id, pending_review=None)
