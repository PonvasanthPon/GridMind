#!/usr/bin/env bash
# GRIDMIND cross-platform launcher (Linux / macOS).
# Prefers Docker Compose when available; falls back to the native .venv stack.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

FORCE_LOCAL=0
ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--local" ]]; then
    FORCE_LOCAL=1
  else
    ARGS+=("$arg")
  fi
done

if [[ "$FORCE_LOCAL" -eq 0 ]] \
  && command -v docker >/dev/null 2>&1 \
  && docker compose version >/dev/null 2>&1; then
  echo "Starting GRIDMIND container stack with Docker Compose (mosquitto + edge-api + dashboard)..."
  docker compose up -d --build
  echo "GRIDMIND Dashboard: http://localhost:8501"
  echo "GRIDMIND API docs:  http://localhost:8000/docs"
  echo "Stop with: launcher/stop.sh"
  exit 0
fi

if [[ ! -x "$ROOT_DIR/.venv/bin/python" ]]; then
  echo "GRIDMIND native launcher requires the project virtual environment at .venv/bin/python." >&2
  echo "Create it with: python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi

mkdir -p "$ROOT_DIR/data/runtime"
PID_FILE="$ROOT_DIR/data/runtime/gridmind_stack.pid"
export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

echo "Starting GRIDMIND native local stack (FastAPI gateway + Streamlit console)..."
echo "GRIDMIND Dashboard: http://localhost:8501"
echo "GRIDMIND API docs:  http://localhost:8000/docs"
echo "Stop with: launcher/stop.sh"
if [[ "${ARGS[*]:-}" != *"--dry-run"* ]]; then
  echo "$$" > "$PID_FILE"
fi
exec "$ROOT_DIR/.venv/bin/python" scripts/run_local_stack.py "${ARGS[@]}"
