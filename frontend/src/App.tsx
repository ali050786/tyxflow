import { useState } from 'react';
import { 
  Terminal, 
  Play, 
  Check, 
  Layers, 
  Database, 
  RefreshCw, 
  User, 
  FileText,
  Activity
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

// Initial mock artifacts to present a realistic design state out-of-the-box
const INITIAL_ARTIFACTS: Artifact[] = [
  {
    id: "art_persona_user_01",
    type: "persona",
    version: 2,
    status: "approved",
    depends_on: [],
    created_by_tool: "generate_persona",
    reasoning: "Updated demographics and behaviors based on Q3 regulatory updates and user interviews.",
    content: {
      name: "Marcus Vance",
      role: "Compliance Officer",
      demographics: { age: 47, tech_savviness: "Medium" },
      goals: ["Perform rapid audit checks without navigating multiple tabs", "Ensure 100% adherence to FINRA guidelines"],
      frustrations: ["Session timeouts while filling audit reports", "Lack of keyboard shortcuts for fast workflows"]
    }
  },
  {
    id: "art_story_compliance_02",
    type: "user_story",
    version: 1,
    status: "draft",
    depends_on: ["art_persona_user_01"],
    created_by_tool: "generate_user_stories",
    reasoning: "Generated to cover high-priority compliance audit flows from Marcus's goals.",
    content: {
      story: "As a Compliance Officer, I want to approve reports in a batch, so that I don't lose time clicking each item.",
      acceptance_criteria: [
        "Given 10 pending reports, when selecting batch mode, then multi-select checkboxes are visible.",
        "When click 'Approve All Selected', a summary confirmation modal displays total counts."
      ]
    }
  }
];

export default function App() {
  const [prompt, setPrompt] = useState('');
  const [llmProvider, setLlmProvider] = useState('groq');
  const [isRunning, setIsRunning] = useState(false);
  const [logs, setLogs] = useState<string[]>([
    "System status: Ready.",
    "Durable artifact store connected (Neon Postgres).",
  ]);
  const [artifacts, setArtifacts] = useState<Artifact[]>(INITIAL_ARTIFACTS);
  const [selectedArtifact, setSelectedArtifact] = useState<Artifact | null>(INITIAL_ARTIFACTS[0]);
  const [activeTab, setActiveTab] = useState('dashboard');

  const triggerAgentLoop = async () => {
    if (!prompt.trim()) return;
    
    setIsRunning(true);
    setLogs(prev => [...prev, `[USER_REQUEST]: ${prompt}`, "Initializing planning loop..."]);
    
    try {
      // v0 request/response shape: natural-language request in; run result out
      // (artifacts created/updated + the plan and reasoning that produced them).
      const response = await fetch(`${import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000'}/api/v1/runs`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${import.meta.env.VITE_API_BEARER_TOKEN || ''}`,
        },
        body: JSON.stringify({ request: prompt, llm_provider: llmProvider }),
      });

      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }

      const data = await response.json();

      const reasoningLog: string[] = data.reasoning_log || [];
      reasoningLog.forEach((logLine: string, index: number) => {
        setTimeout(() => {
          setLogs(prev => [...prev, `[Agent] ${logLine}`]);
        }, index * 400);
      });

      const created = [...(data.artifacts_created || []), ...(data.artifacts_updated || [])];
      if (created.length > 0) {
        const mapped: Artifact[] = created.map((art: any) => ({
          id: art.row_id,
          type: art.type,
          version: art.version,
          status: art.status,
          depends_on: (art.depends_on || []).map((d: any) => `${d.lineage_id}@v${d.version}`),
          created_by_tool: art.created_by?.actor_id ?? 'unknown',
          reasoning: art.reasoning,
          content: art.content,
        }));
        setTimeout(() => {
          setArtifacts(prev => {
            const updated = [...prev];
            mapped.forEach((newArt) => {
              if (!updated.some(item => item.id === newArt.id)) {
                updated.unshift(newArt);
              }
            });
            return updated;
          });
          setSelectedArtifact(mapped[0]);
          setLogs(prev => [...prev, "Memory updated. Output generated successfully."]);
          setIsRunning(false);
        }, reasoningLog.length * 400);
      } else {
        setTimeout(() => {
          setIsRunning(false);
        }, 1000);
      }
      
    } catch (err) {
      console.error(err);
      setLogs(prev => [...prev, `[ERROR] Failed to connect to FastAPI backend: ${(err as Error).message}`, "Operating in fallback simulation mode..."]);
      
      // Simulated fallback mode when API server is not running
      setTimeout(() => {
        setLogs(prev => [...prev, "[Agent] Planner node activated.", "[Agent] Generating plan for request: " + prompt]);
      }, 500);
      
      setTimeout(() => {
        setLogs(prev => [...prev, "[Agent] Plan generated: [{'tool': 'generate_persona', 'args': {'project_description': ...}}]", "[Agent] Executing step 1: generate_persona"]);
      }, 1500);
      
      setTimeout(() => {
        const fallbackId = `art_persona_fallback_${Math.random().toString(36).substr(2, 9)}`;
        const fallbackArtifact: Artifact = {
          id: fallbackId,
          type: "persona",
          version: 1,
          status: "draft",
          depends_on: [],
          created_by_tool: "generate_persona",
          reasoning: `Simulated fallback generation for task: "${prompt}"`,
          content: {
            name: "Devon Lane",
            role: "Enterprise IT Lead",
            demographics: { age: 41, tech_savviness: "Expert" },
            goals: ["Streamline developer onboarding for external APIs", "Enforce strict security/access controls"],
            frustrations: ["Scattered API key documentation", "No self-service portal for developers"]
          }
        };
        
        setArtifacts(prev => [fallbackArtifact, ...prev]);
        setSelectedArtifact(fallbackArtifact);
        setLogs(prev => [...prev, `[Agent] Successfully generated artifact: ${fallbackId}`, "Memory updated. Loop terminated."]);
        setIsRunning(false);
      }, 3000);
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

  const approveArtifact = (id: string) => {
    setArtifacts(prev => prev.map(art => {
      if (art.id === id) {
        const updated = { ...art, status: 'approved' };
        if (selectedArtifact?.id === id) {
          setSelectedArtifact(updated);
        }
        return updated;
      }
      return art;
    }));
    setLogs(prev => [...prev, `[System] Artifact ${id} approved.`]);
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

            {/* Right Column: Artifact Details Panel */}
            <div className="col-right">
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
