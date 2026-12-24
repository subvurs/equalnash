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
import shutil
from pathlib import Path
from typing import Any

import jinja2

from ..config import get_settings
from ..ics import render as render_ics
from ..sources import active_sources, credit_for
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
        out[field] = [{**row, **credit_for(row.get("account", ""))} for row in rows]
    return out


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
    today = _dt.date.today()
    ev_dir = out / "events"
    ev_dir.mkdir(exist_ok=True)
    for ev in all_events:
        d = _dt.date.fromisoformat(ev["starts_at"][:10])
        e = dict(ev)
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
    return len(all_events)


def _build_preview(
    env,
    out: Path,
    posts: list[dict[str, Any]],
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

    (out / "index.html").write_text(
        env.get_template("index.html").render(
            events=prepared,
            grouped=_group_by_day(prepared),
            calendars=_home_calendars(prepared, today=today),
            horizon=s.event_horizon_days,
            source_count=len(active_sources()),
            page="home",
            **ctx,
        ),
        encoding="utf-8",
    )
    (out / "sources.html").write_text(
        env.get_template("sources.html").render(sources=active_sources(), page="sources", **ctx),
        encoding="utf-8",
    )
    (out / "about.html").write_text(
        env.get_template("about.html").render(page="about", **ctx), encoding="utf-8"
    )
    _build_calendar(env, out, history, ctx)
    _build_event_pages(env, out, history, ctx)
    _build_preview(env, out, posts or [], ctx, ig_handle=ig_handle)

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
