"""iCalendar feed.

A subscribe-able feed is the other half of "calendar function": the site is for
browsing, the .ics is for putting an event into your own calendar app. It
carries past events too, because a feed that silently drops history makes a
subscriber's calendar look like nothing ever happened.

Times are local to Nashville. A VTIMEZONE block is included so clients resolve
daylight saving correctly rather than guessing.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from .sources import SUBMISSION_ACCOUNT

TZID = "America/Chicago"

_VTIMEZONE = """BEGIN:VTIMEZONE
TZID:America/Chicago
BEGIN:DAYLIGHT
TZOFFSETFROM:-0600
TZOFFSETTO:-0500
TZNAME:CDT
DTSTART:19700308T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:-0500
TZOFFSETTO:-0600
TZNAME:CST
DTSTART:19701101T020000
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU
END:STANDARD
END:VTIMEZONE"""


def _escape(text: str) -> str:
    """RFC 5545 text escaping. Order matters: backslash first."""
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", r"\;")
        .replace(",", r"\,")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """RFC 5545 caps lines at 75 octets; continuations start with a space."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > 73:
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def render(events: list[dict[str, Any]], *, site_url: str, name: str) -> str:
    stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Equal Nashville//Community Events//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(name)}",
        f"X-WR-TIMEZONE:{TZID}",
        *_VTIMEZONE.split("\n"),
    ]
    for e in events:
        day = e["starts_at"][:10].replace("-", "")
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{e['id']}@equalnash")
        lines.append(f"DTSTAMP:{stamp}")
        if e.get("all_day"):
            nxt = _dt.date.fromisoformat(e["starts_at"][:10]) + _dt.timedelta(days=1)
            lines.append(f"DTSTART;VALUE=DATE:{day}")
            lines.append(f"DTEND;VALUE=DATE:{nxt.strftime('%Y%m%d')}")
        else:
            t = e["starts_at"][11:16].replace(":", "")
            lines.append(f"DTSTART;TZID={TZID}:{day}T{t}00")
            if e.get("ends_at"):
                et = e["ends_at"][11:16].replace(":", "")
                lines.append(f"DTEND;TZID={TZID}:{e['ends_at'][:10].replace('-', '')}T{et}00")
        lines.append(_fold(f"SUMMARY:{_escape(e['title'])}"))
        where = " ".join(x for x in (e.get("venue"), e.get("address")) if x)
        if where:
            lines.append(_fold(f"LOCATION:{_escape(where)}"))
        # A submission has no handle; "@submitted" belongs to a stranger.
        credit = ", ".join("@" + a for a in e.get("accounts", []) if a != SUBMISSION_ACCOUNT)
        desc = e.get("description") or ""
        if credit:
            desc = f"{desc}\nAnnounced by {credit}." if desc else f"Announced by {credit}."
        desc += "\nNot organized by Equal Nashville; confirm details with the organizer."
        lines.append(_fold(f"DESCRIPTION:{_escape(desc)}"))
        lines.append(f"URL:{site_url.rstrip('/')}/events/{e['id']}.html")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
