#!/usr/bin/env bash
# Start the API on :8000 and the web app on :3000.
# The API reloads only when files in backend/app change, so `uv sync` (which rewrites .venv)
# never triggers a reload. Stop this script before running `uv sync` on Windows.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd backend && uv run uvicorn app.main:app --reload --reload-dir app --port 8000) &
API_PID=$!
trap 'kill $API_PID' EXIT
cd frontend && npm run dev
