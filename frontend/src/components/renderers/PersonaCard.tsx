/**
 * Persona renderer (Artifact Display §4: HTML document/card). Reads the
 * stored persona JSON — name/role/demographics/behaviors/goals/frustrations/
 * design_implications — and lays it out as a designer-facing one-pager.
 *
 * Deterministic, non-AI: this is layer 2/3 (render + presentation) over the
 * unchanged layer-1 JSON. Built behind a `template` prop so alternate looks
 * can be added later without touching the data or this call site.
 *
 * Defensive by contract: content shape can drift or arrive partial, and a
 * missing field must never crash the workspace — every section is guarded.
 */

import { Lightbulb, Target, Frown, Activity } from 'lucide-react';
import type { RendererProps } from './types';

const asList = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && x.length > 0) : [];

interface Demographics {
  age?: number | string;
  education?: string;
  tech_savviness?: string;
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map(p => p[0]?.toUpperCase() ?? '').join('') || '?';
}

export function PersonaCard({ content }: RendererProps) {
  const c = content || {};
  const name: string = typeof c.name === 'string' && c.name ? c.name : 'Unnamed persona';
  const role: string = typeof c.role === 'string' ? c.role : '';
  const demo: Demographics = c.demographics && typeof c.demographics === 'object' ? c.demographics : {};

  const behaviors = asList(c.behaviors);
  const goals = asList(c.goals);
  const frustrations = asList(c.frustrations);
  const implications = asList(c.design_implications);

  const demoRows: [string, string][] = [
    ['Age', demo.age != null ? String(demo.age) : ''],
    ['Education', demo.education ?? ''],
    ['Tech savviness', demo.tech_savviness ?? ''],
  ].filter(([, v]) => v) as [string, string][];

  return (
    <div className="max-w-3xl">
      {/* Header: avatar monogram + name + role */}
      <div className="flex items-center gap-4">
        <div className="w-14 h-14 flex-shrink-0 rounded-full bg-accent-500/15 border border-accent-500/30 flex items-center justify-center text-accent-300 text-[18px] font-semibold">
          {initials(name)}
        </div>
        <div className="min-w-0">
          <h3 className="text-[18px] font-semibold text-neutral-100 leading-tight">{name}</h3>
          {role && <p className="text-[13px] text-accent-300/90 mt-0.5">{role}</p>}
        </div>
      </div>

      {/* Demographics strip */}
      {demoRows.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {demoRows.map(([label, value]) => (
            <div
              key={label}
              className="px-3 py-1.5 rounded-lg bg-ink-900 border border-white/8"
            >
              <span className="text-[10px] uppercase tracking-wider text-neutral-500">{label}</span>
              <p className="text-[12.5px] text-neutral-200 mt-0.5">{value}</p>
            </div>
          ))}
        </div>
      )}

      {/* Two-column: goals + frustrations */}
      <div className="mt-5 grid grid-cols-1 sm:grid-cols-2 gap-4">
        <Section icon={Target} title="Goals" tint="emerald" items={goals} />
        <Section icon={Frown} title="Frustrations" tint="red" items={frustrations} />
      </div>

      {/* Behaviors */}
      {behaviors.length > 0 && (
        <div className="mt-4">
          <Section icon={Activity} title="Behaviors" tint="sky" items={behaviors} />
        </div>
      )}

      {/* Design implications — the actionable payoff, given its own emphasis */}
      {implications.length > 0 && (
        <div className="mt-4 rounded-xl border border-accent-500/25 bg-accent-500/[0.06] px-4 py-3.5">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-accent-300">
            <Lightbulb size={13} /> Design implications
          </div>
          <ul className="mt-2 space-y-1.5">
            {implications.map((item, i) => (
              <li key={i} className="flex gap-2 text-[13px] leading-relaxed text-neutral-200">
                <span className="text-accent-400 flex-shrink-0">→</span>
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

const TINTS: Record<string, string> = {
  emerald: 'text-emerald-300',
  red: 'text-red-300',
  sky: 'text-sky-300',
};

function Section({
  icon: Icon,
  title,
  tint,
  items,
}: {
  icon: typeof Target;
  title: string;
  tint: string;
  items: string[];
}) {
  if (items.length === 0) return null;
  return (
    <div className="rounded-xl bg-ink-900 border border-white/8 px-4 py-3.5">
      <div className={`flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider ${TINTS[tint] ?? 'text-neutral-400'}`}>
        <Icon size={13} /> {title}
      </div>
      <ul className="mt-2 space-y-1.5">
        {items.map((item, i) => (
          <li key={i} className="flex gap-2 text-[13px] leading-relaxed text-neutral-300">
            <span className="text-neutral-600 flex-shrink-0">•</span>
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
