#!/usr/bin/env bash
# Start the SEHG-Core PhD Live HIL Runtime & Multi-Agent Telemetry Observatory
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

HOST="${1:-127.0.0.1}"
PORT="${2:-8765}"
VENV_PY="$REPO_ROOT/.venv/bin/python"

if [[ ! -x "$VENV_PY" ]]; then
  echo "ERROR: Virtual environment not found at $VENV_PY. Run ./reproduce_benchmark.sh first." >&2
  exit 1
fi

echo "Starting SEHG-Core Runtime & Telemetry Observatory at http://${HOST}:${PORT} ..."
exec "$VENV_PY" ui/live_dashboard.py --host "$HOST" --port "$PORT"
