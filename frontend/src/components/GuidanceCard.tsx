import React from 'react';
import { BookOpen } from 'lucide-react';
import type { PendingGuidanceProposal } from '../types';

interface GuidanceCardProps {
  proposal: PendingGuidanceProposal;
  answered: boolean;
  disabled: boolean;
  onConfirm: () => void;
}

export function GuidanceCard({ proposal, answered, disabled, onConfirm }: GuidanceCardProps) {
  return (
    <div className={`mt-2 rounded-xl border p-4 shadow-sm bg-sky-900/20 border-sky-800/40 ${answered ? 'opacity-70' : ''}`}>
      <div className="flex items-center gap-2 text-sky-400 mb-2">
        <BookOpen size={16} />
        <h3 className="text-[13px] font-semibold">Guidance update proposed</h3>
      </div>
      <p className="text-[12.5px] text-sky-200/90 mb-3 leading-relaxed">
        {proposal.reason}
      </p>
      <div className="rounded-lg bg-sky-950/40 border border-sky-800/30 p-3 mb-4">
        <pre className="text-[12px] text-sky-100 whitespace-pre-wrap font-sans">
          {proposal.text}
        </pre>
      </div>
      {!answered ? (
        <button
          onClick={onConfirm}
          disabled={disabled}
          className="w-full sm:w-auto px-4 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[12.5px] font-medium transition-colors disabled:opacity-60"
        >
          Confirm Update
        </button>
      ) : (
        <div className="text-[12px] text-emerald-400 font-medium">Update confirmed</div>
      )}
    </div>
  );
}
