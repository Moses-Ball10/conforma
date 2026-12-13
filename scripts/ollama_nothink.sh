#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Create a "no-think" alias for thinking-variant qwen3-vl tags (local, no download).
#
#   bash scripts/ollama_nothink.sh qwen3-vl:2b      # -> qwen3-vl-2b-nothink
#
# Some Ollama builds ship `qwen3-vl:<size>` as the *Thinking* variant
# (RENDERER qwen3-vl-thinking). Its template always opens a <think> block and
# Ollama only applies the JSON grammar after thinking ends, so `think=false` is
# ignored and every structured extraction burns ~2-3k hidden reasoning tokens
# (6+ minutes on CPU). Re-registering the same weights with the instruct
# renderer/parser makes the grammar apply from the first token: same model
# file, ~6x faster, JSON-only output. The alias shares the existing blob.
# -----------------------------------------------------------------------------
set -euo pipefail

BASE="${1:?usage: $0 <ollama-model-tag>}"
OLLAMA_URL="${OLLAMA_BASE_URL:-http://localhost:11434}"
ALIAS="$(printf '%s' "${BASE}" | tr ':' '-' )-nothink"

RENDERER="$(ollama show "${BASE}" --modelfile 2>/dev/null | awk '/^RENDERER/{print $2}')"
if [[ "${RENDERER}" != *thinking* ]]; then
  echo "${BASE} is not a thinking-only variant (renderer: ${RENDERER:-template}); use it directly."
  exit 0
fi

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
cat > "${TMP}/Modelfile" <<EOF
FROM ${BASE}
RENDERER ${RENDERER/thinking/instruct}
PARSER ${RENDERER/thinking/instruct}
PARAMETER temperature 0
EOF
ollama create "${ALIAS}" -f "${TMP}/Modelfile" >/dev/null
CAPS="$(curl -fsS "${OLLAMA_URL}/api/show" -d "{\"model\":\"${ALIAS}\"}" | python -c 'import sys,json; print(",".join(json.load(sys.stdin).get("capabilities", [])))')"
echo "Created ${ALIAS} (capabilities: ${CAPS}). Set in .env:  OLLAMA_MODEL=${ALIAS}"
