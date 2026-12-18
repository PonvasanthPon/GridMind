#!/usr/bin/env bash
# GRIDMIND Desktop launcher (Linux / macOS) — native Qt 6 workstation.
# Launches the in-process PySide6 + PyQtGraph desktop application; no browser,
# no Electron, no mandatory localhost server.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

DRY_RUN=0
FORWARD_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --dry-run)
      DRY_RUN=1
      ;;
    *)
      FORWARD_ARGS+=("$arg")
      ;;
  esac
done

if [[ ! -x "$ROOT_DIR/.venv/bin/python" ]]; then
  echo "GRIDMIND Desktop requires the project virtual environment at .venv/bin/python." >&2
  echo "Create it with: python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi

export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "GRIDMIND Desktop v4.0.0 — native Qt 6 (PySide6 + PyQtGraph) workstation"
  echo "Command: $ROOT_DIR/.venv/bin/python -m gridmind.desktop ${FORWARD_ARGS[*]:-}"
  echo "Feeder data: $ROOT_DIR/data/feeders"
  echo "ONNX models: $ROOT_DIR/data/models"
  echo "No browser, no Electron, no localhost server required."
  exit 0
fi

exec "$ROOT_DIR/.venv/bin/python" -m gridmind.desktop "${FORWARD_ARGS[@]}"
