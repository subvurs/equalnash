"""Day-of stories: selection, rendering, the manifest, the gate, and sending.

The image is the whole message (no caption, tag or link on an API story), so
what is rendered and what is sent are both checked against the files on disk
and the records in the database, not against return values alone.
"""

from __future__ import annotations

import datetime as _dt
import io
import json

import pytest
from click.testing import CliRunner

from equalnash import approval, db, notify, stories
from equalnash.carousel import manifest_stories, read_manifest
from equalnash.cli import cli
from equalnash.config import get_settings

TODAY = _dt.date.today()


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.com")
    monkeypatch.setenv("EN_REVIEW_NOTIFY_EMAIL", "mark@example.com")
    monkeypatch.setenv("EN_SMTP_EMAIL", "box@example.com")
    monkeypatch.setenv("EN_SMTP_APP_PASSWORD", "x")
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


def _add(eid: str, when: str, *, all_day: bool = False, status: str = "draft", account="tnjfon"):
    db.upsert_event(
        {
            "id": eid,
            "title": f"Event {eid}",
            "starts_at": when,
            "ends_at": None,
            "all_day": int(all_day),
            "venue": "Casa Azafran",
            "address": "2195 Nolensville Pike",
            "description": "",
            "cost": "",
            "registration_url": "",
            "confidence": 0.9,
            "status": status,
            "category": "immigration",
        },
        [(f"p-{eid}", account)],
    )


def _at(h: int, m: int = 0, days: int = 0) -> str:
    return f"{TODAY + _dt.timedelta(days=days)}T{h:02d}:{m:02d}"


def _soon() -> str:
    """A timed event later today whatever the clock says now: ninety minutes
    ahead, or 23:59 when that would cross midnight. A fixed 18:30 failed the
    first evening the suite ran after 19:30."""
    t = _dt.datetime.now() + _dt.timedelta(minutes=90)
    if t.date() != TODAY:
        t = _dt.datetime.combine(TODAY, _dt.time(23, 59))
    return t.strftime("%Y-%m-%dT%H:%M")


# ------------------------------------------------------------ selection


def test_todays_events_only_and_not_the_ones_already_under_way(store):
    now = _dt.datetime.combine(TODAY, _dt.time(10, 30))
    _add("early", _at(8))  # began 2.5h ago: not "today" to a reader at 10:30
    _add("soon", _at(10))  # began 30 min ago, inside the grace hour
    _add("tonight", _soon())
    _add("allday", _at(0), all_day=True)
    _add("tomorrow", _at(18, days=1))
    _add("pending", _at(19), status="pending")
    chosen = [e["id"] for e in stories.events_for_stories(now)]
    assert chosen == ["allday", "soon", "tonight"], chosen


def test_a_quiet_day_has_no_stories(store):
    _add("tomorrow", _at(18, days=1))
    assert stories.events_for_stories() == []


# ------------------------------------------------------------ rendering


def _flyer() -> bytes:
    from PIL import Image

    from equalnash.images import normalize

    im = Image.new("RGB", (800, 1000), (230, 190, 110))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return normalize(buf.getvalue())


def test_a_story_is_the_story_slot_with_the_slide_in_the_middle():
    from PIL import Image

    from equalnash.cards import INK, STOCK, render_story

    ev = {
        "id": "x",
        "title": "Know Your Rights Clinic",
        "starts_at": f"{TODAY}T18:30",
        "all_day": 0,
        "venue": "Casa Azafran",
        "accounts": ["tnjfon"],
    }
    data = render_story(
        ev, slide=_flyer(), credit="Announced by @tnjfon", host="equalnashville.com"
    )
    im = Image.open(io.BytesIO(data)).convert("RGB")
    assert im.size == (1080, 1920)
    px = im.load()

    def near(a, b, tol=6):  # JPEG is lossy; exact equality is not the claim
        return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))

    assert near(px[10, 10], INK)  # the frame
    assert near(px[540, 330 + 675], (230, 190, 110))  # the flyer, unscaled, where it was put
    assert near(px[540, 1900], STOCK)  # the cream band at the foot
    # An all-day event and a timed one render differently (TODAY vs TODAY 6:30PM).
    allday = render_story({**ev, "all_day": 1}, slide=_flyer(), credit="", host="x")
    assert allday != data


def test_build_stories_uses_the_flyer_when_it_has_one_and_text_otherwise(
    store, tmp_path, monkeypatch
):
    import equalnash.carousel as car

    monkeypatch.setattr(car, "slide_from_source", lambda url: _flyer())
    with_flyer = {
        "id": "a",
        "title": "Flyer Event",
        "starts_at": f"{TODAY}T18:00",
        "all_day": 0,
        "venue": "V",
        "address": "",
        "accounts": ["tnjfon"],
        "posts": [
            {
                "account": "tnjfon",
                "post_id": "p1",
                "permalink": "x",
                "media_url": "https://cdn/f.jpg",
            }
        ],
    }
    without = {**with_flyer, "id": "b", "title": "Text Event", "posts": []}
    recs = stories.build_stories(
        [with_flyer, without], out_dir=tmp_path / "s", day=TODAY.isoformat()
    )
    assert [r["kind"] for r in recs] == ["source", "typographic"]
    assert recs[0]["account"] == "tnjfon" and recs[1]["account"] == ""
    assert all((tmp_path / "s" / r["file"]).exists() for r in recs)
    assert len({r["file"] for r in recs}) == 2


# ------------------------------------------------------------ build + manifest + preview


def test_build_renders_todays_stories_into_the_manifest_and_the_preview(store, tmp_path):
    _add("tonight", _soon())
    _add("later", _at(18, days=9))  # upcoming, but not today: a carousel slide, not a story
    out = tmp_path / "site"
    r = CliRunner().invoke(cli, ["build", "--output", str(out)])
    assert r.exit_code == 0, r.output
    assert "stories 1 for today" in r.output
    m = read_manifest(out / "cards")
    st = manifest_stories(m)
    assert [s["event_id"] for s in st] == ["tonight"]
    assert (out / "cards" / st[0]["file"]).exists()
    preview = (out / "preview.html").read_text(encoding="utf-8")
    assert 'id="stories"' in preview and st[0]["file"] in preview


def test_a_day_with_nothing_happening_writes_no_stories(store, tmp_path):
    _add("later", _at(18, days=9))
    _add("later2", _at(19, days=9))
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0
    assert manifest_stories(read_manifest(out / "cards")) == []
    r = CliRunner().invoke(cli, ["stories", "--site-dir", str(out)])
    assert r.exit_code == 0 and "nothing happening today" in r.output


# ------------------------------------------------------------ the gate and the send


@pytest.fixture
def built(store, tmp_path, monkeypatch):
    _add("tonight", _soon())
    _add("allday", _at(0), all_day=True)
    _add("later", _at(18, days=9))
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        notify, "send", lambda subject, body: sent.append((subject, body)) or "<req-st@x>"
    )
    posted: list[str] = []
    import equalnash.publish as pub

    tagged: list[list[dict] | None] = []

    class FakeClient:
        def publish_story(self, *, image_url, user_tags=None):
            posted.append(image_url)
            tagged.append(user_tags)
            return f"m{len(posted)}"

    monkeypatch.setattr(pub, "_client", lambda: FakeClient())
    monkeypatch.setenv("EN_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("EN_STORIES_ENABLED", "true")
    get_settings.cache_clear()
    return {"out": out, "sent": sent, "posted": posted, "tagged": tagged}


def test_first_run_emails_the_stories_and_posts_nothing(built):
    r = CliRunner().invoke(cli, ["stories", "--site-dir", str(built["out"])])
    assert r.exit_code == 0, r.output
    assert "stories approval requested" in r.output
    assert built["posted"] == []
    (subject, body) = built["sent"][0]
    assert "stories" in subject and "ref " in subject
    assert "2 stories" in body and "preview.html#stories" in body
    ap = db.get_approval(stories.approval_key(TODAY.isoformat()))
    assert ap and ap["decision"] is None and f"ref {ap['ref']}" in subject
    # A second run does not email again.
    r2 = CliRunner().invoke(cli, ["stories", "--site-dir", str(built["out"])])
    assert "waiting for a reply" in r2.output and len(built["sent"]) == 1


def test_an_approve_reply_posts_each_story_once(built, monkeypatch):
    CliRunner().invoke(cli, ["stories", "--site-dir", str(built["out"])])
    ap = db.get_approval(stories.approval_key(TODAY.isoformat()))
    reply = {
        "from": "mark@example.com",
        "subject": "Re: " + approval.subject_for_stories(TODAY.isoformat(), ap["ref"]),
        "text": "APPROVE",
        "message_id": "<r1@x>",
        "in_reply_to": "<req-st@x>",
        "references": "<req-st@x>",
    }
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: [reply])
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert r.exit_code == 0, r.output
    assert "stories: reply received - APPROVE" in r.output
    assert len(built["posted"]) == 2
    assert all(u.startswith("https://equalnashville.com/cards/") for u in built["posted"])
    # The organization is mentioned on every story, which is what notifies it.
    assert built["tagged"] == [[{"username": "tnjfon"}], [{"username": "tnjfon"}]]
    keys = {
        r_[0]
        for r_ in db.get_connection()
        .execute("select publish_key from publications where kind='instagram_story'")
        .fetchall()
    }
    day = TODAY.isoformat()
    assert keys == {stories.publish_key(day, "tonight"), stories.publish_key(day, "allday")}
    # The ten-minute timer comes round again: nothing is sent twice.
    r2 = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert "stories already posted today" in r2.output
    assert len(built["posted"]) == 2


def test_the_carousel_and_the_stories_are_separate_gates(built):
    """A posting day has two requests open with two refs; the stories' ref
    cannot approve the carousel and a SKIP on one leaves the other alone."""
    day = TODAY.isoformat()
    CliRunner().invoke(cli, ["stories", "--site-dir", str(built["out"])])
    db.record_approval_request(day, "POSTRF", "<req-post@x>")
    db.record_approval_decision(stories.approval_key(day), "skip", "mark@example.com")
    r = CliRunner().invoke(cli, ["approvals", "--status", "--site-dir", str(built["out"])])
    assert "post    ref POSTRF" in r.output and "stories ref" in r.output
    assert "decision: skip" in r.output and "decision: waiting" in r.output
    assert CliRunner().invoke(cli, ["approvals", "--void"]).output.count("request") == 1
    assert db.get_approval(day) is None and db.get_approval(stories.approval_key(day)) is None


def test_the_switches_stop_a_send_at_the_last_step(built, monkeypatch):
    monkeypatch.setenv("EN_STORIES_ENABLED", "false")
    get_settings.cache_clear()
    r = CliRunner().invoke(cli, ["stories", "--skip-approval", "--site-dir", str(built["out"])])
    assert "stories are off" in r.output and built["posted"] == []
    monkeypatch.setenv("EN_STORIES_ENABLED", "true")
    monkeypatch.setenv("EN_PUBLISH_ENABLED", "false")
    get_settings.cache_clear()
    r = CliRunner().invoke(cli, ["stories", "--skip-approval", "--site-dir", str(built["out"])])
    assert "publishing is off" in r.output and built["posted"] == []


def test_dry_run_prints_the_urls_and_sends_nothing(built):
    r = CliRunner().invoke(cli, ["stories", "--dry-run", "--site-dir", str(built["out"])])
    assert r.exit_code == 0, r.output
    assert r.output.count("https://equalnashville.com/cards/") == 2
    assert built["posted"] == [] and built["sent"] == []


def test_the_meta_client_sends_a_story_container():
    from equalnash import meta_client as mc

    calls: list[tuple[str, dict]] = []

    def fake_post(path, params, **kw):
        calls.append((path, params))
        return {"id": "c1"} if path.endswith("/media") else {"id": "story-9"}

    def fake_get(path, params, **kw):
        return {"status_code": "FINISHED"}

    c = mc.MetaClient(token="t", ig_user_id="17841")
    orig_post, orig_get = mc._post, mc._get
    mc._post, mc._get = fake_post, fake_get
    try:
        assert (
            c.publish_story(image_url="https://x/s.jpg", user_tags=[{"username": "tnjfon"}])
            == "story-9"
        )
    finally:
        mc._post, mc._get = orig_post, orig_get
    assert calls[0][1]["media_type"] == "STORIES" and calls[0][1]["image_url"] == "https://x/s.jpg"
    assert "caption" not in calls[0][1]
    assert json.loads(calls[0][1]["user_tags"]) == [{"username": "tnjfon"}]
    assert calls[1][0].endswith("/media_publish") and calls[1][1]["creation_id"] == "c1"


def test_a_submitted_event_mentions_nobody(store, monkeypatch):
    """The placeholder account behind a hashtag submission is a stranger's."""
    import equalnash.publish as pub

    sent: list = []

    class Client:
        def publish_story(self, *, image_url, user_tags=None):
            sent.append(user_tags)
            return "m1"

    monkeypatch.setattr(pub, "_client", lambda: Client())
    ev = {
        "id": "s1",
        "title": "T",
        "starts_at": f"{TODAY}T18:00",
        "all_day": 0,
        "accounts": ["submitted"],
    }
    assert pub.publish_instagram_story(ev, file="s.jpg", day=TODAY.isoformat()) == "m1"
    assert sent == [None]
