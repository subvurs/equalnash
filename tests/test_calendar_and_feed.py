"""The calendar keeps history; the front page and the social card do not.

That split is the whole point: an event that has happened must never be
posted as if it were upcoming, but it must stay findable afterwards.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

from equalnash.ics import _escape, _fold, render
from equalnash.site.builder import build


def _ev(i: int, delta: int, title: str, all_day: int = 0) -> dict:
    d = _dt.date.today() + _dt.timedelta(days=delta)
    return {
        "id": f"e{i}",
        "title": title,
        "starts_at": f"{d}T{'00:00' if all_day else '17:00'}",
        "ends_at": None,
        "all_day": all_day,
        "venue": "Legislative Plaza",
        "address": "301 6th Ave N",
        "cost": "",
        "description": "d",
        "registration_url": "",
        "confidence": 0.9,
        "sources": [{"account": "tnjustice", "permalink": "https://x", "is_canonical": 1}],
        "accounts": ["tnjustice"],
    }


def _history() -> list[dict]:
    return [
        _ev(1, -45, "Past Rally"),
        _ev(2, -2, "Yesterday Vigil"),
        _ev(3, 0, "Today Meeting"),
        _ev(4, 6, "Next Week March", 1),
    ]


def _upcoming(h: list[dict]) -> list[dict]:
    iso = _dt.date.today().isoformat()
    return [e for e in h if e["starts_at"][:10] >= iso]


def test_front_page_excludes_past_but_calendar_keeps_it(tmp_path: Path):
    hist = _history()
    out = build(_upcoming(hist), tmp_path / "site", all_events=hist)
    index = (out / "index.html").read_text()
    assert "Past Rally" not in index
    assert "Yesterday Vigil" not in index
    assert "Next Week March" in index

    cal_index = (out / "calendar" / "index.html").read_text()
    # The archive index lists every month that holds an event, the current one
    # included. (It was headed "Calendar" before the 2026-12-20 redesign moved
    # the calendar itself onto the front page.)
    assert f"{_dt.date.today():%B %Y}" in cal_index
    months = sorted(p.name for p in (out / "calendar").glob("20*.html"))
    assert len(months) >= 2  # the old rally sits in its own month
    all_cal = "".join((out / "calendar" / m).read_text() for m in months)
    assert "Past Rally" in all_cal and "Yesterday Vigil" in all_cal


def test_past_events_are_marked_in_the_calendar(tmp_path: Path):
    """Read the month page the past event is actually in, not this month's:
    early in a month the fixture's past events fall in the previous one, and
    this test failed on 2027-01-01 for exactly that reason."""
    hist = _history()
    out = build(_upcoming(hist), tmp_path / "site", all_events=hist)
    today = _dt.date.today().isoformat()
    past_month = min(e["starts_at"][:7] for e in hist if e["starts_at"][:10] < today)
    html = (out / "calendar" / f"{past_month}.html").read_text()
    assert "past-tag" in html
    assert "is-past" in html


def test_feed_carries_history(tmp_path: Path):
    hist = _history()
    out = build(_upcoming(hist), tmp_path / "site", all_events=hist)
    ics = (out / "events.ics").read_text()
    assert ics.count("BEGIN:VEVENT") == len(hist)
    assert "Past Rally" in ics


def test_build_without_history_does_not_invent_a_contradictory_calendar(tmp_path: Path):
    up = _upcoming(_history())
    out = build(up, tmp_path / "site")
    ics = (out / "events.ics").read_text()
    assert ics.count("BEGIN:VEVENT") == len(up)


def test_ics_escaping_and_folding():
    assert _escape("A; B, C") == r"A\; B\, C"
    assert _escape("a\\b") == r"a\\b"
    assert _escape("x\ny") == r"x\ny"
    long = "SUMMARY:" + "x" * 200
    folded = _fold(long)
    assert "\r\n " in folded
    assert folded.replace("\r\n ", "") == long


def test_ics_all_day_event_uses_date_values():
    ics = render([_ev(9, 3, "March", all_day=1)], site_url="https://x", name="N")
    assert "DTSTART;VALUE=DATE:" in ics
    assert "DTEND;VALUE=DATE:" in ics
