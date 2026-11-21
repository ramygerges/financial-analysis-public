#!/usr/bin/env bash
# Build financial-analysis-demo.zip: the Docker demo, ready to hand to someone.
#
# Made with `git archive` from a commit (HEAD unless another is given), so only
# what is committed goes in - never .env, the dev database, node_modules or
# anything else gitignored, and never an edit not yet committed.
#
#   scripts/package_demo.sh                 # HEAD, into ./financial-analysis-demo.zip
#   scripts/package_demo.sh main out.zip    # another commit, another file
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REF="${1:-HEAD}"
OUT="${2:-$ROOT_DIR/financial-analysis-demo.zip}"

if [ -n "$(git -C "$ROOT_DIR" status --porcelain)" ]; then
  echo "Note: there are uncommitted changes. They are NOT in the zip, which is built from $REF." >&2
fi

# .claude/ is this machine's tooling, of no use to anyone running the demo.
git -C "$ROOT_DIR" archive --format=zip --prefix=financial-analysis-demo/ -o "$OUT" "$REF" -- . ':(exclude).claude'
echo "Wrote $OUT ($(du -h "$OUT" | cut -f1)) from $(git -C "$ROOT_DIR" rev-parse --short "$REF")."
echo "To run it: unzip, cd financial-analysis-demo, docker compose up --build, open http://localhost:8080"
