import type { Artifact, ArtifactChip } from './types';

export const mapArtifact = (art: any): Artifact => ({
  id: art.row_id,
  type: art.type,
  version: art.version,
  status: art.status,
  depends_on: (art.depends_on || []).map((d: any) => `${d.lineage_id}@v${d.version}`),
  created_by_tool: art.created_by?.actor_id ?? 'unknown',
  reasoning: art.reasoning,
  content: art.content,
  rendered_html: art.rendered_html ?? null,
});

// Display label for any artifact type. Content shape varies by type
// (persona/flow/IA have `name`, story sets have `feature`, the legacy
// mock story has `story`) — never assume a field exists, a missing one
// must not crash the whole tree.
export const artifactLabel = (art: Artifact): string => {
  const c: any = art.content || {};
  if (typeof c.name === 'string' && c.name) return c.name;
  if (typeof c.feature === 'string' && c.feature) return c.feature;
  if (typeof c.story === 'string' && c.story) return c.story.substring(0, 30) + '...';
  return typeLabel(art.type);
};

export const typeLabel = (type: string): string =>
  type.replace(/_/g, ' ').replace(/\b\w/g, ch => ch.toUpperCase());

export const toChip = (art: Artifact): ArtifactChip => ({
  id: art.id,
  label: artifactLabel(art),
  type: art.type,
  version: art.version,
  status: art.status,
});

export const STATUS_DOT: Record<string, string> = {
  draft: 'bg-sky-400',
  in_review: 'bg-amber-400',
  pending_review: 'bg-amber-400',
  approved: 'bg-emerald-400',
  rejected: 'bg-red-400',
  superseded: 'bg-neutral-500',
};

export const STATUS_PILL: Record<string, string> = {
  draft: 'bg-sky-400/10 text-sky-300 border-sky-400/20',
  in_review: 'bg-amber-400/10 text-amber-300 border-amber-400/20',
  pending_review: 'bg-amber-400/10 text-amber-300 border-amber-400/20',
  approved: 'bg-emerald-400/10 text-emerald-300 border-emerald-400/20',
  rejected: 'bg-red-400/10 text-red-300 border-red-400/20',
  superseded: 'bg-white/5 text-neutral-400 border-white/10',
};

export const statusDot = (status: string) => STATUS_DOT[status] || 'bg-neutral-500';
export const statusPill = (status: string) =>
  STATUS_PILL[status] || 'bg-white/5 text-neutral-400 border-white/10';
