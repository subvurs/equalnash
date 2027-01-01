"""Static site generation.

The site is the destination for Instagram's "link in bio", which is the only
place Instagram allows a working link. Everything the card cannot say — the
address, the registration URL, the account that announced it — lives here.

The carousel slides are written into the output tree too, because Instagram
fetches images by URL rather than accepting bytes, so every slide has to be
publicly reachable before it can be published.
"""

from __future__ import annotations

import calendar as _cal
import datetime as _dt
import json
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import jinja2

from ..categories import CATEGORIES, label_for
from ..config import get_settings
from ..ics import render as render_ics
from ..sources import SUBMISSION_ACCOUNT, active_sources, credit_for, is_submission
from ..text import plain, plain_event

#: Sunday first, matching how a wall calendar in Nashville is printed. The
#: short form is what the grid shows; the full name is what a screen reader
#: announces, via <abbr title>.
WEEKDAY_NAMES = [
    {"short": "Sun", "full": "Sunday"},
    {"short": "Mon", "full": "Monday"},
    {"short": "Tue", "full": "Tuesday"},
    {"short": "Wed", "full": "Wednesday"},
    {"short": "Thu", "full": "Thursday"},
    {"short": "Fri", "full": "Friday"},
    {"short": "Sat", "full": "Saturday"},
]

#: How many months the homepage grid shows. Two, because event density here is
#: lumpy enough that one month regularly misleads: on 2026-12-20 the current
#: month held two events and the next held eleven, so a single grid would have
#: implied the calendar was nearly empty.
HOME_MONTHS = 2

#: The strip above the month grids on the homepage: today and the days after
#: it, one row. A week, which is also the near window the posts always carry.
WEEK_DAYS = 7

TEMPLATES = Path(__file__).parent / "templates"


def _with_credits(event: dict[str, Any]) -> dict[str, Any]:
    """Give every source and post the label and profile link to render with.

    Decided here rather than in each template, because the templates had been
    building the handle by hand: "@" plus the stored account, linked to
    instagram.com/<account>/. For an event that arrived by hashtag the stored
    account is the placeholder "submitted", and that URL belongs to a live,
    unrelated user.
    """
    out = dict(event)
    for field in ("sources", "posts"):
        rows = out.get(field) or []
        out[field] = [
            {
                **row,
                **credit_for(row.get("account", "")),
                # The organization's own page on this site. Empty for a
                # submission: there is no account to build one for.
                "org_slug": "" if is_submission(row.get("account", "")) else row.get("account", ""),
            }
            for row in rows
        ]
    cat = out.get("category") or ""
    out["category"] = cat
    out["category_label"] = label_for(cat) if cat else ""
    return out


def _event_url(event: dict[str, Any], site_url: str) -> str:
    return f"{site_url.rstrip('/')}/events/{event['id']}.html"


def _gcal_link(event: dict[str, Any], *, page_url: str) -> str:
    """A Google Calendar "add this" link, built the way their template URL wants.

    Times are stated in Nashville's zone via ``ctz`` rather than converted, so
    the event lands at the hour the organizer printed. An event with no end is
    given two hours, which is what calendar apps assume anyway.
    """
    start = event["starts_at"]
    if event.get("all_day"):
        d = _dt.date.fromisoformat(start[:10])
        dates = f"{d:%Y%m%d}/{d + _dt.timedelta(days=1):%Y%m%d}"
    else:
        s_dt = _dt.datetime.fromisoformat(start[:16])
        e_dt = (
            _dt.datetime.fromisoformat(event["ends_at"][:16])
            if event.get("ends_at")
            else s_dt + _dt.timedelta(hours=2)
        )
        if e_dt <= s_dt:
            e_dt = s_dt + _dt.timedelta(hours=2)
        dates = f"{s_dt:%Y%m%dT%H%M%S}/{e_dt:%Y%m%dT%H%M%S}"
    credit = ", ".join("@" + a for a in event.get("accounts", []) if a and not is_submission(a))
    details = (event.get("description") or "").strip()
    if credit:
        details = f"{details}\n\nAnnounced by {credit}." if details else f"Announced by {credit}."
    details += f"\n\nDetails and links: {page_url}"
    where = ", ".join(x for x in (event.get("venue"), event.get("address")) if x)
    params = {
        "action": "TEMPLATE",
        "text": event["title"],
        "dates": dates,
        "details": details,
        "ctz": "America/Chicago",
    }
    if where:
        params["location"] = where
    return "https://calendar.google.com/calendar/render?" + urlencode(params, quote_via=quote)


def _correction_link(event: dict[str, Any], *, page_url: str, s) -> dict[str, str]:
    """Where "something is wrong with this listing" goes.

    A prefilled mail when a contact address is configured; otherwise the
    Instagram account, which is the channel the About page already names.
    The event id is in the subject so a reply can be acted on without a
    search, by a person now and by the inbox reader later.
    """
    if s.contact_email:
        subject = f"[{s.site_name}] Correction: {event['title']} ({event['id'][:8]})"
        body = f"Listing: {page_url}\n\nWhat is wrong, or should this listing be removed?\n\n"
        return {
            "mailto": f"mailto:{s.contact_email}?"
            + urlencode({"subject": subject, "body": body}, quote_via=quote),
            "instagram": "",
        }
    return {"mailto": "", "instagram": f"https://www.instagram.com/{s.instagram_handle}/"}


def _day_anchor(iso_date: str) -> str:
    """Id of the day heading an event belongs under."""
    return "day-" + iso_date[:10]


def _clock(event: dict[str, Any]) -> str:
    """Short clock time for a calendar mark, or "" when the event is all day."""
    if event.get("all_day"):
        return ""
    stamp = event["starts_at"]
    h, m = int(stamp[11:13]), stamp[14:16]
    h12 = h % 12 or 12
    suffix = "a" if h < 12 else "p"
    return f"{h12}:{m}{suffix}" if m != "00" else f"{h12}{suffix}"


def _month_grid(
    slug: str, events_by_day: dict[str, list[dict[str, Any]]], *, today: _dt.date, anchors: bool
) -> dict[str, Any]:
    """One month as rows of day cells, ready for the grid template."""
    year, month = int(slug[:4]), int(slug[5:7])
    weeks = []
    count = 0
    for week in _cal.Calendar(firstweekday=6).monthdayscalendar(year, month):
        row = []
        for day in week:
            if not day:
                row.append({"day": None, "events": [], "is_past": False, "is_today": False})
                continue
            d = _dt.date(year, month, day)
            iso = d.isoformat()
            marks = [
                {"id": e["id"], "title": e["title"], "clock": _clock(e)}
                for e in events_by_day.get(iso, [])
            ]
            count += len(marks)
            row.append(
                {
                    "day": day,
                    "anchor": _day_anchor(iso) if anchors else "",
                    "events": marks,
                    "is_past": d < today,
                    "is_today": d == today,
                }
            )
        weeks.append(row)
    return {"slug": slug, "label": _month_label(slug), "weeks": weeks, "count": count}


def _week_strip(
    events: list[dict[str, Any]], *, today: _dt.date, days: int = WEEK_DAYS
) -> dict[str, Any]:
    """The next seven days as one calendar row, today first.

    Same cells as the month grids, same marks pointing at the same day
    headings, so a reader who has learned the grid can read this at once. It
    exists because the month grids show the week ahead as seven cells among
    sixty, and the week ahead is what most readers came for.
    """
    by_day: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        by_day.setdefault(e["starts_at"][:10], []).append(e)
    out = []
    count = 0
    for i in range(days):
        d = today + _dt.timedelta(days=i)
        iso = d.isoformat()
        marks = [
            {"id": e["id"], "title": e["title"], "clock": _clock(e)} for e in by_day.get(iso, [])
        ]
        count += len(marks)
        out.append(
            {
                "iso": iso,
                "day": d.day,
                "dow": WEEKDAY_NAMES[(d.weekday() + 1) % 7]["short"],
                "dow_full": WEEKDAY_NAMES[(d.weekday() + 1) % 7]["full"],
                "month": d.strftime("%b"),
                # Name the month on the first cell and whenever it turns over.
                "show_month": i == 0 or d.day == 1,
                "is_today": i == 0,
                "anchor": _day_anchor(iso),
                "events": marks,
            }
        )
    return {"days": out, "count": count}


def _home_calendars(
    events: list[dict[str, Any]], *, today: _dt.date, months: int = HOME_MONTHS
) -> list[dict[str, Any]]:
    """The grids at the top of the homepage.

    Only events listed further down the page are marked, so every mark has
    somewhere to go. Days in the past are dimmed and carry no marks; those
    events live in the archive.
    """
    by_day: dict[str, list[dict[str, Any]]] = {}
    for ev in events:
        by_day.setdefault(ev["starts_at"][:10], []).append(ev)

    grids = []
    year, month = today.year, today.month
    for _ in range(months):
        grids.append(_month_grid(f"{year:04d}-{month:02d}", by_day, today=today, anchors=True))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return grids


STATIC = Path(__file__).parent / "static"


def _time_label(event: dict[str, Any]) -> str:
    if event.get("all_day"):
        return "All day"
    stamp = event["starts_at"]
    h, m = int(stamp[11:13]), stamp[14:16]
    ampm = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    label = f"{h12}:{m}{ampm}" if m != "00" else f"{h12}{ampm}"
    if event.get("ends_at"):
        eh, em = int(event["ends_at"][11:13]), event["ends_at"][14:16]
        e_ampm = "am" if eh < 12 else "pm"
        eh12 = eh % 12 or 12
        # A plain hyphen, not an en dash. House style is no en or em dashes
        # anywhere on the site, and this is the one place the site generated
        # one itself rather than inheriting it from a caption.
        label += f"-{eh12}:{em}{e_ampm}" if em != "00" else f"-{eh12}{e_ampm}"
    return label


def _group_by_day(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Events as day sections, each with the anchor the calendar grid links to.

    The parts of the date are carried separately as well as joined. A show bill
    sets the day of the month enormous and the rest small around it, which only
    works if the template can place them independently; ``label`` stays for the
    screen reader, which wants the date as a sentence rather than three
    fragments.
    """
    out: list[dict[str, Any]] = []
    today = _dt.date.today()
    for ev in events:
        iso = ev["starts_at"][:10]
        d = _dt.date.fromisoformat(iso)
        relative = ""
        if d == today:
            relative = "Today"
        elif d == today + _dt.timedelta(days=1):
            relative = "Tomorrow"
        label = d.strftime("%A, %B %-d")
        if relative:
            label = f"{relative}, {label}"
        if out and out[-1]["anchor"] == _day_anchor(iso):
            out[-1]["events"].append(ev)
        else:
            out.append(
                {
                    "label": label,
                    "anchor": _day_anchor(iso),
                    "num": d.strftime("%-d"),
                    "dow": d.strftime("%A"),
                    "month": d.strftime("%B"),
                    "relative": relative,
                    "events": [ev],
                }
            )
    return out


def _month_slug(iso_date: str) -> str:
    return iso_date[:7]


def _month_label(slug: str) -> str:
    y, m = slug.split("-")
    return f"{_cal.month_name[int(m)]} {y}"


def _build_calendar(env, out: Path, all_events: list[dict[str, Any]], ctx: dict[str, Any]) -> int:
    """Month index plus one page per month, past months included.

    Past events are the point of this section. Once an event has happened it
    drops off the front page and off the social card; this is where it stays
    findable.
    """
    today = _dt.date.today()
    by_month: dict[str, list[dict[str, Any]]] = {}
    for ev in all_events:
        by_month.setdefault(_month_slug(ev["starts_at"]), []).append(ev)

    months = [
        {
            "slug": s,
            "label": _month_label(s),
            "count": len(by_month[s]),
            "upcoming": any(e["starts_at"][:10] >= today.isoformat() for e in by_month[s]),
        }
        for s in sorted(by_month, reverse=True)
    ]

    cal_dir = out / "calendar"
    cal_dir.mkdir(exist_ok=True)
    (cal_dir / "index.html").write_text(
        env.get_template("calendar_index.html").render(months=months, page="archive", **ctx),
        encoding="utf-8",
    )

    ordered = sorted(by_month)
    for i, slug in enumerate(ordered):
        prepared = []
        by_day_iso: dict[str, list[dict[str, Any]]] = {}
        for ev in sorted(by_month[slug], key=lambda e: e["starts_at"]):
            e = dict(ev)
            d = _dt.date.fromisoformat(ev["starts_at"][:10])
            e["is_past"] = d < today
            e["date_label"] = d.strftime("%a %-d")
            e["time_label"] = "All day" if ev.get("all_day") else _time_label(ev)
            e.setdefault("org_count", len(ev.get("accounts") or ev.get("sources") or []))
            prepared.append(e)
            by_day_iso.setdefault(d.isoformat(), []).append(e)

        (cal_dir / f"{slug}.html").write_text(
            env.get_template("calendar_month.html").render(
                month={"slug": slug, "label": _month_label(slug)},
                events=prepared,
                grid=_month_grid(slug, by_day_iso, today=today, anchors=False),
                has_past=any(e["is_past"] for e in prepared),
                page="archive",
                prev_month=(
                    {"slug": ordered[i - 1], "label": _month_label(ordered[i - 1])}
                    if i > 0
                    else None
                ),
                next_month=(
                    {"slug": ordered[i + 1], "label": _month_label(ordered[i + 1])}
                    if i + 1 < len(ordered)
                    else None
                ),
                **ctx,
            ),
            encoding="utf-8",
        )
    return len(months)


def _build_event_pages(
    env, out: Path, all_events: list[dict[str, Any]], ctx: dict[str, Any]
) -> int:
    """One page per event: the full record behind a title.

    The front page and the calendar are deliberately terse, and the social
    card more so. Everything that will not fit — the address, the registration
    link, and crucially every organization that announced it with a link to
    each post — lives here. A title anywhere on the site points at this page.
    """
    s = get_settings()
    today = _dt.date.today()
    ev_dir = out / "events"
    ev_dir.mkdir(exist_ok=True)
    for ev in all_events:
        d = _dt.date.fromisoformat(ev["starts_at"][:10])
        e = dict(ev)
        e.setdefault("category", "")
        e.setdefault("category_label", label_for(e["category"]) if e["category"] else "")
        page_url = _event_url(ev, s.site_url)
        e["page_url"] = page_url
        e["gcal"] = _gcal_link(ev, page_url=page_url)
        e["correction"] = _correction_link(ev, page_url=page_url, s=s)
        e["is_past"] = d < today
        e["date_label"] = d.strftime("%A, %B %-d, %Y")
        e["time_label"] = "All day" if ev.get("all_day") else _time_label(ev)
        e["month_slug"] = _month_slug(ev["starts_at"])
        e["month_label"] = _month_label(e["month_slug"])
        # `build()` is a public entry point and callers may hand over event
        # dicts that did not come from db.list_events(). Derive the counts from
        # whatever is present rather than failing the whole render on a
        # missing key; the templates run under StrictUndefined.
        e.setdefault("accounts", [s_["account"] for s_ in ev.get("sources", [])])
        e.setdefault("org_count", len(e["accounts"]))
        if not ev.get("posts"):
            e["posts"] = [dict(s_) for s_ in ev.get("sources", [])]
        e.setdefault("post_count", len(e["posts"]))
        e["posts"] = [
            {
                "account": p.get("account", ""),
                "label": p.get("label", "@" + p.get("account", "")),
                "profile": p.get("profile", ""),
                "org_slug": p.get("org_slug", ""),
                "permalink": p.get("permalink", ""),
                "posted_label": (
                    _dt.date.fromisoformat(p["posted_at"][:10]).strftime("%b %-d")
                    if p.get("posted_at")
                    else ""
                ),
            }
            for p in e["posts"]
        ]
        (ev_dir / f"{ev['id']}.html").write_text(
            env.get_template("event.html").render(event=e, page="event", **ctx), encoding="utf-8"
        )
        # One event, one file, so "add to my calendar" is a download and not
        # a subscription to everything.
        (ev_dir / f"{ev['id']}.ics").write_text(
            render_ics([ev], site_url=s.site_url, name=ev["title"]), encoding="utf-8"
        )
    return len(all_events)


def _build_org_pages(
    env,
    out: Path,
    all_events: list[dict[str, Any]],
    upcoming: list[dict[str, Any]],
    ctx: dict[str, Any],
) -> dict[str, int]:
    """One page and one feed per organization.

    Built for every account that appears on any event plus every active
    source, so a link to an organization never dangles and a newly added
    source has a page from its first day, even before its first event. An
    event announced by three organizations is on all three pages; that is the
    point, not a duplication. Returns the count of upcoming events per handle,
    for the Sources page.
    """
    s = get_settings()
    today = _dt.date.today()
    org_dir = out / "org"
    org_dir.mkdir(exist_ok=True)
    handles: set[str] = {src.username for src in active_sources()}
    for ev in all_events:
        handles.update(a for a in ev.get("accounts", []) if a and not is_submission(a))
    handles.discard(SUBMISSION_ACCOUNT)

    upcoming_ids = {e["id"] for e in upcoming}
    counts: dict[str, int] = {}
    for handle in sorted(handles):
        theirs = [ev for ev in all_events if handle in (ev.get("accounts") or [])]
        ahead = [ev for ev in theirs if ev["id"] in upcoming_ids]
        ahead.sort(key=lambda ev: ev["starts_at"])
        past = [ev for ev in theirs if _dt.date.fromisoformat(ev["starts_at"][:10]) < today]
        past.sort(key=lambda ev: ev["starts_at"], reverse=True)
        counts[handle] = len(ahead)
        prepared = []
        for ev in ahead:
            e = dict(ev)
            e["time_label"] = _time_label(ev)
            e.setdefault("org_count", len(ev.get("accounts") or []))
            prepared.append(e)
        (org_dir / f"{handle}.html").write_text(
            env.get_template("org.html").render(
                handle=handle,
                profile=f"https://www.instagram.com/{handle}/",
                grouped=_group_by_day(prepared),
                upcoming_count=len(ahead),
                past=[
                    {
                        **p,
                        "date_label": _dt.date.fromisoformat(p["starts_at"][:10]).strftime(
                            "%b %-d, %Y"
                        ),
                    }
                    for p in past[:40]
                ],
                past_total=len(past),
                page="sources",
                **ctx,
            ),
            encoding="utf-8",
        )
        (org_dir / f"{handle}.ics").write_text(
            render_ics(theirs, site_url=s.site_url, name=f"@{handle} via {s.site_name}"),
            encoding="utf-8",
        )
    return counts


def _category_chips(upcoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The categories present among upcoming events, in list order, with
    counts. Categories with nothing ahead get no chip and no page: an empty
    filter page is a dead end."""
    counts: dict[str, int] = {}
    for ev in upcoming:
        c = ev.get("category") or ""
        if c:
            counts[c] = counts.get(c, 0) + 1
    return [
        {"slug": slug, "label": label, "count": counts[slug]}
        for slug, label in CATEGORIES
        if slug in counts
    ]


def _build_category_pages(
    env,
    out: Path,
    prepared_upcoming: list[dict[str, Any]],
    all_events: list[dict[str, Any]],
    chips: list[dict[str, Any]],
    ctx: dict[str, Any],
) -> int:
    """One listing page and one feed per category that has something ahead.

    Pages, not a script: the site loads nothing and runs nothing, so a filter
    is a URL. The feed for a category carries its history like the main feed
    does, so a subscriber's calendar does not look like nothing ever happened.
    """
    s = get_settings()
    cat_dir = out / "category"
    cat_dir.mkdir(exist_ok=True)
    for chip in chips:
        slug = chip["slug"]
        mine = [e for e in prepared_upcoming if (e.get("category") or "") == slug]
        (cat_dir / f"{slug}.html").write_text(
            env.get_template("category.html").render(
                category=chip,
                categories=chips,
                grouped=_group_by_day(mine),
                events=mine,
                page="home",
                **ctx,
            ),
            encoding="utf-8",
        )
        history = [e for e in all_events if (e.get("category") or "") == slug]
        (cat_dir / f"{slug}.ics").write_text(
            render_ics(history, site_url=s.site_url, name=f"{chip['label']} via {s.site_name}"),
            encoding="utf-8",
        )
    return len(chips)


def _write_events_json(out: Path, upcoming: list[dict[str, Any]], *, horizon: int) -> None:
    """The upcoming calendar as data, for anyone who would rather not scrape.

    Only what the site itself shows: upcoming, publishable events with the
    organizers credited the way the pages credit them. A submission carries no
    handle, so it is credited as a submission and never as the placeholder
    account name.
    """
    s = get_settings()
    rows = []
    for ev in upcoming:
        page_url = _event_url(ev, s.site_url)
        organizers = []
        for src in ev.get("sources") or []:
            acct = src.get("account", "")
            organizers.append(
                {
                    "handle": "" if is_submission(acct) else acct,
                    "label": src.get("label") or credit_for(acct)["label"],
                    "profile": src.get("profile") or credit_for(acct)["profile"],
                    "post": src.get("permalink", ""),
                    "page": ""
                    if is_submission(acct)
                    else f"{s.site_url.rstrip('/')}/org/{acct}.html",
                }
            )
        rows.append(
            {
                "id": ev["id"],
                "title": ev["title"],
                "starts_at": ev["starts_at"],
                "ends_at": ev.get("ends_at"),
                "all_day": bool(ev.get("all_day")),
                "timezone": "America/Chicago",
                "venue": ev.get("venue", ""),
                "address": ev.get("address", ""),
                "description": ev.get("description", ""),
                "cost": ev.get("cost", ""),
                "registration_url": ev.get("registration_url", ""),
                "category": ev.get("category") or "",
                "category_label": ev.get("category_label") or "",
                "url": page_url,
                "ics": f"{s.site_url.rstrip('/')}/events/{ev['id']}.ics",
                "organizers": organizers,
            }
        )
    payload = {
        "site": s.site_url.rstrip("/"),
        "name": s.site_name,
        "generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "horizon_days": horizon,
        "timezone": "America/Chicago",
        "disclaimer": (
            "Gathered from public Instagram posts by Nashville community organizations. "
            "Not the organizer; confirm details with the organization before you go."
        ),
        "count": len(rows),
        "events": rows,
    }
    (out / "events.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")


def _build_preview(
    env,
    out: Path,
    posts: list[dict[str, Any]],
    stories: list[dict[str, Any]],
    ctx: dict[str, Any],
    *,
    ig_handle: str,
) -> None:
    """Render what the carousel would look like, before anything is posted.

    Instagram has drafts in its app but does not expose them to the API, and a
    media container created without publishing is invisible and expires in 24
    hours, so seeing the post before it exists has to happen here.

    This page is for the public, not the operator. It once carried a panel of
    slide counts and caption lengths against Instagram's API limits, which
    asked someone who came to see what was on to read a build report instead.
    Those numbers now print in the daily run, where the person who can act on
    them already is.
    """
    (out / "preview.html").write_text(
        env.get_template("preview.html").render(
            posts=[{**p, "caption": plain(p.get("caption") or "")} for p in posts],
            stories=stories,
            ig_handle=ig_handle,
            page="preview",
            **ctx,
        ),
        encoding="utf-8",
    )


def build(
    events: list[dict[str, Any]],
    output_dir: Path | str,
    *,
    all_events: list[dict[str, Any]] | None = None,
    posts: list[dict[str, Any]] | None = None,
    stories: list[dict[str, Any]] | None = None,
    ig_handle: str = "equalnash",
) -> Path:
    """Render the site. Returns the output directory.

    ``events`` are the upcoming ones shown on the front page and on the social
    card. ``all_events`` is the full history behind the calendar and the feed;
    when omitted it falls back to ``events`` so a caller cannot accidentally
    publish a calendar that contradicts the front page. ``posts`` are the
    carousels going out next, one dict each with ``slides`` and ``caption``,
    for the preview page.
    """
    s = get_settings()
    out = Path(output_dir)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES)),
        autoescape=jinja2.select_autoescape(["html"]),
        undefined=jinja2.StrictUndefined,
    )

    # Normalize once, at the door. Everything downstream (the grids, the day
    # list, the event pages, the .ics) then renders the same plain text, and no
    # page can be the one that forgets.
    events = [_with_credits(plain_event(ev)) for ev in events]
    history = [
        _with_credits(plain_event(ev)) for ev in (all_events if all_events is not None else events)
    ]

    today = _dt.date.today()
    prepared = []
    for ev in events:
        e = dict(ev)
        e["time_label"] = _time_label(ev)
        e.setdefault("org_count", len(ev.get("accounts") or ev.get("sources") or []))
        prepared.append(e)

    built_at = _dt.datetime.now().strftime("%B %-d")
    env.globals["base_path"] = s.base_path
    env.globals["weekday_names"] = WEEKDAY_NAMES
    ctx = {"config": s, "built_at": built_at}
    chips = _category_chips(prepared)

    (out / "index.html").write_text(
        env.get_template("index.html").render(
            events=prepared,
            week=_week_strip(prepared, today=today),
            grouped=_group_by_day(prepared),
            calendars=_home_calendars(prepared, today=today),
            categories=chips,
            horizon=s.event_horizon_days,
            source_count=len(active_sources()),
            page="home",
            **ctx,
        ),
        encoding="utf-8",
    )
    org_counts = _build_org_pages(env, out, history, events, ctx)
    (out / "sources.html").write_text(
        env.get_template("sources.html").render(
            sources=[
                {"username": src.username, "upcoming": org_counts.get(src.username, 0)}
                for src in active_sources()
            ],
            page="sources",
            **ctx,
        ),
        encoding="utf-8",
    )
    (out / "about.html").write_text(
        env.get_template("about.html").render(page="about", **ctx), encoding="utf-8"
    )
    _build_calendar(env, out, history, ctx)
    _build_event_pages(env, out, history, ctx)
    _build_category_pages(env, out, prepared, history, chips, ctx)
    _build_preview(env, out, posts or [], stories or [], ctx, ig_handle=ig_handle)
    _write_events_json(out, events, horizon=s.event_horizon_days)

    # Feed carries history too: a subscriber's calendar should not look like
    # nothing ever happened.
    (out / "events.ics").write_text(
        render_ics(history, site_url=s.site_url, name=s.site_name), encoding="utf-8"
    )

    shutil.copytree(STATIC, out / "static")
    # The share card the Open Graph tags point at. Rendered, not checked in,
    # so it always matches the tagline in config.
    from ..cards import render_og

    (out / "static" / "og.jpg").write_bytes(render_og(tagline=s.site_tagline))

    # GitHub Pages: no Jekyll processing, and the custom domain if configured.
    (out / ".nojekyll").write_text("")
    if s.site_url.startswith("https://"):
        host = s.site_url.split("://", 1)[1].strip("/")
        if host and "github.io" not in host:
            (out / "CNAME").write_text(host + "\n")

    return out
