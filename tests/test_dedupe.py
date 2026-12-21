"""Deduplication is the load-bearing logic, so it is tested directly.

The scenarios are taken from what the December 2026 screening actually showed:
one account posting six vendor spotlights for a single market, and several
organizations announcing one coalition rally.
"""

from __future__ import annotations

from equalnash.dedupe import candidate_to_event, event_id, group
from equalnash.extract import Candidate


def c(title, date, account, post_id, **kw):
    return Candidate(
        title=title,
        date=date,
        start_time=kw.get("start_time"),
        end_time=kw.get("end_time"),
        venue=kw.get("venue", ""),
        address=kw.get("address", ""),
        description=kw.get("description", ""),
        cost=kw.get("cost", ""),
        registration_url=kw.get("registration_url", ""),
        confidence=kw.get("confidence", 0.8),
        post_id=post_id,
        account=account,
        permalink=f"https://instagram.com/p/{post_id}",
    )


def test_event_id_is_stable_and_order_insensitive():
    assert event_id("2027-01-15", "MLK Day March") == event_id("2027-01-15", "march mlk day")
    assert event_id("2027-01-15", "MLK Day March") != event_id("2027-01-16", "MLK Day March")


def test_same_event_from_several_accounts_merges_once():
    cands = [
        c(
            "Coalition Rally for Housing",
            "2027-01-20",
            "standupnashville",
            "p1",
            start_time="17:00",
        ),
        c("Housing Coalition Rally", "2027-01-20", "tnjustice", "p2", venue="Legislative Plaza"),
        c("Rally for Housing Coalition", "2027-01-20", "noah.nashville", "p3"),
    ]
    out = group(cands)
    assert len(out) == 1
    event, members = out[0]
    assert len(members) == 3
    assert {m[1] for m in members} == {"standupnashville", "tnjustice", "noah.nashville"}
    # Detail from the second post fills a gap the first left.
    assert event["venue"] == "Legislative Plaza"
    # Corroboration raises confidence above any single report.
    assert event["confidence"] > 0.8


def test_vendor_spotlights_collapse_into_the_market():
    cands = [
        c("615 Asian Market", "2027-02-06", "apimidtn", f"v{i}", venue="L&L Market")
        for i in range(6)
    ]
    out = group(cands)
    assert len(out) == 1
    assert len(out[0][1]) == 6


def test_distinct_events_on_the_same_day_stay_separate():
    cands = [
        c("Know Your Rights Workshop", "2027-01-20", "tnimmigrant", "p1"),
        c("Queer Testimony Service", "2027-01-20", "hrc_nash", "p2"),
    ]
    assert len(group(cands)) == 2


def test_same_title_different_dates_stay_separate():
    cands = [
        c("Know Your Rights Workshop", "2027-01-20", "tnimmigrant", "p1"),
        c("Know Your Rights Workshop", "2027-02-20", "tnimmigrant", "p2"),
    ]
    assert len(group(cands)) == 2


def test_venue_assist_merges_weaker_title_overlap():
    cands = [
        c("Holiday Social", "2027-01-08", "apimidtn", "p1", venue="Umami Thai Hermitage"),
        c("Third Thursday Social", "2027-01-08", "apimidtn", "p2", venue="Umami Thai Hermitage"),
    ]
    assert len(group(cands)) == 1


def test_folds_into_an_existing_event_from_a_previous_run():
    prior = candidate_to_event(c("Coalition Rally for Housing", "2027-01-20", "x", "old"))
    new = [c("Housing Coalition Rally", "2027-01-20", "tnjustice", "p9", address="301 6th Ave N")]
    out = group(new, existing=[prior])
    assert len(out) == 1
    event, members = out[0]
    assert event["id"] == prior["id"]  # id survives, no duplicate created
    assert event["address"] == "301 6th Ave N"
    assert [m[0] for m in members] == ["p9"]


def test_events_with_no_new_posts_are_not_returned():
    prior = candidate_to_event(c("Old Event", "2027-01-20", "x", "old"))
    assert group([], existing=[prior]) == []


def test_untimed_event_is_marked_all_day_then_upgraded():
    first = c("Volunteer Shift", "2027-03-01", "thenashvillefoodproject", "p1")
    ev = candidate_to_event(first)
    assert ev["all_day"] == 1
    later = c("Volunteer Shift", "2027-03-01", "thenashvillefoodproject", "p2", start_time="09:30")
    out = group([later], existing=[ev])
    assert out[0][0]["all_day"] == 0
    assert out[0][0]["starts_at"].endswith("T09:30")


def test_same_venue_same_day_but_hours_apart_stays_separate():
    """Venue agreement must not merge a morning workshop into an evening rally."""
    morning = c(
        "Morning Yoga",
        "2027-03-02",
        "oasiscenternashville",
        "p1",
        venue="Oasis Center",
        start_time="09:00",
    )
    evening = c(
        "Morning Meeting",
        "2027-03-02",
        "oasiscenternashville",
        "p2",
        venue="Oasis Center",
        start_time="19:00",
    )
    assert len(group([morning, evening])) == 2


def test_same_venue_close_times_merges():
    a = c("Holiday Social", "2027-01-08", "apimidtn", "p1", venue="Umami Thai", start_time="17:00")
    b = c(
        "Third Thursday Social",
        "2027-01-08",
        "apimidtn",
        "p2",
        venue="Umami Thai",
        start_time="18:00",
    )
    assert len(group([a, b])) == 1


def test_merge_never_overwrites_a_known_value():
    """A later, vaguer announcement must not blank out detail we already have."""
    first = c(
        "Rally",
        "2027-02-01",
        "a",
        "p1",
        venue="Legislative Plaza",
        address="301 6th Ave N",
        cost="free",
    )
    ev = candidate_to_event(first)
    vague = c("Rally", "2027-02-01", "b", "p2")  # no venue, address or cost
    out = group([vague], existing=[ev])
    merged = out[0][0]
    assert merged["venue"] == "Legislative Plaza"
    assert merged["address"] == "301 6th Ave N"
    assert merged["cost"] == "free"


def test_same_venue_same_clock_time_merges_however_the_titles_differ():
    """Observed: two posts for one MLK worship service at Fifteenth Avenue
    Baptist Church, both 18:30, sharing only the word 'worship'."""
    a = c(
        "MLK Week Worship",
        "2027-01-14",
        "nashvillemlkday",
        "p1",
        venue="Fifteenth Avenue Baptist Church",
        start_time="18:30",
    )
    b = c(
        "Inspiring Evening of Worship for Dr. Martin Luther King Jr.",
        "2027-01-14",
        "nashvillemlkday",
        "p2",
        venue="Fifteenth Avenue Baptist Church",
        start_time="18:30",
    )
    assert len(group([a, b])) == 1


def test_same_venue_different_clock_time_still_separate():
    a = c(
        "Morning Service",
        "2027-01-14",
        "x",
        "p1",
        venue="Fifteenth Avenue Baptist Church",
        start_time="09:00",
    )
    b = c(
        "Evening Service",
        "2027-01-14",
        "x",
        "p2",
        venue="Fifteenth Avenue Baptist Church",
        start_time="18:30",
    )
    assert len(group([a, b])) == 2


def test_similar_events_compares_two_stored_rows():
    """The re-merge pass needs stored-vs-stored matching, not candidate-vs-stored."""
    from equalnash.dedupe import similar_events

    a = candidate_to_event(
        c(
            "MLK Week Worship",
            "2027-01-14",
            "x",
            "p1",
            venue="Fifteenth Avenue Baptist Church",
            start_time="18:30",
        )
    )
    b = candidate_to_event(
        c(
            "Inspiring Evening of Worship for Dr. Martin Luther King Jr.",
            "2027-01-14",
            "x",
            "p2",
            venue="Fifteenth Avenue Baptist Church",
            start_time="18:30",
        )
    )
    assert similar_events(a, b)

    different_day = candidate_to_event(
        c(
            "MLK Week Worship",
            "2027-01-15",
            "x",
            "p3",
            venue="Fifteenth Avenue Baptist Church",
            start_time="18:30",
        )
    )
    assert not similar_events(a, different_day)

    different_time = candidate_to_event(
        c(
            "Morning Service",
            "2027-01-14",
            "x",
            "p4",
            venue="Fifteenth Avenue Baptist Church",
            start_time="09:00",
        )
    )
    assert not similar_events(a, different_time)
