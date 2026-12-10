#!/usr/bin/env bash
# One-time local setup: database, migrations, seed with synthetic demo data, JS deps.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f backend/.env ]; then
  cp backend/.env.example backend/.env
  echo "Created backend/.env from backend/.env.example"
fi

(cd backend && uv sync && uv run alembic upgrade head && uv run python -m app.cli seed --demo)
(cd frontend && npm ci)
echo "Setup done. Run scripts/dev.sh to start the app."
