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

// --- v2 sessions: the streamed turn (Roadmap Phase A) ---------------------

export interface SessionTurnBody {
  text?: string;
  decision?: 'approve' | 'reject';
  notes?: string;
  llm_provider?: string;
}

// One designer turn on the session engine: POST opens the turn, the response
// is a live SSE stream of the event protocol (Architecture §11). Events are
// parsed here and handed to `onEvent` as they arrive.
export async function streamSessionMessage(
  sessionId: string, body: SessionTurnBody, onEvent: (ev: any) => void,
): Promise<void> {
  const response = await fetch(`${API_BASE}/api/v1/sessions/${sessionId}/messages`, {
    method: 'POST',
    headers: HEADERS,
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body) {
    const detail = await response.json().catch(() => null);
    throw new Error(detail?.detail || `HTTP ${response.status}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep;
    while ((sep = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      const data = frame.split('\n').find(l => l.startsWith('data: '));
      if (data) onEvent(JSON.parse(data.slice(6)));
    }
  }
}

// The session's control-plane state (status, budget counters, and the parked
// review payload when present) — the reload path for a review card lost to a
// page refresh. Null when the session has no agent state yet.
export function getSessionState(sessionId: string): Promise<any | null> {
  return fetch(`${API_BASE}/api/v1/sessions/${sessionId}/state`, {
    headers: HEADERS,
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
