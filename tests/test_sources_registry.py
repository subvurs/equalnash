"""Adding and retiring accounts without a code edit.

The registry shipped as a hand-written tuple in `sources.py`, which meant
changing the account list took a developer, a commit and a deploy. The tuple is
still the built-in list; anything added afterwards lives in the database and
overrides it by name.

The validation matters as much as the storage: six of the original 34 accounts
could not be read at all (code 110, not a professional account or renamed), and
a registry that accepts those produces a silent gap in the next day's fetch
rather than an error anyone sees.
"""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from equalnash import db
from equalnash.cli import cli
from equalnash.config import get_settings
from equalnash.meta_client import AccountRead, MetaError
from equalnash.sources import (
    SOURCES,
    active_sources,
    all_sources,
    allows_image_reuse,
    builtin_usernames,
)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


class _FakeClient:
    """Stands in for Instagram. `ok` decides whether the account reads."""

    def __init__(self, ok=True, error="Invalid user id", code=110):
        self.ok, self.error, self.code = ok, error, code

    def read_account(self, username, *, limit=25):
        if self.ok:
            return AccountRead(username=username, ok=True, followers=1234, media_count=56)
        return AccountRead(username=username, ok=False, error=self.error, error_code=self.code)


def _patch_client(monkeypatch, client):
    from equalnash import pipeline

    monkeypatch.setattr(pipeline, "make_client", lambda: client)


# ------------------------------------------------------------------ registry


def test_the_builtin_list_is_the_default(store):
    assert {s.username for s in all_sources()} >= builtin_usernames()
    assert len(active_sources()) == len([s for s in SOURCES if s.is_active])


def test_an_added_account_joins_the_active_list(store):
    db.upsert_source("newcoalition", note="a new coalition")
    assert "newcoalition" in {s.username for s in active_sources()}


def test_an_override_wins_over_a_builtin_of_the_same_name(store):
    builtin = next(s for s in SOURCES if s.is_active)
    db.upsert_source(builtin.username, status="dormant")
    assert builtin.username not in {s.username for s in active_sources()}
    # The account is still in the registry, just not read any more.
    assert builtin.username in {s.username for s in all_sources()}


def test_image_reuse_follows_the_stored_flag(store):
    db.upsert_source("shy_org", allow_image_reuse=False)
    db.upsert_source("happy_org", allow_image_reuse=True)
    assert allows_image_reuse("shy_org") is False
    assert allows_image_reuse("happy_org") is True
    # Unknown accounts stay fail-closed.
    assert allows_image_reuse("someone_random") is False


def test_a_broken_database_falls_back_to_the_builtins(store, monkeypatch):
    """A registry lookup must never be what stops the daily fetch."""
    from equalnash import db as dbmod

    monkeypatch.setattr(
        dbmod, "list_source_overrides", lambda: (_ for _ in ()).throw(RuntimeError("disk gone"))
    )
    assert {s.username for s in all_sources()} == builtin_usernames()


# ----------------------------------------------------------------------- CLI


def test_add_checks_with_instagram_before_storing(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=True))
    r = CliRunner().invoke(cli, ["sources", "add", "@NewOrg", "--note", "a new org"])
    assert r.exit_code == 0, r.output
    assert "readable" in r.output
    stored = {s["username"]: s for s in db.list_source_overrides()}
    assert "neworg" in stored  # the @ and the capitals are normalized away
    assert stored["neworg"]["note"] == "a new org"


def test_an_unreadable_account_is_refused(store, monkeypatch):
    """Code 110 is what a personal account returns, and it is the common case."""
    _patch_client(monkeypatch, _FakeClient(ok=False))
    r = CliRunner().invoke(cli, ["sources", "add", "notprofessional"])
    assert r.exit_code == 1
    assert "cannot be read" in r.output
    assert "professional" in r.output
    assert db.list_source_overrides() == []


def test_the_check_can_be_overridden_deliberately(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=False))
    r = CliRunner().invoke(cli, ["sources", "add", "stubborn", "--skip-check"])
    assert r.exit_code == 0
    assert "not checking" in r.output
    assert [s["username"] for s in db.list_source_overrides()] == ["stubborn"]


def test_unreachable_instagram_does_not_half_add_an_account(store, monkeypatch):
    from equalnash import pipeline

    def _boom():
        raise MetaError("no credentials configured")

    monkeypatch.setattr(pipeline, "make_client", _boom)
    r = CliRunner().invoke(cli, ["sources", "add", "someone"])
    assert r.exit_code == 1
    assert "could not reach Instagram" in r.output
    assert db.list_source_overrides() == []


def test_no_image_reuse_flag_is_stored(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=True))
    assert (
        CliRunner().invoke(cli, ["sources", "add", "careful_org", "--no-image-reuse"]).exit_code
        == 0
    )
    assert allows_image_reuse("careful_org") is False


def test_remove_marks_an_account_dormant(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=True))
    CliRunner().invoke(cli, ["sources", "add", "temp_org"])
    r = CliRunner().invoke(cli, ["sources", "remove", "temp_org"])
    assert r.exit_code == 0
    assert "temp_org" not in {s.username for s in active_sources()}


def test_a_builtin_cannot_be_forgotten_only_retired(store):
    """The record of having read an account should survive retiring it."""
    builtin = next(s for s in SOURCES if s.is_active)
    r = CliRunner().invoke(cli, ["sources", "remove", builtin.username, "--forget"])
    assert r.exit_code == 0
    assert "built in" in r.output
    assert builtin.username in {s.username for s in all_sources()}
    assert builtin.username not in {s.username for s in active_sources()}


def test_forget_drops_an_added_account_outright(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=True))
    CliRunner().invoke(cli, ["sources", "add", "mistake"])
    r = CliRunner().invoke(cli, ["sources", "remove", "mistake", "--forget"])
    assert r.exit_code == 0
    assert db.list_source_overrides() == []


def test_the_listing_marks_which_accounts_were_added(store, monkeypatch):
    _patch_client(monkeypatch, _FakeClient(ok=True))
    CliRunner().invoke(cli, ["sources", "add", "brandnew"])
    r = CliRunner().invoke(cli, ["sources"])
    assert r.exit_code == 0
    assert "brandnew" in r.output
    assert "added" in r.output


# -------------------------------------------------------------------- merge


def _ev_row(eid: str, day: str, title: str, account: str, *, time: str = "18:30", venue="V"):
    db.upsert_event(
        {
            "id": eid,
            "title": title,
            "starts_at": f"{day}T{time}",
            "ends_at": None,
            "all_day": 0,
            "venue": venue,
            "address": "",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "status": "draft",
        },
        [(f"p-{eid}", account)],
    )


def test_merge_keeps_the_kept_date_and_moves_the_provenance(store):
    """The organizer moved a service from Wednesday to Thursday; keep Thursday."""
    _ev_row("wed", "2027-01-13", "MLK Week Worship Service", "nashvillemlkday")
    _ev_row("thu", "2027-01-14", "MLK Week Worship", "nashvillemlkday")
    r = CliRunner().invoke(cli, ["merge", "thu", "wed"])
    assert r.exit_code == 0, r.output
    ids = {e["id"]: e for e in db.list_events(publishable_only=False)}
    assert "wed" not in ids
    assert ids["thu"]["starts_at"].startswith("2027-01-14")
    assert {p["post_id"] for p in ids["thu"]["posts"]} == {"p-thu", "p-wed"}


def test_merge_dry_run_changes_nothing(store):
    _ev_row("a", "2027-01-11", "Day of Prayer", "nashvillemlkday")
    _ev_row("b", "2027-01-11", "Citywide Day of Prayer", "nashvillemlkday")
    r = CliRunner().invoke(cli, ["merge", "a", "b", "--dry-run"])
    assert r.exit_code == 0 and "dry run" in r.output
    assert {e["id"] for e in db.list_events()} == {"a", "b"}


def test_merge_refuses_an_unknown_or_ambiguous_id(store):
    _ev_row("abc1", "2027-01-11", "One", "tnjustice")
    _ev_row("abc2", "2027-01-11", "Two", "tnjustice")
    assert CliRunner().invoke(cli, ["merge", "abc1", "zzz"]).exit_code == 1
    r = CliRunner().invoke(cli, ["merge", "abc", "abc1"])
    assert r.exit_code == 1 and "matches 2" in r.output
    assert CliRunner().invoke(cli, ["merge", "abc1", "abc1"]).exit_code == 1
    assert {e["id"] for e in db.list_events()} == {"abc1", "abc2"}
