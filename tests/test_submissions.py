"""Submitted events must not reach the public until a human says so.

The curated source list is vetted; the hashtag is open to anyone. The status
gate is the only thing between an unknown account's post and the calendar, so
it is tested from both directions.
"""

from __future__ import annotations

import datetime as _dt

import pytest

from equalnash import db
from equalnash.config import get_settings


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _event(eid: str, status: str, days: int = 5) -> dict:
    d = _dt.date.today() + _dt.timedelta(days=days)
    return {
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
    }


def test_pending_events_are_withheld_from_the_site(store):
    db.upsert_event(_event("ok1", "draft"), [("p1", "tnjustice")])
    db.upsert_event(_event("sub1", "pending"), [("p2", "submitted")])
    visible = {e["id"] for e in db.list_events()}
    assert "ok1" in visible
    assert "sub1" not in visible


def test_approving_publishes_it(store):
    db.upsert_event(_event("sub2", "pending"), [("p3", "submitted")])
    assert "sub2" not in {e["id"] for e in db.list_events()}
    db.set_event_status("sub2", "approved")
    assert "sub2" in {e["id"] for e in db.list_events()}


def test_rejected_stays_hidden_forever(store):
    db.upsert_event(_event("sub3", "pending"), [("p4", "submitted")])
    db.set_event_status("sub3", "rejected")
    assert "sub3" not in {e["id"] for e in db.list_events()}
    assert "sub3" not in {e["id"] for e in db.pending_events()}


def test_pending_queue_lists_only_what_needs_a_decision(store):
    db.upsert_event(_event("d1", "draft"), [("p5", "tnjustice")])
    db.upsert_event(_event("p1", "pending"), [("p6", "submitted")])
    db.upsert_event(_event("a1", "approved"), [("p7", "submitted")])
    assert {e["id"] for e in db.pending_events()} == {"p1"}


def test_a_reviewed_post_is_not_offered_again(store):
    """A rejected post sits inside the hashtag's 24-hour window for a while;
    it must not come back for review on every run during that time."""
    from equalnash.meta_client import IGPost

    post = IGPost(
        id="m1",
        account="submitted",
        caption="x" * 60,
        timestamp=_dt.datetime.now(_dt.UTC).isoformat(),
        permalink="https://x",
    )
    db.save_posts([post])
    assert not db.submission_already_seen("m1")
    db.mark_extracted(["m1"])
    assert db.submission_already_seen("m1")


def test_hashtags_parse_from_config(monkeypatch):
    monkeypatch.setenv("EN_SUBMISSION_HASHTAGS", " #equalnashville , equalnash ")
    get_settings.cache_clear()
    assert get_settings().hashtags == ["equalnashville", "equalnash"]
    get_settings.cache_clear()


def test_our_own_post_is_never_ingested_as_a_submission(store):
    """The caption ends with the submission hashtag so organizations know how
    to get listed, which puts our own post into the search we read. Ingesting
    it would re-extract the events we just announced and file them for review
    as if a stranger had sent them."""
    from equalnash.submissions import OWN_CAPTION_MARKER

    db.record_publication("instagram", "2026-12-20", "media_abc", {"events": ["e1"]})
    assert "media_abc" in db.published_media_ids()

    ours = db.published_media_ids()
    feed = [
        {"id": "media_abc", "caption": "ours by id"},
        {"id": "other_1", "caption": f"a real submission. {OWN_CAPTION_MARKER} quoted oddly"},
        {"id": "other_2", "caption": "a genuine submission #equalnashville"},
    ]
    kept = [
        m
        for m in feed
        if str(m["id"]) not in ours and OWN_CAPTION_MARKER not in (m["caption"] or "")
    ]
    assert [m["id"] for m in kept] == ["other_2"]


def test_caption_carries_the_submission_prompt_and_no_dashes():
    import datetime as _d

    from equalnash.publish import SUBMISSION_PROMPT_TAG, build_instagram_caption

    t = _d.date.today() + _d.timedelta(days=4)
    evs = [
        {
            "id": "a",
            "title": "Rally – Downtown",
            "starts_at": f"{t}T17:00",
            "all_day": 0,
            "venue": "Plaza",
            "accounts": ["tnjustice"],
        }
    ]
    cap = build_instagram_caption(evs, site_url="https://x")
    assert SUBMISSION_PROMPT_TAG in cap
    assert "—" not in cap and "–" not in cap
    # The date sits alone on its own line, upper case, for emphasis without
    # Unicode pseudo-bold (a WCAG F87 failure).
    assert any(line.strip().startswith(t.strftime("%a").upper()) for line in cap.split("\n"))


def test_the_prompt_promises_a_review_not_a_listing():
    """Every submission goes to a human and some will not fit. Promising
    inclusion in the post itself would be a commitment we cannot keep."""
    from equalnash.publish import SUBMISSION_PROMPT, SUBMISSION_PROMPT_TAG

    assert SUBMISSION_PROMPT_TAG in SUBMISSION_PROMPT
    assert "review" in SUBMISSION_PROMPT.lower()
    for promise in ("will include", "will add", "will post", "will feature"):
        assert promise not in SUBMISSION_PROMPT.lower()


def test_both_captions_carry_the_same_prompt():
    import datetime as _d

    from equalnash.publish import (
        SUBMISSION_PROMPT,
        build_facebook_message,
        build_instagram_caption,
    )

    t = _d.date.today() + _d.timedelta(days=4)
    evs = [
        {
            "id": "a",
            "title": "Rally",
            "starts_at": f"{t}T17:00",
            "all_day": 0,
            "venue": "Plaza",
            "accounts": ["tnjustice"],
        }
    ]
    assert SUBMISSION_PROMPT in build_instagram_caption(evs, site_url="https://x")
    assert SUBMISSION_PROMPT in build_facebook_message(evs)
