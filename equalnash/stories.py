"""Day-of stories: one per event happening today.

Monday's carousel announces an event two weeks out; by the day it arrives the
post is ten posts down the feed. A story is the reminder on the day itself, it
is what people actually look at, and it is gone in 24 hours, so announcing an
event a second time costs the feed nothing.

The image is the whole message: the API allows no caption, no tag and no link
on a story. So each one is the event's own carousel slide (the organizer's
flyer, or the text slide) framed by TODAY, the time, the title, the venue, the
credit, and the site address. ``build`` renders them beside the carousel slides
every morning and records them in the manifest; ``stories`` sends what the
manifest describes, under its own approval and its own switch.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
from pathlib import Path
from typing import Any

from . import db
from .cards import render_event_slide, render_story
from .carousel import _slide_for_post, _source_image
from .config import get_settings
from .images import ImageError
from .sources import is_submission


def events_for_stories(now: _dt.datetime | None = None) -> list[dict[str, Any]]:
    """Today's publishable events, in start order.

    A timed event that began more than ``stories_grace_hours`` before ``now``
    is left out: a 9am clinic is not "today" to a reader at 10:30. All-day
    events are always in.
    """
    s = get_settings()
    now = now or _dt.datetime.now()
    today = now.date().isoformat()
    cutoff = now - _dt.timedelta(hours=s.stories_grace_hours)
    out = []
    for e in db.list_events(since=today, until=today + "T23:59"):
        if e["starts_at"][:10] != today:
            continue
        if not e.get("all_day"):
            start = _dt.datetime.fromisoformat(e["starts_at"][:16])
            if start < cutoff:
                continue
        out.append(e)
    out.sort(key=lambda e: (0 if e.get("all_day") else 1, e["starts_at"]))
    return out


def _credit(event: dict[str, Any]) -> str:
    handles = [a for a in event.get("accounts", []) if a and not is_submission(a)]
    if not handles:
        return "Submitted via #equalnashville"
    return "Announced by " + ", ".join("@" + h for h in handles[:2])


def build_stories(events: list[dict[str, Any]], *, out_dir: Path, day: str) -> list[dict[str, Any]]:
    """Render one story per event into ``out_dir``. Returns their records.

    Each record is ``{"file", "event_id", "title", "kind", "account", "sha"}``
    where ``kind`` says whether the middle is the organizer's flyer
    (``source``) or the text slide (``typographic``).
    """
    s = get_settings()
    out_dir.mkdir(parents=True, exist_ok=True)
    host = s.site_url.split("://", 1)[-1].strip("/")
    records: list[dict[str, Any]] = []
    for i, ev in enumerate(events, start=1):
        url, account, post_id = _source_image(ev)
        slide = b""
        kind = "source"
        if url:
            try:
                slide = _slide_for_post(url, post_id)
            except ImageError as exc:
                print(f"[stories] {ev['id']}: source image unusable ({exc}); using a text slide")
        if not slide:
            kind = "typographic"
            account = ""
            # The text slide already sets the title, venue and address, so
            # the frame repeats none of it, and the slide drops its own credit
            # band because the frame carries the credit.
            slide = render_event_slide(ev, credit="")
        data = render_story(
            ev,
            slide=slide,
            credit=_credit(ev),
            host=host,
            show_title=kind == "source",
            show_venue=kind == "source",
        )
        name = f"{day}-story-{i:02d}.jpg"
        (out_dir / name).write_bytes(data)
        records.append(
            {
                "file": name,
                "event_id": ev["id"],
                "title": ev["title"],
                "kind": kind,
                "account": account,
                "sha": hashlib.sha256(data).hexdigest()[:16],
            }
        )
    return records


def publish_key(day: str, event_id: str) -> str:
    """One publication record per story per day."""
    return f"{day}/{event_id}"


def approval_key(day: str) -> str:
    """The approvals row for a day's stories, beside the carousel's own."""
    return f"{day}/stories"
