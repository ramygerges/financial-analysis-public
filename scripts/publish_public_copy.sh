#!/bin/sh
# Bring the public copy of this repository on GitHub up to date: this
# checkout's main and its tags, with every commit rewritten without the
# provider data FMP's and Yahoo's terms don't allow to be passed on (README.md,
# "Provider data the public copy leaves out").
#
#   scripts/publish_public_copy.sh
#
# It publishes main as it is in this checkout, pushed to origin or not. The
# rewrite comes out the same every time, so after new commits the push only
# adds them. It never forces: if a rewrite ever disagrees with what is already
# public (a newer git-filter-repo, a changed list below), the push is refused
# and nothing public changes.
#
# Needs git-filter-repo: brew install git-filter-repo
set -eu

PUBLIC_REPO="${PUBLIC_REPO:-https://github.com/ramygerges/financial-analysis-public.git}"
LEFT_OUT="tests/fixtures/fmp_oracle_036540.json
tests/fixtures/yahoo_lever_style_1346hk.json
app/demo_prices.json.gz"

if ! command -v git-filter-repo >/dev/null 2>&1; then
  echo "Needs git-filter-repo: brew install git-filter-repo" >&2
  exit 1
fi

repo=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

git clone --quiet --no-local --single-branch --branch main "$repo" "$work/copy"
printf '%s\n' "$LEFT_OUT" >"$work/left-out"
cd "$work/copy"
git filter-repo --quiet --force --invert-paths --paths-from-file "$work/left-out"

# Nothing left out may survive anywhere in what is about to be pushed.
for path in $LEFT_OUT; do
  if [ -n "$(git log --all --format=%h -- "$path")" ]; then
    echo "$path is still in the rewritten history. Nothing was pushed." >&2
    exit 1
  fi
done

git push "$PUBLIC_REPO" refs/heads/main:refs/heads/main 'refs/tags/*:refs/tags/*'
echo "Public copy is up to date at ${PUBLIC_REPO%.git}"
