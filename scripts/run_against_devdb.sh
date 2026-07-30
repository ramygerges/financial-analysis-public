#!/usr/bin/env bash
# Run the app against the THROWAWAY .devdb instance instead of the real
# database, for exercising the write flows (Execute Commands, Populate
# Companies, Delete Statements) without touching real data.
#
# Uses a different port than the normal dev server so both can run at once.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export DB_HOST=127.0.0.1
export DB_PORT=3307
export DB_USER=fadev
export DB_PASSWORD=fadev_local_only
export DB_NAME=financial_analysis_dev

exec .venv/bin/uvicorn app.main:app --port "${PORT:-8001}" --reload
