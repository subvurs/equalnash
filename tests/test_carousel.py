"""Carousel assembly, and the rules about whose artwork gets reused.

Instagram is an image surface first. Organizations already make the right
image — a designed 4:5 flyer with the date and address set in type — so the
carousel reuses theirs rather than generating anything. Reuse republishes
someone else's work, so the gating is tested from every direction.
"""

from __future__ import annotations

import datetime as _dt
import io
from pathlib import Path

import pytest

from equalnash.carousel import _source_image_url, build_slides, user_tags_for
from equalnash.config import get_settings


def _ev(eid: str, account: str, media_url: str = "") -> dict:
    d = _dt.date.today() + _dt.timedelta(days=3)
    return {
        "id": eid,
        "title": f"Event {eid}",
        "starts_at": f"{d}T18:00",
        "ends_at": None,
        "all_day": 0,
        "venue": "Somewhere",
        "address": "1 Main St",
        "cost": "",
        "description": "",
        "registration_url": "",
        "confidence": 0.9,
        "accounts": [account],
        "posts": [{"account": account, "permalink": "https://x", "media_url": media_url}],
    }


@pytest.fixture(autouse=True)
def _clean_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_curated_source_image_is_reused():
    ev = _ev("a", "nashvillemlkday", "https://cdn/x.jpg")
    url, account = _source_image_url(ev)
    assert url == "https://cdn/x.jpg"
    assert account == "nashvillemlkday"


def test_unknown_account_artwork_is_never_reused():
    """A submission comes from an account nobody vetted."""
    ev = _ev("b", "submitted", "https://cdn/x.jpg")
    assert _source_image_url(ev) == ("", "")


def test_opted_out_source_is_not_reused(monkeypatch):
    import equalnash.carousel as car

    monkeypatch.setattr(car, "allows_image_reuse", lambda a: False)
    assert _source_image_url(_ev("c", "nashvillemlkday", "https://cdn/x.jpg")) == ("", "")


def test_global_switch_disables_reuse(monkeypatch):
    monkeypatch.setenv("EN_REUSE_SOURCE_IMAGES", "false")
    get_settings.cache_clear()
    assert _source_image_url(_ev("d", "nashvillemlkday", "https://cdn/x.jpg")) == ("", "")


def test_event_with_no_image_falls_back(tmp_path: Path):
    ev = _ev("e", "nashvillemlkday", "")
    slides = build_slides([ev], out_dir=tmp_path, day=_dt.date.today().isoformat())
    assert [s["kind"] for s in slides] == ["cover", "typographic"]
    assert all((tmp_path / s["file"]).exists() for s in slides)


def test_cover_is_portrait_so_flyers_are_not_cropped(tmp_path: Path):
    """Instagram crops every slide to the FIRST one's ratio. A square cover
    would shave the top and bottom off every 4:5 flyer behind it."""
    from PIL import Image

    slides = build_slides(
        [_ev("f", "nashvillemlkday")], out_dir=tmp_path, day=_dt.date.today().isoformat()
    )
    cover = Image.open(io.BytesIO((tmp_path / slides[0]["file"]).read_bytes()))
    assert cover.size == (1080, 1350)


def test_one_flyer_is_never_shown_twice(tmp_path: Path, monkeypatch):
    """Two events, two different CDN URLs, the same picture behind both.

    Organizers put several dates on one flyer and repost the same image under
    new captions. The first review of a real build (2026-12-21) had three pairs
    of byte-identical slides in ten. The second event keeps a slide, so the
    caption and the carousel still agree, but it is a typographic one.
    """
    from PIL import Image

    import equalnash.carousel as car
    from equalnash.images import normalize

    im = Image.new("RGB", (800, 1000), (200, 40, 40))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    same_bytes = normalize(buf.getvalue())
    monkeypatch.setattr(car, "slide_from_source", lambda url: same_bytes)

    a = _ev("a", "nashvillemlkday", "https://cdn/one.jpg")
    b = _ev("b", "nashvillemlkday", "https://cdn/two.jpg")
    slides = car.build_slides([a, b], out_dir=tmp_path, day=_dt.date.today().isoformat())

    assert [s["kind"] for s in slides] == ["cover", "source", "typographic"]
    assert slides[1]["sha"] != slides[2]["sha"]
    assert slides[2]["account"] == ""  # a text slide tags nobody
    assert len({s["sha"] for s in slides}) == len(slides)


def test_slide_count_is_capped_for_instagram(tmp_path: Path):
    events = [_ev(f"e{i}", "nashvillemlkday") for i in range(15)]
    slides = build_slides(events, out_dir=tmp_path, day=_dt.date.today().isoformat())
    assert len(slides) <= 10


def test_only_source_slides_carry_a_tag(tmp_path: Path):
    slides = [
        {"file": "c.jpg", "kind": "cover", "account": "", "event_id": ""},
        {"file": "1.jpg", "kind": "source", "account": "hrc_nash", "event_id": "x"},
        {"file": "2.jpg", "kind": "typographic", "account": "", "event_id": "y"},
    ]
    tags = user_tags_for(slides)
    assert tags[0] == []
    assert tags[1] == [{"username": "hrc_nash", "x": 0.5, "y": 0.92}]
    assert tags[2] == []


def test_normalize_fits_without_cropping():
    """A flyer's address sits on its bottom edge; filling would cut it off."""
    from PIL import Image

    from equalnash.images import normalize

    tall = Image.new("RGB", (600, 1600), (10, 20, 30))
    buf = io.BytesIO()
    tall.save(buf, format="JPEG")
    out = Image.open(io.BytesIO(normalize(buf.getvalue())))
    assert out.size == (1080, 1350)
    # Letterboxed on the sides, so the far-left column is background, not image.
    assert out.getpixel((2, 675)) != (10, 20, 30)


class TestSlideRendering:
    """The slides are set in the same register as the site, and are measured.

    Sizes are chosen by bisection and lines are stacked by measured ink height
    rather than point size, so these guard the arithmetic: a wordmark cut to
    fill the measure is a different size on every line, and stacking those by
    `size * a_guess` printed one word through the bottom of the one above it.
    """

    @staticmethod
    def _ev(title: str, **kw) -> dict:
        d = _dt.date.today() + _dt.timedelta(days=5)
        base = {
            "starts_at": f"{d}T18:30",
            "all_day": 0,
            "title": title,
            "venue": "Fifteenth Avenue Baptist Church",
            "address": "1000 Main Street, Nashville, TN",
        }
        base.update(kw)
        return base

    def test_the_cover_is_the_portrait_slot(self):
        from PIL import Image

        from equalnash.cards import render_cover

        data = render_cover(headline="Coming up in Nashville", subtitle="Dec 26 to Jan 14", count=9)
        assert Image.open(io.BytesIO(data)).size == (1080, 1350)

    def test_the_cover_changes_with_the_count(self):
        """The count is the reason this is not the same picture every time."""
        from equalnash.cards import render_cover

        a = render_cover(headline="H", subtitle="S", count=2)
        b = render_cover(headline="H", subtitle="S", count=9)
        assert a != b

    def test_a_single_event_is_not_called_events(self):
        from equalnash.cards import render_cover

        one = render_cover(headline="H", subtitle="S", count=1)
        two = render_cover(headline="H", subtitle="S", count=2)
        assert one != two

    def test_a_very_long_title_still_renders_in_the_slot(self):
        """The size-down loop has to terminate, and nothing may overflow."""
        from PIL import Image

        from equalnash.cards import render_event_slide

        long_title = "A Community Gathering " * 8
        data = render_event_slide(self._ev(long_title), credit="Announced by @tnjustice")
        assert Image.open(io.BytesIO(data)).size == (1080, 1350)

    def test_an_event_with_almost_nothing_still_renders(self):
        from PIL import Image

        from equalnash.cards import render_event_slide

        data = render_event_slide(self._ev("Rally", venue="", address=""))
        assert Image.open(io.BytesIO(data)).size == (1080, 1350)

    def test_an_all_day_event_shows_no_clock_time(self):
        from equalnash.cards import _when

        assert "am" not in _when(self._ev("X", all_day=1)).lower()
        assert "6:30pm" in _when(self._ev("X")).lower()

    def test_the_slides_use_the_same_inks_as_the_site(self):
        from equalnash.cards import INK, RED, STOCK

        assert (STOCK, INK, RED) == ((243, 232, 210), (21, 17, 13), (194, 48, 29))
