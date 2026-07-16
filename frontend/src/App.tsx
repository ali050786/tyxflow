import { useCallback, useEffect, useState } from 'react';
import {
  Terminal,
  Play,
  Check,
  X,
  Layers,
  Database,
  RefreshCw,
  User,
  FileText,
  Activity,
  GitBranch
} from 'lucide-react';
import './App.css';

interface Artifact {
  id: string;
  type: string;
  version: number;
  status: string;
  depends_on: string[];
  created_by_tool: string;
  reasoning: string;
  content: any;
}

// The consolidated review a paused run surfaces (Phase 4): what auto-updates,
// what needs the human's call. One batch, never one-by-one prompts.
interface PendingReview {
  runId: string;
  change_description: string;
  review_note: string;
  staged_change: any;
  diff: any;
  auto_resolved: any[];
  needs_review: any[];
}

const API_BASE = import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';
const API_HEADERS = {
  'Content-Type': 'application/json',
  'Authorization': `Bearer ${import.meta.env.VITE_API_BEARER_TOKEN || ''}`,
};

const mapArtifact = (art: any): Artifact => ({
  id: art.row_id,
  type: art.type,
  version: art.version,
  status: art.status,
  depends_on: (art.depends_on || []).map((d: any) => `${d.lineage_id}@v${d.version}`),
  created_by_tool: art.created_by?.actor_id ?? 'unknown',
  reasoning: art.reasoning,
  content: art.content,
});

export default function App() {
  const [prompt, setPrompt] = useState('');
  const [llmProvider, setLlmProvider] = useState('groq');
  const [isRunning, setIsRunning] = useState(false);
  const [logs, setLogs] = useState<string[]>([
    "System status: Ready.",
  ]);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [selectedArtifact, setSelectedArtifact] = useState<Artifact | null>(null);
  const [activeTab, setActiveTab] = useState('dashboard');
  const [pendingReview, setPendingReview] = useState<PendingReview | null>(null);

  // The workspace reads the real artifact store, not mocks: a page refresh
  // shows exactly what is in Neon.
  const loadArtifacts = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/api/v1/artifacts`, { headers: API_HEADERS });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const rows = await response.json();
      setArtifacts(rows.map(mapArtifact));
      return rows.length as number;
    } catch (err) {
      setLogs(prev => [...prev, `[ERROR] Could not load the artifact store: ${(err as Error).message}`]);
      return null;
    }
  }, []);

  useEffect(() => {
    loadArtifacts().then(count => {
      if (count !== null) {
        setLogs(prev => [...prev, `Durable artifact store connected (Neon Postgres): ${count} rows.`]);
      }
    });
  }, [loadArtifacts]);

  // Shared handling for a RunResult from POST /runs or POST /runs/{id}/resume.
  const processRunResult = async (data: any) => {
    const reasoningLog: string[] = data.reasoning_log || [];
    reasoningLog.forEach((logLine: string, index: number) => {
      setTimeout(() => {
        setLogs(prev => [...prev, `[Agent] ${logLine}`]);
      }, index * 400);
    });

    if (data.status === 'awaiting_review' && data.review) {
      setPendingReview({ runId: data.run_id, ...data.review });
      setTimeout(() => {
        setLogs(prev => [...prev, "[System] Run paused: consolidated review awaiting your decision."]);
        setIsRunning(false);
      }, reasoningLog.length * 400);
    } else {
      setPendingReview(null);
      setTimeout(() => setIsRunning(false), reasoningLog.length * 400);
    }

    // Refresh from the store so status flips (approved/superseded) show too.
    await loadArtifacts();
    const created = [...(data.artifacts_created || []), ...(data.artifacts_updated || [])];
    if (created.length > 0) {
      setSelectedArtifact(mapArtifact(created[created.length - 1]));
    }
  };

  const triggerAgentLoop = async () => {
    if (!prompt.trim()) return;

    setIsRunning(true);
    setLogs(prev => [...prev, `[USER_REQUEST]: ${prompt}`, "Initializing planning loop..."]);

    try {
      // v0 request/response shape: natural-language request in; run result out
      // (artifacts created/updated + the plan and reasoning that produced them).
      const response = await fetch(`${API_BASE}/api/v1/runs`, {
        method: 'POST',
        headers: API_HEADERS,
        body: JSON.stringify({ request: prompt, llm_provider: llmProvider }),
      });

      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }

      await processRunResult(await response.json());
    } catch (err) {
      console.error(err);
      setLogs(prev => [...prev, `[ERROR] Run failed: ${(err as Error).message}`]);
      setIsRunning(false);
    }
  };

  const resolveReview = async (decision: 'approve' | 'reject') => {
    if (!pendingReview) return;
    setIsRunning(true);
    setLogs(prev => [...prev, `[USER_DECISION]: ${decision} the staged change (run ${pendingReview.runId})`]);
    try {
      const response = await fetch(`${API_BASE}/api/v1/runs/${pendingReview.runId}/resume`, {
        method: 'POST',
        headers: API_HEADERS,
        body: JSON.stringify({ decision }),
      });
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }
      setPendingReview(null);
      await processRunResult(await response.json());
    } catch (err) {
      console.error(err);
      setLogs(prev => [...prev, `[ERROR] Resume failed: ${(err as Error).message}`]);
      setIsRunning(false);
    }
  };

  // Display label for any artifact type. Content shape varies by type
  // (persona/flow/IA have `name`, story sets have `feature`, the legacy
  // mock story has `story`) — never assume a field exists, a missing one
  // must not crash the whole tree.
  const artifactLabel = (art: Artifact): string => {
    const c: any = art.content || {};
    if (typeof c.name === 'string' && c.name) return c.name;
    if (typeof c.feature === 'string' && c.feature) return c.feature;
    if (typeof c.story === 'string' && c.story) return c.story.substring(0, 30) + '...';
    return art.type.replace(/_/g, ' ');
  };

  const approveArtifact = async (id: string) => {
    try {
      // The transactional approval action (§5.2.2) — the store flips the
      // previous approved version to superseded in the same transaction.
      const response = await fetch(`${API_BASE}/api/v1/artifacts/${id}/approve`, {
        method: 'POST',
        headers: API_HEADERS,
      });
      if (!response.ok) {
        const detail = await response.json().catch(() => null);
        throw new Error(detail?.detail || `HTTP ${response.status}`);
      }
      const approved = mapArtifact(await response.json());
      setSelectedArtifact(approved);
      await loadArtifacts();
      setLogs(prev => [...prev, `[System] Artifact ${id} approved (previous version superseded).`]);
    } catch (err) {
      setLogs(prev => [...prev, `[ERROR] Approval failed: ${(err as Error).message}`]);
    }
  };

  return (
    <div className="app-container">
      {/* Sidebar Panel */}
      <aside className="sidebar">
        <div>
          <div className="brand-section">
            <div className="logo-icon">T</div>
            <span className="logo-text">TyxFlow</span>
          </div>
          <nav className="nav-links">
            <button 
              className={`nav-item ${activeTab === 'dashboard' ? 'active' : ''}`}
              onClick={() => setActiveTab('dashboard')}
            >
              <Activity size={18} />
              Dashboard
            </button>
            <button 
              className={`nav-item ${activeTab === 'artifacts' ? 'active' : ''}`}
              onClick={() => setActiveTab('artifacts')}
            >
              <Layers size={18} />
              Artifact Store
            </button>
          </nav>
        </div>
        <div style={{ color: 'var(--text-muted)', fontSize: '0.8rem' }}>
          <div>Memory: Neon Postgres</div>
          <div>Analytics: Langfuse</div>
          <div style={{ marginTop: '0.25rem' }}>v0.1.0-alpha</div>
        </div>
      </aside>

      {/* Main Workspace Panel */}
      <main className="main-content">
        <header className="header-row">
          <div className="header-title">
            <h1>UX Core Loop Workspace</h1>
            <p>Durable planning agent orchestration & artifact generation system</p>
          </div>
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <span className="status-badge approved" style={{ display: 'inline-flex', alignItems: 'center', gap: '0.25rem' }}>
              <Database size={12} /> Neon Postgres
            </span>
          </div>
        </header>

        {activeTab === 'dashboard' ? (
          <div className="dashboard-grid">
            {/* Left Column: Loop Controller & Logs */}
            <div className="col-left">
              <section className="section-box glass">
                <h2 className="section-title">
                  <Terminal size={18} className="text-purple" /> Agent Loop Controller
                </h2>
                <div className="terminal-container">
                  <div className="terminal-input-row">
                    <input 
                      type="text" 
                      className="terminal-input"
                      placeholder="e.g. Scaffold enterprise dashboard for compliance auditors..."
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && triggerAgentLoop()}
                      disabled={isRunning}
                    />
                    <select
                      className="provider-select"
                      value={llmProvider}
                      onChange={(e) => setLlmProvider(e.target.value)}
                      disabled={isRunning}
                      title="LLM provider for this run"
                    >
                      <option value="groq">Groq</option>
                      <option value="openrouter">OpenRouter</option>
                      <option value="anthropic">Claude</option>
                    </select>
                    <button
                      className="action-btn"
                      onClick={triggerAgentLoop}
                      disabled={isRunning || !prompt.trim()}
                    >
                      {isRunning ? <RefreshCw size={16} className="animate-spin" /> : <Play size={16} />}
                      Run Loop
                    </button>
                  </div>
                  <div className="terminal-body">
                    {logs.map((log, index) => (
                      <div 
                        key={index} 
                        className={`terminal-line ${
                          log.startsWith('[USER_REQUEST]') ? 'result' : 
                          log.startsWith('[Agent]') ? 'action' : 'system'
                        }`}
                      >
                        {log}
                      </div>
                    ))}
                  </div>
                </div>
              </section>

              <section className="section-box glass">
                <h2 className="section-title">
                  <Layers size={18} /> Dynamic Artifact Store
                </h2>
                <div className="artifact-list">
                  {artifacts.map(art => (
                    <div 
                      key={art.id} 
                      className={`artifact-card glass-interactive ${selectedArtifact?.id === art.id ? 'pulse-glow' : ''}`}
                      onClick={() => setSelectedArtifact(art)}
                    >
                      <div className="artifact-info">
                        <div className="artifact-name" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                          {art.type === 'persona' ? <User size={16} /> : <FileText size={16} />}
                          {artifactLabel(art)}
                        </div>
                        <div className="artifact-meta">
                          <span>ID: {art.id}</span>
                          <span>Version: {art.version}</span>
                        </div>
                      </div>
                      <span className={`status-badge ${art.status}`}>
                        {art.status}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            </div>

            {/* Right Column: Consolidated Review (when paused) + Artifact Details */}
            <div className="col-right">
              {pendingReview && (
                <section className="section-box glass" style={{ marginBottom: '1rem', border: '1px solid var(--accent, #a78bfa)' }}>
                  <h2 className="section-title">
                    <GitBranch size={18} className="text-purple" /> Consolidated Review — Run Paused
                  </h2>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem', fontSize: '0.9rem' }}>
                    <div>
                      <strong>Change:</strong> {pendingReview.change_description}
                    </div>
                    <div style={{ color: 'var(--text-secondary)' }}>{pendingReview.review_note}</div>
                    {pendingReview.diff?.removed_nodes?.length > 0 && (
                      <div>
                        <strong>Removed screens/steps:</strong>{' '}
                        {pendingReview.diff.removed_nodes.join(', ')}
                      </div>
                    )}
                    {pendingReview.needs_review.length > 0 && (
                      <div>
                        <strong>Needs your call ({pendingReview.needs_review.length}):</strong>
                        <ul style={{ margin: '0.25rem 0 0 1.25rem', display: 'flex', flexDirection: 'column', gap: '0.35rem' }}>
                          {pendingReview.needs_review.map((item: any) => (
                            <li key={item.row_id}>
                              <code>{item.type}</code> ({item.relation}) — {item.review_reason}
                              {item.orphaned_cases?.length > 0 && (
                                <ul style={{ margin: '0.15rem 0 0 1.25rem', color: 'var(--text-secondary)' }}>
                                  {item.orphaned_cases.map((c: any) => (
                                    <li key={c.case_id}>
                                      {c.case_id} "{c.title}" → orphaned nodes: {c.orphaned_nodes.join(', ')}
                                    </li>
                                  ))}
                                </ul>
                              )}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    <div>
                      <strong>Auto-updates ({pendingReview.auto_resolved.length}):</strong>{' '}
                      <span style={{ color: 'var(--text-secondary)' }}>
                        {pendingReview.auto_resolved.map((a: any) => a.type).join(', ') || 'none'}
                      </span>
                    </div>
                    <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.25rem' }}>
                      <button className="action-btn" disabled={isRunning} onClick={() => resolveReview('approve')}>
                        <Check size={14} /> Approve Change
                      </button>
                      <button
                        className="action-btn"
                        style={{ background: 'transparent', border: '1px solid var(--text-muted)' }}
                        disabled={isRunning}
                        onClick={() => resolveReview('reject')}
                      >
                        <X size={14} /> Reject
                      </button>
                    </div>
                  </div>
                </section>
              )}
              <section className="section-box glass" style={{ height: '100%' }}>
                <h2 className="section-title">
                  <Database size={18} /> Active Memory Viewer
                </h2>
                {selectedArtifact ? (
                  <div className="details-panel">
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <h3>{artifactLabel(selectedArtifact)}</h3>
                      {selectedArtifact.status === 'draft' && (
                        <button 
                          className="action-btn"
                          style={{ padding: '0.4rem 0.8rem', fontSize: '0.85rem' }}
                          onClick={() => approveArtifact(selectedArtifact.id)}
                        >
                          <Check size={14} /> Approve Draft
                        </button>
                      )}
                    </div>

                    <div className="reasoning-trail">
                      <strong>Why-Trail Reasoning:</strong>
                      <p style={{ marginTop: '0.25rem' }}>{selectedArtifact.reasoning}</p>
                    </div>

                    <div style={{ fontSize: '0.9rem', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                      <div><strong>Type:</strong> <span style={{ textTransform: 'capitalize' }}>{selectedArtifact.type}</span></div>
                      <div><strong>Created By Tool:</strong> <code>{selectedArtifact.created_by_tool}</code></div>
                      <div><strong>Depends On:</strong> {selectedArtifact.depends_on.length > 0 ? selectedArtifact.depends_on.join(', ') : 'None'}</div>
                    </div>

                    <div>
                      <strong>Payload Content:</strong>
                      <pre className="json-block">
                        {JSON.stringify(selectedArtifact.content, null, 2)}
                      </pre>
                    </div>
                  </div>
                ) : (
                  <div style={{ color: 'var(--text-muted)', textAlign: 'center', marginTop: '4rem' }}>
                    Select an artifact from the store to inspect details.
                  </div>
                )}
              </section>
            </div>
          </div>
        ) : (
          <section className="section-box glass">
            <h2 className="section-title">Artifact Store Registry</h2>
            <p style={{ color: 'var(--text-secondary)', marginBottom: '1.5rem' }}>
              Durable audit records of all approved and draft UX components.
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
              {artifacts.map(art => (
                <div key={art.id} className="glass" style={{ padding: '1rem', borderRadius: 'var(--radius-sm)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <strong>{artifactLabel(art)}</strong>
                    <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', display: 'flex', gap: '1rem', marginTop: '0.25rem' }}>
                      <span>ID: {art.id}</span>
                      <span>Type: {art.type}</span>
                      <span>Version: {art.version}</span>
                      <span>Tool: {art.created_by_tool}</span>
                    </div>
                  </div>
                  <span className={`status-badge ${art.status}`}>{art.status}</span>
                </div>
              ))}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
