#!/usr/bin/env bash
# ---------------------------------------------------------------
# run_backlog.sh — one-time catch-up extraction.
#
# First fetch pulls ~25 posts of history per account (550 or so). Steady state
# is only ~8 model calls a day, so this is the one slow pass in the project's
# life. `nice` is deliberate: the box usually has other work on it and this
# job has no deadline.
#
# Run under nohup; it loops until `extract` reports nothing left to do.
# ---------------------------------------------------------------
set -uo pipefail
cd "$(dirname "$0")/.."
echo "[$(date -u +%FT%TZ)] backlog extraction starting"
while :; do
  out=$(nice -n 15 .venv/bin/equalnash extract --limit 25 2>&1)
  echo "[$(date -u +%FT%TZ)] $out"
  echo "$out" | grep -q "extracted 0 posts" && break
done
echo "[$(date -u +%FT%TZ)] backlog extraction complete"
.venv/bin/equalnash events 2>&1 | tail -5
