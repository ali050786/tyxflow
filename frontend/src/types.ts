export interface Artifact {
  id: string;
  type: string;
  version: number;
  status: string;
  depends_on: string[];
  created_by_tool: string;
  reasoning: string;
  content: any;
  // Model-authored HTML render for persona/user_story/wireframe; absent for
  // every other type (requirement: ai-crafted-html-rendering).
  rendered_html?: string | null;
}

// The project container: owns one design system and its chat sessions
// (Requirement: projects-and-chat-sessions §4.1).
export interface Project {
  id: string;
  name: string;
  design_system_id: string;
  created_at: string;
}

// A chat session within a project. `title` is null until the first message
// (auto-derived, first-message-only). `updated_at` drives sidebar order.
export interface Session {
  id: string;
  project_id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
}

// The consolidated review a parked session surfaces (v2: session state
// `parked_on_review`): what auto-updates, what needs the human's call. One
// batch, never one-by-one prompts. Resolved by a decision message on the
// same session — no separate run/resume identity.
export interface PendingReview {
  change_description: string;
  review_note: string;
  staged_change: any;
  diff: any;
  auto_resolved: any[];
  needs_review: any[];
}

// The clarification a parked session surfaces (v2 slice B3: session state
// `parked_on_user`, event `question.asked`): one batched, decision-worthy
// question asked BEFORE generation. Answered by a normal message on the
// same session — an option click or free text in the composer both work.
export interface PendingQuestion {
  question: string;
  options?: string[];
}

export interface PendingGuidanceProposal {
  level: string;
  text: string;
  reason: string;
}

export interface ChatEvent {
  label: string;
  done: boolean;
}

export interface ArtifactChip {
  id: string;
  label: string;
  type: string;
  version: number;
  status: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  running?: boolean;
  error?: boolean;
  events?: ChatEvent[];
  artifactChips?: ArtifactChip[];
  review?: PendingReview;
  // Set once the user acts on this message's review card, so the card
  // renders its outcome instead of live buttons.
  reviewDecision?: 'approve' | 'reject';
  question?: PendingQuestion;
  // Set once the user answers this message's question card (option click or
  // free text), so the card renders as answered instead of live options.
  questionAnswered?: boolean;
  guidanceProposal?: PendingGuidanceProposal;
  guidanceProposalAnswered?: boolean;
}
