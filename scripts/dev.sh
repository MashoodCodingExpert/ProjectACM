#!/usr/bin/env bash
# Start the API on :8000 and the web app on :3000.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && uv run uvicorn app.main:app --reload --port 8000) &
API_PID=$!
trap 'kill $API_PID' EXIT
cd frontend && npm run dev
