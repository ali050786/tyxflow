#!/usr/bin/env bash
# TyxFlow local dev — runs backend (uvicorn :8000) and frontend (vite :5173)
# together, streaming both logs here with [backend]/[frontend] prefixes and
# also writing them to logs/backend.log and logs/frontend.log.
#
#   ./dev.sh            both servers
#   ./dev.sh backend    backend only
#   ./dev.sh frontend   frontend only
#
# Ctrl+C stops everything.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p logs

what="${1:-all}"
trap 'kill 0 2>/dev/null' EXIT INT TERM

# Stale servers from a previous run make uvicorn fail to bind and push vite
# to :5174 (which breaks CORS). Free every dev port before starting.
free_port() {
  local pids
  pids=$(lsof -ti "tcp:$1" 2>/dev/null || true)
  if [[ -n "$pids" ]]; then
    echo "freeing port $1 (killing pid(s): ${pids//$'\n'/ })"
    kill $pids 2>/dev/null || true
    sleep 1
    pids=$(lsof -ti "tcp:$1" 2>/dev/null || true)
    if [[ -n "$pids" ]]; then
      kill -9 $pids 2>/dev/null || true
    fi
  fi
  return 0
}
if [[ "$what" == "all" || "$what" == "backend" ]]; then free_port 8000; fi
if [[ "$what" == "all" || "$what" == "frontend" ]]; then free_port 5173; free_port 5174; fi

if [[ "$what" == "all" || "$what" == "backend" ]]; then
  (
    cd backend
    exec venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level info
  ) 2>&1 | tee logs/backend.log | sed -e 's/^/[backend]  /' &
fi

if [[ "$what" == "all" || "$what" == "frontend" ]]; then
  (
    cd frontend
    exec npm run dev
  ) 2>&1 | tee logs/frontend.log | sed -e 's/^/[frontend] /' &
fi

echo "backend  → http://127.0.0.1:8000  (health: /health)"
echo "frontend → http://localhost:5173"
echo "logs     → logs/backend.log, logs/frontend.log (Ctrl+C stops everything)"
wait
