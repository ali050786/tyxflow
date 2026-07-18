/**
 * User story set renderer (Artifact Display §4: HTML card/board). Reads the
 * stored story-set JSON — feature + stories[] each with id/title/as_a/i_want/
 * so_that/acceptance_criteria[]/priority — and lays each story out as a
 * scannable Jira/Linear-style card with its acceptance-criteria checklist.
 *
 * Deterministic, non-AI (layer 2/3 over unchanged layer-1 JSON), behind a
 * `template` prop for later variants. Every field is guarded — a partial or
 * drifted story must render what it has, never crash the workspace.
 */

import { CheckSquare } from 'lucide-react';
import type { RendererProps } from './types';

interface Story {
  id?: string;
  title?: string;
  as_a?: string;
  i_want?: string;
  so_that?: string;
  acceptance_criteria?: unknown;
  priority?: string;
}

const asList = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && x.length > 0) : [];

// Priority pill styling; unknown/missing priorities fall back to neutral.
const PRIORITY_STYLES: Record<string, string> = {
  high: 'bg-red-400/10 text-red-300 border-red-400/20',
  medium: 'bg-amber-400/10 text-amber-300 border-amber-400/20',
  low: 'bg-sky-400/10 text-sky-300 border-sky-400/20',
};

function priorityStyle(p?: string): string {
  return (p && PRIORITY_STYLES[p.toLowerCase()]) || 'bg-white/5 text-neutral-400 border-white/10';
}

export function UserStorySet({ content }: RendererProps) {
  const c = content || {};
  const feature: string = typeof c.feature === 'string' ? c.feature : '';
  const stories: Story[] = Array.isArray(c.stories) ? c.stories : [];

  return (
    <div className="max-w-3xl">
      {feature && (
        <div className="mb-4">
          <span className="text-[10.5px] uppercase tracking-wider text-neutral-500">Feature</span>
          <h3 className="text-[16px] font-semibold text-neutral-100 leading-tight mt-0.5">{feature}</h3>
        </div>
      )}

      {stories.length === 0 ? (
        <p className="text-[12.5px] text-neutral-600">No stories in this set.</p>
      ) : (
        <div className="space-y-3">
          {stories.map((story, i) => (
            <StoryCard key={story.id || i} story={story} />
          ))}
        </div>
      )}
    </div>
  );
}

function StoryCard({ story }: { story: Story }) {
  const criteria = asList(story.acceptance_criteria);
  const hasNarrative = story.as_a || story.i_want || story.so_that;

  return (
    <div className="rounded-xl bg-ink-900 border border-white/8 overflow-hidden">
      {/* Card header: id · title · priority */}
      <div className="px-4 py-2.5 border-b border-white/8 flex items-start justify-between gap-3">
        <div className="min-w-0 flex items-baseline gap-2">
          {story.id && (
            <code className="text-[11px] text-neutral-500 flex-shrink-0">{story.id}</code>
          )}
          <span className="text-[13.5px] font-medium text-neutral-100">
            {story.title || 'Untitled story'}
          </span>
        </div>
        {story.priority && (
          <span className={`px-1.5 py-0.5 rounded border text-[10px] font-medium uppercase tracking-wide flex-shrink-0 ${priorityStyle(story.priority)}`}>
            {story.priority}
          </span>
        )}
      </div>

      <div className="px-4 py-3 space-y-3">
        {/* As a … I want … so that … */}
        {hasNarrative && (
          <p className="text-[13px] leading-relaxed text-neutral-300">
            {story.as_a && <><span className="text-neutral-500">As a</span> {story.as_a} </>}
            {story.i_want && <><span className="text-neutral-500">I want to</span> {story.i_want} </>}
            {story.so_that && <><span className="text-neutral-500">so that</span> {story.so_that}</>}
          </p>
        )}

        {/* Acceptance criteria checklist */}
        {criteria.length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-neutral-500">
              <CheckSquare size={12} /> Acceptance criteria
            </div>
            <ul className="mt-1.5 space-y-1">
              {criteria.map((crit, i) => (
                <li key={i} className="flex gap-2 text-[12.5px] leading-relaxed text-neutral-300">
                  <span className="mt-[3px] w-3 h-3 flex-shrink-0 rounded-[3px] border border-white/20" />
                  <span>{crit}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
