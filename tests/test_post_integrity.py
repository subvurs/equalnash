"""The caption and the slides must describe the same events.

Instagram fetches every carousel slide from the public site, so the images a
post carries are whatever `build` deployed. `build` used to render slides for
`pipeline.upcoming()` while `publish` built its caption from
`pipeline.events_for_post()` — two different event sets, written to the same
filenames, with the deploy in between. Nothing 404s when those diverge: the
post simply shows the wrong events under a caption naming the right ones, with
each slide tagged to the wrong organization.

They agree today only because no post has gone out yet. `events_for_post()`
consults the repeat cap, which is empty until the first publication, so the
divergence appears on the first quiet week rather than on day one. These tests
force that state.
"""

from __future__ import annotations

import datetime as _dt
import json

import pytest
from click.testing import CliRunner

from equalnash import db, pipeline
from equalnash.carousel import MANIFEST_NAME, read_manifest
from equalnash.cli import cli
from equalnash.config import get_settings


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EN_SITE_URL", "https://subvurs.github.io/equalnash")
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _add(eid: str, days_out: int, account: str = "nashvillemlkday") -> None:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    db.upsert_event(
        {
            "id": eid,
            "title": f"Event {eid}",
            "starts_at": f"{d}T18:00",
            "ends_at": None,
            "all_day": 0,
            "venue": "Fifteenth Avenue Baptist Church",
            "address": "",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "status": "draft",
        },
        [(f"p-{eid}", account)],
    )


def _exhaust_the_repeat_cap(ids: list[str]) -> None:
    """Record enough posts that `ids` are all over `post_max_repeats`."""
    for n in range(get_settings().post_max_repeats):
        db.record_publication("instagram", f"seed-{n}", f"media-{n}", {"events": ids})


def test_the_manifest_follows_the_post_selection_not_the_site_listing(store, tmp_path):
    """The regression test for the divergence.

    Two imminent events and four distant ones, with the distant four already
    over the repeat cap: the site lists six, a post may only carry two.
    """
    _add("near1", 2)
    _add("near2", 4)
    far = [f"far{i}" for i in range(4)]
    for i, eid in enumerate(far):
        _add(eid, 20 + i)
    _exhaust_the_repeat_cap(far)

    assert len(pipeline.upcoming()) == 6
    selected = {e["id"] for e in pipeline.events_for_post()}
    assert selected == {"near1", "near2"}, "the repeat cap should have excluded the far four"

    out = tmp_path / "site"
    result = CliRunner().invoke(cli, ["build", "--output", str(out)])
    assert result.exit_code == 0, result.output

    manifest = read_manifest(out / "cards")
    assert manifest is not None
    assert set(manifest["events"]) == selected
    # Slides: one cover plus one per selected event, and nothing else.
    event_slides = [s for s in manifest["slides"] if s["kind"] != "cover"]
    assert {s["event_id"] for s in event_slides} == selected
    assert len(manifest["slides"]) == len(selected) + 1


def test_every_event_named_in_the_caption_has_a_slide(store, tmp_path):
    _add("a", 2)
    _add("b", 3)
    _add("c", 25)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    manifest = read_manifest(out / "cards")
    titled = {s["event_id"]: s["title"] for s in manifest["slides"] if s["kind"] != "cover"}
    for eid in manifest["events"]:
        assert eid in titled
        assert titled[eid] in manifest["caption"]


def test_every_slide_the_manifest_names_was_actually_written(store, tmp_path):
    """The manifest is what `publish` hands to Instagram as URLs."""
    _add("a", 2)
    _add("b", 3)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    manifest = read_manifest(out / "cards")
    for sl in manifest["slides"]:
        assert (out / "cards" / sl["file"]).exists(), sl["file"]
    assert (out / "cards" / MANIFEST_NAME).exists()


def test_the_preview_page_shows_the_caption_the_publisher_would_send(store, tmp_path):
    """The preview is the human review gate, so it must not preview something else."""
    _add("a", 2)
    _add("b", 3)
    _add("c", 25)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    manifest = read_manifest(out / "cards")
    preview = (out / "preview.html").read_text(encoding="utf-8")
    for line in manifest["caption"].splitlines():
        if line.strip():
            # The template HTML-escapes, so compare on the parts that survive.
            assert line.replace("&", "&amp;") in preview


def test_a_quiet_week_writes_no_manifest_and_publish_says_so(store, tmp_path):
    _add("lonely", 3)  # one event is not a roundup
    assert pipeline.events_for_post() == []
    out = tmp_path / "site"
    built = CliRunner().invoke(cli, ["build", "--output", str(out)])
    assert built.exit_code == 0
    assert "no carousel" in built.output
    assert read_manifest(out / "cards") is None
    # The site itself is still built and still lists the event.
    assert "Event lonely" in (out / "index.html").read_text(encoding="utf-8")

    pub = CliRunner().invoke(cli, ["publish", "--dry-run", "--force", "--site-dir", str(out)])
    assert pub.exit_code == 0
    assert "too little to post" in pub.output


def test_publish_refuses_a_carousel_built_on_another_day(store, tmp_path):
    """Yesterday's slides are still sitting on the site under yesterday's names."""
    _add("a", 2)
    _add("b", 3)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    path = out / "cards" / MANIFEST_NAME
    stale = json.loads(path.read_text())
    stale["day"] = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
    path.write_text(json.dumps(stale))

    pub = CliRunner().invoke(cli, ["publish", "--dry-run", "--force", "--site-dir", str(out)])
    assert pub.exit_code == 1
    assert "not" in pub.output and stale["day"] in pub.output


def test_publish_refuses_when_build_has_not_run(store, tmp_path):
    _add("a", 2)
    _add("b", 3)
    pub = CliRunner().invoke(
        cli, ["publish", "--dry-run", "--force", "--site-dir", str(tmp_path / "nothing")]
    )
    assert pub.exit_code == 1
    assert "no carousel manifest" in pub.output


def test_a_dry_run_changes_nothing_on_disk(store, tmp_path):
    """`publish --dry-run` runs every non-posting day in the daily runner.

    It used to re-render the slides into the site tree, so the local copy
    stopped matching what had been deployed minutes earlier, and a later
    `deploy` without a `build` would have pushed slides the preview never
    showed.
    """
    import hashlib

    _add("a", 2)
    _add("b", 3)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    def fingerprint() -> dict[str, str]:
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((out / "cards").iterdir())
        }

    before = fingerprint()
    pub = CliRunner().invoke(cli, ["publish", "--dry-run", "--force", "--site-dir", str(out)])
    assert pub.exit_code == 0, pub.output
    assert fingerprint() == before


class TestPreflight:
    """The numbers that used to sit in a panel on the public preview page.

    They were operator content on a page the public reads, and worse, a check
    nobody acts on is not a check. They now print in the daily run and say so
    loudly when a limit is breached.
    """

    def test_a_healthy_post_passes_every_check(self):
        from equalnash.publish import preflight

        checks = preflight([{"file": f"{i}.jpg"} for i in range(10)], "Hello @one and @two.")
        assert [c.label for c in checks] == [
            "slides",
            "caption characters",
            "mentions",
            "repeated images",
        ]
        assert all(c.ok for c in checks)

    def test_a_repeated_image_is_caught(self):
        """The first review of a real build had three byte-identical pairs."""
        from equalnash.publish import preflight

        slides = [
            {"file": "c.jpg", "sha": "cover"},
            {"file": "1.jpg", "sha": "aaaa"},
            {"file": "2.jpg", "sha": "aaaa"},
            {"file": "3.jpg", "sha": "bbbb"},
        ]
        checks = {c.label: c for c in preflight(slides, "hi")}
        assert not checks["repeated images"].ok
        assert checks["repeated images"].value == 1

    def test_too_many_slides_is_caught(self):
        from equalnash.publish import preflight

        checks = {c.label: c for c in preflight([{"file": "x"}] * 11, "hi")}
        assert not checks["slides"].ok
        assert checks["slides"].value == 11

    def test_an_over_long_caption_is_caught(self):
        from equalnash.publish import IG_CAPTION_LIMIT, preflight

        checks = {c.label: c for c in preflight([], "x" * (IG_CAPTION_LIMIT + 1))}
        assert not checks["caption characters"].ok

    def test_too_many_mentions_is_caught(self):
        """Repeated handles count: one organizer with many events repeats."""
        from equalnash.publish import preflight

        checks = {c.label: c for c in preflight([], " ".join(["@nashvillemlkday"] * 21))}
        assert not checks["mentions"].ok
        assert checks["mentions"].value == 21

    def test_an_email_address_is_not_counted_as_a_mention(self):
        from equalnash.publish import preflight

        checks = {c.label: c for c in preflight([], "write to us at hello@example.com")}
        assert checks["mentions"].value == 0
