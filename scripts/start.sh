#!/usr/bin/env bash
# Start Conforma on this machine: PostgreSQL + Redis (Docker), the local model,
# the API, the pipeline worker and the web app.
#
#   conda activate conforma        # env created by scripts/setup_conda.sh
#   ./scripts/start.sh             # then open http://localhost:3000
#   ./scripts/stop.sh
#
# Each process runs in its own process group; its id is kept in storage/run/
# so stop.sh stops exactly what this script started.  Logs: storage/run/*.log
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${ROOT}/storage/run"
mkdir -p "${RUN}"
cd "${ROOT}"

python -c "import fastapi, celery, docling" 2>/dev/null || {
  echo "Python dependencies not found. Run: bash scripts/setup_conda.sh && conda activate conforma"; exit 1; }
command -v ollama >/dev/null || { echo "Ollama is not installed: https://ollama.com/download"; exit 1; }
[ -f .env ] || { echo "No .env yet: run bash scripts/setup_conda.sh (it creates one)"; exit 1; }

echo "1/4 database and broker (127.0.0.1 only)"
docker compose up -d --wait >/dev/null

echo "2/4 local vision model"
curl -fsS http://localhost:11434/api/version >/dev/null 2>&1 || { echo "Ollama is not running: ollama serve"; exit 1; }
bash scripts/ensure_model.sh "$(grep -E '^OLLAMA_MODEL=' .env | cut -d= -f2- || echo qwen3-vl-2b-nothink)"

launch() {  # name dir port command...
  local name="$1" dir="$2" port="$3"; shift 3
  if [ -f "${RUN}/${name}.pid" ] && kill -0 "$(cat "${RUN}/${name}.pid")" 2>/dev/null; then
    echo "    ${name} already running"; return
  fi
  if [ -n "${port}" ] && ss -ltn 2>/dev/null | grep -q "127.0.0.1:${port} "; then
    echo "    ${name}: port ${port} is used by another program; stop it first"; return
  fi
  (cd "${ROOT}/${dir}" && setsid nohup "$@" >"${RUN}/${name}.log" 2>&1 < /dev/null & echo $! >"${RUN}/${name}.pid")
  echo "    ${name} started (log: storage/run/${name}.log)"
}

echo "3/4 API and pipeline worker"
launch api backend 8000 uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
launch worker backend "" celery -A app.worker worker --loglevel=INFO --concurrency=1 --pool=solo -B
echo "4/4 web app"
launch web frontend 3000 npm run dev

for _ in $(seq 1 60); do
  curl -fsS http://localhost:8000/api/health >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS http://localhost:8000/api/health >/dev/null 2>&1 && echo "Ready: http://localhost:3000" \
  || echo "API not answering yet; see storage/run/api.log"
