#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

if [[ "${1:-}" == "--help" ]]; then
    printf 'Usage: ./start.sh [--analysis|--workers]\nStarts backend/viewer; --analysis also starts queued analysis. --workers starts only the analysis worker for an existing server.\n'
    printf 'Optional environment: UGDE_API_PORT=8000 UGDE_VIEWER_PORT=5173 UGDE_DATA_DIR=.data\n'
    exit 0
fi
analysis_mode=0
workers_only=0
if [[ "${1:-}" == "--analysis" ]]; then
    analysis_mode=1
elif [[ "${1:-}" == "--workers" ]]; then
    analysis_mode=1
    workers_only=1
elif [[ $# -ne 0 ]]; then
    printf 'Unknown argument. Use ./start.sh --help\n' >&2
    exit 1
fi
if [[ $# -gt 1 ]]; then
    printf 'Pass only one launcher option.\n' >&2
    exit 1
fi
if [[ ! -x .venv/bin/python || ! -f viewer/node_modules/vite/bin/vite.js ]]; then
    printf 'Dependencies are missing. Complete the Quick start installation in README.md first.\n' >&2
    exit 1
fi
if ! command -v node >/dev/null 2>&1; then
    printf 'Node.js is missing. Install Node.js 24, then run this launcher again.\n' >&2
    exit 1
fi

export UGDE_API_PORT="${UGDE_API_PORT:-8000}"
export UGDE_VIEWER_PORT="${UGDE_VIEWER_PORT:-5173}"
export UGDE_DATA_DIR="${UGDE_DATA_DIR:-$project_dir/.data}"

if [[ "$workers_only" == 1 ]]; then
    .venv/bin/python -m design_engine.adapters.runtime --prepare
    exec .venv/bin/celery -A design_engine.workers.analysis_tasks:app worker \
        --pool=solo --concurrency=1 --queues=analysis
fi

# Check both ports before starting either service. Never stop an existing listener.
.venv/bin/python - <<'PY'
import os
import socket
import sys

ports = []
for name in ("UGDE_API_PORT", "UGDE_VIEWER_PORT"):
    try:
        port = int(os.environ[name])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        sys.exit(f"{name} must be an integer between 1 and 65535.")
    if port in ports:
        sys.exit("Backend and viewer ports must be different.")
    ports.append(port)
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", port))
    except OSError as exc:
        sys.exit(f"Cannot use port {port}: {exc}. Stop its owner or choose another port.")
PY

if [[ "$analysis_mode" == 1 ]]; then
    .venv/bin/python -m design_engine.adapters.runtime --prepare
fi

backend_pid=""
viewer_pid=""
worker_pid=""
cleanup() {
    trap - EXIT INT TERM
    for child_pid in "$backend_pid" "$viewer_pid" "$worker_pid"; do
        if [[ -n "$child_pid" ]]; then
            kill -TERM "$child_pid" 2>/dev/null || true
        fi
    done
    for child_pid in "$backend_pid" "$viewer_pid" "$worker_pid"; do
        if [[ -n "$child_pid" ]]; then
            wait "$child_pid" 2>/dev/null || true
        fi
    done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

.venv/bin/python -m uvicorn design_engine.api.server:app \
    --host 127.0.0.1 --port "$UGDE_API_PORT" --timeout-graceful-shutdown 5 &
backend_pid=$!
(
    cd viewer
    exec node node_modules/vite/bin/vite.js --host 127.0.0.1 \
        --port "$UGDE_VIEWER_PORT" --strictPort
) &
viewer_pid=$!
if [[ "$analysis_mode" == 1 ]]; then
    .venv/bin/celery -A design_engine.workers.analysis_tasks:app worker \
        --pool=solo --concurrency=1 --queues=analysis &
    worker_pid=$!
fi

printf '\nStarting Universal Generative Design Engine\n'
printf 'Viewer:  http://127.0.0.1:%s/\n' "$UGDE_VIEWER_PORT"
printf 'MCP:     http://127.0.0.1:%s/mcp/\n' "$UGDE_API_PORT"
printf 'API docs: http://127.0.0.1:%s/docs\n' "$UGDE_API_PORT"
printf 'Keep this terminal open. Press Ctrl+C to stop both services.\n\n'

while kill -0 "$backend_pid" 2>/dev/null && kill -0 "$viewer_pid" 2>/dev/null; do
    if [[ -n "$worker_pid" ]] && ! kill -0 "$worker_pid" 2>/dev/null; then
        break
    fi
    sleep 1
done
printf '\nA service exited. Stopping the other service; see its output above.\n' >&2
exit 1
