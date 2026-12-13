#!/usr/bin/env bash
# Make sure the local vision model exists in Ollama (downloads ~1.9 GB the first time).
#
#   bash scripts/ensure_model.sh qwen3-vl-2b-nothink
#
# "<name>-nothink" aliases are built from the Ollama tag they point to
# (qwen3-vl-2b-nothink -> qwen3-vl:2b) with scripts/ollama_nothink.sh.
set -euo pipefail
MODEL="${1:-qwen3-vl-2b-nothink}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -Eqx "${MODEL}(:latest)?"; then
  echo "model ${MODEL} is ready"
  exit 0
fi
if [[ "${MODEL}" == *-nothink ]]; then
  stem="${MODEL%-nothink}"                 # qwen3-vl-2b
  base="${stem%-*}:${stem##*-}"            # qwen3-vl:2b
  echo "pulling ${base} (once, ~1.9 GB)…"
  ollama pull "${base}"
  bash "${ROOT}/scripts/ollama_nothink.sh" "${base}"
else
  echo "pulling ${MODEL}…"
  ollama pull "${MODEL}"
fi
