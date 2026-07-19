/**
 * Chat Panel — the conversational control surface of TyxFlow.
 *
 * Left side of the split view (Technical Document §2): requests go in as
 * natural language; the planning loop's reasoning surfaces as an activity
 * timeline; paused runs render their consolidated review card inline.
 */

import React, { useEffect, useRef, useState } from 'react';
import { ArrowUp, Check, ChevronDown, Circle, MessageSquare } from 'lucide-react';
import type { ArtifactChip, ChatMessage } from '../types';
import { statusDot, typeLabel } from '../artifacts';
import { ReviewCard } from './ReviewCard';
import { QuestionCard } from './QuestionCard';
import { GuidanceCard } from './GuidanceCard';

// The v2 loop's hardened path is OpenAI-compatible native tool calling
// (Architecture §14.5): OpenRouter / DeepSeek / Groq. Claude stays listed but
// disabled until an Anthropic tool-use path is conformance-tested.
const PROVIDER_OPTIONS = [
  { id: 'groq', label: 'Groq' },
  { id: 'openrouter', label: 'OpenRouter' },
  { id: 'deepseek', label: 'DeepSeek 4 Flash' },
  { id: 'anthropic', label: 'Claude (not yet on v2 loop)', disabled: true },
];

interface ChatPanelProps {
  messages: ChatMessage[];
  isRunning: boolean;
  provider: string;
  sessionTitle: string;
  onProviderChange: (provider: string) => void;
  onSend: (text: string) => void;
  onResolveReview: (messageId: string, decision: 'approve' | 'reject') => void;
  onAnswerQuestion: (messageId: string, answer: string) => void;
  onConfirmGuidance: (messageId: string) => void;
  onSelectArtifact: (id: string) => void;
}

export function ChatPanel({
  messages, isRunning, provider, sessionTitle, onProviderChange,
  onSend, onResolveReview, onAnswerQuestion, onConfirmGuidance, onSelectArtifact,
}: ChatPanelProps) {
  const [draft, setDraft] = useState('');
  const scrollRef = useRef<HTMLDivElement | null>(null);

  // Keep the newest message in view
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages]);

  const send = () => {
    const text = draft.trim();
    if (!text || isRunning) return;
    setDraft('');
    onSend(text);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  return (
    <div className="flex flex-col h-full w-[400px] flex-shrink-0 bg-ink-900 border-r border-white/8">
      {/* Panel header — the active chat session */}
      <div className="px-4 h-12 flex-shrink-0 border-b border-white/8 flex items-center gap-2 min-w-0">
        <MessageSquare size={14} className="text-neutral-500 flex-shrink-0" />
        <span className="text-[13px] font-semibold text-neutral-100 truncate">{sessionTitle}</span>
      </div>

      {/* Messages */}
      <div ref={scrollRef} className="flex-1 overflow-y-auto px-4 py-4 space-y-4">
        {messages.length === 0 && (
          <div className="text-center mt-20 px-4">
            <p className="text-neutral-200 text-[13.5px] font-medium mb-1.5">What are we designing?</p>
            <p className="text-neutral-500 text-[12px] leading-relaxed">
              Describe a request in plain language — the planner decides which
              tools to call and writes every result to the versioned artifact
              store on the right.
            </p>
            <div className="mt-5 space-y-1.5 text-left">
              {[
                'Create a persona for a compliance auditor',
                'Generate a registration flow with edge cases',
                'Cut the registration flow from 8 screens to 5',
              ].map(example => (
                <button
                  key={example}
                  onClick={() => !isRunning && onSend(example)}
                  className="w-full text-left px-3 py-2 rounded-lg border border-white/8 bg-white/[0.02] hover:bg-white/5 hover:border-white/15 text-[12px] text-neutral-400 hover:text-neutral-200 transition-colors"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map(msg => (
          msg.role === 'user' ? (
            <div key={msg.id} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-ink-800 border border-white/8 px-3.5 py-2 text-[13px] leading-relaxed text-neutral-100 whitespace-pre-wrap">
                {msg.text}
              </div>
            </div>
          ) : (
            <div key={msg.id} className="text-[13px] leading-relaxed text-neutral-200">
              {/* Activity timeline: live while running, collapsed after */}
              {msg.events && msg.events.length > 0 && (
                msg.running ? (
                  <div className="flex flex-col gap-1.5 mb-2">
                    {msg.events.map((ev, i) => (
                      <div key={i} className="flex items-start gap-2 text-[12px]">
                        {ev.done
                          ? <Check size={12} className="text-emerald-400/80 mt-0.5 flex-shrink-0" />
                          : <span className="w-3 h-3 mt-0.5 border border-accent-400/50 border-t-accent-400 rounded-full animate-spin flex-shrink-0" />}
                        <span className={ev.done ? 'text-neutral-500' : 'text-neutral-300'}>{ev.label}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <details className="mb-2 group">
                    <summary className="flex items-center gap-1 text-[11.5px] text-neutral-500 hover:text-neutral-300 cursor-pointer select-none list-none w-fit">
                      <ChevronDown size={12} className="-rotate-90 group-open:rotate-0 transition-transform" />
                      {msg.events.length} steps
                    </summary>
                    <div className="mt-1.5 flex flex-col gap-1 pl-1.5 ml-1 border-l border-white/8">
                      {msg.events.map((ev, i) => (
                        <div key={i} className="flex items-start gap-2 pl-2 text-[12px] text-neutral-500">
                          <Check size={12} className="text-emerald-400/60 mt-0.5 flex-shrink-0" />
                          <span>{ev.label}</span>
                        </div>
                      ))}
                    </div>
                  </details>
                )
              )}

              {msg.text && (
                <div className={`whitespace-pre-wrap ${msg.error ? 'text-red-300' : ''}`}>{msg.text}</div>
              )}

              {msg.running && !msg.text && (!msg.events || msg.events.length === 0) && (
                <span className="text-neutral-500 text-[12px]">Thinking…</span>
              )}

              {/* Artifacts this run touched — click to open in the workspace */}
              {msg.artifactChips && msg.artifactChips.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {msg.artifactChips.map((chip: ArtifactChip) => (
                    <button
                      key={chip.id}
                      onClick={() => onSelectArtifact(chip.id)}
                      className="flex items-center gap-1.5 px-2 py-1 rounded-lg border border-white/8 bg-white/[0.03] hover:bg-white/[0.07] hover:border-white/15 transition-colors"
                      title={`${typeLabel(chip.type)} · ${chip.status}`}
                    >
                      <Circle size={6} className={`${statusDot(chip.status)} rounded-full flex-shrink-0`} fill="currentColor" strokeWidth={0} />
                      <span className="text-[11.5px] text-neutral-300 max-w-40 truncate">{chip.label}</span>
                      <span className="text-[10.5px] text-neutral-500">v{chip.version}</span>
                    </button>
                  ))}
                </div>
              )}

              {msg.review && (
                <ReviewCard
                  review={msg.review}
                  decision={msg.reviewDecision}
                  disabled={isRunning}
                  onDecide={decision => onResolveReview(msg.id, decision)}
                />
              )}

              {msg.question && (
                <QuestionCard
                  question={msg.question}
                  answered={!!msg.questionAnswered}
                  disabled={isRunning}
                  onAnswer={answer => onAnswerQuestion(msg.id, answer)}
                />
              )}

              {msg.guidanceProposal && (
                <GuidanceCard
                  proposal={msg.guidanceProposal}
                  answered={!!msg.guidanceProposalAnswered}
                  disabled={isRunning}
                  onConfirm={() => onConfirmGuidance(msg.id)}
                />
              )}
            </div>
          )
        ))}
      </div>

      {/* Composer */}
      <div className="flex-shrink-0 p-3 pt-0">
        <div className="rounded-2xl border border-white/10 bg-ink-850 focus-within:border-white/20 transition-colors shadow-lg shadow-black/20">
          <textarea
            value={draft}
            onChange={e => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            rows={draft.includes('\n') || draft.length > 60 ? 3 : 1}
            placeholder="Describe a UX request…"
            disabled={isRunning}
            className="w-full bg-transparent px-3.5 pt-3 pb-1 text-[13px] text-neutral-100 placeholder-neutral-500 resize-none focus:outline-none leading-relaxed disabled:opacity-60"
          />
          <div className="flex items-center justify-between px-2 pb-2">
            <select
              value={provider}
              onChange={e => onProviderChange(e.target.value)}
              disabled={isRunning}
              title="LLM provider for this run"
              className="bg-transparent text-[11px] text-neutral-500 hover:text-neutral-300 px-1.5 py-1 rounded-md focus:outline-none cursor-pointer disabled:opacity-60"
            >
              {PROVIDER_OPTIONS.map(p => (
                <option key={p.id} value={p.id} disabled={p.disabled} className="bg-ink-850 text-neutral-200">{p.label}</option>
              ))}
            </select>
            <button
              onClick={send}
              disabled={isRunning || !draft.trim()}
              aria-label="Send"
              className={`p-1.5 rounded-lg transition-colors ${
                isRunning || !draft.trim()
                  ? 'bg-white/5 text-neutral-600'
                  : 'bg-accent-500 hover:bg-accent-400 text-white'
              }`}
            >
              <ArrowUp size={14} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
