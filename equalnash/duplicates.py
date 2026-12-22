"""Pairs of events that are probably one gathering.

The matcher in ``dedupe`` merges only what it is sure of, and should. These are
the pairs it is right not to merge on its own and a person would merge in a
second. The first real corpus (2026-12-21, 13 events) had two of them, 15%, and
both would have shipped: an organizer announced a service for Wednesday and
then posted twice more moving it to Thursday, which to the matcher is two
events a day apart; and one citywide day of prayer under two titles that shared
too few words.

Nothing here changes data. It produces a list for the approval email and the
daily log, each with the merge command ready to paste.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Any

from .dedupe import TITLE_MATCH, _clock, _jaccard, _tokens, _venue_key

#: Below the matcher's bar, but enough shared words to be worth a look.
LOOSE_TITLE = 0.25

#: How far apart two dates may be and still look like one event that moved.
MOVED_DAYS = 3


@dataclass(frozen=True)
class Flag:
    a: dict[str, Any]
    b: dict[str, Any]
    reason: str

    def command(self) -> str:
        return f"en merge {self.a['id'][:8]} {self.b['id'][:8]}"


def _accounts(e: dict[str, Any]) -> set[str]:
    return set(e.get("accounts") or [])


def _posts(e: dict[str, Any]) -> set[str]:
    return {p.get("post_id") for p in (e.get("posts") or []) if p.get("post_id")}


def _day(e: dict[str, Any]) -> _dt.date:
    return _dt.date.fromisoformat(e["starts_at"][:10])


def _reason(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    same_org = bool(_accounts(a) & _accounts(b))
    same_day = a["starts_at"][:10] == b["starts_at"][:10]
    gap = abs((_day(a) - _day(b)).days)
    title = _jaccard(_tokens(a["title"]), _tokens(b["title"]))
    va, vb = _venue_key(a.get("venue", "")), _venue_key(b.get("venue", ""))
    ca, cb = _clock(a.get("starts_at")), _clock(b.get("starts_at"))

    # One caption, two events on the same day: the model split something.
    if same_day and (_posts(a) & _posts(b)):
        return "extracted from the same post"
    # Same organizer, same place, same clock time, a day or three apart: the
    # pattern of a date being corrected after the first announcement.
    if same_org and va and va == vb and ca and ca == cb and 0 < gap <= MOVED_DAYS:
        return f"same organizer, venue and time, {gap} day{'s' if gap > 1 else ''} apart"
    # Same organizer, same day, titles that share words but not enough.
    if same_org and same_day and LOOSE_TITLE <= title < TITLE_MATCH:
        return f"same organizer and day, titles {int(title * 100)}% alike"
    return None


def probable_duplicates(events: list[dict[str, Any]]) -> list[Flag]:
    """Every pair worth a human look, earliest first. Never merges anything."""
    flags: list[Flag] = []
    ordered = sorted(events, key=lambda e: (e["starts_at"], e["id"]))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if a["id"] == b["id"]:
                continue
            if abs((_day(a) - _day(b)).days) > MOVED_DAYS:
                break  # sorted by date; nothing further can be within range
            why = _reason(a, b)
            if why:
                flags.append(Flag(a, b, why))
    return flags
