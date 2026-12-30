"""Caption -> structured event candidates.

One caption can announce several events (a week-ahead roundup) or none at all
(most posts). The model is asked for a JSON array and is told explicitly that
an empty array is the common, correct answer — without that instruction a
helpful model invents an event out of any post containing a weekday.

Relative dates are resolved against the post's own timestamp, not today's, so
re-running the pipeline later cannot silently shift "this Saturday".
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from dataclasses import asdict, dataclass
from typing import Any

from . import llm
from .categories import normalize as normalize_category
from .categories import prompt_list as category_list

SYSTEM = """You extract community event listings from Instagram captions posted by \
Nashville, Tennessee community organizations.

Return a JSON array. Each element describes ONE real, scheduled, public event \
with a specific date. Return [] when the caption does not announce such an event.

Returning [] is the correct answer most of the time. Do NOT invent an event from:
- recaps or thank-yous about something that already happened
- general advocacy, commentary, fundraising appeals, or job postings
- "link in bio" with no date
- recurring descriptions with no specific upcoming date

Each event object uses exactly these keys:
  "title":            short human name of the event, max 80 chars
  "date":             "YYYY-MM-DD" (resolve relative dates against POST_DATE)
  "start_time":       "HH:MM" 24-hour, or null if not stated
  "end_time":         "HH:MM" 24-hour, or null
  "venue":            venue or organization name, or ""
  "address":          street address if stated, or ""
  "description":      one or two plain sentences, max 300 chars
  "cost":             e.g. "free", "$10", or ""
  "registration_url": a URL if one appears in the caption, or ""
  "category":         exactly one of CATEGORY_LIST, whichever fits best; \
"community" when none clearly does
  "confidence":       0.0-1.0, how sure you are this is a real scheduled event

Rules:
- Output ONLY the JSON array. No prose, no code fences.
- If the year is not stated, choose the occurrence NEAREST to POST_DATE, even \
when that is a few days BEFORE the post. Organizations post about an event the \
morning after as often as the week before. Never push a bare "November 18" a \
whole year forward to keep it in the future.
- Never guess a date. If no specific date is derivable, do not emit the event.
""".replace("CATEGORY_LIST", category_list())


# --- cheap pre-filter -------------------------------------------------------
#
# Most posts are not event announcements, and a router call costs tens of
# seconds on a loaded box. These patterns decide which captions are worth
# sending. The bar is deliberately ONE marker, not two: the model is the
# precise stage, this is only here to skip the obvious misses. Erring toward
# sending costs time; erring toward skipping loses events permanently.

_RE_DATE = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d{1,2}\b"
    r"|\b\d{1,2}\s*(st|nd|rd|th)\b"
    r"|\b\d{1,2}/\d{1,2}\b"
    r"|\b(mon|tues|wednes|thurs|fri|satur|sun)day\b"
    r"|\b(today|tomorrow|tonight|this week|next week|this weekend)\b",
    re.I,
)
_RE_TIME = re.compile(r"\b\d{1,2}(:\d{2})?\s*(am|pm)\b|\b\d{1,2}:\d{2}\b", re.I)
_RE_CTA = re.compile(
    r"\b(join us|rsvp|register|sign ?up|come out|save the date|mark your calendar|"
    r"doors open|happening|we'?ll be|will be held|you'?re invited|invited to|"
    r"rally|march|vigil|protest|meeting|workshop|town ?hall|forum|panel|"
    r"celebration|fundraiser|potluck|clinic|open house|info session|orientation|"
    r"volunteer|canvass|training|webinar|screening|market|festival)\b",
    re.I,
)


def looks_like_event(caption: str) -> bool:
    """Cheap gate before spending a model call on a caption."""
    if not caption or len(caption) < 40:
        return False
    return bool(_RE_DATE.search(caption) or _RE_TIME.search(caption) or _RE_CTA.search(caption))


@dataclass
class Candidate:
    title: str
    date: str
    start_time: str | None
    end_time: str | None
    venue: str
    address: str
    description: str
    cost: str
    registration_url: str
    confidence: float
    post_id: str
    account: str
    permalink: str
    category: str = "community"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _parse_array(text: str) -> list[dict[str, Any]]:
    t = _strip_fences(text)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        # Models occasionally wrap the array in commentary; take the first
        # bracketed span rather than discarding a whole batch.
        m = re.search(r"\[.*\]", t, re.S)
        if not m:
            raise
        obj = json.loads(m.group(0))
    if isinstance(obj, dict):
        obj = [obj]
    if not isinstance(obj, list):
        raise ValueError(f"expected a JSON array, got {type(obj).__name__}")
    return [o for o in obj if isinstance(o, dict)]


_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")


def _clean_time(v: Any) -> str | None:
    if not v or not isinstance(v, str):
        return None
    v = v.strip()
    if not _TIME_RE.match(v):
        return None
    hh, mm = v.split(":")
    try:
        h, m = int(hh), int(mm)
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return f"{h:02d}:{m:02d}"


#: A caption saying "November 18" posted on November 19 means *yesterday*, not
#: next year. Beyond this many days after the post, a bare month-and-day is far
#: more likely to be a mis-inferred year than a genuine long-range
#: announcement, so the year is pulled back and re-tested.
YEAR_SUSPECT_DAYS = 150

#: Window the pulled-back date has to land in for the correction to be
#: accepted. Generous on the past side because organizations post recaps.
_SHIFT_MIN, _SHIFT_MAX = -30, 150


def _valid_date(v: Any, *, posted: _dt.date, horizon_days: int = 400) -> str | None:
    """Accept only a parseable date within a sane window of the post.

    Guards three real failure modes, all observed on the December 2026 corpus:
    a hallucinated year, a model echoing a date from historical context, and —
    the costly one — a bare month-and-day pushed a full year forward to keep it
    "in the future". That last one resurrected four finished 2026 events as
    upcoming 2027 ones, which is precisely the stale-listing failure the
    pipeline exists to avoid. It also slipped past the past-event filter,
    because a wrong date in the future is still in the future.
    """
    if not isinstance(v, str):
        return None
    try:
        d = _dt.date.fromisoformat(v.strip())
    except ValueError:
        return None

    delta = (d - posted).days
    if delta > YEAR_SUSPECT_DAYS:
        try:
            shifted = d.replace(year=d.year - 1)
        except ValueError:  # 29 Feb in a non-leap year
            shifted = d - _dt.timedelta(days=365)
        sdelta = (shifted - posted).days
        if _SHIFT_MIN <= sdelta <= _SHIFT_MAX:
            d, delta = shifted, sdelta

    if delta < -3 or delta > horizon_days:
        return None
    return d.isoformat()


def extract_from_post(
    *, post_id: str, account: str, caption: str, posted_at: str, permalink: str
) -> list[Candidate]:
    """Run one caption through the model. Returns [] on no event or on failure.

    Extraction failures are swallowed deliberately and reported by the caller
    as a count: one malformed model response must not stop a nightly run. The
    post is left unmarked so the next run retries it.
    """
    caption = (caption or "").strip()
    if not looks_like_event(caption):
        return []
    posted_date = _dt.date.fromisoformat(posted_at[:10])
    user = f"POST_DATE: {posted_date.isoformat()}\nACCOUNT: @{account}\n\nCAPTION:\n{caption}"

    raw = llm.complete(system=SYSTEM, user=user, allow_escalation=False)
    rows = _parse_array(raw)

    out: list[Candidate] = []
    for r in rows:
        date = _valid_date(r.get("date"), posted=posted_date)
        title = (r.get("title") or "").strip()
        if not date or not title:
            continue
        try:
            conf = float(r.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        out.append(
            Candidate(
                title=title[:80],
                date=date,
                start_time=_clean_time(r.get("start_time")),
                end_time=_clean_time(r.get("end_time")),
                venue=(r.get("venue") or "").strip()[:120],
                address=(r.get("address") or "").strip()[:200],
                description=(r.get("description") or "").strip()[:300],
                cost=(r.get("cost") or "").strip()[:40],
                registration_url=(r.get("registration_url") or "").strip()[:300],
                confidence=max(0.0, min(1.0, conf)),
                post_id=post_id,
                account=account,
                permalink=permalink,
                category=normalize_category(r.get("category")),
            )
        )
    return out
