/**
 * TyxFlow — sessions sidebar, chat, artifact workspace (Technical Document §2
 * + Roadmap Phase A: the loop and the stream).
 *
 * The sidebar lists a project's chat sessions; the chat is a live turn on the
 * v2 session engine — POST /sessions/{id}/messages streams the event protocol
 * (Architecture §11) and the activity timeline renders tool.* events AS THEY
 * HAPPEN (replacing v1's fake post-hoc reasoning_log drip). A blast-radius
 * pause arrives as review.requested and parks the session; the review card's
 * decision resumes it as a new message on the same stream.
 *
 * On session open, persisted messages reload and a session parked_on_review
 * re-attaches its review card from the session's control-plane state; a
 * session parked_on_user (ask_designer, slice B3) re-attaches its question
 * card the same way — the answer is just the next message on the session.
 */

import { useCallback, useEffect, useState } from 'react';
import type { ArtifactChip, ChatEvent, ChatMessage, PendingQuestion, PendingReview, Project, Session, PendingGuidanceProposal } from './types';
import {
  createProject, createSession, getArtifacts, getMessages, getProjects,
  getSessions, getSessionState, postApprove, renameProject,
  streamSessionMessage, type SessionTurnBody,
} from './api';
import { artifactLabel, mapArtifact, toChip } from './artifacts';
import { ChatPanel } from './components/ChatPanel';
import { ArtifactWorkspace } from './components/ArtifactWorkspace';
import { SessionSidebar } from './components/SessionSidebar';

let msgSeq = 0;
const nextId = () => `msg-${Date.now()}-${msgSeq++}`;

export default function App() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);

  const [artifacts, setArtifacts] = useState<ReturnType<typeof mapArtifact>[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [provider, setProvider] = useState('groq');

  const activeProject = projects.find(p => p.id === activeProjectId) ?? null;
  const activeSession = sessions.find(s => s.id === activeSessionId) ?? null;
  const sessionTitle = activeSession?.title || 'New chat';

  const addMessage = (msg: ChatMessage) => setMessages(prev => [...prev, msg]);
  const updateMessage = (id: string, patch: Partial<ChatMessage>) =>
    setMessages(prev => prev.map(m => (m.id === id ? { ...m, ...patch } : m)));

  const loadArtifacts = useCallback(async (designSystemId?: string) => {
    try {
      const rows = await getArtifacts(designSystemId);
      setArtifacts(rows.map(mapArtifact));
    } catch (err) {
      addMessage({
        id: nextId(), role: 'assistant', error: true,
        text: `Could not load the artifact store: ${(err as Error).message}`,
      });
    }
  }, []);

  const refreshSessions = useCallback(async (projectId: string) => {
    try {
      setSessions(await getSessions(projectId));
    } catch { /* sidebar refresh is best-effort */ }
  }, []);

  // Rebuild a session's chat from persisted messages; when the session is
  // parked_on_review, re-attach its review card (from the control-plane
  // state) to the last assistant message — the page-refresh reload path.
  const openSession = async (_projectId: string, sessionId: string) => {
    setActiveSessionId(sessionId);
    setSelectedId(null);
    try {
      const [msgs, state] = await Promise.all([
        getMessages(sessionId),
        getSessionState(sessionId),
      ]);
      const list = msgs.map((m: any): ChatMessage => ({
        id: m.id,
        role: m.role,
        text: m.text,
      }));
      if (state?.status === 'parked_on_review' && state.pending_review) {
        const last = [...list].reverse().find(m => m.role === 'assistant');
        if (last) last.review = state.pending_review as PendingReview;
        else list.push({
          id: nextId(), role: 'assistant',
          text: 'This change needs your call before anything is applied.',
          review: state.pending_review as PendingReview,
        });
      }
      if (state?.status === 'parked_on_user' && state.pending_review) {
        if ('guidance_proposal' in state.pending_review) {
          const g = state.pending_review.guidance_proposal as PendingGuidanceProposal;
          const last = [...list].reverse().find(m => m.role === 'assistant');
          if (last) { last.guidanceProposal = g; last.text = ''; }
          else list.push({ id: nextId(), role: 'assistant', text: '', guidanceProposal: g });
        } else {
          // The pending slot carries the ask_designer question while parked.
          const q = state.pending_review as PendingQuestion;
          const last = [...list].reverse().find(m => m.role === 'assistant');
          if (last) { last.question = q; last.text = ''; }
          else list.push({ id: nextId(), role: 'assistant', text: '', question: q });
        }
      }
      setMessages(list);
    } catch (err) {
      setMessages([{
        id: nextId(), role: 'assistant', error: true,
        text: `Could not load this session: ${(err as Error).message}`,
      }]);
    }
  };

  // Mount: load projects, select the first.
  useEffect(() => {
    (async () => {
      try {
        const ps = await getProjects();
        setProjects(ps);
        if (ps.length > 0) setActiveProjectId(ps[0].id);
      } catch (err) {
        addMessage({
          id: nextId(), role: 'assistant', error: true,
          text: `Could not load projects: ${(err as Error).message}`,
        });
      }
    })();
  }, []);

  // Project change: load its sessions + artifacts, open the most recent session.
  useEffect(() => {
    if (!activeProject) return;
    const { id: projectId, design_system_id } = activeProject;
    (async () => {
      loadArtifacts(design_system_id);
      try {
        const ss = await getSessions(projectId);
        setSessions(ss);
        if (ss.length > 0) {
          openSession(projectId, ss[0].id);
        } else {
          setActiveSessionId(null);
          setMessages([]);
        }
      } catch (err) {
        addMessage({
          id: nextId(), role: 'assistant', error: true,
          text: `Could not load sessions: ${(err as Error).message}`,
        });
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeProjectId]);

  const selectProject = (id: string) => {
    if (id === activeProjectId || isRunning) return;
    setActiveProjectId(id);
  };

  const addProject = async (name: string) => {
    if (isRunning) return;
    try {
      const p = await createProject(name);
      setProjects(prev => [...prev, p]);
      // Switching to the new (empty) project fires the project effect, which
      // loads its empty session/artifact state — ready for a first message.
      setActiveProjectId(p.id);
    } catch (err) {
      addMessage({
        id: nextId(), role: 'assistant', error: true,
        text: `Could not create the project: ${(err as Error).message}`,
      });
    }
  };

  const editProjectName = async (id: string, name: string) => {
    try {
      const p = await renameProject(id, name);
      setProjects(prev => prev.map(x => (x.id === id ? p : x)));
    } catch (err) {
      addMessage({
        id: nextId(), role: 'assistant', error: true,
        text: `Could not rename the project: ${(err as Error).message}`,
      });
    }
  };

  const selectSession = (id: string) => {
    if (id === activeSessionId || isRunning || !activeProjectId) return;
    openSession(activeProjectId, id);
  };

  // "New chat" resets to an unsaved state — no DB row is written until the
  // first message, which send() creates and titles lazily. This avoids empty
  // untitled sessions accumulating and stealing the auto-open slot on reload.
  const newSession = () => {
    if (isRunning || !activeProjectId) return;
    setActiveSessionId(null);
    setSelectedId(null);
    setMessages([]);
  };

  // Drive one live turn on the session engine: consume the SSE event stream
  // and render it as it arrives — text deltas into the message body, tool
  // events into the activity timeline, staged artifacts as chips, a review
  // request as the inline card. This IS the timeline now: real events, live,
  // not a replayed log.
  const streamTurn = async (sessionId: string, body: SessionTurnBody, msgId: string) => {
    let liveText = '';
    let timeline: ChatEvent[] = [];
    let chips: ArtifactChip[] = [];
    let review: PendingReview | undefined;
    let question: PendingQuestion | undefined;
    let guidanceProposal: PendingGuidanceProposal | undefined;
    let finalText = '';
    let error = false;

    // Assistant text that precedes tool calls is working narration — fold it
    // into the timeline when the tools start, keep only the final reply as text.
    const foldTextIntoTimeline = () => {
      const t = liveText.trim();
      if (t) timeline = [...timeline, { label: t, done: true }];
      liveText = '';
    };

    await streamSessionMessage(sessionId, body, ev => {
      const p = ev.payload || {};
      switch (ev.type) {
        case 'assistant.delta':
          liveText += p.text;
          updateMessage(msgId, { text: liveText });
          break;
        case 'tool.started':
          foldTextIntoTimeline();
          timeline = [...timeline, { label: `${p.tool} — running…`, done: false }];
          updateMessage(msgId, { text: '', events: timeline });
          break;
        case 'tool.finished': {
          // Read tools (B1) and ask_designer (B3) return results without
          // writing a row — only generator/stage results carry artifact_type.
          const label = p.status === 'success'
            ? (p.result.artifact_type
                ? `${p.tool} wrote ${p.result.artifact_type} v${p.result.version} (draft)`
                : `${p.tool} done`)
            : `${p.tool} failed: ${p.result.error}`;
          timeline = timeline.map((e, i) =>
            i === timeline.length - 1 && !e.done ? { label, done: true } : e);
          updateMessage(msgId, { events: timeline });
          break;
        }
        case 'artifact.staged':
          chips = [...chips, toChip(mapArtifact(p.row))];
          updateMessage(msgId, { artifactChips: chips });
          break;
        case 'review.requested':
          review = p as PendingReview;
          break;
        case 'question.asked':
          question = p as PendingQuestion;
          break;
        case 'guidance.proposed':
          guidanceProposal = p as PendingGuidanceProposal;
          break;
        case 'review.resolved':
          timeline = [...timeline, { label: p.outcome, done: true }];
          updateMessage(msgId, { events: timeline });
          break;
        case 'budget.warning':
          timeline = [...timeline, { label: `Out of budget — wrapping up (${p.reason})`, done: true }];
          updateMessage(msgId, { events: timeline });
          break;
        case 'turn.finished':
          finalText = p.summary || liveText;
          error = p.status === 'failed' || p.status === 'out_of_budget';
          break;
        case 'error':
          error = true;
          finalText = p.message;
          break;
      }
    });

    if (review && !finalText) {
      finalText = 'This change needs your call before anything is applied.';
    }
    updateMessage(msgId, {
      running: false, text: finalText, error, events: timeline,
      artifactChips: chips.length > 0 ? chips : undefined, review, question, guidanceProposal,
    });

    // Refresh from the store so status flips (approved/superseded) show too,
    // and the sidebar re-titles/re-sorts the session this turn belongs to.
    await loadArtifacts(activeProject?.design_system_id);
    if (activeProjectId) refreshSessions(activeProjectId);
    if (chips.length > 0) setSelectedId(chips[chips.length - 1].id);
  };

  const send = async (text: string) => {
    if (isRunning || !activeProjectId) return;
    setIsRunning(true);
    // Lazy session creation: the first message in a fresh project opens a
    // session so the user can start typing without a separate "new" step.
    let sessionId = activeSessionId;
    try {
      if (!sessionId) {
        const s = await createSession(activeProjectId);
        sessionId = s.id;
        setSessions(prev => [s, ...prev]);
        setActiveSessionId(s.id);
      }
    } catch (err) {
      addMessage({
        id: nextId(), role: 'assistant', error: true,
        text: `Could not start a session: ${(err as Error).message}`,
      });
      setIsRunning(false);
      return;
    }

    // Any message sent while a question card is open IS the answer — mark
    // the card so it stops offering options.
    setMessages(prev => prev.map(m => {
      let updated = m;
      if (updated.question && !updated.questionAnswered) {
        updated = { ...updated, questionAnswered: true };
      }
      if (updated.guidanceProposal && !updated.guidanceProposalAnswered) {
        updated = { ...updated, guidanceProposalAnswered: true };
      }
      return updated;
    }));
    addMessage({ id: nextId(), role: 'user', text });
    const runMsgId = nextId();
    addMessage({
      id: runMsgId, role: 'assistant', text: '', running: true,
      events: [{ label: 'Planning…', done: false }],
    });
    try {
      await streamTurn(sessionId!, { text, llm_provider: provider }, runMsgId);
    } catch (err) {
      updateMessage(runMsgId, {
        running: false, error: true, events: [],
        text: `Turn failed: ${(err as Error).message}`,
      });
    } finally {
      setIsRunning(false);
    }
  };

  // Answering an ask_designer question is just the next message on the same
  // session — the backend un-parks and the model resumes with its question
  // and this answer both in context. Free text through the composer takes
  // the identical path; this handler only exists so option clicks mark the
  // card answered.
  const answerQuestion = (messageId: string, answer: string) => {
    const msg = messages.find(m => m.id === messageId);
    if (!msg?.question || msg.questionAnswered || isRunning) return;
    updateMessage(messageId, { questionAnswered: true });
    send(answer);
  };

  const confirmGuidance = (messageId: string) => {
    const msg = messages.find(m => m.id === messageId);
    if (!msg?.guidanceProposal || msg.guidanceProposalAnswered || isRunning) return;
    updateMessage(messageId, { guidanceProposalAnswered: true });
    send('confirmed');
  };

  const resolveReview = async (messageId: string, decision: 'approve' | 'reject') => {
    const msg = messages.find(m => m.id === messageId);
    if (!msg?.review || isRunning || !activeSessionId) return;
    setIsRunning(true);
    updateMessage(messageId, { reviewDecision: decision });
    addMessage({
      id: nextId(), role: 'user',
      text: decision === 'approve' ? 'Approve the staged change' : 'Reject the staged change',
    });
    const runMsgId = nextId();
    addMessage({
      id: runMsgId, role: 'assistant', text: '', running: true,
      events: [{ label: 'Applying your decision…', done: false }],
    });
    try {
      await streamTurn(activeSessionId, { decision }, runMsgId);
    } catch (err) {
      updateMessage(messageId, { reviewDecision: undefined });
      updateMessage(runMsgId, {
        running: false, error: true, events: [],
        text: `Resume failed: ${(err as Error).message}`,
      });
    } finally {
      setIsRunning(false);
    }
  };

  const approveArtifact = async (id: string) => {
    try {
      const approved = mapArtifact(await postApprove(id));
      await loadArtifacts(activeProject?.design_system_id);
      setSelectedId(approved.id);
      addMessage({
        id: nextId(), role: 'assistant',
        text: `Approved "${artifactLabel(approved)}" v${approved.version} — the previous approved version is superseded.`,
      });
    } catch (err) {
      addMessage({
        id: nextId(), role: 'assistant', error: true,
        text: `Approval failed: ${(err as Error).message}`,
      });
    }
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Top app bar — spans the full width above every panel */}
      <header className="h-11 flex-shrink-0 border-b border-white/8 bg-ink-900 flex items-center px-4 gap-2.5">
        <div className="w-5.5 h-5.5 rounded-md bg-accent-500 flex items-center justify-center text-[11px] font-bold text-white">
          T
        </div>
        <span className="text-[13px] font-semibold text-neutral-100">TyxFlow</span>
        <span className="text-[11px] text-neutral-500 mt-px">planning loop</span>
      </header>

      {/* Panels row, below the app bar */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        <SessionSidebar
          projects={projects}
          activeProjectId={activeProjectId}
          onSelectProject={selectProject}
          onCreateProject={addProject}
          onRenameProject={editProjectName}
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelectSession={selectSession}
          onNewSession={newSession}
          disabled={isRunning}
        />
        <ChatPanel
          messages={messages}
          isRunning={isRunning}
          provider={provider}
          sessionTitle={sessionTitle}
          onProviderChange={setProvider}
          onSend={send}
          onResolveReview={resolveReview}
          onAnswerQuestion={answerQuestion}
          onConfirmGuidance={confirmGuidance}
          onSelectArtifact={setSelectedId}
        />
        <ArtifactWorkspace
          artifacts={artifacts}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onApprove={approveArtifact}
          onRefresh={() => loadArtifacts(activeProject?.design_system_id)}
          isRunning={isRunning}
        />
      </div>
    </div>
  );
}
