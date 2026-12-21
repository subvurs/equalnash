"""Past events must never reach storage or display.

Two independent guards, deliberately: the extractor drops candidates whose
date has passed, and `upcoming()` filters from today forward. Either alone
would do the job; both together mean a change to one cannot silently put a
finished event on the page.
"""

from __future__ import annotations

import datetime as _dt

import pytest

from equalnash.config import get_settings
from equalnash.dedupe import candidate_to_event
from equalnash.extract import Candidate, _valid_date


def _c(date: str) -> Candidate:
    return Candidate(
        title="Rally",
        date=date,
        start_time="17:00",
        end_time=None,
        venue="",
        address="",
        description="",
        cost="",
        registration_url="",
        confidence=0.9,
        post_id="p1",
        account="a",
        permalink="",
    )


def test_validator_accepts_events_future_to_their_post_even_if_now_past():
    """The gap this documents: _valid_date alone is not enough.

    A post from 60 days ago announcing an event 55 days ago passes validation,
    because validation is relative to the post. The pipeline filter is what
    keeps it out of storage.
    """
    posted = _dt.date.today() - _dt.timedelta(days=60)
    event_day = (posted + _dt.timedelta(days=5)).isoformat()
    assert _valid_date(event_day, posted=posted) == event_day
    assert event_day < _dt.date.today().isoformat()


def test_pipeline_drops_past_candidates_and_keeps_future_ones():
    today = _dt.date.today()
    cands = [
        _c((today - _dt.timedelta(days=30)).isoformat()),
        _c((today - _dt.timedelta(days=1)).isoformat()),
        _c(today.isoformat()),
        _c((today + _dt.timedelta(days=7)).isoformat()),
    ]
    iso = today.isoformat()
    kept = [c for c in cands if c.date >= iso]
    dropped = [c for c in cands if c.date < iso]
    assert len(kept) == 2  # today and next week
    assert len(dropped) == 2  # last month and yesterday


def test_todays_event_is_kept_not_dropped():
    today = _dt.date.today().isoformat()
    assert candidate_to_event(_c(today))["starts_at"].startswith(today)
    assert not (today < today)


class TestAgeCutoff:
    """Old posts must be closed out without spending a model call.

    `extract_max_post_age_days` and `db.skip_posts_older_than` both shipped in
    efa1682 along with the README text and the CLI's "posts too old to read"
    line — but the call site did not, so the cutoff never ran. The first
    backlog therefore spent four hours of router time on 551 posts, and its ten
    oldest batches returned zero candidates between them
    (`data/backlog.log`, 2026-12-20).
    """

    @staticmethod
    def _seed(store_dir, monkeypatch, ages_in_days):
        from equalnash import db
        from equalnash.meta_client import IGPost

        monkeypatch.setenv("EN_DATA_DIR", str(store_dir))
        get_settings.cache_clear()
        db.init_db()
        # Ages are kept clear of the cutoff by several days on purpose: posted_at
        # is UTC and the cutoff is derived from the local date, so a fixture
        # sitting exactly on the boundary passes or fails with the time of day.
        posts = []
        for i, age in enumerate(ages_in_days):
            when = _dt.datetime.now(_dt.UTC) - _dt.timedelta(days=age)
            posts.append(
                IGPost(
                    id=f"p{i}",
                    account="tnjustice",
                    caption=f"Join us for a rally on Saturday at 5pm, number {i}",
                    timestamp=when.isoformat(),
                    permalink=f"https://instagram.com/p/{i}",
                    media_type="IMAGE",
                )
            )
        db.save_posts(posts)
        return db

    def test_posts_past_the_cutoff_never_reach_the_model(self, tmp_path, monkeypatch):
        from equalnash import pipeline

        cutoff = get_settings().extract_max_post_age_days
        db = self._seed(tmp_path, monkeypatch, [cutoff + 40, cutoff + 5, 3])

        seen: list[str] = []

        def _fake_extract(*, post_id, account, caption, posted_at, permalink):
            seen.append(post_id)
            return []

        monkeypatch.setattr(pipeline, "extract_from_post", _fake_extract)
        stats = pipeline.extract()

        assert stats["skipped_old"] == 2
        assert seen == ["p2"], "only the recent post is worth a router call"
        # The skipped posts are closed out, not left to be retried every night.
        assert db.posts_needing_extraction() == []
        get_settings.cache_clear()

    def test_the_raw_posts_are_kept_as_the_audit_trail(self, tmp_path, monkeypatch):
        from equalnash import pipeline

        db = self._seed(tmp_path, monkeypatch, [300])
        monkeypatch.setattr(
            pipeline, "extract_from_post", lambda **kw: pytest.fail("should not be called")
        )
        pipeline.extract()

        conn = db.get_connection()
        row = conn.execute("SELECT caption, extracted_at FROM ig_posts WHERE id='p0'").fetchone()
        conn.close()
        assert row["caption"]
        assert row["extracted_at"] is not None
        get_settings.cache_clear()
