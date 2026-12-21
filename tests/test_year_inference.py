"""Regression: a bare month-and-day must not be pushed a year forward.

Observed on the December 2026 corpus. The extraction prompt told the model to
pick the year that kept a date in the future, so "Thursday, November 18" in a
post dated 2026-11-19 became 2027-11-18 — a finished event resurrected as an
upcoming one, 364 days out. Four of nineteen events were wrong this way, and
every one slipped past the past-event filter, because a wrong date in the
future is still in the future.
"""

from __future__ import annotations

import datetime as _dt

from equalnash.extract import YEAR_SUSPECT_DAYS, _valid_date


def test_bare_date_just_after_the_post_is_pulled_back():
    posted = _dt.date(2026, 11, 19)
    assert _valid_date("2027-11-18", posted=posted) == "2026-11-18"


def test_each_observed_case_is_corrected():
    for posted, model_said, expected in [
        (_dt.date(2026, 10, 25), "2027-10-22", "2026-10-22"),
        (_dt.date(2026, 11, 19), "2027-11-18", "2026-11-18"),
        (_dt.date(2026, 11, 20), "2027-11-20", "2026-11-20"),
        (_dt.date(2026, 12, 2), "2027-12-01", "2026-12-01"),
    ]:
        assert _valid_date(model_said, posted=posted) == expected


def test_genuine_near_future_is_untouched():
    posted = _dt.date(2026, 12, 19)
    assert _valid_date("2027-01-18", posted=posted) == "2027-01-18"  # +30d
    assert _valid_date("2027-03-01", posted=posted) == "2027-03-01"  # +72d
    assert _valid_date("2026-12-26", posted=posted) == "2026-12-26"  # +7d


def test_the_suspect_threshold_is_where_behaviour_changes():
    posted = _dt.date(2026, 1, 1)
    inside = (posted + _dt.timedelta(days=YEAR_SUSPECT_DAYS - 1)).isoformat()
    assert _valid_date(inside, posted=posted) == inside


def test_a_genuine_long_range_announcement_survives():
    """The pull-back only fires when the earlier year is plausibly *recent*.

    An event genuinely 300 days out shifts to 65 days BEFORE the post, which
    is outside the accepted window, so the correction is declined and the real
    date is kept. That is what keeps the guard from eating legitimate
    save-the-date posts: it only rewrites a year when doing so lands the event
    near the post that announced it.
    """
    posted = _dt.date(2026, 1, 1)
    far = (posted + _dt.timedelta(days=300)).isoformat()
    assert _valid_date(far, posted=posted) == far


def test_past_dates_well_before_the_post_are_still_rejected():
    posted = _dt.date(2026, 12, 19)
    assert _valid_date("2026-11-01", posted=posted) is None
