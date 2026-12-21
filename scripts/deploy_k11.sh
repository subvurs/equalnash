#!/usr/bin/env bash
# Sync this tree to the box that runs the daily job.
#
# --delete is deliberate: files removed here should disappear there too.
# That is exactly why .env and data/ are excluded. ~/equalnash/.env holds the
# only copy of the non-expiring Meta Page token, and data/ holds the database.
# A --delete sync without those excludes destroyed the token once already
# (2026-12-19); regenerating it is a ten-minute manual dance through the Meta
# dashboard, so the excludes are load-bearing, not cosmetic.
# The target is read from the environment rather than hardcoded: this script
# lives in a public repository and an ssh user@host is nobody else's business.
# Set EN_DEPLOY_TARGET in your shell, e.g. user@host.
set -euo pipefail
TARGET="${EN_DEPLOY_TARGET:?set EN_DEPLOY_TARGET to user@host before deploying}"
cd "$(dirname "$0")/.."
rsync -az --delete \
  --exclude '.git' --exclude '.env' --exclude 'data' --exclude '.venv' \
  --exclude '*.egg-info' --exclude '__pycache__' --exclude '.pytest_cache' \
  --exclude 'site_output' \
  ./ "$TARGET":~/equalnash/
ssh "$TARGET" 'cd ~/equalnash && .venv/bin/pip install -q -e . 2>/dev/null; echo deployed'
