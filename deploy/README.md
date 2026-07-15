# Droplet setup (Technical Document §7 & §9)

Target: DigitalOcean droplet `ubuntu-s-1vcpu-1gb-sgp1`. The droplet's only job
is the FastAPI + LangGraph backend; everything stateful (Neon, Langfuse) is a
managed free tier it talks to.

## One-time setup

```bash
# 1. Code + venv
sudo useradd -r -m -d /opt/tyxflow tyxflow
sudo -u tyxflow git clone <repo-url> /opt/tyxflow
cd /opt/tyxflow/backend
sudo -u tyxflow python3 -m venv venv
sudo -u tyxflow venv/bin/pip install -r requirements.txt

# 2. Secrets — env vars only, never in the repo (§9). If a key is ever
#    exposed, rotate it immediately; deleting the commit is not enough.
sudo -u tyxflow cp .env.example .env
sudo -u tyxflow chmod 600 .env
#    Fill in: API_BEARER_TOKEN (openssl rand -hex 32), DATABASE_URL (Neon),
#    OPENROUTER_API_KEY, GROQ_API_KEY, Langfuse keys, CORS_ORIGINS (deployed
#    frontend origin).

# 3. Database (idempotent)
sudo -u tyxflow venv/bin/python -m app.db.migrate
sudo -u tyxflow venv/bin/python -m app.db.seed
sudo -u tyxflow venv/bin/python -m app.db.verify_phase0

# 4. Service
sudo cp /opt/tyxflow/deploy/tyxflow-backend.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now tyxflow-backend

# 5. Nginx + HTTPS (before the frontend ever talks to it from a deployed origin)
sudo apt install -y nginx certbot python3-certbot-nginx
sudo cp /opt/tyxflow/deploy/nginx-tyxflow.conf /etc/nginx/sites-available/tyxflow
#    Edit server_name to the real domain, then:
sudo ln -s /etc/nginx/sites-available/tyxflow /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d api.<your-domain>
```

## Security posture (must all hold)

- Uvicorn binds `127.0.0.1` only; Nginx is the sole public entry point.
- Every non-`/health` request requires `Authorization: Bearer $API_BEARER_TOKEN`.
- Rate limiting at both layers: Nginx `limit_req` + slowapi inside the app.
- `.env` is mode 600, owned by the service user, and gitignored.

## Smoke test

```bash
curl https://api.<your-domain>/health
curl -X POST https://api.<your-domain>/api/v1/runs \
  -H "Authorization: Bearer $API_BEARER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"request": "Generate a persona for branch operations staff"}'
```
