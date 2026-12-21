"""Twice-weekly posting, and choosing what each post carries.

Event density is lumpy. On the December 2026 corpus the next fourteen days
held two events while the week of MLK day held eleven, so a fixed window would
publish a near-empty post one week and bury nine events the next.
"""

from __future__ import annotations

import datetime as _dt

import pytest

from equalnash import db, pipeline
from equalnash.config import get_settings


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _add(eid: str, days_out: int, status: str = "draft") -> None:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    db.upsert_event(
        {
            "id": eid,
            "title": f"Event {eid}",
            "starts_at": f"{d}T18:00",
            "ends_at": None,
            "all_day": 0,
            "venue": "V",
            "address": "",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "status": status,
        },
        [(f"p-{eid}", "tnjustice")],
    )


def test_posting_days_are_monday_and_thursday():
    s = get_settings()
    assert s.posting_days == {0, 3}
    assert pipeline.is_posting_day(_dt.date(2026, 12, 21))  # Monday
    assert pipeline.is_posting_day(_dt.date(2026, 12, 24))  # Thursday
    assert not pipeline.is_posting_day(_dt.date(2026, 12, 22))  # Tuesday
    assert not pipeline.is_posting_day(_dt.date(2026, 12, 26))  # Saturday


def test_everything_imminent_is_always_included(store):
    """An event three days out is the point of the post, featured before or not."""
    for i, d in enumerate([1, 2, 3, 6]):
        _add(f"near{i}", d)
    chosen = pipeline.events_for_post()
    assert {e["id"] for e in chosen} == {"near0", "near1", "near2", "near3"}


def test_window_stretches_when_the_near_term_is_quiet(store):
    """Two events this fortnight and nine next month: reach out for them."""
    _add("soon", 5)
    for i in range(9):
        _add(f"far{i}", 25 + i)
    chosen = pipeline.events_for_post()
    assert len(chosen) == get_settings().post_target_events
    assert "soon" in {e["id"] for e in chosen}


def test_a_busy_near_term_is_not_diluted_by_distant_events(store):
    for i in range(9):
        _add(f"near{i}", i % 7)
    for i in range(5):
        _add(f"far{i}", 40)
    chosen = pipeline.events_for_post()
    assert all(e["id"].startswith("near") for e in chosen)


def test_too_little_to_post_returns_nothing(store):
    _add("lonely", 3)
    assert pipeline.events_for_post() == []  # one event is not a roundup


def test_pending_submissions_never_reach_a_post(store):
    _add("ok1", 2)
    _add("ok2", 3)
    _add("unreviewed", 4, status="pending")
    assert "unreviewed" not in {e["id"] for e in pipeline.events_for_post()}


def test_recently_featured_events_yield_to_fresh_ones(store):
    """Two posts a week drawing from a 45-day window would otherwise repeat."""
    for i in range(12):
        _add(f"far{i}", 20 + i)
    first = pipeline.events_for_post()
    db.record_publication("instagram", "k1", "m1", {"events": [e["id"] for e in first]})
    second = pipeline.events_for_post()
    assert {e["id"] for e in second} != {e["id"] for e in first}


def test_results_are_in_date_order(store):
    for i, d in enumerate([9, 2, 30, 5]):
        _add(f"e{i}", d)
    chosen = pipeline.events_for_post()
    assert [e["starts_at"] for e in chosen] == sorted(e["starts_at"] for e in chosen)


def test_a_far_event_cannot_be_republished_forever(store):
    """Without a cap a quiet stretch republishes itself: a twelve-post
    simulation produced five identical posts in a row."""
    for i in range(4):
        _add(f"far{i}", 25 + i)
    cap = get_settings().post_max_repeats
    seen = []
    for n in range(cap + 2):
        chosen = pipeline.events_for_post()
        seen.append({e["id"] for e in chosen})
        if chosen:
            db.record_publication(
                "instagram", f"k{n}", f"m{n}", {"events": [e["id"] for e in chosen]}
            )
    counts = db.event_feature_counts()
    assert counts and max(counts.values()) <= cap
    assert seen[-1] == set(), "a pool exhausted by the repeat cap should post nothing"


def test_imminent_events_are_exempt_from_the_repeat_cap(store):
    """A reminder days before an event is the most useful thing a roundup does."""
    _add("soon1", 2)
    _add("soon2", 4)
    cap = get_settings().post_max_repeats
    for n in range(cap + 3):
        chosen = pipeline.events_for_post()
        assert {e["id"] for e in chosen} == {"soon1", "soon2"}
        db.record_publication("instagram", f"k{n}", f"m{n}", {"events": [e["id"] for e in chosen]})


def test_span_label_matches_what_the_post_actually_covers(store):
    _add("a", 2)
    _add("b", 5)
    assert pipeline.post_span(pipeline.events_for_post()) == "This week"
    _add("c", 30)
    span = pipeline.post_span(pipeline.events_for_post())
    assert span != "This week" and " to " in span


def _cap_ev(i: int, days_out: int, *, today: _dt.date | None = None) -> dict:
    dd = (today or _dt.date.today()) + _dt.timedelta(days=days_out)
    return {
        "id": f"e{i}",
        "title": f"Event {i}",
        "starts_at": f"{dd}T17:00",
        "all_day": 0,
        "venue": "V",
        "accounts": ["tnjustice"],
    }


def test_caption_separates_imminent_from_later():
    from equalnash.publish import _later_heading, build_instagram_caption

    far = [_cap_ev(2, 25)]
    cap = build_instagram_caption([_cap_ev(1, 3), *far], site_url="https://x")
    assert "THIS WEEK" in cap
    # The second heading names the month the far events are actually in, which
    # may or may not be the current one depending on today's date.
    assert _later_heading(far, today=_dt.date.today()) in cap

    # A post entirely in the near term needs no headings at all.
    cap2 = build_instagram_caption([_cap_ev(1, 3), _cap_ev(2, 5)], site_url="https://x")
    assert "THIS WEEK" not in cap2 and "LATER THIS MONTH" not in cap2


def test_later_heading_names_the_month_it_actually_covers():
    """ "LATER THIS MONTH" was wrong whenever a post reached into the next month.

    The December 20 2026 preview headed a run of January 10-16 events "LATER
    THIS MONTH", which is simply false to a reader.
    """
    from equalnash.publish import _later_heading

    dec = _dt.date(2026, 12, 20)
    same_month = [_cap_ev(1, 8, today=dec)]  # Dec 28
    next_month = [_cap_ev(2, 21, today=dec), _cap_ev(3, 27, today=dec)]  # Jan 10, Jan 16
    spanning = [_cap_ev(4, 8, today=dec), _cap_ev(5, 27, today=dec)]  # Dec 28 -> Jan 16

    assert _later_heading(same_month, today=dec) == "LATER THIS MONTH"
    assert _later_heading(next_month, today=dec) == "IN JANUARY"
    assert _later_heading(spanning, today=dec) == "DECEMBER INTO JANUARY"


def test_the_disclaimer_survives_a_caption_that_has_to_be_truncated():
    """The footer is budgeted first, not appended and then cut.

    The disclaimer used to sit at the very end of a caption that was truncated
    from the end, so it was the first thing to go. It is also
    `submissions.OWN_CAPTION_MARKER`, the backup guard against the pipeline
    ingesting its own posts through the submission hashtag, so truncation must
    never be able to remove it.
    """
    from equalnash.publish import IG_CAPTION_LIMIT, SUBMISSION_PROMPT, build_instagram_caption
    from equalnash.submissions import OWN_CAPTION_MARKER

    fat = []
    for i in range(40):
        ev = _cap_ev(i, 2 + (i % 5))
        ev["title"] = f"Event {i} " + "with a very long descriptive title " * 4
        ev["venue"] = "A venue with a notably long name, Nashville, Tennessee"
        fat.append(ev)
    cap = build_instagram_caption(fat, site_url="https://x")

    assert len(cap) <= IG_CAPTION_LIMIT
    assert OWN_CAPTION_MARKER in cap
    assert SUBMISSION_PROMPT in cap
    assert "link in bio" in cap
