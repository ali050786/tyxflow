/**
 * Session Sidebar — the leftmost column (Requirement:
 * projects-and-chat-sessions §8.6). A project switcher on top, a "New chat"
 * action, and the project's chat sessions ordered by most-recently-active.
 *
 * Sessions are just a durable conversation log over the project's artifacts;
 * switching sessions never changes what the planner can see (§3) — artifacts
 * are project-wide, resolved from the design system, not the session.
 */

import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Check, FolderPlus, Pencil, Plus, X } from 'lucide-react';
import type { Project, Session } from '../types';

interface SessionSidebarProps {
  projects: Project[];
  activeProjectId: string | null;
  onSelectProject: (id: string) => void;
  onCreateProject: (name: string) => void;
  onRenameProject: (id: string, name: string) => void;
  sessions: Session[];
  activeSessionId: string | null;
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  disabled: boolean;
}

// Compact relative time for the session list (e.g. "3m", "2h", "5d").
function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const secs = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (secs < 60) return 'now';
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  const days = Math.round(hrs / 24);
  if (days < 7) return `${days}d`;
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function SessionSidebar({
  projects, activeProjectId, onSelectProject, onCreateProject, onRenameProject,
  sessions, activeSessionId, onSelectSession, onNewSession, disabled,
}: SessionSidebarProps) {
  // The project header switches between a picker and an inline name editor for
  // creating a new project or renaming the active one.
  const [mode, setMode] = useState<'idle' | 'create' | 'rename'>('idle');
  const [name, setName] = useState('');
  const inputRef = useRef<HTMLInputElement | null>(null);
  const activeProject = projects.find(p => p.id === activeProjectId) ?? null;

  useEffect(() => { if (mode !== 'idle') inputRef.current?.focus(); }, [mode]);

  const startCreate = () => { setName(''); setMode('create'); };
  const startRename = () => { setName(activeProject?.name ?? ''); setMode('rename'); };
  const cancel = () => { setMode('idle'); setName(''); };

  const commit = () => {
    const trimmed = name.trim();
    if (!trimmed) return cancel();
    if (mode === 'create') onCreateProject(trimmed);
    else if (mode === 'rename' && activeProjectId) onRenameProject(activeProjectId, trimmed);
    cancel();
  };

  const onNameKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter') { e.preventDefault(); commit(); }
    else if (e.key === 'Escape') { e.preventDefault(); cancel(); }
  };

  return (
    <div className="flex flex-col h-full w-56 flex-shrink-0 bg-ink-950 border-r border-white/8">
      {/* Project header: picker + create/rename */}
      <div className="px-2.5 h-12 flex-shrink-0 border-b border-white/8 flex items-center gap-1">
        {mode === 'idle' ? (
          <>
            <select
              value={activeProjectId ?? ''}
              onChange={e => onSelectProject(e.target.value)}
              disabled={disabled || projects.length === 0}
              title="Project"
              className="flex-1 min-w-0 bg-transparent text-[12.5px] font-semibold text-neutral-100 px-1 py-1 rounded-md focus:outline-none cursor-pointer disabled:opacity-60 truncate"
            >
              {projects.length === 0 && <option value="">No projects</option>}
              {projects.map(p => (
                <option key={p.id} value={p.id} className="bg-ink-850 text-neutral-200">
                  {p.name}
                </option>
              ))}
            </select>
            <button
              onClick={startRename}
              disabled={disabled || !activeProject}
              title="Rename project"
              className="p-1.5 rounded-md text-neutral-500 hover:text-neutral-200 hover:bg-white/5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed flex-shrink-0"
            >
              <Pencil size={13} />
            </button>
            <button
              onClick={startCreate}
              disabled={disabled}
              title="New project"
              className="p-1.5 rounded-md text-neutral-500 hover:text-neutral-200 hover:bg-white/5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed flex-shrink-0"
            >
              <FolderPlus size={13} />
            </button>
          </>
        ) : (
          <>
            <input
              ref={inputRef}
              value={name}
              onChange={e => setName(e.target.value)}
              onKeyDown={onNameKey}
              placeholder={mode === 'create' ? 'New project name…' : 'Rename project…'}
              className="flex-1 min-w-0 bg-ink-850 border border-white/12 rounded-md px-2 py-1 text-[12px] text-neutral-100 placeholder-neutral-500 focus:outline-none focus:border-white/25"
            />
            <button
              onClick={commit}
              title="Save"
              className="p-1.5 rounded-md text-emerald-400/80 hover:text-emerald-300 hover:bg-white/5 transition-colors flex-shrink-0"
            >
              <Check size={13} />
            </button>
            <button
              onClick={cancel}
              title="Cancel"
              className="p-1.5 rounded-md text-neutral-500 hover:text-neutral-200 hover:bg-white/5 transition-colors flex-shrink-0"
            >
              <X size={13} />
            </button>
          </>
        )}
      </div>

      {/* New session */}
      <div className="px-2.5 pt-2.5 flex-shrink-0">
        <button
          onClick={onNewSession}
          disabled={disabled || !activeProjectId}
          className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg border border-white/8 bg-white/[0.02] hover:bg-white/5 hover:border-white/15 text-[12px] text-neutral-300 hover:text-neutral-100 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <Plus size={13} />
          New chat
        </button>
      </div>

      {/* Session list */}
      <div className="flex-1 overflow-y-auto px-2.5 py-2.5 space-y-0.5">
        {sessions.length === 0 && (
          <p className="text-[11.5px] text-neutral-600 px-1.5 pt-2 leading-relaxed">
            No sessions yet. Start a chat and it appears here.
          </p>
        )}
        {sessions.map(s => {
          const active = s.id === activeSessionId;
          return (
            <button
              key={s.id}
              onClick={() => onSelectSession(s.id)}
              disabled={disabled}
              className={`w-full text-left px-2.5 py-2 rounded-lg transition-colors group disabled:cursor-not-allowed ${
                active
                  ? 'bg-white/[0.07] border border-white/12'
                  : 'border border-transparent hover:bg-white/[0.03]'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className={`text-[12px] truncate ${active ? 'text-neutral-100' : 'text-neutral-300 group-hover:text-neutral-200'}`}>
                  {s.title || 'New chat'}
                </span>
                <span className="text-[10.5px] text-neutral-600 flex-shrink-0">
                  {relativeTime(s.updated_at)}
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
