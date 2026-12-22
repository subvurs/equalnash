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


# ----------------------------------------------------------------- request


def compose(
    *,
    day: str,
    ref: str,
    manifest: dict[str, Any],
    checks: list[Any],
    flags: list[Flag],
    site_url: str,
    mailbox: str,
) -> tuple[str, str]:
    """``(subject, body)`` for the approval mail. Plain text, like the rest."""
    subject = subject_for(day, ref)
    d = _dt.date.fromisoformat(day)
    slides = manifest.get("slides") or []
    kinds = {"source": 0, "typographic": 0}
    for sl in slides:
        if sl.get("kind") in kinds:
            kinds[sl["kind"]] += 1

    quick = f"mailto:{mailbox}?subject={quote('Re: ' + subject)}&body=APPROVE"

    lines = [
        f"The {d:%A} post is built and waiting.",
        "",
        "Reply APPROVE to send it. Reply SKIP to hold it. If you do nothing, it",
        "will not go out.",
        "",
        f"Preview:   {site_url.rstrip('/')}/preview.html",
        f"Quick yes: {quick}",
        "",
        f"{len(manifest.get('events') or [])} events, {len(slides)} slides "
        f"({kinds['source']} flyers, {kinds['typographic']} text), "
        + ", ".join(f"{c.value}/{c.limit} {c.label}" for c in checks)
        + ".",
    ]
    bad = [c for c in checks if not c.ok]
    if bad:
        lines += ["", "OVER A LIMIT: " + "; ".join(f"{c.label} {c.value}/{c.limit}" for c in bad)]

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

    lines += ["CAPTION", "-------", manifest.get("caption") or "", "", "SLIDES", "------"]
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


def request(
    *, day: str, manifest: dict[str, Any], checks: list[Any], flags: list[Flag]
) -> str | None:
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
        checks=checks,
        flags=flags,
        site_url=s.site_url,
        mailbox=s.smtp_email,
    )
    if not notify.send(subject, body):
        return None
    db.record_approval_request(day, ref)
    return ref


# ------------------------------------------------------------------- reply


def strip_quoted(text: str) -> str:
    """The reply's own words: everything above the quoted original."""
    cut = _QUOTE_START.search(text)
    head = text[: cut.start()] if cut else text
    own = [ln for ln in head.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(own).strip()


def parse_reply(text: str) -> str | None:
    """``"approve"``, ``"skip"`` or None, from the reply's own words only.

    The quoted original says "Reply APPROVE" in it, so the quote has to go
    before anything is read, or every reply would approve.
    """
    own = strip_quoted(text or "")
    if not own:
        return None
    first = own.splitlines()[0]
    if _APPROVE.search(first):
        return "approve"
    if _SKIP.search(first):
        return "skip"
    # Fall back to the whole of the reply's own text, same order.
    if _APPROVE.search(own):
        return "approve"
    if _SKIP.search(own):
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


def fetch_replies_imap(ref: str) -> list[tuple[str, str, str]]:
    """``[(from, subject, text)]`` for unread mail mentioning ``ref``.

    Marks each one read so it is acted on once. Gmail IMAP, same credentials
    as SMTP.
    """
    s = get_settings()
    out: list[tuple[str, str, str]] = []
    with imaplib.IMAP4_SSL(s.imap_host, s.imap_port) as box:
        box.login(s.smtp_email, s.smtp_app_password)
        box.select("INBOX")
        status, data = box.search(None, "UNSEEN", "SUBJECT", f'"ref {ref}"')
        if status != "OK":
            return out
        for num in (data[0] or b"").split():
            status, parts = box.fetch(num, "(RFC822)")
            if status != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            msg = email.message_from_bytes(parts[0][1])
            out.append((_addr(_header(msg, "From")), _header(msg, "Subject"), _text_of(msg)))
            box.store(num, "+FLAGS", "\\Seen")
    return out


def check_inbox(
    ref: str,
    *,
    fetch: Callable[[str], list[tuple[str, str, str]]] | None = None,
) -> tuple[str | None, str]:
    """``(decision, from)`` for the first valid reply, or ``(None, "")``.

    A reply is valid only if it is from the approver, carries the ref in its
    subject, and says something. ``fetch`` is injectable for tests; it is
    resolved at call time rather than bound as a default, so a patched module
    attribute is honoured.
    """
    s = get_settings()
    fetch = fetch or fetch_replies_imap
    for sender, subject, text in fetch(ref):
        if (sender or "").strip().lower() != s.approver_email:
            continue
        if f"ref {ref}" not in subject:
            continue
        decision = parse_reply(text)
        if decision:
            return decision, sender
    return None, ""
