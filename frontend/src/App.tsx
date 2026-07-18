/**
 * TyxFlow — sessions sidebar, chat, artifact workspace (Technical Document §2
 * + Requirement: projects-and-chat-sessions).
 *
 * The sidebar lists a project's chat sessions; the chat is the conversation
 * with the planning loop for the selected session; the workspace is the
 * project-wide versioned artifact store. Chat history is durable but is never
 * fed back to the planner (§3) — a run always grounds itself against the
 * artifact store, so switching sessions changes only what the human sees.
 *
 * Runs are non-streaming (POST /runs returns the finished RunResult), so the
 * reasoning log is replayed into the running message's activity timeline when
 * the response lands. On session open, persisted messages are reloaded and a
 * parked awaiting_review run re-attaches its review card via its run_id.
 */

import { useCallback, useEffect, useState } from 'react';
import type { ChatMessage, PendingReview, Project, Session } from './types';
import {
  createProject, createSession, getArtifacts, getMessages, getParkedRuns,
  getProjects, getSessions, postApprove, postResume, postRun, renameProject,
} from './api';
import { artifactLabel, mapArtifact, toChip } from './artifacts';
import { ChatPanel } from './components/ChatPanel';
import { ArtifactWorkspace } from './components/ArtifactWorkspace';
import { SessionSidebar } from './components/SessionSidebar';

let msgSeq = 0;
const nextId = () => `msg-${Date.now()}-${msgSeq++}`;
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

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

  // Rebuild a session's chat from persisted messages; re-attach the review
  // card to any assistant message whose run is still parked awaiting_review.
  const openSession = async (projectId: string, sessionId: string) => {
    setActiveSessionId(sessionId);
    setSelectedId(null);
    try {
      const [msgs, parked] = await Promise.all([
        getMessages(sessionId),
        getParkedRuns(projectId),
      ]);
      const reviewByRun = new Map<string, any>(
        parked.filter(r => r.result_summary?.review).map(r => [r.id, r.result_summary.review]),
      );
      setMessages(msgs.map((m: any): ChatMessage => ({
        id: m.id,
        role: m.role,
        text: m.text,
        review: m.role === 'assistant' && m.run_id && reviewByRun.has(m.run_id)
          ? { runId: m.run_id, ...reviewByRun.get(m.run_id) }
          : undefined,
      })));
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

  // Replay the finished run into the chat: drip the reasoning log through
  // the activity timeline, then settle the message with its outcome.
  const processRunResult = async (data: any, msgId: string) => {
    const log: string[] = data.reasoning_log || [];
    const delay = Math.min(280, Math.max(60, 4000 / Math.max(log.length, 1)));
    for (let i = 0; i < log.length; i++) {
      const events = [
        ...log.slice(0, i).map(label => ({ label, done: true })),
        { label: log[i], done: false },
      ];
      updateMessage(msgId, { events });
      await sleep(delay);
    }
    const doneEvents = log.map(label => ({ label, done: true }));

    const touched = [...(data.artifacts_created || []), ...(data.artifacts_updated || [])]
      .map(a => toChip(mapArtifact(a)));

    let text = '';
    let review: PendingReview | undefined;
    let error = false;

    if (data.status === 'awaiting_review' && data.review) {
      review = { runId: data.run_id, ...data.review };
      text = 'This change needs your call before anything is applied.';
    } else if (data.status === 'completed') {
      const created = (data.artifacts_created || []).length;
      const updated = (data.artifacts_updated || []).length;
      text = created + updated === 0
        ? 'Done — no artifacts needed changes.'
        : `Done — ${[
            created && `${created} artifact${created > 1 ? 's' : ''} created`,
            updated && `${updated} updated`,
          ].filter(Boolean).join(', ')}.`;
    } else if (data.status === 'out_of_budget') {
      error = true;
      text = 'Run stopped: out of budget. Partial progress is saved in the store.';
    } else {
      error = true;
      text = 'Run failed. Check the backend logs for details.';
    }

    updateMessage(msgId, {
      running: false, events: doneEvents, text, error,
      artifactChips: touched.length > 0 ? touched : undefined,
      review,
    });

    // Refresh from the store so status flips (approved/superseded) show too,
    // and the sidebar re-titles/re-sorts the session this run belongs to.
    await loadArtifacts(activeProject?.design_system_id);
    if (activeProjectId) refreshSessions(activeProjectId);
    if (touched.length > 0) setSelectedId(touched[touched.length - 1].id);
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

    addMessage({ id: nextId(), role: 'user', text });
    const runMsgId = nextId();
    addMessage({
      id: runMsgId, role: 'assistant', text: '', running: true,
      events: [{ label: 'Planning…', done: false }],
    });
    try {
      await processRunResult(await postRun(text, provider, sessionId ?? undefined), runMsgId);
    } catch (err) {
      updateMessage(runMsgId, {
        running: false, error: true, events: [],
        text: `Run failed: ${(err as Error).message}`,
      });
    } finally {
      setIsRunning(false);
    }
  };

  const resolveReview = async (messageId: string, decision: 'approve' | 'reject') => {
    const msg = messages.find(m => m.id === messageId);
    if (!msg?.review || isRunning) return;
    setIsRunning(true);
    updateMessage(messageId, { reviewDecision: decision });
    addMessage({
      id: nextId(), role: 'user',
      text: decision === 'approve' ? 'Approve the staged change' : 'Reject the staged change',
    });
    const runMsgId = nextId();
    addMessage({
      id: runMsgId, role: 'assistant', text: '', running: true,
      events: [{ label: 'Resuming from checkpoint…', done: false }],
    });
    try {
      await processRunResult(await postResume(msg.review.runId, decision), runMsgId);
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
