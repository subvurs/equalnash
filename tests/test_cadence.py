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
    """An event three days out is the point of the post."""
    for i, d in enumerate([1, 2, 3, 6]):
        _add(f"near{i}", d)
    chosen = pipeline.events_for_post()
    assert {e["id"] for e in chosen} == {"near0", "near1", "near2", "near3"}


def test_everything_inside_the_window_is_included(store):
    """Nine imminent events and five distant ones: all fourteen go out.

    Distant events used to be trimmed to fill the carousel. Now the set is
    the whole window and `split_posts` decides how many carousels it takes.
    """
    for i in range(9):
        _add(f"near{i}", i % 7)
    for i in range(5):
        _add(f"far{i}", 40)
    chosen = pipeline.events_for_post()
    assert len(chosen) == 14
    assert len(pipeline.split_posts(chosen)) == 2


def test_nothing_past_the_window_is_reached_for(store):
    _add("in1", 5)
    _add("in2", get_settings().post_max_window_days)
    _add("out", get_settings().post_max_window_days + 1)
    assert {e["id"] for e in pipeline.events_for_post()} == {"in1", "in2"}


def test_too_little_to_post_returns_nothing(store):
    _add("lonely", 3)
    assert pipeline.events_for_post() == []  # one event is not a roundup


def test_pending_submissions_never_reach_a_post(store):
    _add("ok1", 2)
    _add("ok2", 3)
    _add("unreviewed", 4, status="pending")
    assert "unreviewed" not in {e["id"] for e in pipeline.events_for_post()}


def test_posting_history_does_not_change_the_selection(store):
    """Every upcoming event is in every post, however often it has been shown.

    A repeat cap ran for the first two real posts (Dec 21 and 24, 2026) and
    was dropped: the two posts of one week carried nine events each but only
    three in common, which read as events going missing.
    """
    for i in range(12):
        _add(f"ev{i}", 5 + i)
    first = pipeline.events_for_post()
    for n in range(5):
        db.record_publication("instagram", f"k{n}", f"m{n}", {"events": [e["id"] for e in first]})
    again = pipeline.events_for_post()
    assert [e["id"] for e in again] == [e["id"] for e in first]


def test_results_are_in_date_order(store):
    for i, d in enumerate([9, 2, 30, 5]):
        _add(f"e{i}", d)
    chosen = pipeline.events_for_post()
    assert [e["starts_at"] for e in chosen] == sorted(e["starts_at"] for e in chosen)


def test_split_posts_is_balanced_and_keeps_date_order(store):
    """Ten events are two carousels of five, not nine and a lonely one."""
    per = get_settings().post_target_events
    assert per == 9

    def ids(n):
        return [
            {"id": f"e{i:02d}", "starts_at": f"2027-01-{1 + i // 2:02d}T18:00"} for i in range(n)
        ]

    assert [len(b) for b in pipeline.split_posts(ids(9))] == [9]
    assert [len(b) for b in pipeline.split_posts(ids(10))] == [5, 5]
    assert [len(b) for b in pipeline.split_posts(ids(15))] == [8, 7]
    assert [len(b) for b in pipeline.split_posts(ids(19))] == [7, 6, 6]
    assert pipeline.split_posts([]) == []
    batches = pipeline.split_posts(ids(15))
    flat = [e["id"] for b in batches for e in b]
    assert flat == [e["id"] for e in ids(15)], "order preserved, nothing dropped or doubled"
    # Each carousel covers a contiguous run of dates, so its cover can say which.
    assert batches[0][-1]["starts_at"] <= batches[1][0]["starts_at"]


def test_no_carousel_is_ever_smaller_than_the_posting_minimum(store):
    s = get_settings()
    for n in range(s.post_min_events, 60):
        rows = [{"id": str(i), "starts_at": "2027-01-01T18:00"} for i in range(n)]
        sizes = [len(b) for b in pipeline.split_posts(rows)]
        assert all(s.post_min_events <= k <= s.post_target_events for k in sizes), (n, sizes)
        assert sum(sizes) == n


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


def test_a_caption_says_which_post_of_the_day_it_is():
    from equalnash.publish import build_instagram_caption

    evs = [_cap_ev(1, 3), _cap_ev(2, 5)]
    alone = build_instagram_caption(evs, site_url="https://x")
    assert "(1 of" not in alone and alone.splitlines()[0] == "Community events in Nashville."
    second = build_instagram_caption(evs, site_url="https://x", part=2, parts=3)
    assert second.splitlines()[0] == "Community events in Nashville (2 of 3)."


def test_the_caption_is_not_trimmed_to_a_carousel_on_its_own():
    """Splitting is upstream; the caption carries every event it is given."""
    from equalnash.publish import build_instagram_caption

    evs = [_cap_ev(i, 2 + i % 5) for i in range(12)]
    cap = build_instagram_caption(evs, site_url="https://x")
    assert all(f"Event {i}" in cap for i in range(12))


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
