#!/usr/bin/env bash
# GRIDMIND cross-platform stop script (Linux / macOS).
# Stops the Docker Compose stack and/or the native local stack PID.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  if [[ -n "$(docker compose ps -q 2>/dev/null || true)" ]]; then
    echo "Stopping GRIDMIND Docker Compose stack..."
    docker compose down
  fi
fi

PID_FILE="$ROOT_DIR/data/runtime/gridmind_stack.pid"
if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    echo "Stopping native GRIDMIND stack (PID $PID)..."
    kill -TERM "$PID" 2>/dev/null || true
    for _ in {1..20}; do
      if ! kill -0 "$PID" 2>/dev/null; then
        break
      fi
      sleep 0.25
    done
    if kill -0 "$PID" 2>/dev/null; then
      kill -KILL "$PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE"
fi

echo "GRIDMIND stack stopped."
