#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PORT="${JOB_HUNTER_PORT:-8787}"

if [ ! -f "web/dist/index.html" ]; then
  echo "Building web UI (first run)..."
  (cd web && npm install && npm run build)
fi

export JOB_HUNTER_PORT="$PORT"
echo "Starting Job Hunter Universal at http://127.0.0.1:${PORT}"
exec python3 server.py
