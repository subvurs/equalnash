"""The rules the site's look depends on, checked against the rendered HTML.

Two of these are house style and would otherwise erode one careless template at
a time: no em dashes and no emoji, anywhere, including in text that arrived
from an organizer's caption. The rest guard the structural decisions behind the
2026-12-20 redesign, because they are the kind that a later "small fix" undoes
without anyone noticing: the calendar is the first thing on the front page, its
marks point at real anchors, and the page carries no third-party request.

Modelled on the forbidden-language lint in the Q-day Clock and Sign Atlas,
which exist for the same reason.
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import pytest

from equalnash.config import get_settings
from equalnash.site.builder import build
from equalnash.text import plain


def _ev(
    eid: str, days_out: int, title: str, *, venue: str = "Hadley Park", ends: bool = False
) -> dict:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    return {
        "id": eid,
        "title": title,
        "starts_at": f"{d}T18:30",
        # An end time renders a range, which is the one label the site builds a
        # dash into itself. The lint missed an en dash there for exactly as long
        # as no fixture set this.
        "ends_at": f"{d}T21:00" if ends else None,
        "all_day": 0,
        "venue": venue,
        "address": "1 Main St",
        "description": "A description for ages 7-18.",
        "cost": "free",
        "registration_url": "",
        "confidence": 0.9,
        "accounts": ["tnjustice"],
        "org_count": 1,
        "post_count": 1,
        "sources": [{"account": "tnjustice", "permalink": "https://x", "is_canonical": 1}],
        "posts": [{"account": "tnjustice", "permalink": "https://x", "posted_at": f"{d}T00:00:00"}],
    }


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.com")
    get_settings.cache_clear()
    events = [
        _ev("e1", 2, "Walk with Shawn \u2013 MLK Day of Service", ends=True),
        _ev("e2", 9, "Coalition Breakfast", venue="Scarritt Bennett Center — Laskey Hall"),
        _ev("e3", 34, "Next Month Forum"),
    ]
    past = _ev("old", -20, "Finished Vigil")
    out = build(
        events,
        tmp_path / "site",
        all_events=[past, *events],
        posts=[
            {
                "part": 1,
                "parts": 1,
                "span": "",
                "caption": "Community events in Nashville.\n\nWe are not the organizers.",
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
    (out / "cards").mkdir(exist_ok=True)
    (out / "cards" / "c.jpg").write_bytes(b"\xff\xd8\xff")
    yield out
    get_settings.cache_clear()


def _all_html(out: Path) -> dict[str, str]:
    return {str(p.relative_to(out)): p.read_text(encoding="utf-8") for p in out.rglob("*.html")}


# --------------------------------------------------------------- typography

EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⬀-⯿️]")


def test_no_em_or_en_dashes_anywhere_in_the_rendered_site(site):
    """Including inside titles and venues that arrived with one."""
    offenders = {
        name: [ln for ln in html.splitlines() if "—" in ln or "–" in ln]
        for name, html in _all_html(site).items()
    }
    offenders = {k: v for k, v in offenders.items() if v}
    assert not offenders, offenders


def test_no_emoji_anywhere_in_the_rendered_site(site):
    offenders = {
        name: EMOJI.findall(html) for name, html in _all_html(site).items() if EMOJI.search(html)
    }
    assert not offenders, offenders


def test_an_organizers_dash_becomes_a_plain_hyphen_not_a_deletion(site):
    """Normalizing presentation must not lose the words around the dash."""
    index = (site / "index.html").read_text(encoding="utf-8")
    assert "Walk with Shawn - MLK Day of Service" in index


def test_a_digit_range_keeps_a_tight_hyphen():
    """ "ages 7 - 18" reads wrong; the range dash is not a sentence dash."""
    assert plain("ages 7–18") == "ages 7-18"
    assert plain("Center – Laskey Hall") == "Center - Laskey Hall"
    assert plain("Rally \U0001f525 tonight") == "Rally tonight"


# ------------------------------------------------------------ front page


def test_the_front_page_opens_on_a_week_strip_then_the_grids_then_the_listing(site):
    """Order asked for on 2026-12-31: the next seven days as one calendar row,
    today first; the two month grids under it; the subscribe band; then the
    full listing, unchanged. (A first cut put the week ahead at the top as a
    list; the ask was the calendar form.) The strip's marks point at the same
    day headings the grids point at, and each heading renders once.
    """
    index = (site / "index.html").read_text(encoding="utf-8")
    body = index.split('id="main"', 1)[1]
    strip = body.index('<table class="cal cal-week">')
    grid = body.index('<table class="cal">')
    band = body.index('class="subscribe"')
    listing = body.index('class="listing"')
    assert strip < grid < band < listing
    week = body[strip:grid]
    assert week.count("<td") == 7
    assert "(today)" in week
    # e1 is two days out: in the strip. e2 (9 days) and e3 (34 days) are not.
    assert "Walk with Shawn" in week
    assert "Coalition Breakfast" not in week and "Next Month Forum" not in week
    # Every strip mark lands on a heading in the listing below.
    targets = set(re.findall(r'id="(day-[0-9-]+)"', body))
    for mark in re.findall(r'class="pip" href="#(day-[0-9-]+)"', week):
        assert mark in targets, mark
    ids = re.findall(r'id="(day-[0-9-]+)"', body)
    assert len(ids) == len(set(ids)), "a day heading rendered twice"
    # The listing still carries everything, in one run.
    for eid in ("e1", "e2", "e3"):
        assert body.count(f'<article class="event" id="{eid}"') == 1


def test_the_subscribe_band_is_on_the_front_page_and_not_a_footnote(site):
    index = (site / "index.html").read_text(encoding="utf-8")
    assert 'class="subscribe"' in index
    assert "Put it in your calendar" in index
    assert "/events.ics" in index.split('class="subscribe"', 1)[1][:600]


def test_the_front_page_shows_this_month_and_the_next(site):
    """One grid regularly misleads: in December 2026 the current month held two
    events and the next held eleven."""
    index = (site / "index.html").read_text(encoding="utf-8")
    today = _dt.date.today()
    nxt = (today.replace(day=1) + _dt.timedelta(days=32)).replace(day=1)
    assert f"{today:%B %Y}" in index
    assert f"{nxt:%B %Y}" in index


def test_every_calendar_mark_points_at_a_heading_that_exists(site):
    """A mark that scrolls nowhere is worse than no mark."""
    index = (site / "index.html").read_text(encoding="utf-8")
    targets = set(re.findall(r'id="(day-[0-9-]+)"', index))
    marks = set(re.findall(r'class="pip" href="#(day-[0-9-]+)"', index))
    assert marks, "the front page should carry calendar marks"
    assert marks <= targets, marks - targets


def test_the_date_is_the_largest_thing_in_a_listing(site):
    """The show-bill signature, and the thing the first design was missing.

    A venue calendar is read from across a room by its date numerals. The
    numeral and the weekday are decorative fragments, so they are hidden from
    assistive tech and the band carries the date as a sentence instead.
    """
    index = (site / "index.html").read_text(encoding="utf-8")
    bands = re.findall(r'<h2 class="day-band[^"]*"[^>]*>(.*?)</h2>', index, re.S)
    assert bands, "the listing should be broken by date bands"
    for band in bands:
        assert '<span class="d-num" aria-hidden="true">' in band
        assert '<span class="sr-only">' in band


def test_the_date_band_reads_as_a_sentence_to_a_screen_reader(site):
    index = (site / "index.html").read_text(encoding="utf-8")
    spoken = re.findall(r'<span class="sr-only">([^<]+)</span>', index)
    assert spoken, "every date band needs a spoken label"
    # "Saturday, December 26" rather than "26 Saturday December".
    assert any(
        re.match(r"^(Today, |Tomorrow, )?[A-Z][a-z]+day, [A-Z][a-z]+ \d+$", t) for t in spoken
    ), spoken


def test_today_is_marked_in_the_grid(site):
    index = (site / "index.html").read_text(encoding="utf-8")
    assert "is-today" in index
    assert "(today)" in index  # announced, not conveyed by the ink block alone


def test_past_days_carry_no_marks_on_the_front_page(site):
    """Their events are in the archive, so a mark would be a dead link."""
    index = (site / "index.html").read_text(encoding="utf-8")
    for cell in re.findall(r"<td class=\"[^\"]*is-past[^\"]*\">(.*?)</td>", index, re.S):
        assert 'class="pip"' not in cell


# --------------------------------------------------------------- integrity


def test_the_site_loads_nothing_from_anyone_else(site):
    """No analytics, no CDN, no webfont. Checked, not asserted in prose.

    Outbound links to an organizer's post are the point of the site and fetch
    nothing. What matters is subresources: anything the browser loads on its
    own, which is what would report a visit to a third party.
    """
    subresource = re.compile(r'(?:<img[^>]+src|<script[^>]+src|<link[^>]+href)="([^"]+)"')
    for name, html in _all_html(site).items():
        for url in subresource.findall(html):
            assert not url.startswith(("http://", "https://", "//")), f"{name} loads {url}"
        assert "<script" not in html, name
        assert "fonts.googleapis" not in html, name


def test_every_page_has_a_skip_link_and_one_h1(site):
    for name, html in _all_html(site).items():
        assert 'class="skip"' in html, name
        assert html.count("<h1") == 1, f"{name} has {html.count('<h1')} h1 elements"


def test_the_next_post_page_carries_no_operator_detail(site):
    """That page is read by the public, not by whoever runs the box.

    It used to show slide counts and caption lengths against Instagram's API
    limits and a paragraph about media containers expiring. Those numbers now
    print in the daily run, where the person who can act on them already is.

    The phrases are matched exactly rather than by keyword: a first draft of
    this test banned the bare word "API" and tripped over API Middle TN, which
    is one of the organizations in the sources list.
    """
    operator_detail = [
        "Instagram allows 10",
        "limit 2,200",
        "limit 20",
        "caption characters",
        "media container",
        "typographic",
        "expose them to the API",
        "EN_PUBLISH_ENABLED",
        "1080 by 1350",
    ]
    page = (site / "preview.html").read_text(encoding="utf-8")
    for term in operator_detail:
        assert term not in page, f"next-post page shows operator detail: {term!r}"


def test_the_next_post_page_credits_the_organizer_on_their_own_slide(site):
    """What replaced the stats: the credit a reader would actually want."""
    page = (site / "preview.html").read_text(encoding="utf-8")
    assert "of" in page  # "1 of 10"
    assert "Is your event here?" in page


def test_the_current_section_is_marked_for_assistive_tech(site):
    assert 'aria-current="page"' in (site / "index.html").read_text(encoding="utf-8")


def test_a_custom_domain_emits_a_cname(site):
    assert (site / "CNAME").read_text(encoding="utf-8").strip() == "equalnashville.com"


class TestSubmissionCredit:
    """A hashtag submission has no handle, and the placeholder is a real user.

    Instagram's hashtag search returns no username, so an event that arrives
    that way is stored against the placeholder account "submitted". The site
    and the caption both used to build a handle out of the stored account,
    which pointed readers at instagram.com/submitted/ and would have tagged
    that stranger in a public post crediting them for somebody else's event.
    """

    @staticmethod
    def _submitted_event():
        d = _dt.date.today() + _dt.timedelta(days=3)
        return {
            "id": "sub1",
            "title": "Submitted Potluck",
            "starts_at": f"{d}T18:00",
            "ends_at": None,
            "all_day": 0,
            "venue": "A Church",
            "address": "",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "accounts": ["submitted"],
            "org_count": 1,
            "post_count": 1,
            "sources": [
                {
                    "account": "submitted",
                    "permalink": "https://instagram.com/p/x",
                    "is_canonical": 1,
                }
            ],
            "posts": [
                {
                    "account": "submitted",
                    "permalink": "https://instagram.com/p/x",
                    "posted_at": f"{d}T00:00:00",
                }
            ],
        }

    def test_the_site_never_links_to_the_placeholder_profile(self, tmp_path, monkeypatch):
        monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.com")
        get_settings.cache_clear()
        ev = self._submitted_event()
        out = build([ev], tmp_path / "s", all_events=[ev])
        for name, html in _all_html(out).items():
            assert "instagram.com/submitted" not in html, name
            assert "@submitted" not in html, name
        assert "Submitted via #equalnashville" in (out / "events" / "sub1.html").read_text()
        get_settings.cache_clear()

    def test_a_real_account_still_gets_its_handle_and_profile(self, site):
        page = (site / "events" / "e1.html").read_text(encoding="utf-8")
        assert "https://www.instagram.com/tnjustice/" in page
        assert "@tnjustice" in page

    def test_the_caption_never_mentions_the_placeholder(self):
        from equalnash.publish import build_instagram_caption

        d = _dt.date.today() + _dt.timedelta(days=3)
        rows = [
            {
                "id": "a",
                "title": "Potluck",
                "starts_at": f"{d}T18:00",
                "all_day": 0,
                "venue": "V",
                "accounts": ["submitted"],
            },
            {
                "id": "b",
                "title": "Rally",
                "starts_at": f"{d}T19:00",
                "all_day": 0,
                "venue": "V",
                "accounts": ["tnjustice"],
            },
        ]
        cap = build_instagram_caption(rows, site_url="https://x")
        assert "@submitted" not in cap
        assert "@tnjustice" in cap

    def test_the_feed_never_credits_the_placeholder(self):
        from equalnash.ics import render

        ics = render([self._submitted_event()], site_url="https://x", name="N")
        assert "@submitted" not in ics


def test_the_sources_page_does_not_publish_the_registry_notes(site):
    """Those notes are our internal assessment of an account, not a bio.

    A note is a plain descriptor of what an organization does. The notes used
    to carry our own assessment of each account, including how often it posts
    and in one case whether to trust it, which is a fair working judgment and
    not something to publish about somebody else. Those were removed; this
    keeps the rest off the page.
    """
    from equalnash.sources import active_sources

    page = (site / "sources.html").read_text(encoding="utf-8")
    notes = [s.note for s in active_sources() if s.note]
    assert notes, "the registry should still carry notes internally"
    for note in notes:
        assert note not in page, f"sources page publishes an internal note: {note!r}"
    # The accounts themselves are still listed.
    assert "@tnjustice" in page


def test_every_page_carries_open_graph_tags_pointing_at_a_real_card(site):
    """A link to the site unfurls into a card on Facebook and elsewhere.

    The first Facebook post went out with no preview: the publisher attached
    the URL, but the page had no og: tags, so there was nothing to build a card
    from.
    """
    for name, html in _all_html(site).items():
        assert 'property="og:title"' in html, name
        assert 'property="og:description"' in html, name
        assert 'content="https://equalnashville.com/static/og.jpg"' in html, name
    card = site / "static" / "og.jpg"
    assert card.exists()
    from PIL import Image

    assert Image.open(card).size == (1200, 630)
