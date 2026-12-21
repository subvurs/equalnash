"""Parsing and validation guards around the model's output."""

from __future__ import annotations

import datetime as _dt

from equalnash.extract import _clean_time, _parse_array, _valid_date


def test_parses_plain_array():
    assert _parse_array('[{"title":"x"}]') == [{"title": "x"}]


def test_strips_code_fences():
    assert _parse_array('```json\n[{"title":"x"}]\n```') == [{"title": "x"}]


def test_recovers_array_from_surrounding_prose():
    assert _parse_array('Sure!\n[{"title":"x"}]\nHope that helps') == [{"title": "x"}]


def test_single_object_is_wrapped():
    assert _parse_array('{"title":"x"}') == [{"title": "x"}]


def test_time_validation():
    assert _clean_time("9:05") == "09:05"
    assert _clean_time("17:00") == "17:00"
    assert _clean_time("5pm") is None
    assert _clean_time("25:00") is None
    assert _clean_time(None) is None


def test_date_window_rejects_hallucinated_years():
    posted = _dt.date(2026, 12, 19)
    assert _valid_date("2026-12-20", posted=posted) == "2026-12-20"
    assert _valid_date("2027-01-15", posted=posted) == "2027-01-15"
    assert _valid_date("2025-01-15", posted=posted) is None  # past year
    assert _valid_date("2030-01-15", posted=posted) is None  # beyond horizon
    assert _valid_date("not-a-date", posted=posted) is None


def test_slightly_past_dates_allowed_for_late_reads():
    # A post read a day or two after an event still resolves; the site filters
    # past events out, but the extractor should not silently drop them.
    posted = _dt.date(2026, 12, 19)
    assert _valid_date("2026-12-17", posted=posted) == "2026-12-17"
    assert _valid_date("2026-12-10", posted=posted) is None


def test_prefilter_keeps_event_captions():
    from equalnash.extract import looks_like_event

    assert looks_like_event(
        "Join us this Third Thursday for our holiday social at Umami Thai in Hermitage! "
        "We'll be there from 5 to 8pm."
    )
    assert looks_like_event(
        "Nashville Regional Roundtable on Friday, December 4. Bringing together advocates, "
        "educators, families and community members from across the region."
    )


def test_prefilter_skips_non_events():
    from equalnash.extract import looks_like_event

    assert not looks_like_event("Thank you to everyone who donated. Link in bio.")
    assert not looks_like_event("short")
    assert not looks_like_event(
        "We are hiring a bilingual case manager to support families across Davidson County. "
        "Competitive salary and benefits. Apply through the careers page on our website."
    )
