#!/usr/bin/env bash
# Linux/macOS equivalent of start_all.ps1.
# Starts app.py, worker.py and ingest_worker.py in the background and writes
# their console output to logs/*.console.log. Run AFTER the infrastructure is up:
#   docker compose up -d
#   chroma run --path chroma_data --port 8000
# Stop everything with:  kill $(cat .pids)
set -e
cd "$(dirname "$0")"
source venv/bin/activate
mkdir -p logs

if ! curl -sf http://localhost:8000/api/v2/heartbeat >/dev/null; then
  echo "WARNING: ChromaDB is not reachable on localhost:8000 - start it first:"
  echo "  chroma run --path chroma_data --port 8000"
fi

: > .pids
for proc in app worker ingest_worker; do
  python "$proc.py" > "logs/$proc.console.log" 2>&1 &
  echo $! >> .pids
  echo "started $proc.py (pid $!) -> logs/$proc.console.log"
  sleep 2
done
echo "Open http://127.0.0.1:5000  |  stop with: kill \$(cat .pids)"
