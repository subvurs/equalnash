"""Collapse several posts about one gathering into a single event.

This is the part that makes an aggregator useful rather than a firehose. On the
screening sample one market event produced six vendor-spotlight posts from a
single account, and a coalition rally will routinely be announced by four
organizations in the same week.

Matching is intentionally conservative: same calendar date is required, and
then either the titles overlap strongly or the venue matches with some title
overlap. Two different events on one day stay separate; the cost of a wrong
merge (an event disappears) is higher than a duplicate (reader sees it twice).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from .extract import Candidate

STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "for",
    "to",
    "at",
    "in",
    "on",
    "with",
    "our",
    "your",
    "we",
    "us",
    "you",
    "this",
    "that",
    "is",
    "are",
    "be",
    "will",
    "join",
    "come",
    "event",
    "nashville",
    "tn",
    "tennessee",
    "community",
    "free",
    "annual",
    "day",
    "night",
}

TITLE_MATCH = 0.55  # Jaccard over content tokens
VENUE_ASSIST = 0.20  # lower title bar when the venue agrees AND times are compatible
VENUE_ASSIST_MAX_HOUR_GAP = 4  # same venue, same day, hours apart => different events


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _venue_key(venue: str) -> str:
    t = _tokens(venue)
    return " ".join(sorted(t))


def _clock(stamp: str | None) -> str | None:
    """``HH:MM`` from an ``...THH:MM`` stamp, or None if untimed."""
    if not stamp or "T" not in stamp:
        return None
    part = stamp.split("T", 1)[1][:5]
    return part if len(part) == 5 else None


def _hour(stamp: str | None) -> int | None:
    """Hour-of-day from an ``...THH:MM`` stamp, or None if untimed."""
    if not stamp or "T" not in stamp:
        return None
    try:
        return int(stamp.split("T", 1)[1][:2])
    except (ValueError, IndexError):
        return None


def _times_compatible(cand_time: str | None, existing_start: str | None) -> bool:
    """True when two start times could describe the same gathering.

    An unknown time on either side is compatible: most captions omit it, and
    a later post adding the time is the common way an event gets completed.
    Two known times far apart are not — a 9am workshop and a 7pm rally at the
    same community centre on the same day are two events, and merging them
    would make one of them vanish.
    """
    if not cand_time or existing_start is None:
        return True
    a = int(cand_time[:2])
    b = _hour(existing_start)
    if b is None:
        return True
    return abs(a - b) <= VENUE_ASSIST_MAX_HOUR_GAP


def event_id(date: str, title: str) -> str:
    """Stable id from the date and the title's content tokens.

    Deliberately not a random uuid: re-running extraction on the same caption
    must land on the same event rather than creating a second one.
    """
    key = f"{date}|{' '.join(sorted(_tokens(title)))}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _similar(a: Candidate, b: dict[str, Any]) -> bool:
    if a.date != (b.get("starts_at") or "")[:10]:
        return False
    ta, tb = _tokens(a.title), _tokens(b.get("title", ""))
    score = _jaccard(ta, tb)
    if score >= TITLE_MATCH:
        return True
    va, vb = _venue_key(a.venue), _venue_key(b.get("venue", ""))
    # Same day, same venue, same clock time is one gathering however
    # differently two posts describe it. Observed: "MLK Week Worship" and
    # "Inspiring Evening of Worship for Dr. Martin Luther King Jr." at
    # Fifteenth Avenue Baptist Church, both 18:30, shared only the word
    # "worship" and so fell under the title threshold.
    if va and va == vb and a.start_time and a.start_time == _clock(b.get("starts_at")):
        return True
    if va and va == vb and score >= VENUE_ASSIST:
        # Venue agreement lowers the title bar, but only when the clock does
        # not contradict it. See _times_compatible.
        return _times_compatible(a.start_time, b.get("starts_at"))
    return False


def _merge(primary: dict[str, Any], cand: Candidate) -> dict[str, Any]:
    """Fill gaps from a second announcement; never overwrite what we have.

    Earlier posts tend to be the organizer's own and carry the better title;
    later ones often add the detail (time, address) the first one omitted.
    """
    out = dict(primary)
    if not out.get("ends_at") and cand.end_time:
        out["ends_at"] = f"{cand.date}T{cand.end_time}"
    for field, value in (
        ("venue", cand.venue),
        ("address", cand.address),
        ("cost", cand.cost),
        ("registration_url", cand.registration_url),
    ):
        if not out.get(field) and value:
            out[field] = value
    if len(cand.description) > len(out.get("description", "")):
        out["description"] = cand.description
    if not out.get("category"):
        out["category"] = cand.category
    # A second independent announcement is corroboration.
    out["confidence"] = min(1.0, max(out.get("confidence", 0.0), cand.confidence) + 0.1)
    # If we had no time and this one does, take it.
    if out.get("all_day") and cand.start_time:
        out["starts_at"] = f"{cand.date}T{cand.start_time}"
        out["all_day"] = 0
    return out


def candidate_to_event(cand: Candidate) -> dict[str, Any]:
    all_day = 0 if cand.start_time else 1
    starts = f"{cand.date}T{cand.start_time}" if cand.start_time else f"{cand.date}T00:00"
    ends = f"{cand.date}T{cand.end_time}" if cand.end_time else None
    return {
        "id": event_id(cand.date, cand.title),
        "title": cand.title,
        "starts_at": starts,
        "ends_at": ends,
        "all_day": all_day,
        "venue": cand.venue,
        "address": cand.address,
        "description": cand.description,
        "cost": cand.cost,
        "registration_url": cand.registration_url,
        "confidence": cand.confidence,
        "status": "draft",
        "category": cand.category,
    }


def group(
    candidates: list[Candidate], existing: list[dict[str, Any]] | None = None
) -> list[tuple[dict[str, Any], list[tuple[str, str]]]]:
    """Cluster candidates, folding into ``existing`` events where they match.

    Returns ``[(event_dict, [(post_id, account), ...]), ...]`` with the
    canonical post first. ``existing`` lets a run join announcements to events
    discovered on a previous day.
    """
    clusters: list[dict[str, Any]] = []
    members: list[list[tuple[str, str]]] = []

    # Seed with events we already know about so cross-run merging works.
    for ev in existing or []:
        clusters.append(dict(ev))
        members.append([])

    # Earliest post first: the first announcement sets the canonical title.
    for cand in sorted(candidates, key=lambda c: (c.date, c.post_id)):
        placed = False
        for i, ev in enumerate(clusters):
            if _similar(cand, ev):
                clusters[i] = _merge(ev, cand)
                members[i].append((cand.post_id, cand.account))
                placed = True
                break
        if not placed:
            clusters.append(candidate_to_event(cand))
            members.append([(cand.post_id, cand.account)])

    return [(ev, mem) for ev, mem in zip(clusters, members, strict=True) if mem]


def similar_events(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two *stored* events describe one gathering.

    Mirrors :func:`_similar`, which compares a fresh candidate against a stored
    event. This one compares two stored rows, which is what a re-merge pass
    needs after the matching rules change: dedup otherwise only ever runs at
    extraction time, so a rule improvement never reaches rows already written.
    """
    if a["starts_at"][:10] != b["starts_at"][:10]:
        return False
    score = _jaccard(_tokens(a["title"]), _tokens(b["title"]))
    if score >= TITLE_MATCH:
        return True
    va, vb = _venue_key(a.get("venue", "")), _venue_key(b.get("venue", ""))
    if not va or va != vb:
        return False
    ca, cb = _clock(a.get("starts_at")), _clock(b.get("starts_at"))
    if ca and ca == cb:
        return True
    return score >= VENUE_ASSIST and _times_compatible(ca, b.get("starts_at"))
