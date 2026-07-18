const API_BASE = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';

const HEADERS = {
  'Content-Type': 'application/json',
  'Authorization': `Bearer ${import.meta.env.VITE_API_BEARER_TOKEN || ''}`,
};

async function unwrap(response: Response) {
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new Error(detail?.detail || `HTTP ${response.status}`);
  }
  return response.json();
}

export function getArtifacts(designSystemId?: string): Promise<any[]> {
  const qs = designSystemId ? `?design_system_id=${designSystemId}` : '';
  return fetch(`${API_BASE}/api/v1/artifacts${qs}`, { headers: HEADERS }).then(unwrap);
}

// v0 request/response shape: natural-language request in; run result out
// (artifacts created/updated + the plan and reasoning that produced them).
// A session_id attaches the run to a chat session so it's durably logged; the
// design system is then resolved from the session's project, not the payload.
export function postRun(
  request: string, llmProvider: string, sessionId?: string,
): Promise<any> {
  return fetch(`${API_BASE}/api/v1/runs`, {
    method: 'POST',
    headers: HEADERS,
    body: JSON.stringify({ request, llm_provider: llmProvider, session_id: sessionId }),
  }).then(unwrap);
}

// --- Projects, chat sessions, run history --------------------------------

export function getProjects(): Promise<any[]> {
  return fetch(`${API_BASE}/api/v1/projects`, { headers: HEADERS }).then(unwrap);
}

// A new project owns a fresh, isolated (empty) design system.
export function createProject(name: string): Promise<any> {
  return fetch(`${API_BASE}/api/v1/projects`, {
    method: 'POST',
    headers: HEADERS,
    body: JSON.stringify({ name }),
  }).then(unwrap);
}

export function renameProject(id: string, name: string): Promise<any> {
  return fetch(`${API_BASE}/api/v1/projects/${id}`, {
    method: 'PATCH',
    headers: HEADERS,
    body: JSON.stringify({ name }),
  }).then(unwrap);
}

export function getSessions(projectId: string): Promise<any[]> {
  return fetch(`${API_BASE}/api/v1/projects/${projectId}/sessions`, {
    headers: HEADERS,
  }).then(unwrap);
}

export function createSession(projectId: string): Promise<any> {
  return fetch(`${API_BASE}/api/v1/projects/${projectId}/sessions`, {
    method: 'POST',
    headers: HEADERS,
  }).then(unwrap);
}

export function getMessages(sessionId: string): Promise<any[]> {
  return fetch(`${API_BASE}/api/v1/sessions/${sessionId}/messages`, {
    headers: HEADERS,
  }).then(unwrap);
}

// The parked-review read path: awaiting_review runs come back with their
// review payload in result_summary, so a page reload can re-attach the
// review card to its assistant message.
export function getParkedRuns(projectId: string): Promise<any[]> {
  return fetch(
    `${API_BASE}/api/v1/projects/${projectId}/runs?status=awaiting_review`,
    { headers: HEADERS },
  ).then(unwrap);
}

export function postResume(runId: string, decision: 'approve' | 'reject'): Promise<any> {
  return fetch(`${API_BASE}/api/v1/runs/${runId}/resume`, {
    method: 'POST',
    headers: HEADERS,
    body: JSON.stringify({ decision }),
  }).then(unwrap);
}

// The transactional approval action (§5.2.2) — the store flips the
// previous approved version to superseded in the same transaction.
export function postApprove(artifactId: string): Promise<any> {
  return fetch(`${API_BASE}/api/v1/artifacts/${artifactId}/approve`, {
    method: 'POST',
    headers: HEADERS,
  }).then(unwrap);
}

// A human canvas edit → a new human-attributed draft version of the same
// lineage (Artifact Display §5; immutable-versioning rule). The edited
// content goes through the normal versioning path, never an in-place mutate.
export function postArtifactEdit(
  rowId: string, content: any, note?: string,
): Promise<any> {
  return fetch(`${API_BASE}/api/v1/artifacts/${rowId}/edit`, {
    method: 'POST',
    headers: HEADERS,
    body: JSON.stringify({ content, note }),
  }).then(unwrap);
}
