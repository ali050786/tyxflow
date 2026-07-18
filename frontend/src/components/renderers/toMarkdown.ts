/**
 * Deterministic content → Markdown transforms (Artifact Display §4: edge
 * cases and impact analysis render as Markdown documents). Pure functions,
 * no AI: layer-1 JSON in, a Markdown string out. Producing a real Markdown
 * string (rather than bespoke JSX) keeps these export-ready for the Phase 7
 * `.md` export layer (§5).
 *
 * Every field is guarded — partial or drifted content must degrade to a
 * readable document, never throw.
 */

const humanize = (s: string): string =>
  s.replace(/_/g, ' ').replace(/\b\w/g, ch => ch.toUpperCase());

const asStr = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));

const codeList = (nodes: unknown): string =>
  Array.isArray(nodes) && nodes.length > 0
    ? nodes.map(n => `\`${asStr(n)}\``).join(', ')
    : '';

// ── Edge cases ─────────────────────────────────────────────────────────────
// Reads as a spec, grouped by category; each case a short titled block
// (§4: "grouped by category or flow node, each entry a short block").
interface EdgeCase {
  id?: string;
  category?: string;
  title?: string;
  scenario?: string;
  expected_behavior?: string;
  affected_flow_nodes?: unknown;
}

export function edgeCasesToMarkdown(content: any): string {
  const c = content || {};
  const feature = asStr(c.feature);
  const cases: EdgeCase[] = Array.isArray(c.edge_cases) ? c.edge_cases : [];

  const lines: string[] = [];
  lines.push(`# Edge cases${feature ? ` — ${feature}` : ''}`);
  lines.push('');

  if (cases.length === 0) {
    lines.push('_No edge cases in this artifact._');
    return lines.join('\n');
  }

  // Group by category, preserving first-seen order.
  const groups = new Map<string, EdgeCase[]>();
  for (const ec of cases) {
    const key = asStr(ec.category) || 'uncategorized';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(ec);
  }

  lines.push(`${cases.length} case${cases.length === 1 ? '' : 's'} across ${groups.size} categor${groups.size === 1 ? 'y' : 'ies'}.`);
  lines.push('');

  for (const [category, group] of groups) {
    lines.push(`## ${humanize(category)}  ·  ${group.length}`);
    lines.push('');
    for (const ec of group) {
      const id = asStr(ec.id);
      const title = asStr(ec.title) || 'Untitled case';
      lines.push(`### ${id ? `${id} — ` : ''}${title}`);
      lines.push('');
      if (ec.scenario) lines.push(`**Scenario.** ${asStr(ec.scenario)}`, '');
      if (ec.expected_behavior) lines.push(`**Expected.** ${asStr(ec.expected_behavior)}`, '');
      const nodes = codeList(ec.affected_flow_nodes);
      if (nodes) lines.push(`**Affected flow nodes:** ${nodes}`, '');
    }
  }

  return lines.join('\n').trimEnd();
}

// ── Impact analysis ────────────────────────────────────────────────────────
// A diff/audit record → changelog-style report (§4).
export function impactAnalysisToMarkdown(content: any): string {
  const c = content || {};
  const lines: string[] = [];

  lines.push('# Impact analysis');
  lines.push('');
  if (c.change_description) {
    lines.push(`> ${asStr(c.change_description)}`);
    lines.push('');
  }

  // Staged change header
  const staged = c.staged_change && typeof c.staged_change === 'object' ? c.staged_change : null;
  if (staged) {
    const type = asStr(staged.type);
    const from = staged.from_version;
    const to = staged.to_version;
    const ver = from != null && to != null ? ` v${from} → v${to}` : '';
    lines.push(`**Staged change:** ${type ? humanize(type) : 'artifact'}${ver}`);
    if (staged.lineage_id) lines.push('', `Lineage \`${asStr(staged.lineage_id)}\``);
    lines.push('');
  }

  // Diff — flow-shaped or generic key-level, whichever the record carries.
  const diff = c.diff && typeof c.diff === 'object' ? c.diff : {};
  const diffBlocks: [string, unknown][] = [
    ['Removed nodes', diff.removed_nodes],
    ['Added nodes', diff.added_nodes],
    ['Removed edges', diff.removed_edges],
    ['Added edges', diff.added_edges],
    ['Removed fields', diff.removed_fields],
    ['Added fields', diff.added_fields],
    ['Changed fields', diff.changed_fields],
  ];
  const shownDiff = diffBlocks.filter(([, v]) => Array.isArray(v) && v.length > 0);
  if (shownDiff.length > 0) {
    lines.push('## Diff', '');
    for (const [label, v] of shownDiff) {
      lines.push(`**${label}:** ${(v as unknown[]).map(x => `\`${asStr(x)}\``).join(', ')}`, '');
    }
  }

  // Impact summary
  const sum = c.impact_summary && typeof c.impact_summary === 'object' ? c.impact_summary : null;
  if (sum) {
    lines.push('## Impact summary', '');
    lines.push(`- **Total impacted:** ${asStr(sum.total_impacted)} (${asStr(sum.direct)} direct, ${asStr(sum.transitive)} transitive)`);
    if (sum.review_threshold != null) lines.push(`- **Review threshold:** ${asStr(sum.review_threshold)}`);
    lines.push(`- **Requires human review:** ${c.requires_human_review ? 'Yes' : 'No'}`);
    lines.push('');
  }

  if (c.review_note) {
    lines.push(`_${asStr(c.review_note)}_`, '');
  }

  // Needs review
  const needs: any[] = Array.isArray(c.needs_review) ? c.needs_review : [];
  if (needs.length > 0) {
    lines.push(`## Needs your call · ${needs.length}`, '');
    for (const item of needs) {
      const type = asStr(item.type);
      const rel = asStr(item.relation);
      lines.push(`- **${type ? humanize(type) : 'Artifact'}**${rel ? ` _(${rel})_` : ''}`);
      if (item.review_reason) lines.push(`  ${asStr(item.review_reason)}`);
      const orphans: any[] = Array.isArray(item.orphaned_cases) ? item.orphaned_cases : [];
      for (const o of orphans) {
        const on = codeList(o.orphaned_nodes);
        lines.push(`    - \`${asStr(o.case_id)}\` "${asStr(o.title)}"${on ? ` — orphaned: ${on}` : ''}`);
      }
    }
    lines.push('');
  }

  // Auto-resolved
  const auto: any[] = Array.isArray(c.auto_resolved) ? c.auto_resolved : [];
  if (auto.length > 0) {
    lines.push(`## Auto-updates · ${auto.length}`, '');
    for (const item of auto) {
      const type = asStr(item.type);
      const rel = asStr(item.relation);
      lines.push(`- **${type ? humanize(type) : 'Artifact'}**${rel ? ` _(${rel})_` : ''}`);
      if (item.auto_action) lines.push(`  ${asStr(item.auto_action)}`);
    }
    lines.push('');
  }

  return lines.join('\n').trimEnd();
}
