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

// Keys are the canonical stored artifact types (backend UXArtifactType,
// app/tools/base.py) — e.g. `user_story`, not the requirement doc's
// aspirational `user_story_set`. The store is the source of truth.
const RENDERERS: Record<string, FC<RendererProps>> = {
  persona: PersonaCard,
  user_story: UserStorySet,
  edge_case: EdgeCasesDoc,
  impact_analysis: ImpactAnalysisDoc,
  user_flow: FlowCanvas,
  ia_decision: IACanvas,
};

export const getRenderer = (type: string): FC<RendererProps> | null =>
  RENDERERS[type] ?? null;

export type { RendererProps };
