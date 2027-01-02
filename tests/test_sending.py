"""Two senders, one post.

On 2027-01-01 a hand-run approval checker and the timer's run overlapped by
forty seconds and the third carousel went out twice. These pin the two guards
added afterwards: the claim on the publication row before the call to
Instagram, and the process lock around a sender.
"""

from __future__ import annotations

import datetime as _dt

import pytest

from equalnash import db
from equalnash import publish as pub
from equalnash.config import get_settings
from equalnash.sending import Busy, sending


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.com")
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _rows():
    d = _dt.date.today() + _dt.timedelta(days=3)
    return [{"id": "e1", "title": "T", "starts_at": f"{d}T18:00", "all_day": 0, "accounts": []}]


SLIDES = [
    {"file": "c.jpg", "kind": "cover", "account": "", "event_id": ""},
    {"file": "1.jpg", "kind": "source", "account": "x", "event_id": "e1"},
]


def test_a_claim_is_taken_once_and_released_only_while_unfinished(store):
    assert db.claim_publication("instagram", "k") is True
    assert db.claim_publication("instagram", "k") is False
    assert db.already_published("instagram", "k")  # a claim counts: nobody else may send
    db.release_claim("instagram", "k")
    assert not db.already_published("instagram", "k")
    assert db.claim_publication("instagram", "k") is True
    db.record_publication("instagram", "k", "media-1", {})
    db.release_claim("instagram", "k")  # a finished record is never released
    assert db.already_published("instagram", "k")
    rows = db.get_connection().execute("select count(*) from publications").fetchone()[0]
    assert rows == 1


def test_a_second_sender_arriving_mid_call_does_not_post_again(store, monkeypatch):
    """The exact shape of the incident, run inside one process: while the
    first call is waiting on Instagram, a second sender asks for the same key."""
    posted: list[str] = []

    class Client:
        def publish_carousel(self, *, image_urls, caption, user_tags=None):
            # The overlapping run: same key, while we are "waiting on Instagram".
            again = pub.publish_instagram_carousel(
                _rows(), slides=SLIDES, caption="c", publish_key="2027-01-01/3"
            )
            assert again is None, "the overlapping sender must find the claim"
            posted.append("media-A")
            return "media-A"

    monkeypatch.setattr(pub, "_client", lambda: Client())
    first = pub.publish_instagram_carousel(
        _rows(), slides=SLIDES, caption="c", publish_key="2027-01-01/3"
    )
    assert first == "media-A" and posted == ["media-A"]
    row = (
        db.get_connection()
        .execute("select target_ref from publications where publish_key='2027-01-01/3'")
        .fetchone()
    )
    assert row[0] == "media-A"


def test_a_failed_call_gives_the_claim_back(store, monkeypatch):
    class Failing:
        def publish_carousel(self, **kw):
            raise RuntimeError("Instagram said no")

    monkeypatch.setattr(pub, "_client", lambda: Failing())
    with pytest.raises(RuntimeError):
        pub.publish_instagram_carousel(_rows(), slides=SLIDES, caption="c", publish_key="k")
    assert not db.already_published("instagram", "k"), "a failed send must be retryable"


def test_a_failed_story_gives_the_claim_back_too(store, monkeypatch):
    class Failing:
        def publish_story(self, **kw):
            raise RuntimeError("no")

    monkeypatch.setattr(pub, "_client", lambda: Failing())
    ev = _rows()[0]
    with pytest.raises(RuntimeError):
        pub.publish_instagram_story(ev, file="s.jpg", day="2027-01-01")
    assert not db.already_published("instagram_story", "2027-01-01/e1")


def test_the_sender_lock_admits_one_at_a_time(store):
    with sending():
        with pytest.raises(Busy):
            with sending():
                pass
    with sending():  # released cleanly
        pass


def test_a_busy_lock_makes_the_second_sender_step_aside(store, monkeypatch, tmp_path):
    """Through the CLI path: the second `approvals`/`publish` prints and exits
    rather than posting alongside the first."""
    from click.testing import CliRunner

    from equalnash.cli import cli

    monkeypatch.setenv("EN_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("EN_PUBLISH_FACEBOOK", "false")
    get_settings.cache_clear()
    d = _dt.date.today()
    for i in range(2):
        db.upsert_event(
            {
                "id": f"e{i}",
                "title": f"Event {i}",
                "starts_at": f"{d + _dt.timedelta(days=2 + i)}T18:00",
                "ends_at": None,
                "all_day": 0,
                "venue": "V",
                "address": "",
                "description": "",
                "cost": "",
                "registration_url": "",
                "confidence": 0.9,
                "status": "draft",
            },
            [(f"p{i}", "tnjustice")],
        )
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0
    posted = []
    monkeypatch.setattr(pub, "publish_instagram_carousel", lambda *a, **k: posted.append(1) or "m1")
    with sending():  # "the first sender is still on the phone with Instagram"
        r = CliRunner().invoke(
            cli, ["publish", "--force", "--skip-approval", "--site-dir", str(out)]
        )
    assert r.exit_code == 0, r.output
    assert "another sender is running" in r.output
    assert posted == []
