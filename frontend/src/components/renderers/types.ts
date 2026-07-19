/**
 * Shared contract for artifact renderers (Artifact Display requirement).
 * Every per-type renderer is a deterministic view over the unchanged
 * layer-1 JSON. `template` selects a presentation variant (layer 3);
 * v1 ships one per type but the prop keeps the door open for more.
 */

export interface RendererProps {
  content: any;
  /** Model-authored HTML render for persona/user_story/wireframe (requirement:
   *  ai-crafted-html-rendering). Absent/null for deterministically-rendered
   *  types; when present it is displayed in place of a deterministic view. */
  renderedHtml?: string | null;
  template?: string;
  /** Row id of the artifact being rendered — canvas edits need it to write
   *  a new version of the same lineage. Absent for pure-display renderers. */
  rowId?: string;
  /** Called after a renderer commits a new version (canvas save) so the
   *  workspace can refresh from the store. */
  onEdited?: () => void;
}
