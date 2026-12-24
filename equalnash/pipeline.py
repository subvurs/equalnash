"""Pipeline stages: fetch, extract, and the credential health check.

Each stage is independently runnable and reports a dict of counts, so a daily
runner can log them and the email can say what actually happened.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from . import db
from .config import get_settings
from .dedupe import group
from .extract import Candidate, extract_from_post
from .llm import RouterError
from .meta_client import MetaClient, MetaError
from .sources import active_sources


def make_client() -> MetaClient:
    s = get_settings()
    if not s.has_meta:
        raise MetaError("Meta credentials are not configured (EN_META_PAGE_TOKEN / EN_IG_USER_ID)")
    return MetaClient(
        token=s.meta_page_token,
        ig_user_id=s.ig_user_id,
        page_id=s.fb_page_id,
        version=s.graph_version,
    )


def health() -> dict[str, Any]:
    """Credential status. Cheap enough to run at the top of every stage."""
    s = get_settings()
    client = make_client()
    ok, days, msg = client.data_access_status()
    return {
        "data_access_ok": ok,
        "data_access_days": days,
        "message": msg,
        "warn": days <= s.token_warn_days,
    }


def fetch() -> dict[str, Any]:
    """Read every active source. One bad account does not stop the run."""
    s = get_settings()
    client = make_client()
    db.init_db()

    stats: dict[str, Any] = {
        "accounts": 0,
        "ok": 0,
        "failed": 0,
        "new": 0,
        "updated": 0,
        "failures": [],
    }
    all_posts = []
    for src in active_sources():
        stats["accounts"] += 1
        read = client.read_account(src.username, limit=s.fetch_posts_per_account)
        if not read.ok:
            stats["failed"] += 1
            stats["failures"].append(
                {"account": src.username, "error": read.error[:120], "code": read.error_code}
            )
            continue
        stats["ok"] += 1
        all_posts.extend(read.posts)

    new, updated = db.save_posts(all_posts)
    stats["new"], stats["updated"] = new, updated
    stats["posts_seen"] = len(all_posts)
    return stats


def extract(limit: int = 200) -> dict[str, Any]:
    """Turn unprocessed captions into deduplicated events.

    Extraction failures leave the post unmarked so the next run retries it;
    they are counted and reported rather than raised, because one malformed
    model response should not cost a night's events.
    """
    s = get_settings()
    db.init_db()

    # Age cutoff FIRST, before any post is selected for a model call. A post
    # from four months ago almost always announces an event that has already
    # happened, and the router call costs tens of seconds on a loaded box.
    #
    # This was configured, documented and never wired: `extract_max_post_age_days`
    # and `db.skip_posts_older_than` both shipped in efa1682, but the call site
    # did not, so the cutoff has never run. The measured cost on the first
    # backlog (data/backlog.log, 2026-12-20): four hours of router time over 551
    # posts, of which the ten oldest batches — roughly 250 posts — returned zero
    # candidates between them.
    cutoff = (_dt.date.today() - _dt.timedelta(days=s.extract_max_post_age_days)).isoformat()
    skipped_old = db.skip_posts_older_than(cutoff)

    rows = db.posts_needing_extraction(limit=limit)
    stats: dict[str, Any] = {
        "posts": len(rows),
        "with_events": 0,
        "candidates": 0,
        "errors": 0,
        "events_touched": 0,
        "skipped_old": skipped_old,
    }
    if not rows:
        return stats

    candidates: list[Candidate] = []
    done: list[str] = []
    for row in rows:
        try:
            found = extract_from_post(
                post_id=row["id"],
                account=row["account"],
                caption=row["caption"],
                posted_at=row["posted_at"],
                permalink=row["permalink"],
            )
        except (RouterError, ValueError) as exc:
            stats["errors"] += 1
            stats.setdefault("error_samples", []).append(f"{row['id']}: {str(exc)[:100]}")
            continue
        done.append(row["id"])
        if found:
            stats["with_events"] += 1
            candidates.extend(found)

    # Drop anything already in the past. The date validator in extract.py
    # checks a candidate against the date of the POST, so an old post
    # announcing an event that has since happened passes it. Those rows would
    # never be displayed — `upcoming()` filters from today forward — so
    # storing them is pure waste, and on the first run the backlog reaches
    # months of history. Events earlier *today* are kept: the site labels them
    # "Today" and a reader may still make them.
    today = _dt.date.today().isoformat()
    stale = [c for c in candidates if c.date < today]
    candidates = [c for c in candidates if c.date >= today]
    stats["candidates"] = len(candidates)
    stats["dropped_past"] = len(stale)

    if candidates:
        # Consider existing events in the same date range so a new
        # announcement joins the event it describes instead of forking it.
        dates = sorted({c.date for c in candidates})
        existing = db.list_events(since=dates[0], until=dates[-1] + "T23:59")
        for event, members in group(candidates, existing=existing):
            db.upsert_event(event, members)
            stats["events_touched"] += 1

    db.mark_extracted(done)
    return stats


def all_events() -> list[dict[str, Any]]:
    """Every event ever recorded, past included.

    Feeds the calendar and the .ics. Nothing is deleted when an event passes;
    it simply stops appearing on the front page and in the social roundup.
    """
    return db.list_events()


def upcoming(days: int | None = None) -> list[dict[str, Any]]:
    """Events from today forward, for the site and the social cards."""
    s = get_settings()
    horizon = days if days is not None else s.event_horizon_days
    today = _dt.date.today()
    return db.list_events(
        since=today.isoformat(),
        until=(today + _dt.timedelta(days=horizon)).isoformat() + "T23:59",
    )


def remerge(*, apply: bool = False) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Re-apply the current matching rules to events already stored.

    Deduplication normally runs once, at extraction. When the rules improve —
    as they did on 2026-12-20, when same-venue-same-time was added after two
    posts for one MLK worship service stayed separate — rows already written
    keep the old behaviour. This pass closes that gap.

    Returns the pairs it merged (or would merge). The older row survives: it
    carries the first announcement, which is usually the organizer's own.
    """
    from .dedupe import similar_events

    events = sorted(db.list_events(), key=lambda e: (e["starts_at"], e["created_at"]))
    merged: list[tuple[dict[str, Any], dict[str, Any]]] = []
    gone: set[str] = set()
    for i, keep in enumerate(events):
        if keep["id"] in gone:
            continue
        for drop in events[i + 1 :]:
            if drop["id"] in gone or keep["id"] == drop["id"]:
                continue
            if similar_events(keep, drop):
                merged.append((keep, drop))
                gone.add(drop["id"])
                if apply:
                    db.merge_events(keep["id"], drop["id"])
    return merged


def submissions(limit: int = 25) -> dict[str, Any]:
    """Pull hashtag submissions and file them for review."""
    from .submissions import ingest

    return ingest(make_client(), limit=limit)


def notify_if_review_needed() -> bool:
    """Mail the pending queue, if there is one. Returns whether mail was sent."""
    from . import notify

    pending = db.pending_events()
    if not pending:
        return False
    days = None
    try:
        days = health()["data_access_days"]
    except MetaError:
        pass  # credential check is a nicety here, not the point of the mail
    return notify.review_request(pending, token_days=days)


def is_posting_day(when: _dt.date | None = None) -> bool:
    """Whether today is one of the configured posting days."""
    s = get_settings()
    return (when or _dt.date.today()).weekday() in s.posting_days


def events_for_post(now: _dt.date | None = None) -> list[dict[str, Any]]:
    """Everything a posting day should carry, in date order.

    Every publishable event from today through ``post_max_window_days`` out,
    however often it has been shown before. A reminder is the most useful
    thing a roundup does, and a reader who sees Thursday's post and not
    Monday's should still see the whole picture. Below ``post_min_events``
    nothing is returned and the caller skips: the site is still current, and
    a one-line roundup is not worth an account's reach.

    A set larger than one carousel holds is not trimmed here; ``split_posts``
    divides it into several. A repeat cap that let never-shown events displace
    already-shown ones ran for the first two posts, Dec 21 and 24 2026, and
    was dropped: both carried nine events but only three in common, and the
    owner's reading was that events had gone missing.
    """
    s = get_settings()
    today = now or _dt.date.today()
    pool = db.list_events(
        since=today.isoformat(),
        until=(today + _dt.timedelta(days=s.post_max_window_days)).isoformat() + "T23:59",
    )
    pool.sort(key=lambda e: e["starts_at"])
    return pool if len(pool) >= s.post_min_events else []


def split_posts(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Divide a posting day's events into carousels of at most
    ``post_target_events`` each.

    Balanced rather than filled-then-remaindered: fifteen events go out as
    8 + 7, not 9 + 6, and ten as 5 + 5 rather than 9 + 1. The input is in date
    order, so each carousel covers a contiguous run of dates and its cover can
    say which.
    """
    if not events:
        return []
    per = max(1, get_settings().post_target_events)
    parts = -(-len(events) // per)
    base, extra = divmod(len(events), parts)
    out: list[list[dict[str, Any]]] = []
    i = 0
    for k in range(parts):
        n = base + (1 if k < extra else 0)
        out.append(events[i : i + n])
        i += n
    return out


def post_span(events: list[dict[str, Any]], now: _dt.date | None = None) -> str:
    """Human label for what a post actually covers.

    "Coming up in Nashville" over a set of events three weeks out is vague to
    the point of misleading. This says what the post really spans.
    """
    if not events:
        return ""
    today = now or _dt.date.today()
    first = _dt.date.fromisoformat(events[0]["starts_at"][:10])
    last = _dt.date.fromisoformat(events[-1]["starts_at"][:10])
    if (last - today).days <= 7:
        return "This week"
    return f"{first:%b %-d} to {last:%b %-d}"
