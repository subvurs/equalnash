"""The approval gate: the run emails the post, a reply sends it.

The pieces are tested apart. Reply parsing has to ignore the quoted original,
because the original says "Reply APPROVE" in it and every reply would otherwise
approve. The inbox check has to ignore anyone but the approver and any subject
without today's reference. The gate itself has to request once, wait, and then
post or hold on the decision, and has to step aside entirely when switched off.
"""

from __future__ import annotations

import datetime as _dt

import pytest
from click.testing import CliRunner

from equalnash import approval, db, notify
from equalnash.cli import cli
from equalnash.config import get_settings
from equalnash.duplicates import probable_duplicates

TODAY = _dt.date.today().isoformat()


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("EN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EN_SITE_URL", "https://equalnashville.com")
    monkeypatch.setenv("EN_SMTP_EMAIL", "box@example.com")
    monkeypatch.setenv("EN_SMTP_APP_PASSWORD", "x")
    monkeypatch.setenv("EN_REVIEW_NOTIFY_EMAIL", "mark@example.com")
    monkeypatch.setenv("EN_PUBLISH_ENABLED", "true")
    get_settings.cache_clear()
    db.init_db()
    yield
    get_settings.cache_clear()


# ------------------------------------------------------------ reply parsing


class TestParseReply:
    def test_a_bare_approve(self):
        assert approval.parse_reply("APPROVE") == "approve"
        assert approval.parse_reply("approve") == "approve"
        assert approval.parse_reply("Approved, looks good") == "approve"

    def test_a_bare_skip(self):
        assert approval.parse_reply("SKIP") == "skip"
        assert approval.parse_reply("hold this one") == "skip"

    def test_the_quoted_original_cannot_approve_on_its_own(self):
        """The original mail says "Reply APPROVE to send it". Only the reply counts."""
        only_quote = (
            "\n\nOn Mon, Dec 22, 2026 Equal Nashville <box@example.com> wrote:\n"
            "> Reply APPROVE to send it. Reply SKIP to hold it.\n"
        )
        assert approval.parse_reply(only_quote) is None

    def test_approve_above_a_quoted_original(self):
        text = (
            "APPROVE\n\n"
            "On Mon, Dec 22, 2026 Equal Nashville <box@example.com> wrote:\n"
            "> Reply APPROVE to send it. Reply SKIP to hold it.\n"
        )
        assert approval.parse_reply(text) == "approve"

    def test_skip_above_a_quoted_original_that_says_approve(self):
        text = "skip\n> Reply APPROVE to send it."
        assert approval.parse_reply(text) == "skip"

    def test_gmail_style_quote_marker_is_a_boundary(self):
        text = "Approve\nFrom: Equal Nashville\nSent: Monday\nReply SKIP to hold it."
        assert approval.parse_reply(text) == "approve"

    def test_nothing_said_is_no_decision(self):
        assert approval.parse_reply("") is None
        assert approval.parse_reply("Thanks, will look later") is None

    def test_the_first_line_wins(self):
        """ "APPROVE... actually no, skip" is ambiguous; the first word said rules."""
        assert approval.parse_reply("APPROVE\nhmm maybe skip") == "approve"


# -------------------------------------------------------------- inbox check


class TestCheckInbox:
    def test_only_the_approver_can_decide(self, store):
        ref = "ABC234"
        subject = approval.subject_for(TODAY, ref)
        replies = [
            ("stranger@example.com", "Re: " + subject, "APPROVE"),
            ("mark@example.com", "Re: " + subject, "APPROVE"),
        ]
        assert approval.check_inbox(ref, fetch=lambda r: replies) == ("approve", "mark@example.com")

    def test_a_stranger_alone_is_ignored(self, store):
        ref = "ABC234"
        replies = [("stranger@example.com", "Re: " + approval.subject_for(TODAY, ref), "APPROVE")]
        assert approval.check_inbox(ref, fetch=lambda r: replies) == (None, "")

    def test_the_wrong_reference_is_ignored(self, store):
        replies = [("mark@example.com", "Re: ... (ref ZZZ999)", "APPROVE")]
        assert approval.check_inbox("ABC234", fetch=lambda r: replies) == (None, "")

    def test_the_approver_is_matched_case_insensitively(self, store):
        ref = "ABC234"
        replies = [("Mark@Example.com", "Re: " + approval.subject_for(TODAY, ref), "approve")]
        assert approval.check_inbox(ref, fetch=lambda r: replies)[0] == "approve"


# ------------------------------------------------------------- duplicates


def _ev(eid, day, title, *, time="18:30", venue="Fifteenth Avenue Baptist", acct="mlk", posts=None):
    return {
        "id": eid,
        "title": title,
        "starts_at": f"{day}T{time}",
        "all_day": 0,
        "venue": venue,
        "accounts": [acct],
        "posts": [{"post_id": p} for p in (posts or [f"p-{eid}"])],
    }


class TestProbableDuplicates:
    def test_a_moved_date_is_flagged(self):
        """The organizer announced Wednesday, then posted twice saying Thursday."""
        a = _ev("wed", "2027-01-13", "MLK Week Worship Service")
        b = _ev("thu", "2027-01-14", "MLK Week Worship")
        flags = probable_duplicates([a, b])
        assert len(flags) == 1
        assert "1 day apart" in flags[0].reason
        assert flags[0].command().startswith("en merge ")

    def test_same_day_same_org_overlapping_titles_is_flagged(self):
        a = _ev(
            "a", "2027-01-11", "Nashville Citywide Day of Prayer", time="00:00", venue="Various"
        )
        b = _ev(
            "b",
            "2027-01-11",
            "MLK Day of Service: Citywide Day of Prayer",
            time="00:00",
            venue="Across",
        )
        flags = probable_duplicates([a, b])
        assert len(flags) == 1
        assert "titles" in flags[0].reason

    def test_two_events_from_one_post_on_one_day_are_flagged(self):
        a = _ev("a", "2027-01-11", "Morning Session", posts=["shared"])
        b = _ev("b", "2027-01-11", "Something Else Entirely", posts=["shared"], time="09:00")
        flags = probable_duplicates([a, b])
        assert len(flags) == 1 and "same post" in flags[0].reason

    def test_two_different_events_are_left_alone(self):
        """Saturday and Sunday registration sessions are two events, not one."""
        a = _ev(
            "sat",
            "2026-12-26",
            "Extended Vehicle Registration - Saturday",
            time="09:00",
            venue="Clerk",
            acct="tirrc",
        )
        b = _ev(
            "sun",
            "2026-12-27",
            "Extended Vehicle Registration - Sunday",
            time="09:00",
            venue="Clerk",
            acct="tirrc",
        )
        # Same org, venue, time, a day apart: this DOES match the moved-date
        # pattern. It is a flag, not a merge, and the email says to check.
        assert len(probable_duplicates([a, b])) == 1

    def test_different_organizers_same_day_are_not_flagged(self):
        a = _ev("a", "2027-01-16", "MLK Day of Service Walk", acct="hrc")
        b = _ev("b", "2027-01-16", "MLK Day Youth Symposium", acct="mlk")
        assert probable_duplicates([a, b]) == []

    def test_far_apart_dates_are_never_compared(self):
        a = _ev("a", "2027-01-01", "Worship")
        b = _ev("b", "2027-01-20", "Worship")
        assert probable_duplicates([a, b]) == []


# ------------------------------------------------------------------- gate


def _add(eid: str, days_out: int) -> None:
    d = _dt.date.today() + _dt.timedelta(days=days_out)
    db.upsert_event(
        {
            "id": eid,
            "title": f"Event {eid}",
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
        },
        [(f"p-{eid}", "tnjustice")],
    )


@pytest.fixture
def built(store, tmp_path, monkeypatch):
    """Two events, a built manifest, mail and posting both captured."""
    _add("a", 2)
    _add("b", 3)
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(notify, "send", lambda subject, body: sent.append((subject, body)) or True)
    posted: list[str] = []
    import equalnash.publish as pub

    # The fakes honour dry_run the way the real functions do: print, post
    # nothing, return None.
    def fake_ig(rows, *, slides, caption, publish_key, dry_run=False):
        if dry_run:
            return None
        posted.append("ig")
        return "media-1"

    def fake_fb(rows, *, publish_key, dry_run=False):
        if dry_run:
            return None
        posted.append("fb")
        return "post-1"

    monkeypatch.setattr(pub, "publish_instagram_carousel", fake_ig)
    monkeypatch.setattr(pub, "publish_facebook_roundup", fake_fb)
    return {"out": out, "sent": sent, "posted": posted}


def _publish(out):
    return CliRunner().invoke(cli, ["publish", "--force", "--site-dir", str(out)])


def test_with_the_gate_on_the_first_run_emails_and_posts_nothing(built):
    r = _publish(built["out"])
    assert r.exit_code == 0, r.output
    assert "approval requested" in r.output
    assert built["posted"] == []
    assert len(built["sent"]) == 1
    subject, body = built["sent"][0]
    assert subject.startswith("[Equal Nashville] Approve the post for")
    assert "Reply APPROVE" in body and "mailto:" in body and "CAPTION" in body
    ap = db.get_approval(TODAY)
    assert ap and ap["decision"] is None and f"ref {ap['ref']}" in subject


def test_a_second_run_does_not_email_again(built):
    _publish(built["out"])
    r = _publish(built["out"])
    assert "waiting for a reply" in r.output
    assert len(built["sent"]) == 1
    assert built["posted"] == []


def test_an_approve_reply_posts(built, monkeypatch):
    _publish(built["out"])
    ap = db.get_approval(TODAY)
    reply = [("mark@example.com", "Re: " + approval.subject_for(TODAY, ap["ref"]), "APPROVE")]
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: reply)
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert r.exit_code == 0, r.output
    assert "APPROVE from mark@example.com" in r.output
    assert built["posted"] == ["ig", "fb"]
    assert db.get_approval(TODAY)["decision"] == "approve"


def test_a_skip_reply_holds_and_the_run_stays_held(built, monkeypatch):
    _publish(built["out"])
    ap = db.get_approval(TODAY)
    reply = [("mark@example.com", "Re: " + approval.subject_for(TODAY, ap["ref"]), "SKIP")]
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: reply)
    CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert built["posted"] == []
    r = _publish(built["out"])
    assert "held" in r.output and built["posted"] == []


def test_no_reply_yet_is_not_an_error(built, monkeypatch):
    _publish(built["out"])
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: [])
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert r.exit_code == 0 and "still waiting" in r.output
    assert built["posted"] == []


def test_the_checker_is_quiet_when_nothing_is_pending(built, monkeypatch):
    called = []
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: called.append(ref) or [])
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert "no approval request today" in r.output
    assert called == []  # the mailbox is not opened


def test_an_imap_outage_is_a_retry_not_a_failure(built, monkeypatch):
    _publish(built["out"])

    def _boom(ref):
        raise OSError("imap down")

    monkeypatch.setattr(approval, "fetch_replies_imap", _boom)
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert r.exit_code == 0 and "could not read the inbox" in r.output


def test_the_switch_turns_the_gate_off(built, monkeypatch):
    """EN_REQUIRE_APPROVAL=false: no email, posts directly, as before the gate."""
    monkeypatch.setenv("EN_REQUIRE_APPROVAL", "false")
    get_settings.cache_clear()
    r = _publish(built["out"])
    assert r.exit_code == 0, r.output
    assert built["sent"] == []
    assert built["posted"] == ["ig", "fb"]


def test_skip_approval_is_a_one_off_override(built):
    r = CliRunner().invoke(
        cli, ["publish", "--force", "--skip-approval", "--site-dir", str(built["out"])]
    )
    assert r.exit_code == 0, r.output
    assert built["sent"] == [] and built["posted"] == ["ig", "fb"]


def test_a_dry_run_never_requests_approval(built):
    r = CliRunner().invoke(
        cli, ["publish", "--force", "--dry-run", "--site-dir", str(built["out"])]
    )
    assert r.exit_code == 0
    assert built["sent"] == [] and built["posted"] == []
    assert db.get_approval(TODAY) is None


def test_a_failed_email_records_nothing(built, monkeypatch):
    monkeypatch.setattr(notify, "send", lambda subject, body: False)
    r = _publish(built["out"])
    assert r.exit_code == 1 and "could not send" in r.output
    assert db.get_approval(TODAY) is None
    assert built["posted"] == []


def test_the_email_names_probable_duplicates(store, tmp_path, monkeypatch):
    d = _dt.date.today() + _dt.timedelta(days=5)
    for eid, title in (("x", "MLK Week Worship Service"), ("y", "MLK Week Worship")):
        day = d if eid == "x" else d + _dt.timedelta(days=1)
        db.upsert_event(
            {
                "id": eid,
                "title": title,
                "starts_at": f"{day}T18:30",
                "ends_at": None,
                "all_day": 0,
                "venue": "Fifteenth Avenue Baptist",
                "address": "",
                "description": "",
                "cost": "",
                "registration_url": "",
                "confidence": 0.9,
                "status": "draft",
            },
            [(f"p-{eid}", "nashvillemlkday")],
        )
    out = tmp_path / "site"
    assert CliRunner().invoke(cli, ["build", "--output", str(out)]).exit_code == 0
    sent = []
    monkeypatch.setattr(notify, "send", lambda subject, body: sent.append(body) or True)
    assert _publish(out).exit_code == 0
    assert "POSSIBLE DUPLICATES" in sent[0]
    assert "en merge" in sent[0]
    assert "1 day apart" in sent[0]


def test_an_approve_cannot_post_while_publishing_is_off(built, monkeypatch):
    """The master switch is honoured at the last step, from the timer's path too."""
    _publish(built["out"])
    ap = db.get_approval(TODAY)
    reply = [("mark@example.com", "Re: " + approval.subject_for(TODAY, ap["ref"]), "APPROVE")]
    monkeypatch.setattr(approval, "fetch_replies_imap", lambda ref: reply)
    monkeypatch.setenv("EN_PUBLISH_ENABLED", "false")
    get_settings.cache_clear()
    r = CliRunner().invoke(cli, ["approvals", "--site-dir", str(built["out"])])
    assert r.exit_code == 0, r.output
    assert "publishing is off" in r.output
    assert built["posted"] == []
    assert db.get_approval(TODAY)["decision"] == "approve"  # the reply is still recorded
