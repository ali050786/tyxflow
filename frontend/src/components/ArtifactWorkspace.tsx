/**
 * Artifact Workspace — the right side of the split view (Technical
 * Document §2): the artifact tree for the design system grouped by type,
 * and the currently open artifact with its why-trail, dependencies, and
 * review actions. Reads the real store; a refresh shows Neon's truth.
 */

import { useState } from 'react';
import {
  AlertTriangle,
  Check,
  Code2,
  Database,
  FileText,
  GitBranch,
  GitCompare,
  LayoutTemplate,
  ListChecks,
  Network,
  RefreshCw,
  User,
} from 'lucide-react';
import type { Artifact } from '../types';
import { artifactLabel, statusDot, statusPill, typeLabel } from '../artifacts';
import { getRenderer } from './renderers';

// Keyed by the canonical stored artifact types (backend UXArtifactType,
// app/tools/base.py): user_story / ia_decision / edge_case — not the
// requirement doc's aspirational names.
const TYPE_ICONS: Record<string, typeof FileText> = {
  persona: User,
  user_story: ListChecks,
  user_flow: GitBranch,
  ia_decision: Network,
  edge_case: AlertTriangle,
  impact_analysis: GitCompare,
};

// Tree group ordering follows the UX process: definition artifacts first,
// structure next, analysis records last. Unknown types go to the end.
const TYPE_ORDER = [
  'persona', 'user_story', 'user_flow',
  'ia_decision', 'edge_case', 'wireframe', 'impact_analysis',
];

const typeIcon = (type: string) => TYPE_ICONS[type] || FileText;

interface ArtifactWorkspaceProps {
  artifacts: Artifact[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onApprove: (id: string) => void;
  onRefresh: () => void;
  isRunning: boolean;
}

export function ArtifactWorkspace({
  artifacts, selectedId, onSelect, onApprove, onRefresh, isRunning,
}: ArtifactWorkspaceProps) {
  const selected = artifacts.find(a => a.id === selectedId) || null;
  // Per-type formatted view vs. the raw JSON dump. Defaults to formatted;
  // the toggle is only meaningful when the selected type has a renderer.
  const [rawView, setRawView] = useState(false);
  const Renderer = selected ? getRenderer(selected.type) : null;

  const groups = new Map<string, Artifact[]>();
  for (const art of artifacts) {
    if (!groups.has(art.type)) groups.set(art.type, []);
    groups.get(art.type)!.push(art);
  }
  const orderedTypes = [...groups.keys()].sort((a, b) => {
    const ia = TYPE_ORDER.indexOf(a), ib = TYPE_ORDER.indexOf(b);
    return (ia === -1 ? TYPE_ORDER.length : ia) - (ib === -1 ? TYPE_ORDER.length : ib);
  });

  return (
    <div className="flex flex-col h-full flex-1 min-w-0 bg-ink-950">
      {/* Header */}
      <div className="px-4 h-12 flex-shrink-0 border-b border-white/8 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-neutral-100">Artifact workspace</span>
          <span className="text-[11px] text-neutral-500">{artifacts.length} versions</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="flex items-center gap-1.5 px-2 py-1 rounded-md border border-emerald-400/20 bg-emerald-400/10 text-emerald-300 text-[11px]">
            <Database size={11} /> Neon Postgres
          </span>
          <button
            onClick={onRefresh}
            disabled={isRunning}
            title="Refresh from the store"
            className="p-1.5 rounded-md text-neutral-500 hover:text-neutral-200 hover:bg-white/5 transition-colors disabled:opacity-40"
          >
            <RefreshCw size={13} className={isRunning ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      <div className="flex flex-1 min-h-0">
        {/* Artifact tree, grouped by type */}
        <div className="w-64 flex-shrink-0 border-r border-white/8 overflow-y-auto py-2">
          {artifacts.length === 0 && (
            <p className="text-[12px] text-neutral-500 px-4 mt-4">
              No artifacts yet — make a request in the chat.
            </p>
          )}
          {orderedTypes.map(type => {
            const Icon = typeIcon(type);
            const items = groups.get(type)!;
            return (
              <div key={type} className="mb-1">
                <div className="px-4 py-1.5 flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-neutral-500">
                  <Icon size={11} />
                  {typeLabel(type)}
                  <span className="text-neutral-600 font-normal">{items.length}</span>
                </div>
                {items.map(art => (
                  <button
                    key={art.id}
                    onClick={() => onSelect(art.id)}
                    className={`w-full flex items-center gap-2 px-4 py-1.5 text-left transition-colors ${
                      art.id === selectedId
                        ? 'bg-white/[0.06] text-neutral-100'
                        : 'text-neutral-400 hover:bg-white/[0.03] hover:text-neutral-200'
                    }`}
                  >
                    <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${statusDot(art.status)}`} />
                    <span className="text-[12.5px] truncate flex-1">{artifactLabel(art)}</span>
                    <span className="text-[10.5px] text-neutral-600 flex-shrink-0">v{art.version}</span>
                  </button>
                ))}
              </div>
            );
          })}
        </div>

        {/* Artifact detail */}
        <div className="flex-1 min-w-0 overflow-y-auto">
          {selected ? (
            <div className="px-6 py-5 max-w-3xl">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <h2 className="text-[15px] font-semibold text-neutral-100 truncate">
                    {artifactLabel(selected)}
                  </h2>
                  <div className="mt-1 flex items-center gap-2 text-[11.5px] text-neutral-500">
                    <span>{typeLabel(selected.type)}</span>
                    <span className="text-neutral-700">·</span>
                    <span>v{selected.version}</span>
                    <span className="text-neutral-700">·</span>
                    <span className={`px-1.5 py-0.5 rounded border text-[10.5px] font-medium ${statusPill(selected.status)}`}>
                      {selected.status.replace(/_/g, ' ')}
                    </span>
                  </div>
                </div>
                {selected.status === 'draft' && (
                  <button
                    onClick={() => onApprove(selected.id)}
                    disabled={isRunning}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-accent-500 hover:bg-accent-400 text-white text-[12px] font-medium transition-colors flex-shrink-0 disabled:opacity-50"
                  >
                    <Check size={13} /> Approve draft
                  </button>
                )}
              </div>

              {selected.reasoning && (
                <div className="mt-4 rounded-lg bg-ink-900 border-l-2 border-accent-500/60 px-3.5 py-2.5">
                  <span className="text-[10.5px] font-semibold uppercase tracking-wider text-neutral-500">
                    Why-trail
                  </span>
                  <p className="mt-1 text-[12.5px] leading-relaxed text-neutral-300">
                    {selected.reasoning}
                  </p>
                </div>
              )}

              <div className="mt-4 grid grid-cols-[110px_1fr] gap-x-4 gap-y-1.5 text-[12px]">
                <span className="text-neutral-500">Created by</span>
                <code className="text-neutral-300 text-[11.5px]">{selected.created_by_tool}</code>
                <span className="text-neutral-500">Depends on</span>
                <div className="flex flex-wrap gap-1 min-w-0">
                  {selected.depends_on.length > 0
                    ? selected.depends_on.map(dep => (
                        <code key={dep} className="px-1.5 py-0.5 rounded bg-white/5 border border-white/8 text-neutral-400 text-[10.5px]">
                          {dep}
                        </code>
                      ))
                    : <span className="text-neutral-600">none</span>}
                </div>
                <span className="text-neutral-500">Row id</span>
                <code className="text-neutral-400 text-[11.5px] truncate">{selected.id}</code>
              </div>

              <div className="mt-4">
                <div className="flex items-center justify-between">
                  <span className="text-[10.5px] font-semibold uppercase tracking-wider text-neutral-500">
                    Content
                  </span>
                  {Renderer && (
                    <div className="flex items-center gap-0.5 rounded-md border border-white/8 p-0.5">
                      <ViewToggleButton
                        active={!rawView}
                        onClick={() => setRawView(false)}
                        icon={LayoutTemplate}
                        label="Formatted"
                      />
                      <ViewToggleButton
                        active={rawView}
                        onClick={() => setRawView(true)}
                        icon={Code2}
                        label="JSON"
                      />
                    </div>
                  )}
                </div>
                {Renderer && !rawView ? (
                  <div className="mt-2.5">
                    <Renderer content={selected.content} renderedHtml={selected.rendered_html} rowId={selected.id} onEdited={onRefresh} />
                  </div>
                ) : (
                  <pre className="mt-1.5 rounded-lg bg-ink-900 border border-white/8 px-3.5 py-3 text-[11.5px] leading-relaxed text-neutral-300 overflow-x-auto font-mono">
                    {JSON.stringify(selected.content, null, 2)}
                  </pre>
                )}
              </div>
            </div>
          ) : (
            <div className="h-full flex items-center justify-center">
              <p className="text-[12.5px] text-neutral-600">
                Select an artifact to inspect its versions, dependencies, and why-trail.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ViewToggleButton({
  active, onClick, icon: Icon, label,
}: {
  active: boolean;
  onClick: () => void;
  icon: typeof Code2;
  label: string;
}) {
  return (
    <button
      onClick={onClick}
      className={`flex items-center gap-1 px-2 py-0.5 rounded text-[10.5px] font-medium transition-colors ${
        active
          ? 'bg-white/[0.08] text-neutral-100'
          : 'text-neutral-500 hover:text-neutral-300'
      }`}
    >
      <Icon size={11} /> {label}
    </button>
  );
}
