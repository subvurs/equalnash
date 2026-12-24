"""Every internal link must survive being served from a subpath.

GitHub Pages project sites live at /<repo>/, not at the root. Root-absolute
hrefs looked correct locally and 404'd on everything once deployed, stylesheet
included, so the live site rendered unstyled with broken images. This is the
regression guard.
"""

from __future__ import annotations

import datetime as _dt
import re

import pytest

from equalnash.config import get_settings
from equalnash.site.builder import build

SUBPATH = "https://subvurs.github.io/equalnash"


def _ev(eid: str = "e1") -> dict:
    d = _dt.date.today() + _dt.timedelta(days=3)
    return {
        "id": eid,
        "title": "Test Event",
        "starts_at": f"{d}T18:00",
        "ends_at": None,
        "all_day": 0,
        "venue": "V",
        "address": "A",
        "cost": "",
        "description": "",
        "registration_url": "",
        "confidence": 0.9,
        "sources": [{"account": "tnjustice", "permalink": "https://x", "is_canonical": 1}],
        "accounts": ["tnjustice"],
        "org_count": 1,
        "post_count": 1,
        "posts": [{"account": "tnjustice", "permalink": "https://x", "posted_at": f"{d}T00:00:00"}],
    }


@pytest.fixture
def subpath_site(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_SITE_URL", SUBPATH)
    get_settings.cache_clear()
    ev = _ev()
    out = build(
        [ev],
        tmp_path / "site",
        all_events=[ev],
        posts=[
            {
                "part": 1,
                "parts": 1,
                "span": "",
                "caption": "hello",
                "events": [],
                "slides": [
                    {
                        "file": "c.jpg",
                        "kind": "cover",
                        "account": "",
                        "event_id": "",
                        "title": "Cover",
                    }
                ],
            }
        ],
    )
    # The CLI writes carousel slides into the tree after build_site clears it;
    # mirror that here so the link checks see a complete site.
    (out / "cards").mkdir(exist_ok=True)
    (out / "cards" / "c.jpg").write_bytes(b"\xff\xd8\xff")
    yield out
    get_settings.cache_clear()


def test_base_path_is_derived_from_site_url(monkeypatch):
    monkeypatch.setenv("EN_SITE_URL", SUBPATH)
    get_settings.cache_clear()
    assert get_settings().base_path == "/equalnash"
    monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.org")
    get_settings.cache_clear()
    assert get_settings().base_path == ""
    get_settings.cache_clear()


def test_no_page_links_outside_the_base_path(subpath_site):
    """The exact failure: href="/calendar/" resolves off the project site.

    Any absolute internal link must begin with /equalnash. Protocol-relative
    and external links are left alone.
    """
    offenders = []
    for page in subpath_site.rglob("*.html"):
        for m in re.finditer(r'(?:href|src)="(/[^/"][^"]*)"', page.read_text()):
            if not m.group(1).startswith("/equalnash"):
                offenders.append(f"{page.name}: {m.group(1)}")
    assert not offenders, "links that will 404 on a project site: " + "; ".join(offenders[:6])


def test_stylesheet_and_nav_carry_the_prefix(subpath_site):
    index = (subpath_site / "index.html").read_text()
    assert "/equalnash/static/css/style.css" in index
    for target in ("/equalnash/calendar/", "/equalnash/about.html", "/equalnash/sources.html"):
        assert target in index, target


def test_every_internal_link_points_at_a_file_that_exists(subpath_site):
    """Catches a prefix applied to a path that was never generated."""
    missing = []
    for page in subpath_site.rglob("*.html"):
        for m in re.finditer(r'(?:href|src)="/equalnash(/[^"#]*)', page.read_text()):
            rel = m.group(1).lstrip("/")
            if rel.endswith("/"):
                rel += "index.html"
            if not rel:
                continue
            if not (subpath_site / rel).exists():
                missing.append(f"{page.name} -> /{rel}")
    assert not missing, "links to files that were not built: " + "; ".join(sorted(set(missing))[:6])
