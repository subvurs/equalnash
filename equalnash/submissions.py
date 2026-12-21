"""Hashtag submissions: how an organization gets onto the calendar unasked.

The curated list in ``sources.py`` only covers accounts we went looking for.
This is the open door: an organization posts their event publicly with
``#equalnashville`` (or ``#equalnash``) and the daily run picks it up.

Why a hashtag rather than @mentions or DMs. Reading caption @mentions needs a
webhook to even learn a post exists, and a webhook needs a public HTTPS
endpoint, and the box that runs this sits on a private network. Photo
tags need a permission we did not
request. Hashtag search works with the token we already hold, because
Instagram Public Content Access was enabled during setup.

Two limits worth knowing. ``recent_media`` reaches back roughly 24 hours, so
this depends on the daily run actually running; a missed day is a missed
submission. And the response carries no username, so a review lists the post
link rather than naming the account.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from . import db
from .config import get_settings
from .dedupe import group
from .extract import Candidate, extract_from_post
from .llm import RouterError
from .meta_client import MetaError, _get
from .sources import SUBMISSION_ACCOUNT

#: Instagram returns this when nobody has ever posted under a tag. It is the
#: normal state of a brand-new submission hashtag, not a failure.
HASHTAG_NOT_FOUND = 24

__all__ = ["SUBMISSION_ACCOUNT", "fetch_submissions", "ingest"]

#: A phrase that appears only in captions we wrote. Backs up the media-id
#: check below: if a publication row were ever lost, the id match would miss
#: and the pipeline would start eating its own posts.
OWN_CAPTION_MARKER = "We are not the organizers."


def _hashtag_id(client, tag: str) -> str | None:
    s = get_settings()
    try:
        obj = _get(
            f"{s.graph_version}/ig_hashtag_search",
            {"user_id": s.ig_user_id, "q": tag, "access_token": client.token},
        )
    except MetaError as exc:
        if exc.code == HASHTAG_NOT_FOUND:
            return None  # nobody has used it yet
        raise
    data = obj.get("data") or []
    return str(data[0]["id"]) if data else None


def fetch_submissions(client, *, limit: int = 25) -> list[dict[str, Any]]:
    """Recent public posts carrying any configured submission hashtag."""
    s = get_settings()
    seen: dict[str, dict[str, Any]] = {}
    for tag in s.hashtags:
        hid = _hashtag_id(client, tag)
        if hid is None:
            continue
        obj = _get(
            f"{s.graph_version}/{hid}/recent_media",
            {
                "user_id": s.ig_user_id,
                "fields": "id,caption,permalink,timestamp,media_type",
                "limit": str(limit),
                "access_token": client.token,
            },
        )
        for m in obj.get("data") or []:
            mid = str(m.get("id", ""))
            if mid and mid not in seen:
                m["_tag"] = tag
                seen[mid] = m
    return list(seen.values())


def ingest(client, *, limit: int = 25) -> dict[str, Any]:
    """Read submissions, extract events, file them for review.

    Submitted events are stored as ``pending`` and are invisible to the site,
    the feed and the social post until a human approves them. That gate is the
    whole point: these come from accounts nobody vetted.
    """
    s = get_settings()
    db.init_db()
    stats: dict[str, Any] = {
        "tags": s.hashtags,
        "posts": 0,
        "new_posts": 0,
        "candidates": 0,
        "pending": 0,
        "errors": 0,
    }

    media = fetch_submissions(client, limit=limit)

    # Drop our own posts. Our caption carries the submission hashtag so that
    # organizations know how to get listed, which puts it in the very search
    # this reads. Two independent checks, because a feedback loop here would
    # be quiet and self-reinforcing.
    ours = db.published_media_ids()
    before = len(media)
    media = [
        m
        for m in media
        if str(m.get("id")) not in ours and OWN_CAPTION_MARKER not in (m.get("caption") or "")
    ]
    stats["skipped_own"] = before - len(media)

    stats["posts"] = len(media)
    if not media:
        return stats

    # Store the raw posts so provenance survives and a repeat submission of
    # the same post is recognised rather than re-reviewed.
    from .meta_client import IGPost

    posts = [
        IGPost(
            id=str(m["id"]),
            account=SUBMISSION_ACCOUNT,
            caption=m.get("caption") or "",
            timestamp=m.get("timestamp") or "",
            permalink=m.get("permalink") or "",
            media_type=m.get("media_type") or "",
        )
        for m in media
    ]
    new, _ = db.save_posts(posts)
    stats["new_posts"] = new

    today = _dt.date.today().isoformat()
    candidates: list[Candidate] = []
    done: list[str] = []
    for m in media:
        if db.submission_already_seen(str(m["id"])):
            continue
        try:
            found = extract_from_post(
                post_id=str(m["id"]),
                account=SUBMISSION_ACCOUNT,
                caption=m.get("caption") or "",
                posted_at=m.get("timestamp") or "",
                permalink=m.get("permalink") or "",
            )
        except (RouterError, ValueError) as exc:
            stats["errors"] += 1
            stats.setdefault("error_samples", []).append(str(exc)[:100])
            continue
        done.append(str(m["id"]))
        candidates.extend(c for c in found if c.date >= today)

    stats["candidates"] = len(candidates)
    for event, members in group(candidates):
        event["status"] = "pending" if s.submission_requires_review else "approved"
        db.upsert_event(event, members)
        stats["pending"] += 1

    db.mark_extracted(done)
    return stats
