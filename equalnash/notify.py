"""Email the one thing that needs a human: submissions awaiting review.

Deliberately narrow. The daily run already logs everything it did, and an
email per run would train you to ignore them. This sends only when there is a
decision to make, or when a credential is about to lapse.
"""

from __future__ import annotations

import datetime as _dt
import smtplib
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

from .config import get_settings


def _recipient() -> str:
    s = get_settings()
    return s.review_notify_email or s.smtp_email


def send(subject: str, body: str) -> str | None:
    """Send one plain-text mail. Returns its Message-ID, or None if not sent.

    The Message-ID is ours, not the server's, so a reply's In-Reply-To can be
    matched against it. That is how the approval checker tells a reply from
    the request it sent, which matters because both can come from the same
    mailbox.

    Never raises: a mail outage must not fail the pipeline run that produced
    the thing worth mailing about.
    """
    s = get_settings()
    if not s.has_smtp:
        return None
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Equal Nashville <{s.smtp_email}>"
    msg["To"] = _recipient()
    msg["Message-ID"] = make_msgid(domain="equalnashville.com")
    msg.set_content(body)
    try:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.login(s.smtp_email, s.smtp_app_password)
            smtp.send_message(msg)
        return msg["Message-ID"]
    except (OSError, smtplib.SMTPException) as exc:
        print(f"[notify] email failed: {exc}")
        return None


def review_request(pending: list[dict[str, Any]], *, token_days: int | None = None) -> bool:
    """Mail the pending submissions with everything needed to judge them."""
    if not pending:
        return False
    s = get_settings()
    lines = [
        f"{len(pending)} event submission{'' if len(pending) == 1 else 's'} "
        "are waiting for review.",
        "",
        "These came in by hashtag from accounts that are not in the curated",
        "source list, so nothing below is on the site yet.",
        "",
    ]
    for e in pending:
        when = e["starts_at"][:10] if e["all_day"] else e["starts_at"].replace("T", " ")
        lines += [
            f"  {when}   {e['title']}",
            f"    id        {e['id']}",
            f"    venue     {e['venue'] or '(none given)'}",
            f"    address   {e['address'] or '(none given)'}",
            f"    cost      {e['cost'] or '(not stated)'}",
            f"    confidence {e['confidence']:.2f}",
        ]
        if e.get("description"):
            lines.append(f"    about     {e['description'][:200]}")
        for p in e.get("posts", []):
            lines.append(f"    source    {p.get('permalink', '(no link)')}")
        lines.append("")
    lines += [
        "To act on these, on the box that runs the daily job:",
        "",
        "    cd ~/equalnash",
        "    .venv/bin/equalnash review              # full detail",
        "    .venv/bin/equalnash approve <id>        # publish it",
        "    .venv/bin/equalnash reject <id>         # never show it",
        "",
        "Approved events appear on the next build. Rejected ones are kept so",
        "the same post is not offered again.",
    ]
    if token_days is not None and token_days <= s.token_warn_days:
        lines += [
            "",
            f"ALSO: Instagram data access expires in {token_days} days. "
            "Renew via Explorer, Extend Access Token, me/accounts.",
        ]
    subject = (
        f"[Equal Nashville] {len(pending)} event submission"
        f"{'' if len(pending) == 1 else 's'} to review"
    )
    return bool(send(subject, "\n".join(lines)))


def credential_warning(days: int, message: str) -> bool:
    return bool(
        send(
            f"[Equal Nashville] Instagram access expires in {days} days",
            f"{message}\n\nRenew: Graph API Explorer -> Access Token Debugger ->\n"
            f"Extend Access Token -> me/accounts -> copy the Page token into\n"
            f"~/equalnash/.env as EN_META_PAGE_TOKEN.\n\n"
            f"Checked {_dt.datetime.now(_dt.UTC):%Y-%m-%d %H:%M UTC}.",
        )
    )
