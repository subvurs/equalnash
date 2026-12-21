"""What storage must keep, on every write path.

The flyer URL is the case this file exists for. `media_url` used to be written
only when a post was re-read with an unchanged caption, so the organizer's own
artwork — the whole premise of the carousel — was missing on the day a post was
first seen and only arrived a day later. A post that fell out of the
per-account fetch window before that second read never got one at all, which
had already happened once in production (`nashvillemlkday`, 2026-11-28).
"""

from __future__ import annotations

import pytest

from equalnash import db
from equalnash.config import get_settings
from equalnash.meta_client import IGPost


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _post(caption: str = "a caption", media_url: str = "https://cdn/flyer.jpg") -> IGPost:
    return IGPost(
        id="m1",
        account="nashvillemlkday",
        caption=caption,
        timestamp="2026-12-20T02:10:48+0000",
        permalink="https://instagram.com/p/x",
        media_type="IMAGE",
        media_url=media_url,
    )


def _stored_media_url() -> str:
    conn = db.get_connection()
    row = conn.execute("SELECT media_url FROM ig_posts WHERE id='m1'").fetchone()
    conn.close()
    return row["media_url"]


def test_the_flyer_url_is_stored_on_first_insert(store):
    """The day a post is first seen is the day its event is most likely to post."""
    assert db.save_posts([_post()]) == (1, 0)
    assert _stored_media_url() == "https://cdn/flyer.jpg"


def test_an_edited_caption_refreshes_the_flyer_url(store):
    """Instagram's CDN URLs are signed and expire, so the freshest value wins.

    Organizers edit captions often, usually to add or correct a time, and that
    path used to keep whatever URL was on file.
    """
    db.save_posts([_post()])
    db.save_posts([_post(caption="a corrected caption", media_url="https://cdn/flyer-v2.jpg")])
    assert _stored_media_url() == "https://cdn/flyer-v2.jpg"


def test_an_edited_caption_still_queues_the_post_for_re_extraction(store):
    db.save_posts([_post()])
    db.mark_extracted(["m1"])
    assert not db.posts_needing_extraction()
    db.save_posts([_post(caption="now with a time: 6pm")])
    assert [r["id"] for r in db.posts_needing_extraction()] == ["m1"]


def test_an_unchanged_re_read_keeps_the_flyer_url(store):
    db.save_posts([_post()])
    db.save_posts([_post()])
    assert _stored_media_url() == "https://cdn/flyer.jpg"


def test_a_post_with_no_artwork_stores_an_empty_url_not_an_error(store):
    db.save_posts([_post(media_url="")])
    assert _stored_media_url() == ""
