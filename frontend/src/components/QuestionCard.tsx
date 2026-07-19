/**
 * The clarification card — rendered inline in the chat when the session
 * parks on ask_designer (v2 slice B3, session state `parked_on_user`).
 * One batched, decision-worthy question before generation; an option click
 * answers it as a normal message on the same session, and free text in the
 * composer works too (the card says so).
 */

import { Check, MessageCircleQuestion } from 'lucide-react';
import type { PendingQuestion } from '../types';

interface QuestionCardProps {
  question: PendingQuestion;
  answered: boolean;
  disabled: boolean;
  onAnswer: (answer: string) => void;
}

export function QuestionCard({ question, answered, disabled, onAnswer }: QuestionCardProps) {
  return (
    <div className="mt-2 rounded-xl border border-sky-400/25 bg-sky-400/5 overflow-hidden">
      <div className="px-3.5 py-2.5 border-b border-sky-400/15 flex items-center gap-2">
        <MessageCircleQuestion size={13} className="text-sky-300 flex-shrink-0" />
        <span className="text-[12px] font-semibold text-sky-200">
          {answered ? 'Answered' : 'Waiting on you — quick brief before generating'}
        </span>
      </div>

      <div className="px-3.5 py-3 space-y-2.5 text-[12.5px] leading-relaxed text-neutral-300">
        <p className="text-neutral-200 whitespace-pre-wrap">{question.question}</p>

        {!answered && question.options && question.options.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {question.options.map(option => (
              <button
                key={option}
                onClick={() => onAnswer(option)}
                disabled={disabled}
                className="px-2.5 py-1.5 rounded-lg border border-sky-400/25 bg-sky-400/10 text-sky-200 text-[12px] hover:bg-sky-400/20 hover:border-sky-400/40 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {option}
              </button>
            ))}
          </div>
        )}

        {!answered && (
          <p className="text-[11.5px] text-neutral-500">
            Pick an option or just reply below — your next message is the answer.
          </p>
        )}

        {answered && (
          <div className="flex items-center gap-1.5 text-[12px] text-emerald-300">
            <Check size={13} /> Answer sent — continuing on this session.
          </div>
        )}
      </div>
    </div>
  );
}
