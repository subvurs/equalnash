"""Approve a post from the inbox: the run emails it, a reply sends it.

Why a reply and not a link. A link needs something to receive the click, which
means a public HTTPS endpoint or a login to some other service, and the whole
point is that approving should take nothing but the mail already in hand. The
reply is read back over IMAP from the same Gmail mailbox the request went out
of, with the same app password SMTP already uses. No new credential, no new
system.

Safety. A reply counts only if it comes from the approver address, its subject
carries the reference for that day's post, and its own text, with the quoted
original stripped, says APPROVE or SKIP. The reference is random per request
and the publisher already refuses any manifest that is not today's, so a late
reply cannot send a different day's post. Replies are marked read once acted
on, so one APPROVE is one post.
"""

from __future__ import annotations

import datetime as _dt
import email
import imaplib
import re
import secrets
import string
from collections.abc import Callable
from email.header import decode_header, make_header
from typing import Any
from urllib.parse import quote

from . import db, notify
from .config import get_settings
from .duplicates import Flag

_ALPHABET = string.ascii_uppercase + string.digits
_QUOTE_START = re.compile(
    r"^(On .{0,200}wrote:\s*$|From: |-----Original Message|Sent from my |_{5,}|-{5,})",
    re.I | re.M,
)
_APPROVE = re.compile(r"\b(approve|approved|yes|send it|go)\b", re.I)
_SKIP = re.compile(r"\b(skip|hold|no|not yet|wait)\b", re.I)


def new_ref() -> str:
    """Six characters, unambiguous in a subject line and easy to say aloud."""
    alphabet = _ALPHABET.replace("0", "").replace("O", "").replace("1", "").replace("I", "")
    return "".join(secrets.choice(alphabet) for _ in range(6))


def subject_for(day: str, ref: str) -> str:
    d = _dt.date.fromisoformat(day)
    return f"[Equal Nashville] Approve the post for {d:%A, %b %-d}? (ref {ref})"


def subject_for_stories(day: str, ref: str) -> str:
    d = _dt.date.fromisoformat(day)
    return f"[Equal Nashville] Approve today's stories for {d:%A, %b %-d}? (ref {ref})"


def compose_stories(
    *,
    day: str,
    ref: str,
    stories: list[dict[str, Any]],
    site_url: str,
    mailbox: str,
) -> tuple[str, str]:
    """``(subject, body)`` for the day-of stories. One reply sends them all."""
    subject = subject_for_stories(day, ref)
    d = _dt.date.fromisoformat(day)
    quick = f"mailto:{mailbox}?subject={quote('Re: ' + subject)}&body=APPROVE"
    n = len(stories)
    lines = [
        f"{n} {'story' if n == 1 else 'stories'} for {d:%A, %B %-d}, "
        "one per event happening today.",
        "",
        "Reply APPROVE to send them. Reply SKIP to hold them. If you do nothing,",
        "they will not go out, and they are not carried over to tomorrow.",
        "",
        f"Preview:   {site_url.rstrip('/')}/preview.html#stories",
        f"Quick yes: {quick}",
        "",
        "STORIES",
        "-------",
    ]
    for i, st in enumerate(stories, 1):
        when = st.get("when") or ""
        who = f"  @{st['account']}" if st.get("account") else ""
        label = "flyer" if st.get("kind") == "source" else "text "
        lines.append(f" {i:2} {when:8} {label}{who}  {st.get('title', '')}")
    lines += ["", f"ref {ref}"]
    return subject, "\n".join(lines)


def request_stories(*, day: str, stories: list[dict[str, Any]]) -> str | None:
    """Email the day's stories for approval, once. Returns the ref, or None
    if the mail could not be sent (nothing recorded in that case)."""
    from .stories import approval_key

    s = get_settings()
    key = approval_key(day)
    existing = db.get_approval(key)
    if existing:
        return existing["ref"]
    ref = new_ref()
    subject, body = compose_stories(
        day=day, ref=ref, stories=stories, site_url=s.site_url, mailbox=s.smtp_email
    )
    message_id = notify.send(subject, body)
    if not message_id:
        return None
    db.record_approval_request(key, ref, message_id)
    return ref


# ----------------------------------------------------------------- request


def compose(
    *,
    day: str,
    ref: str,
    manifest: dict[str, Any],
    flags: list[Flag],
    site_url: str,
    mailbox: str,
) -> tuple[str, str]:
    """``(subject, body)`` for the approval mail. Plain text, like the rest.

    One mail for the day, however many carousels it holds: a single APPROVE
    sends them all, in order. Each carousel is listed in full, caption and
    slides, with its own pre-flight numbers.
    """
    from .carousel import manifest_posts
    from .publish import preflight

    subject = subject_for(day, ref)
    d = _dt.date.fromisoformat(day)
    posts = manifest_posts(manifest)
    total_events = sum(len(p.get("events") or []) for p in posts)

    quick = f"mailto:{mailbox}?subject={quote('Re: ' + subject)}&body=APPROVE"

    if len(posts) > 1:
        lines = [
            f"The {d:%A} posts are built and waiting: {len(posts)} carousels, "
            f"{total_events} events, going out one after another.",
            "",
            "Reply APPROVE to send them all. Reply SKIP to hold them. If you do",
            "nothing, they will not go out.",
        ]
    else:
        lines = [
            f"The {d:%A} post is built and waiting.",
            "",
            "Reply APPROVE to send it. Reply SKIP to hold it. If you do nothing, it",
            "will not go out.",
        ]
    lines += [
        "",
        f"Preview:   {site_url.rstrip('/')}/preview.html",
        f"Quick yes: {quick}",
    ]

    if flags:
        lines += [
            "",
            "POSSIBLE DUPLICATES. If a pair is one event, merge it before approving",
            "and the next build picks it up. Keep the one with the right date:",
            "",
        ]
        for f in flags:
            lines += [
                f"  {f.a['starts_at'][:10]}  {f.a['title'][:46]}",
                f"  {f.b['starts_at'][:10]}  {f.b['title'][:46]}",
                f"      {f.reason}",
                f"      {f.command()}",
                "",
            ]

    for p in posts:
        slides = p.get("slides") or []
        kinds = {"source": 0, "typographic": 0}
        for sl in slides:
            if sl.get("kind") in kinds:
                kinds[sl["kind"]] += 1
        checks = preflight(slides, p.get("caption") or "")
        if len(posts) > 1:
            head = f"POST {p.get('part')} OF {p.get('parts')}"
            if p.get("span"):
                head += f": {p['span']}"
            lines += ["", "", head, "=" * len(head)]
        lines += [
            "",
            f"{len(p.get('events') or [])} events, {len(slides)} slides "
            f"({kinds['source']} flyers, {kinds['typographic']} text), "
            + ", ".join(f"{c.value}/{c.limit} {c.label}" for c in checks)
            + ".",
        ]
        bad = [c for c in checks if not c.ok]
        if bad:
            lines += [
                "",
                "OVER A LIMIT: " + "; ".join(f"{c.label} {c.value}/{c.limit}" for c in bad),
            ]
        lines += ["", "CAPTION", "-------", p.get("caption") or "", "", "SLIDES", "------"]
        for i, sl in enumerate(slides, 1):
            who = f"  @{sl['account']}" if sl.get("account") else ""
            label = (
                "cover"
                if sl.get("kind") == "cover"
                else ("flyer" if sl.get("kind") == "source" else "text ")
            )
            lines.append(f" {i:2} {label}{who}  {sl.get('title', '')}")

    lines += ["", f"ref {ref}"]
    return subject, "\n".join(lines)


def request(*, day: str, manifest: dict[str, Any], flags: list[Flag]) -> str | None:
    """Email the post for approval, once per day. Returns the ref, or None if
    the mail could not be sent (in which case nothing is recorded either)."""
    s = get_settings()
    existing = db.get_approval(day)
    if existing:
        return existing["ref"]
    ref = new_ref()
    subject, body = compose(
        day=day,
        ref=ref,
        manifest=manifest,
        flags=flags,
        site_url=s.site_url,
        mailbox=s.smtp_email,
    )
    message_id = notify.send(subject, body)
    if not message_id:
        return None
    db.record_approval_request(day, ref, message_id)
    return ref


# ------------------------------------------------------------------- reply


def strip_quoted(text: str) -> str:
    """The reply's own words: everything above the quoted original."""
    cut = _QUOTE_START.search(text)
    head = text[: cut.start()] if cut else text
    own = [ln for ln in head.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(own).strip()


def parse_reply(text: str) -> str | None:
    """``"approve"``, ``"skip"`` or None, from the FIRST line the sender wrote.

    First line only, deliberately. An earlier version fell back to searching
    the whole reply, and the request mail itself says "Reply APPROVE to send
    it" a few lines down; when the request and the reply share a mailbox, the
    request was read back as an approval of itself. The quoted original is
    stripped first for the same reason.
    """
    own = strip_quoted(text or "")
    if not own:
        return None
    first = own.splitlines()[0]
    if _APPROVE.search(first):
        return "approve"
    if _SKIP.search(first):
        return "skip"
    return None


def _text_of(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True) or b""
                return payload.decode(part.get_content_charset() or "utf-8", "replace")
        return ""
    payload = msg.get_payload(decode=True) or b""
    return payload.decode(msg.get_content_charset() or "utf-8", "replace")


def _addr(header: str) -> str:
    m = re.search(r"<([^>]+)>", header or "")
    return (m.group(1) if m else (header or "")).strip().lower()


def _header(msg: email.message.Message, name: str) -> str:
    raw = msg.get(name, "") or ""
    try:
        return str(make_header(decode_header(raw)))
    except Exception:  # a malformed header is just a header we cannot read
        return raw


Candidate = dict[str, str]


def fetch_replies_imap(ref: str) -> list[Candidate]:
    """Every INBOX message whose subject carries ``ref``, headers and text.

    Read with PEEK: nothing in the mailbox is marked read or otherwise touched.
    The decision is recorded in the database, and the checker stops reading
    once a day is decided, so the mailbox needs no bookkeeping of ours.
    """
    s = get_settings()
    out: list[Candidate] = []
    with imaplib.IMAP4_SSL(s.imap_host, s.imap_port) as box:
        box.login(s.smtp_email, s.smtp_app_password)
        box.select("INBOX", readonly=True)
        status, data = box.search(None, "SUBJECT", f'"ref {ref}"')
        if status != "OK":
            return out
        for num in (data[0] or b"").split():
            status, parts = box.fetch(num, "(BODY.PEEK[])")
            if status != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            msg = email.message_from_bytes(parts[0][1])
            out.append(
                {
                    "from": _addr(_header(msg, "From")),
                    "subject": _header(msg, "Subject"),
                    "text": _text_of(msg),
                    "message_id": (msg.get("Message-ID") or "").strip(),
                    "in_reply_to": (msg.get("In-Reply-To") or "").strip(),
                    "references": (msg.get("References") or "").strip(),
                }
            )
    return out


def check_inbox(
    ref: str,
    request_message_id: str,
    *,
    fetch: Callable[[str], list[Candidate]] | None = None,
) -> tuple[str | None, str]:
    """``(decision, from)`` for the first valid reply, or ``(None, "")``.

    Valid means all of: from the approver; the ref still in the subject; it is
    a *reply to the request*, i.e. its In-Reply-To or References names the
    request's Message-ID and it is not the request itself; and its first line
    says APPROVE or SKIP.

    The reply-to check is the one that matters. The approver and the mailbox
    are usually the same Gmail account, so the request lands in the very inbox
    the checker reads, from the approver's own address, with the ref in its
    subject and the word APPROVE in its body. Without this check the gate
    approved its own request ten minutes after sending it. ``fetch`` is
    injectable for tests and resolved at call time.
    """
    s = get_settings()
    fetch = fetch or fetch_replies_imap
    for m in fetch(ref):
        if (m.get("from") or "").strip().lower() != s.approver_email:
            continue
        if f"ref {ref}" not in (m.get("subject") or ""):
            continue
        if request_message_id and m.get("message_id") == request_message_id:
            continue  # the request we sent, not an answer to it
        threaded = f"{m.get('in_reply_to', '')} {m.get('references', '')}"
        if request_message_id:
            if request_message_id not in threaded:
                continue
        elif not threaded.strip():
            continue  # no request id on file: at least insist it is a reply to something
        decision = parse_reply(m.get("text") or "")
        if decision:
            return decision, m["from"]
    return None, ""
