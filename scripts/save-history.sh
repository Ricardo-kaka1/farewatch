#!/usr/bin/env bash
set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -f -- history/
if ! git diff --cached --quiet; then
  git commit -m "Update private fare observations"
  git push
fi
