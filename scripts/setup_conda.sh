#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# Conforma — one-shot Conda setup (Linux).
#
#   bash scripts/setup_conda.sh            # backend + frontend + OCR models
#   SKIP_FRONTEND=1 bash scripts/setup_conda.sh
#   SKIP_OCR_MODELS=1 bash scripts/setup_conda.sh
#
# Creates the `conforma` env (python=3.11), installs CPU-only torch (for
# docling's layout model), the backend requirements, pre-downloads docling /
# RapidOCR model weights so runtime OCR is fully offline, installs the Next.js
# frontend dependencies, and checks that Ollama is reachable *locally*.
# -----------------------------------------------------------------------------
set -euo pipefail

ENV_NAME="${ENV_NAME:-conforma}"
PY_VERSION="3.11"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log()  { printf '\033[1;34m[setup]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn ]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

command -v conda >/dev/null 2>&1 || die "conda not found. Install Miniconda: https://docs.conda.io/en/latest/miniconda.html"

# Make `conda activate` usable inside a non-interactive script.
CONDA_BASE="$(conda info --base)"
# shellcheck disable=SC1091
source "${CONDA_BASE}/etc/profile.d/conda.sh"

# --- 1. Conda environment ------------------------------------------------------
if conda env list | awk '{print $1}' | grep -qx "${ENV_NAME}"; then
  log "Conda env '${ENV_NAME}' already exists — reusing it."
else
  log "Creating Conda env '${ENV_NAME}' (python=${PY_VERSION})…"
  conda create -y -n "${ENV_NAME}" "python=${PY_VERSION}" pip
fi
conda activate "${ENV_NAME}"
log "Python: $(python --version) at $(command -v python)"

python -m pip install --upgrade pip wheel setuptools

# --- 2. CPU-only torch (docling layout model) ------------------------------------
if python -c "import torch" >/dev/null 2>&1; then
  log "torch already installed ($(python -c 'import torch; print(torch.__version__)'))."
else
  log "Installing CPU-only torch/torchvision (avoids multi-GB CUDA wheels)…"
  python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
fi

# --- 3. Backend requirements ------------------------------------------------------
log "Installing backend requirements…"
python -m pip install -r "${ROOT_DIR}/backend/requirements.txt"

# RapidOCR pulls the GUI build of OpenCV; both wheels ship the same `cv2`
# package, so keep exactly one (headless) to avoid a broken import.
if python -m pip show opencv-python >/dev/null 2>&1; then
  log "Replacing opencv-python with opencv-python-headless…"
  python -m pip uninstall -y opencv-python
  python -m pip install --force-reinstall --no-deps "opencv-python-headless>=4.10"
fi
python -c "import cv2, fitz, pikepdf, rapidfuzz, json_logic, docling; print('backend imports OK — cv2', cv2.__version__)"

# --- 4. Offline OCR / layout models ----------------------------------------------------
if [[ "${SKIP_OCR_MODELS:-0}" != "1" ]]; then
  log "Pre-downloading docling layout + RapidOCR weights (one-time, model files only)…"
  OCR_LANG="$(grep -E '^OCR_LANG=' "${ROOT_DIR}/.env" 2>/dev/null | cut -d= -f2- || true)"
  OCR_LANG="${OCR_LANG:-fr}"
  if HF_HUB_OFFLINE=0 docling-tools models download layout rapidocr \
       --rapidocr-backend-lang "onnxruntime:${OCR_LANG}" -o "${HOME}/.cache/docling/models"; then
    log "docling layout + RapidOCR (${OCR_LANG}) weights cached in ~/.cache/docling/models"
  else
    warn "Could not pre-download docling models now; re-run this script before processing scanned documents."
  fi
fi

# --- 5. Node.js + frontend -------------------------------------------------------------
if [[ "${SKIP_FRONTEND:-0}" != "1" ]]; then
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
  if [[ "${NODE_MAJOR}" -lt 18 ]]; then
    log "Node.js >= 18 not found — installing nodejs 22 from conda-forge into '${ENV_NAME}'…"
    conda install -y -c conda-forge "nodejs=22"
  fi
  log "Node: $(node --version)  npm: $(npm --version)"
  if [[ -f "${ROOT_DIR}/frontend/package.json" ]]; then
    log "Installing frontend dependencies…"
    (cd "${ROOT_DIR}/frontend" && npm install --no-fund --no-audit)
  else
    warn "frontend/package.json not found — skipping npm install."
  fi
fi

# --- 6. .env ------------------------------------------------------------------------------
if [[ ! -f "${ROOT_DIR}/.env" ]]; then
  cp "${ROOT_DIR}/.env.example" "${ROOT_DIR}/.env"
  chmod 600 "${ROOT_DIR}/.env"
  SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
  sed -i "s/^RECEIPT_SIGNING_KEY=.*/RECEIPT_SIGNING_KEY=${SECRET}/" "${ROOT_DIR}/.env"
  log "Created .env from .env.example (with a fresh RECEIPT_SIGNING_KEY)."
fi
# The frontend only needs the API base URL — never copy backend secrets into it.
API_BASE="$(grep -E '^NEXT_PUBLIC_API_BASE=' "${ROOT_DIR}/.env" | cut -d= -f2- || true)"
printf 'NEXT_PUBLIC_API_BASE=%s\n' "${API_BASE:-http://localhost:8000}" > "${ROOT_DIR}/frontend/.env.local"

# --- 7. Local Ollama check -------------------------------------------------------------------
OLLAMA_URL="$(grep -E '^OLLAMA_BASE_URL=' "${ROOT_DIR}/.env" | cut -d= -f2- || echo http://localhost:11434)"
OLLAMA_MODEL="$(grep -E '^OLLAMA_MODEL=' "${ROOT_DIR}/.env" | cut -d= -f2- || echo qwen3-vl-2b-nothink)"
if curl -fsS "${OLLAMA_URL}/api/version" >/dev/null 2>&1; then
  log "Ollama reachable at ${OLLAMA_URL} (version $(curl -fsS "${OLLAMA_URL}/api/version" | python -c 'import sys,json; print(json.load(sys.stdin)["version"])'))."
  bash "${ROOT_DIR}/scripts/ensure_model.sh" "${OLLAMA_MODEL}"
  if ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -Eq '(:|-)cloud$'; then
    warn "Cloud-backed Ollama models are installed; the backend refuses to use them (zero egress)."
  fi
else
  warn "Ollama is not reachable at ${OLLAMA_URL}. Start it with:  ollama serve"
fi

log "Done. Next:  conda activate ${ENV_NAME} && ./scripts/start.sh"
