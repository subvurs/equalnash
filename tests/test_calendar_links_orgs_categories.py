"""The 2026-12-30 additions: save-to-calendar, organization pages, the
correction link, events.json, and categories.

Each is checked against the rendered output, because every one of them is a
promise made on a public page: a link that must resolve, a feed that must
parse, a credit that must not name the wrong account.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from click.testing import CliRunner

from equalnash import categories, db
from equalnash.cli import cli
from equalnash.config import get_settings
from equalnash.site.builder import build

SITE = "https://equalnashville.com"


def _ev(
    eid: str,
    days_out: int,
    title: str,
    *,
    orgs: list[str] | None = None,
    category: str = "",
    all_day: bool = False,
    ends: bool = True,
) -> dict:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    orgs = orgs or ["tnjustice"]
    return {
        "id": eid,
        "title": title,
        "starts_at": f"{d}T00:00" if all_day else f"{d}T18:30",
        "ends_at": None if (all_day or not ends) else f"{d}T20:00",
        "all_day": int(all_day),
        "venue": "Hadley Park",
        "address": "1037 28th Ave N",
        "description": "A description, with a comma; and a semicolon.",
        "cost": "free",
        "registration_url": "",
        "confidence": 0.9,
        "category": category,
        "accounts": orgs,
        "org_count": len(orgs),
        "post_count": len(orgs),
        "sources": [
            {"account": o, "permalink": f"https://instagram.com/p/{o}", "is_canonical": 1}
            for o in orgs
        ],
        "posts": [
            {
                "account": o,
                "permalink": f"https://instagram.com/p/{o}",
                "posted_at": f"{d}T00:00:00",
            }
            for o in orgs
        ],
    }


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_SITE_URL", SITE)
    monkeypatch.delenv("EN_CONTACT_EMAIL", raising=False)
    get_settings.cache_clear()
    events = [
        _ev("e1", 2, "Wage Action", orgs=["workersdignity"], category="labor"),
        _ev(
            "e2",
            5,
            "Citywide Day of Prayer",
            orgs=["nashvillemlkday", "tnjustice"],
            category="faith",
        ),
        _ev(
            "e3",
            9,
            "Know Your Rights Clinic",
            orgs=["tnjfon"],
            category="immigration",
            all_day=True,
        ),
        _ev("e4", 12, "Uncategorized Thing", orgs=["tnjustice"]),
        _ev("e5", 14, "Submitted Thing", orgs=["submitted"], category="community"),
    ]
    past = _ev("old", -20, "Finished Vigil", orgs=["tnjustice"], category="faith")
    out = build(events, tmp_path / "site", all_events=[past, *events])
    yield out
    get_settings.cache_clear()


def _read(out: Path, rel: str) -> str:
    return (out / rel).read_text(encoding="utf-8")


# ------------------------------------------------------------ 1. save it


def test_every_event_page_has_a_google_link_and_its_own_ics(site):
    page = _read(site, "events/e1.html")
    assert "/events/e1.ics" in page
    assert "/events.ics" in page  # the whole feed is still offered
    m = re.search(r'href="(https://calendar\.google\.com/calendar/render\?[^"]+)"', page)
    assert m, "no Google Calendar link"
    q = parse_qs(urlparse(m.group(1).replace("&amp;", "&")).query)
    assert q["action"] == ["TEMPLATE"]
    assert q["text"] == ["Wage Action"]
    assert q["ctz"] == ["America/Chicago"]
    start, end = q["dates"][0].split("/")
    assert start.endswith("T183000") and end.endswith("T200000")
    assert "Hadley Park" in q["location"][0]
    assert "@workersdignity" in unquote(q["details"][0])
    assert f"{SITE}/events/e1.html" in unquote(q["details"][0])

    ics = _read(site, "events/e1.ics")
    assert ics.count("BEGIN:VEVENT") == 1
    assert "UID:e1@equalnash" in ics
    assert f"URL:{SITE}/events/e1.html" in ics


def test_google_link_for_an_all_day_event_uses_whole_dates(site):
    page = _read(site, "events/e3.html")
    m = re.search(r"dates=([0-9T%2F/]+)", page)
    assert m
    start, end = unquote(m.group(1)).split("/")
    assert len(start) == 8 and len(end) == 8
    assert int(end) > int(start)


def test_google_link_credits_no_placeholder_account(site):
    """A submission has no handle; "@submitted" is a stranger's account."""
    page = _read(site, "events/e5.html")
    assert "%40submitted" not in page and "@submitted" not in page


# ------------------------------------------------------------ 2. organizations


def test_every_organization_on_an_event_gets_a_page_and_a_feed(site):
    for handle in ("workersdignity", "nashvillemlkday", "tnjustice", "tnjfon"):
        assert (site / "org" / f"{handle}.html").exists(), handle
        assert (site / "org" / f"{handle}.ics").exists(), handle
    assert not (site / "org" / "submitted.html").exists()
    assert not (site / "org" / "submitted.ics").exists()


def test_an_organizations_page_lists_its_events_and_only_its_events(site):
    page = _read(site, "org/tnjustice.html")
    assert "Citywide Day of Prayer" in page  # shared with nashvillemlkday
    assert "Uncategorized Thing" in page
    assert "Wage Action" not in page  # workersdignity's
    assert "Finished Vigil" in page  # past, under Earlier
    assert "https://www.instagram.com/tnjustice/" in page
    assert "/org/tnjustice.ics" in page

    feed = _read(site, "org/tnjustice.ics")
    assert feed.count("BEGIN:VEVENT") == 3  # e2, e4, old
    assert "SUMMARY:Wage Action" not in feed


def test_a_shared_event_is_on_every_organizers_page(site):
    assert "Citywide Day of Prayer" in _read(site, "org/nashvillemlkday.html")
    assert "Citywide Day of Prayer" in _read(site, "org/tnjustice.html")


def test_active_sources_with_no_events_still_get_a_page(site):
    from equalnash.sources import active_sources

    some = active_sources()[0].username
    page = _read(site, f"org/{some}.html")
    assert "@" + some in page


def test_sources_page_links_to_the_organization_pages(site):
    page = _read(site, "sources.html")
    from equalnash.sources import active_sources

    for src in active_sources()[:5]:
        assert f"/org/{src.username}.html" in page


def test_event_page_links_to_each_organizers_page_but_not_for_submissions(site):
    assert "/org/nashvillemlkday.html" in _read(site, "events/e2.html")
    assert "/org/tnjustice.html" in _read(site, "events/e2.html")
    assert "/org/" not in _read(site, "events/e5.html")


# ------------------------------------------------------------ 3. corrections


def test_correction_link_points_at_instagram_when_no_address_is_configured(site):
    page = _read(site, "events/e1.html")
    assert "mailto:" not in page
    assert "Something wrong" in page
    assert 'href="https://www.instagram.com/equalnash/"' in page


def test_correction_link_is_a_prefilled_mail_when_an_address_is_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_SITE_URL", SITE)
    monkeypatch.setenv("EN_CONTACT_EMAIL", "hello@example.org")
    get_settings.cache_clear()
    ev = _ev("e1", 2, "Wage Action", orgs=["workersdignity"], category="labor")
    out = build([ev], tmp_path / "site", all_events=[ev])
    page = (out / "events" / "e1.html").read_text(encoding="utf-8")
    m = re.search(r'href="(mailto:[^"]+)"', page)
    assert m, "no mailto"
    link = m.group(1).replace("&amp;", "&")
    assert link.startswith("mailto:hello@example.org?")
    q = parse_qs(urlparse(link).query)
    assert "Correction: Wage Action (e1)" in q["subject"][0]
    assert f"{SITE}/events/e1.html" in q["body"][0]
    get_settings.cache_clear()


# ------------------------------------------------------------ 4. events.json


def test_events_json_carries_the_upcoming_calendar_with_credits(site):
    data = json.loads(_read(site, "events.json"))
    assert data["site"] == SITE
    assert data["count"] == 5 == len(data["events"])
    assert data["timezone"] == "America/Chicago"
    assert "Not the organizer" in data["disclaimer"]
    titles = [e["title"] for e in data["events"]]
    assert "Finished Vigil" not in titles  # upcoming only
    e2 = next(e for e in data["events"] if e["id"] == "e2")
    assert e2["url"] == f"{SITE}/events/e2.html"
    assert e2["ics"] == f"{SITE}/events/e2.ics"
    assert e2["category"] == "faith" and e2["category_label"] == "Faith"
    handles = {o["handle"] for o in e2["organizers"]}
    assert handles == {"nashvillemlkday", "tnjustice"}
    assert all(o["page"].startswith(f"{SITE}/org/") for o in e2["organizers"])


def test_events_json_never_names_the_submission_placeholder(site):
    data = json.loads(_read(site, "events.json"))
    e5 = next(e for e in data["events"] if e["id"] == "e5")
    (org,) = e5["organizers"]
    assert org["handle"] == "" and org["page"] == ""
    assert "submitted" not in org["profile"]
    assert "Submitted via" in org["label"]
    assert "@submitted" not in _read(site, "events.json")


# ------------------------------------------------------------ 5. categories


def test_the_fixed_list_is_consistent():
    assert categories.FALLBACK in categories.SLUGS
    assert len(set(categories.SLUGS)) == len(categories.SLUGS)
    for slug in categories.SLUGS:
        assert re.fullmatch(r"[a-z-]+", slug), slug  # a URL segment
        assert categories.normalize(slug) == slug
        assert categories.normalize(categories.label_for(slug)) == slug


def test_normalize_forgives_the_obvious_and_falls_back_otherwise():
    assert categories.normalize("LGBTQ+") == "lgbtq"
    assert categories.normalize("Mutual Aid") == "mutual-aid"
    assert categories.normalize(" Labor ") == "labor"
    assert categories.normalize("civic") == "voting"
    assert categories.normalize("something else") == "community"
    assert categories.normalize(None) == "community"
    assert categories.normalize(42) == "community"


def test_the_extractor_asks_for_and_normalizes_a_category():
    from equalnash.extract import SYSTEM, Candidate

    assert '"category"' in SYSTEM
    for slug in categories.SLUGS:
        assert f'"{slug}"' in SYSTEM
    assert Candidate.__dataclass_fields__["category"].default == "community"


def test_chips_show_only_categories_with_something_ahead(site):
    index = _read(site, "index.html")
    assert 'class="chips"' in index
    for slug in ("labor", "faith", "immigration", "community"):
        assert f"/category/{slug}.html" in index, slug
        assert (site / "category" / f"{slug}.html").exists(), slug
        assert (site / "category" / f"{slug}.ics").exists(), slug
    assert "/category/housing.html" not in index
    assert not (site / "category" / "housing.html").exists()
    # The uncategorized event is on the front page but on no category page.
    assert "Uncategorized Thing" in index
    for p in (site / "category").glob("*.html"):
        assert "Uncategorized Thing" not in p.read_text(encoding="utf-8"), p.name


def test_a_category_page_lists_its_events_and_marks_itself_current(site):
    page = _read(site, "category/faith.html")
    assert "Citywide Day of Prayer" in page
    assert "Wage Action" not in page
    assert 'href="/category/faith.html" aria-current="page"' in page
    assert "/category/faith.ics" in page
    feed = _read(site, "category/faith.ics")
    assert feed.count("BEGIN:VEVENT") == 2  # e2 and the past vigil: feeds keep history


def test_event_listings_and_pages_name_the_category(site):
    assert ">Labor<" in _read(site, "index.html")
    detail = _read(site, "events/e1.html")
    assert "Category" in detail and "/category/labor.html" in detail
    assert "Category" not in _read(site, "events/e4.html")  # none set, none claimed


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _add(eid: str, days_out: int, category: str = "", title: str | None = None) -> None:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    db.upsert_event(
        {
            "id": eid,
            "title": title or f"Event {eid}",
            "starts_at": f"{d}T18:00",
            "ends_at": None,
            "all_day": 0,
            "venue": "V",
            "address": "",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "status": "draft",
            "category": category,
        },
        [(f"p-{eid}", "tnjustice")],
    )


def test_category_is_stored_and_a_hand_set_one_is_not_overwritten(store):
    _add("a", 3, "labor")
    assert db.list_events()[0]["category"] == "labor"
    db.set_event_category("a", "housing")
    _add("a", 3, "labor")  # a re-extraction of the same event
    assert db.list_events()[0]["category"] == "housing", "hand-set category must survive"
    _add("b", 4)  # extracted before categories existed, or model left it blank
    assert [e["id"] for e in db.events_missing_category()] == ["b"]
    _add("b", 4, "faith")  # a later announcement fills the gap
    assert db.events_missing_category() == []


def test_the_category_command_sets_one_and_rejects_nonsense(store):
    _add("abcdef12", 3)
    r = CliRunner().invoke(cli, ["category", "abcdef", "labor"])
    assert r.exit_code == 0, r.output
    assert db.list_events()[0]["category"] == "labor"
    r = CliRunner().invoke(cli, ["category", "abcdef", "knitting"])
    assert r.exit_code == 1 and "not a category" in r.output
    assert db.list_events()[0]["category"] == "labor"


def test_categorize_backfills_blank_events_with_one_call_each(store, monkeypatch):
    import equalnash.llm as llm

    _add("a", 3, title="Tenant Union Meeting")
    _add("b", 5, title="Pride Picnic")
    _add("c", 7, "faith")  # already set: must not be asked about
    asked: list[str] = []

    def fake(*, system, user, allow_escalation=False):
        asked.append(user)
        return ' "Housing" ' if "Tenant" in user else "lgbtq+"

    monkeypatch.setattr(llm, "complete", fake)
    r = CliRunner().invoke(cli, ["categorize"])
    assert r.exit_code == 0, r.output
    assert len(asked) == 2
    by_id = {e["id"]: e["category"] for e in db.list_events()}
    assert by_id == {"a": "housing", "b": "lgbtq", "c": "faith"}
    assert "2 categorized" in r.output
    assert CliRunner().invoke(cli, ["categorize"]).output.strip().endswith("has a category")


def test_merging_events_keeps_a_category_and_fills_a_missing_one(store):
    _add("keep", 3)
    _add("drop", 3, "labor")
    db.merge_events("keep", "drop")
    assert db.list_events()[0]["category"] == "labor"


# ------------------------------------------------------------ flyers that outlive their URLs


def test_a_reel_contributes_its_still_not_its_video():
    from equalnash.meta_client import _still_image

    reel = {
        "media_type": "VIDEO",
        "media_url": "https://cdn/v.mp4",
        "thumbnail_url": "https://cdn/t.jpg",
    }
    assert _still_image(reel) == "https://cdn/t.jpg"
    image = {"media_type": "IMAGE", "media_url": "https://cdn/i.jpg"}
    assert _still_image(image) == "https://cdn/i.jpg"
    album = {"media_type": "CAROUSEL_ALBUM", "media_url": "https://cdn/a.jpg", "thumbnail_url": ""}
    assert _still_image(album) == "https://cdn/a.jpg"
    assert _still_image({"media_type": "VIDEO", "media_url": "https://cdn/v.mp4"}) == ""


def test_a_flyer_is_fetched_once_and_survives_its_url_expiring(tmp_path, monkeypatch):
    """The Dec 30 failure: a flyer fetched fine in early December returned 403
    by the time its event was near. The first build keeps the slide on disk
    under the post id; later builds use it even when the CDN says no."""
    import io

    from PIL import Image

    import equalnash.carousel as car
    from equalnash.images import ImageError

    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    im = Image.new("RGB", (1080, 1350), (120, 30, 30))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    flyer = buf.getvalue()
    calls: list[str] = []

    def fetch_ok(url):
        calls.append(url)
        return flyer

    def fetch_expired(url):
        calls.append(url)
        raise ImageError("could not fetch image: HTTP Error 403: Forbidden")

    d = _dt.date.today() + _dt.timedelta(days=5)
    ev = {
        "id": "ev1",
        "title": "Flyer Event",
        "starts_at": f"{d}T18:00",
        "ends_at": None,
        "all_day": 0,
        "venue": "V",
        "address": "",
        "cost": "",
        "description": "",
        "registration_url": "",
        "confidence": 0.9,
        "accounts": ["nashvillemlkday"],
        "posts": [
            {
                "account": "nashvillemlkday",
                "post_id": "1789",
                "permalink": "https://x",
                "media_url": "https://cdn/signed.jpg",
            }
        ],
    }
    monkeypatch.setattr(car, "slide_from_source", fetch_ok)
    first = car.build_slides([ev], out_dir=tmp_path / "a", day=d.isoformat())
    assert [s["kind"] for s in first] == ["cover", "source"]
    assert (tmp_path / "data" / "media" / "1789.jpg").read_bytes() == flyer
    assert calls == ["https://cdn/signed.jpg"]

    monkeypatch.setattr(car, "slide_from_source", fetch_expired)
    second = car.build_slides([ev], out_dir=tmp_path / "b", day=d.isoformat())
    assert [s["kind"] for s in second] == ["cover", "source"], "the kept slide should be used"
    assert calls == ["https://cdn/signed.jpg"], "no second fetch once the slide is kept"
    assert second[1]["sha"] == first[1]["sha"]

    # A post with no id (older fixtures, hand-built events) is simply not cached.
    ev2 = {**ev, "id": "ev2", "posts": [{**ev["posts"][0], "post_id": ""}]}
    third = car.build_slides([ev2], out_dir=tmp_path / "c", day=d.isoformat())
    assert [s["kind"] for s in third] == ["cover", "typographic"]
    get_settings.cache_clear()


def test_the_cover_sets_count_and_dates_at_one_size_in_one_ink():
    """Asked for on 2026-12-31: the red date range was the hardest thing on the
    cover to read, and it is the one fact that differs between covers."""
    import io

    from PIL import Image

    from equalnash.cards import RED, STOCK, render_cover

    data = render_cover(headline="Coming up in Nashville", subtitle="Jan 15 to Feb 7", count=7)
    im = Image.open(io.BytesIO(data)).convert("RGB")
    assert im.size == (1080, 1350)
    # In the band between the red strip and the footer, the type is cream and
    # nothing is set in red except the rule. Count the red pixels there: a
    # 44px red line of text was thousands; a 7px rule across the measure is
    # about 6,500 and the type adds none.
    px = im.load()
    red_rows = {y for y in range(700, 1150) for x in range(80, 1000) if px[x, y] == RED}
    assert len(red_rows) <= 8, f"red type still present on {len(red_rows)} rows"
    assert any(px[x, y] == STOCK for y in range(700, 1000) for x in range(80, 1000))
    # And a post entirely within the week says so without inventing a range.
    assert render_cover(headline="H", subtitle="This week", count=3) != data


def test_the_cover_names_its_part_beside_the_count_on_a_multi_carousel_day():
    """Asked for 2027-01-01: two covers with the same count and span looked
    like one post; the part now sits on the count line at the same size."""
    from equalnash.cards import render_cover

    alone = render_cover(headline="H", subtitle="Jan 14 to Jan 16", count=6)
    one_of_three = render_cover(headline="H", subtitle="Jan 14 to Jan 16", count=6, part=1, parts=3)
    two_of_three = render_cover(headline="H", subtitle="Jan 14 to Jan 16", count=6, part=2, parts=3)
    assert alone != one_of_three != two_of_three
    assert (
        render_cover(headline="H", subtitle="Jan 14 to Jan 16", count=6, part=1, parts=1) == alone
    )
