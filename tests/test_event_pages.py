"""One page per event, and the multi-organization display.

When several organizations promote one gathering it is a single listing
everywhere, with each organization credited once in the terse views and every
individual post shown on the detail page.
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from equalnash.site.builder import build


def _ev(eid: str, delta: int, title: str, orgs: list[str], posts: int) -> dict:
    d = _dt.date.today() + _dt.timedelta(days=delta)
    return {
        "id": eid,
        "title": title,
        "starts_at": f"{d}T17:00",
        "ends_at": None,
        "all_day": 0,
        "venue": "Scarritt Bennett Center",
        "address": "1008 19th Ave S",
        "cost": "free",
        "description": "An afternoon of conversation.",
        "registration_url": "https://ex.org/r",
        "confidence": 0.95,
        "sources": [
            {"account": o, "permalink": f"https://instagram.com/p/{o}", "is_canonical": 1}
            for o in orgs
        ],
        "accounts": orgs,
        "org_count": len(orgs),
        "post_count": posts,
        "posts": [
            {
                "account": orgs[j % len(orgs)],
                "permalink": f"https://instagram.com/p/x{j}",
                "posted_at": f"{d - _dt.timedelta(days=j + 1)}T12:00:00",
                "post_id": f"x{j}",
            }
            for j in range(posts)
        ],
    }


def test_each_event_gets_a_page(tmp_path: Path):
    hist = [
        _ev("a1", -5, "Past Rally", ["tnjustice"], 1),
        _ev("a2", 4, "Coalition Breakfast", ["nashvillemlkday", "tnjustice"], 3),
    ]
    out = build([hist[1]], tmp_path / "s", all_events=hist)
    assert (out / "events" / "a1.html").exists()
    assert (out / "events" / "a2.html").exists()


def test_multi_org_event_is_one_listing_with_every_org_credited(tmp_path: Path):
    orgs = ["nashvillemlkday", "standupnashville", "tnjustice"]
    e = _ev("m1", 4, "Coalition Breakfast", orgs, 5)
    out = build([e], tmp_path / "s", all_events=[e])

    index = (out / "index.html").read_text()
    # One listing, not three. Since the 2026-12-20 redesign the title also
    # appears as a mark in the month grid that links down to it, and since
    # 2026-12-31 as a mark in the seven-day strip above the grids (this event
    # is four days out), so count the listing headings rather than the raw
    # string.
    assert index.count("<h3><a href") == 1
    assert index.count("Coalition Breakfast") == 3  # listing + grid mark + strip mark
    assert "3 orgs" in index  # badge shows the org count
    for o in orgs:
        assert f"@{o}" in index  # each credited once
        assert index.count(f"@{o}") == 1

    page = (out / "events" / "m1.html").read_text()
    assert "Announced by 3 organizations" in page
    assert page.count('class="permalink"') == 5  # every post listed here


def test_titles_link_to_the_detail_page_everywhere(tmp_path: Path):
    e = _ev("L1", 4, "Linked Event", ["tnjustice"], 1)
    out = build([e], tmp_path / "s", all_events=[e])
    assert "/events/L1.html" in (out / "index.html").read_text()
    month = out / "calendar" / f"{_dt.date.today() + _dt.timedelta(days=4):%Y-%m}.html"
    assert "/events/L1.html" in month.read_text()


def test_single_org_event_shows_no_count_badge(tmp_path: Path):
    e = _ev("s1", 4, "Solo Event", ["tnjustice"], 1)
    out = build([e], tmp_path / "s", all_events=[e])
    assert 'class="orgs"' not in (out / "index.html").read_text()


def test_past_event_page_says_so(tmp_path: Path):
    e = _ev("p1", -5, "Finished Event", ["tnjustice"], 1)
    out = build([], tmp_path / "s", all_events=[e])
    page = (out / "events" / "p1.html").read_text()
    assert "already happened" in page
    assert re.search(r'class="event-detail[^"]*is-past', page)
