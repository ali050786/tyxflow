# TyxFlow — Enterprise UX Agentic System

TyxFlow is an AI system that helps design and maintain enterprise UX (screens, flows, personas, information architecture, design systems) as a living, versioned body of work.

Reference documents: [technical document](documents/tyxflow-technical-document.md) (what and on what stack) and [roadmap](documents/tyxflow-roadmap.md) (in what order).

## Repository Structure

```text
tyxflow/
├── backend/            # FastAPI + LangGraph Python server
│   ├── app/
│   │   ├── api/        # v0 request/response contract (RunRequest → RunResult)
│   │   ├── agents/     # Planning loop (Phase 1 replaces the mock scaffold)
│   │   ├── core/       # Config, bearer-token security
│   │   ├── db/         # Artifact store: schema contract, migrate/seed/verify
│   │   └── tools/      # UX tools (generate_persona, ...)
│   ├── requirements.txt
│   └── .env.example
├── frontend/           # React + Vite client (chat left / artifact workspace right)
├── deploy/             # Droplet runbook: Nginx + HTTPS, systemd, rate limiting
└── documents/          # Architecture and roadmap reference documents
```

## Getting Started

### Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in: API_BEARER_TOKEN, DATABASE_URL (Neon), LLM keys
```

Set up the artifact store (Neon Postgres — the single store for everything persistent):

```bash
python -m app.db.migrate        # schema contract per Technical Document §5
python -m app.db.seed           # synthetic two-brand design system fixture
python -m app.db.verify_phase0  # Phase 0 exit criteria (17 checks, rolls back)
```

Run the server:

```bash
uvicorn app.main:app --reload
```

Every endpoint except `/health` requires `Authorization: Bearer $API_BEARER_TOKEN`.

### Frontend

```bash
cd frontend
npm install
cp .env.example .env   # VITE_BACKEND_URL + VITE_API_BEARER_TOKEN
npm run dev
```

## Deployment

Web-first: frontend on Vercel/Netlify, backend on the DigitalOcean droplet behind
Nginx + HTTPS with rate limiting. Full runbook: [deploy/README.md](deploy/README.md).

## Security

- No secrets in the repository, ever — env vars only; `.env` is gitignored.
- Static bearer token on the public API even in solo v1.
- Rate limiting at both Nginx and app (slowapi) layers.
- Stored artifact content is treated as data, never as instructions, when injected into prompts.
