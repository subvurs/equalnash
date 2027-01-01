#!/usr/bin/env bash
# ---------------------------------------------------------------
# run_daily.sh - the Equal Nashville daily pipeline.
#
# Deliberately separate from the Quantum Curator's run_curator_daily.sh:
# different sources, different credentials, different failure modes. Neither
# should be able to take the other down.
#
# Order matters in one place: the site must be DEPLOYED before Instagram is
# asked to publish, because Instagram fetches the card image from a public URL
# rather than accepting bytes. Publishing before deploying would post a card
# that 404s.
#
# Steps after `build` are soft: a social outage must not cost us the site.
# ---------------------------------------------------------------
set -uo pipefail

DIR="${EN_DIR:-$HOME/equalnash}"
PY="$DIR/.venv/bin/equalnash"
cd "$DIR"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }
soft() { local label="$1"; shift; log ">>> $label (soft)"
         if "$@"; then log "<<< $label OK"; else log "<<< $label FAILED (exit $?) — continuing"; fi; }
hard() { local label="$1"; shift; log ">>> $label"; "$@"; log "<<< $label OK"; }

[ -x "$PY" ] || { log "FATAL: $PY missing — run scripts/deploy_k11.sh"; exit 1; }
[ -f "$DIR/.env" ] || { log "FATAL: $DIR/.env missing (Meta page token)"; exit 1; }

# Defer to the Quantum Curator. Both drive the same local LLM router, and the
# Curator's run is the longer and more time-critical of the two. Observed
# Curator windows: 04:00 start, finishing 05:51-09:10. The timer is set to
# 10:30 to clear that, but a slow Curator day should not make this run fight
# it for the GPU.
CURATOR_PATTERN="subvurs_deploy/curator/run_curator_daily.sh"
WAITED=0
while pgrep -f "$CURATOR_PATTERN" > /dev/null 2>&1; do
    if [ "$WAITED" -ge 5400 ]; then
        log "Curator still running after 90m of waiting — proceeding anyway"
        break
    fi
    [ "$WAITED" -eq 0 ] && log "Quantum Curator is still running; deferring"
    sleep 300
    WAITED=$((WAITED + 300))
done
[ "$WAITED" -gt 0 ] && log "waited ${WAITED}s for the Curator"

log "=== Equal Nashville daily run starting ==="

# Credential canary first: the Page token never expires but Meta's separate
# data-access clock does, and a lapse looks like a silent content drought.
soft "credential health" "$PY" health

hard "fetch"   "$PY" fetch
hard "extract" "$PY" extract --limit 120

# Open submissions. Soft on purpose: the hashtag reaches back only ~24h, so a
# failure here costs a day of submissions, not the whole run. Anything found
# is filed as pending and emailed; nothing reaches the site unreviewed.
soft "submissions" "$PY" submissions
hard "build"   "$PY" build --output ./site_output

if [ -n "${EN_SITE_DEPLOY_URL:-}" ]; then
    hard "deploy site" "$PY" deploy --site-dir ./site_output
else
    log "EN_SITE_DEPLOY_URL unset — built to ./site_output but not deployed"
fi

# Social publishing is gated separately from the site. The site is ours to
# update; an Instagram post is outward-facing, irreversible, and goes out
# under @equalnash's name. EN_PUBLISH_ENABLED stays false until a human has
# read a dry-run caption and said go.
# The site updates every day; the social post goes out twice a week. The
# publish command owns that decision (EN_POST_DAYS) and exits quietly on the
# other days, so the runner does not need its own calendar logic.
if [ "${EN_PUBLISH_ENABLED:-false}" = "true" ] && [ -n "${EN_SITE_DEPLOY_URL:-}" ]; then
    # Pages needs a moment to serve the new slides before Instagram fetches them.
    sleep 45
    soft "publish instagram + facebook" "$PY" publish
    # Day-of stories, every morning there is something happening today. Its
    # own switch (EN_STORIES_ENABLED) and its own approval; exits quietly when
    # there is nothing today.
    soft "stories" "$PY" stories
else
    log "EN_PUBLISH_ENABLED is not true — site updated, nothing posted to social"
    soft "dry-run caption preview" "$PY" publish --dry-run --force
    soft "dry-run stories" "$PY" stories --dry-run
fi

soft "summary" "$PY" events

log "=== Equal Nashville daily run complete ==="
