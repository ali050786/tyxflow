/**
 * Renderer registry (Artifact Display requirement §2): maps an artifact
 * type to its deterministic per-type view. The workspace dispatches here
 * instead of dumping JSON; a type with no registered renderer falls back
 * to the raw JSON view. One shared canvas will later serve user_flow and
 * information_architecture (§5); those slots are intentionally still empty
 * in Phase A.
 */

import type { FC } from 'react';
import type { RendererProps } from './types';
import { PersonaCard } from './PersonaCard';
import { UserStorySet } from './UserStorySet';
import { EdgeCasesDoc } from './EdgeCasesDoc';
import { ImpactAnalysisDoc } from './ImpactAnalysisDoc';
import { FlowCanvas } from './FlowCanvas';
import { IACanvas } from './IACanvas';
import { withCraftedHtml } from './CraftedHtml';

// Keys are the canonical stored artifact types (backend UXArtifactType,
// app/tools/base.py) — e.g. `user_story`, not the requirement doc's
// aspirational `user_story_set`. The store is the source of truth.
//
// persona / user_story / wireframe display their model-authored `rendered_html`
// (requirement: ai-crafted-html-rendering §6), falling back to a deterministic
// view over layer-1 JSON when a render is absent. wireframe has no deterministic
// fallback yet (Phase 5) — it shows the "switch to JSON" notice until then.
const RENDERERS: Record<string, FC<RendererProps>> = {
  persona: withCraftedHtml(PersonaCard),
  user_story: withCraftedHtml(UserStorySet),
  wireframe: withCraftedHtml(),
  edge_case: EdgeCasesDoc,
  impact_analysis: ImpactAnalysisDoc,
  user_flow: FlowCanvas,
  ia_decision: IACanvas,
};

export const getRenderer = (type: string): FC<RendererProps> | null =>
  RENDERERS[type] ?? null;

export type { RendererProps };
