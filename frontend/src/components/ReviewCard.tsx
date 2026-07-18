/**
 * The consolidated review card — rendered inline in the chat when a run
 * pauses on interrupt(). One batch decision: what auto-updates, what needs
 * the human's call. Approve/Reject drives POST /runs/{id}/resume.
 */

import { Check, GitCompare, X } from 'lucide-react';
import type { PendingReview } from '../types';
import { typeLabel } from '../artifacts';

interface ReviewCardProps {
  review: PendingReview;
  decision?: 'approve' | 'reject';
  disabled: boolean;
  onDecide: (decision: 'approve' | 'reject') => void;
}

export function ReviewCard({ review, decision, disabled, onDecide }: ReviewCardProps) {
  return (
    <div className="mt-2 rounded-xl border border-amber-400/25 bg-amber-400/5 overflow-hidden">
      <div className="px-3.5 py-2.5 border-b border-amber-400/15 flex items-center gap-2">
        <GitCompare size={13} className="text-amber-300 flex-shrink-0" />
        <span className="text-[12px] font-semibold text-amber-200">
          Run paused — consolidated review
        </span>
      </div>

      <div className="px-3.5 py-3 space-y-2.5 text-[12.5px] leading-relaxed text-neutral-300">
        <p className="text-neutral-200">{review.change_description}</p>
        {review.review_note && <p className="text-neutral-400">{review.review_note}</p>}

        {review.diff?.removed_nodes?.length > 0 && (
          <div>
            <span className="text-[11px] font-semibold uppercase tracking-wide text-neutral-500">
              Removed screens / steps
            </span>
            <div className="mt-1 flex flex-wrap gap-1">
              {review.diff.removed_nodes.map((node: string) => (
                <code key={node} className="px-1.5 py-0.5 rounded bg-red-400/10 border border-red-400/20 text-red-300 text-[11px]">
                  {node}
                </code>
              ))}
            </div>
          </div>
        )}

        {review.needs_review.length > 0 && (
          <div>
            <span className="text-[11px] font-semibold uppercase tracking-wide text-neutral-500">
              Needs your call ({review.needs_review.length})
            </span>
            <div className="mt-1 space-y-1.5">
              {review.needs_review.map((item: any) => (
                <div key={item.row_id} className="rounded-lg bg-black/20 border border-white/5 px-2.5 py-1.5">
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-neutral-200 font-medium">{typeLabel(item.type)}</span>
                    <span className="text-[11px] text-neutral-500">{item.relation}</span>
                  </div>
                  <p className="text-[11.5px] text-neutral-400 mt-0.5">{item.review_reason}</p>
                  {item.orphaned_cases?.length > 0 && (
                    <ul className="mt-1 space-y-0.5">
                      {item.orphaned_cases.map((c: any) => (
                        <li key={c.case_id} className="text-[11.5px] text-neutral-400 pl-2 border-l border-amber-400/20">
                          <span className="text-amber-300/90">{c.case_id}</span> "{c.title}" — orphaned: {c.orphaned_nodes.join(', ')}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        <div>
          <span className="text-[11px] font-semibold uppercase tracking-wide text-neutral-500">
            Auto-updates ({review.auto_resolved.length})
          </span>
          <p className="text-[11.5px] text-neutral-400 mt-0.5">
            {review.auto_resolved.map((a: any) => typeLabel(a.type)).join(', ') || 'none'}
          </p>
        </div>

        {decision ? (
          <div className={`flex items-center gap-1.5 text-[12px] font-medium ${decision === 'approve' ? 'text-emerald-300' : 'text-red-300'}`}>
            {decision === 'approve' ? <Check size={13} /> : <X size={13} />}
            {decision === 'approve' ? 'Change approved' : 'Change rejected'}
          </div>
        ) : (
          <div className="flex items-center gap-2 pt-0.5">
            <button
              onClick={() => onDecide('approve')}
              disabled={disabled}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-accent-500 hover:bg-accent-400 text-white text-[12px] font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <Check size={13} /> Approve change
            </button>
            <button
              onClick={() => onDecide('reject')}
              disabled={disabled}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-white/15 hover:border-white/30 hover:bg-white/5 text-neutral-300 text-[12px] font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <X size={13} /> Reject
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
