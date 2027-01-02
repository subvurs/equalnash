"""Command line entry point."""

from __future__ import annotations

import datetime as _dt
import json as _json
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from . import db, pipeline
from .config import get_settings
from .meta_client import MetaError

console = Console()


@click.group()
def cli() -> None:
    """Equal Nashville — community event aggregation."""


@cli.command()
def init() -> None:
    """Create the database."""
    db.init_db()
    s = get_settings()
    console.print(f"[green]database ready:[/] {s.database_path}")


@cli.group(invoke_without_command=True)
@click.pass_context
def sources(ctx: click.Context) -> None:
    """Show the account registry, or add and remove accounts."""
    if ctx.invoked_subcommand is not None:
        return
    from .sources import all_sources, builtin_usernames

    builtin = builtin_usernames()
    t = Table("account", "status", "where from", "note")
    rows = all_sources()
    for src in rows:
        colour = {"active": "green", "dormant": "yellow", "unreadable": "red"}.get(
            src.status, "white"
        )
        origin = "built in" if src.username in builtin else "[cyan]added[/]"
        t.add_row(src.username, f"[{colour}]{src.status}[/]", origin, src.note)
    console.print(t)
    n_active = len([s for s in rows if s.is_active])
    console.print(f"[blue]{n_active} active of {len(rows)}[/]")


def _check_account(username: str) -> tuple[bool, str]:
    """Ask Instagram whether we can actually read this account.

    Done before anything is stored. Six of the original 34 accounts could not
    be read at all (code 110: not a professional account, or renamed), and a
    registry that accepts those just produces a silent gap in tomorrow's run.
    """
    read = pipeline.make_client().read_account(username, limit=1)
    if not read.ok:
        return False, f"{read.error_code}: {read.error[:90]}"
    return True, f"{read.followers} followers, {read.media_count} posts"


@sources.command("add")
@click.argument("username")
@click.option("--note", default="", help="Short descriptor of what the organization does")
@click.option(
    "--no-image-reuse", is_flag=True, help="Never reuse this account's artwork on a slide"
)
@click.option("--skip-check", is_flag=True, help="Store it without asking Instagram first")
def sources_add(username: str, note: str, no_image_reuse: bool, skip_check: bool) -> None:
    """Add an account to the registry. Takes effect on the next run."""
    username = username.strip().lstrip("@").lower()
    if not username:
        console.print("[red]no username given[/]")
        raise SystemExit(1)

    if skip_check:
        console.print("[yellow]not checking with Instagram (--skip-check)[/]")
    else:
        try:
            ok, detail = _check_account(username)
        except MetaError as exc:
            console.print(f"[red]could not reach Instagram:[/] {exc}")
            raise SystemExit(1) from exc
        if not ok:
            console.print(f"[red]@{username} cannot be read[/] - {detail}")
            console.print(
                "  The account has to be a public Instagram [bold]professional[/] account.\n"
                "  If you are sure, re-run with --skip-check."
            )
            raise SystemExit(1)
        console.print(f"[green]@{username} is readable[/] - {detail}")

    db.upsert_source(username, status="active", note=note, allow_image_reuse=not no_image_reuse)
    console.print(
        f"[green]added[/] @{username}" + (" (artwork will not be reused)" if no_image_reuse else "")
    )
    console.print("[blue]it will be read on the next fetch[/]")


@sources.command("remove")
@click.argument("username")
@click.option(
    "--forget",
    is_flag=True,
    help="Drop the override row entirely instead of marking the account dormant",
)
def sources_remove(username: str, forget: bool) -> None:
    """Stop reading an account.

    A built-in account is marked dormant rather than deleted, so the record of
    having read it survives. --forget drops an added account outright.
    """
    from .sources import builtin_usernames

    username = username.strip().lstrip("@").lower()
    builtin = username in builtin_usernames()

    if forget and not builtin:
        if db.delete_source_override(username):
            console.print(f"[yellow]forgotten[/] @{username}")
        else:
            console.print(f"[red]@{username} was not an added account[/]")
            raise SystemExit(1)
        return

    if forget and builtin:
        console.print(
            f"[yellow]@{username} is built in[/], so it cannot be forgotten; "
            "marking it dormant instead"
        )
    db.upsert_source(username, status="dormant", note="retired by hand")
    console.print(f"[yellow]dormant[/] @{username} - it will not be read from the next run")


@cli.command()
def health() -> None:
    """Check the Meta credential and its data-access clock."""
    h = pipeline.health()
    colour = "red" if h["warn"] else "green"
    console.print(f"[{colour}]{h['message']}[/]")
    if h["warn"]:
        console.print("[red]Renew: Explorer -> Extend Access Token -> /me/accounts[/]")


@cli.command()
def fetch() -> None:
    """Read posts from every active source."""
    stats = pipeline.fetch()
    console.print(
        f"[green]fetched[/] {stats['posts_seen']} posts from {stats['ok']}/{stats['accounts']} "
        f"accounts — {stats['new']} new, {stats['updated']} updated"
    )
    for f in stats["failures"]:
        console.print(f"  [red]{f['account']}[/]: {f['error']}")


@cli.command()
@click.option("--limit", default=200, show_default=True, help="Max posts to process")
def extract(limit: int) -> None:
    """Extract and deduplicate events from unprocessed captions."""
    stats = pipeline.extract(limit=limit)
    console.print(
        f"[green]extracted[/] {stats['posts']} posts -> {stats['candidates']} candidates "
        f"from {stats['with_events']} posts -> {stats['events_touched']} events "
        f"({stats['errors']} errors"
        + (f", {stats['skipped_old']} posts too old to read" if stats.get("skipped_old") else "")
        + (f", {stats['dropped_past']} events already past" if stats.get("dropped_past") else "")
        + ")"
    )
    for s in stats.get("error_samples", [])[:5]:
        console.print(f"  [yellow]{s}[/]")


@cli.command()
@click.option("--days", default=None, type=int, help="Horizon in days")
@click.option("--json", "as_json", is_flag=True, help="Emit JSON")
def events(days: int | None, as_json: bool) -> None:
    """List upcoming events."""
    rows = pipeline.upcoming(days)
    if as_json:
        click.echo(_json.dumps(rows, indent=1))
        return
    t = Table("when", "title", "venue", "category", "sources", "conf")
    for e in rows:
        when = e["starts_at"].replace("T", " ")
        if e["all_day"]:
            when = e["starts_at"][:10]
        t.add_row(
            when,
            e["title"][:46],
            (e["venue"] or "")[:24],
            e.get("category") or "-",
            ", ".join("@" + a for a in e["accounts"][:3]),
            f"{e['confidence']:.2f}",
        )
    console.print(t)
    console.print(f"[blue]{len(rows)} upcoming[/]")


@cli.command()
@click.option("--output", "-o", default="site_output", show_default=True)
@click.option("--days", default=None, type=int, help="Horizon in days")
def build(output: str, days: int | None) -> None:
    """Render the static site, the carousel slides, and the post preview.

    Two different event sets, deliberately. The SITE shows everything upcoming
    inside the horizon. The CAROUSELS, their captions and the preview all show
    ``events_for_post()`` — what a posting day would actually carry, minimum
    included — divided by ``split_posts()`` into as many carousels as it needs.
    Those used to be the same list here and a different one in ``publish``,
    which meant the deployed slides and the published caption could describe
    different events.
    """
    import shutil
    import tempfile

    from .carousel import build_slides, write_manifest
    from .publish import build_instagram_caption
    from .site.builder import build as build_site
    from .stories import build_stories, events_for_stories
    from .text import plain_event

    s = get_settings()
    site_rows = pipeline.upcoming(days)
    # Normalized here rather than inside the caption builder, so the slide
    # titles, the manifest and the preview page all carry the same plain text
    # the site does. build_site normalizes its own copy of the listing.
    post_rows = [plain_event(e) for e in pipeline.events_for_post()]
    batches = pipeline.split_posts(post_rows)
    today_rows = [plain_event(e) for e in events_for_stories()]
    history = pipeline.all_events()
    day = _dt.date.today().isoformat()

    # Rendered ONCE, into a staging directory, then copied in after build_site
    # has cleared the output tree. This used to render twice — the first result
    # was deleted by build_site, and the second call omitted the subtitle, so
    # the cover that actually shipped said "Week of ..." while the span the
    # pipeline had computed was thrown away.
    posts: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp)
        for n, batch in enumerate(batches, start=1):
            span = pipeline.post_span(batch)
            caption = build_instagram_caption(
                batch, site_url=s.site_url, part=n, parts=len(batches)
            )
            slides = build_slides(
                batch, out_dir=staged, day=day, subtitle=span, part=n, parts=len(batches)
            )
            for sl in slides:
                ev = next((e for e in batch if e["id"] == sl["event_id"]), None)
                sl["title"] = ev["title"] if ev else "Cover"
            posts.append(
                {
                    "part": n,
                    "parts": len(batches),
                    "span": span,
                    "caption": caption,
                    "events": [e["id"] for e in batch],
                    "slides": slides,
                }
            )

        stories = build_stories(today_rows, out_dir=staged, day=day) if today_rows else []

        out = build_site(site_rows, output, all_events=history, posts=posts, stories=stories)
        if posts or stories:
            cards = out / "cards"
            cards.mkdir(exist_ok=True)
            for post in posts:
                for sl in post["slides"]:
                    shutil.copy2(staged / sl["file"], cards / sl["file"])
            for st in stories:
                shutil.copy2(staged / st["file"], cards / st["file"])
            write_manifest(cards, day=day, posts=posts, stories=stories)

    past = len(history) - len(site_rows)
    console.print(
        f"[green]built[/] {out} — {len(site_rows)} upcoming, {past} past kept in the calendar"
    )
    if posts:
        from .publish import preflight

        if len(posts) > 1:
            console.print(
                f"[green]{len(posts)} carousels[/] for {len(post_rows)} events; "
                "they go out one after another"
            )
        for post in posts:
            slides = post["slides"]
            kinds: dict[str, int] = {}
            for sl in slides:
                kinds[sl["kind"]] = kinds.get(sl["kind"], 0) + 1
            label = f"carousel {post['part']}/{post['parts']}" if post["parts"] > 1 else "carousel"
            n_ev = len(post["events"])
            console.print(
                f"[green]{label}[/] "
                + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))
                + f" ({len(slides)} slides) for {n_ev} event"
                + ("" if n_ev == 1 else "s")
                + f", {post['span']}"
            )
            checks = preflight(slides, post["caption"])
            console.print(
                "[green]pre-flight[/] "
                + ", ".join(f"{c.value}/{c.limit} {c.label}" for c in checks)
            )
            for c in checks:
                if not c.ok:
                    console.print(
                        f"  [red]OVER THE LIMIT[/] {c.label}: {c.value} against "
                        f"Instagram's {c.limit}. The post would be rejected or truncated."
                    )
        console.print(f"[blue]preview[/] {s.site_url.rstrip('/')}/preview.html")
        from .duplicates import probable_duplicates

        flags = probable_duplicates(site_rows)
        for f in flags:
            console.print(
                f"[yellow]possible duplicate[/] {f.a['starts_at'][:10]} "
                f"{f.a['title'][:34]!r} / {f.b['starts_at'][:10]} {f.b['title'][:34]!r}: "
                f"{f.reason} -> {f.command()}"
            )
    else:
        console.print(
            f"[yellow]no carousel[/] — fewer than {s.post_min_events} events are postable "
            f"right now; the site is still current"
        )
    if stories:
        kinds = {"source": 0, "typographic": 0}
        for st in stories:
            kinds[st["kind"]] = kinds.get(st["kind"], 0) + 1
        console.print(
            f"[green]stories[/] {len(stories)} for today "
            f"({kinds['source']} flyers, {kinds['typographic']} text)"
        )


@cli.command()
@click.option("--site-dir", default="site_output", show_default=True)
@click.option("--repo", default=None, help="Override the deploy URL")
def deploy(site_dir: str, repo: str | None) -> None:
    """Push the built site to its GitHub Pages branch."""
    from .publish import deploy_site

    s = get_settings()
    url = repo or s.site_deploy_url
    if not url:
        console.print("[red]no deploy URL (set EN_SITE_DEPLOY_URL in .env or pass --repo)[/]")
        raise SystemExit(1)
    sha = deploy_site(site_dir, repo_url=url)
    console.print(f"[green]deployed[/] {sha[:8]} -> {s.site_url}")


@cli.command("publish")
@click.option("--dry-run", is_flag=True, help="Show what would be posted")
@click.option("--site-dir", default="site_output", show_default=True)
@click.option("--skip-instagram", is_flag=True)
@click.option("--skip-facebook", is_flag=True)
@click.option(
    "--validate", is_flag=True, help="Ask Instagram to accept each slide without posting anything"
)
@click.option("--force", is_flag=True, help="Post even if today is not a posting day")
@click.option("--skip-approval", is_flag=True, help="Post without the email approval, this once")
def publish_cmd(
    dry_run: bool,
    site_dir: str,
    skip_instagram: bool,
    skip_facebook: bool,
    validate: bool,
    force: bool,
    skip_approval: bool,
) -> None:
    """Post the roundup to Instagram and the Facebook Page.

    Runs on the configured posting days only. The site updates every day; the
    social post does not, so each one has something new to say.

    Publishes exactly what ``build`` deployed, read from the manifest beside the
    slides. It deliberately does not re-derive the post: Instagram fetches every
    slide from the public site, so a selection recomputed here could only
    disagree with the images already sitting there. ``build`` (and a deploy)
    must therefore have run today.

    A day with more events than one carousel holds is several carousels in the
    manifest. They are approved together, with one reply, and sent one after
    another; each is recorded on its own, so a failure on the second does not
    re-send the first on retry.
    """
    from .carousel import read_manifest

    s = get_settings()
    if not force and not pipeline.is_posting_day():
        names = ", ".join(sorted(d.strip().title() for d in s.post_days.split(",")))
        console.print(
            f"[yellow]not a posting day[/] (posting days: {names}) — use --force to override"
        )
        return

    cards = Path(site_dir) / "cards"
    today = _dt.date.today().isoformat()
    manifest = read_manifest(cards)

    if manifest is None:
        # No manifest has two very different causes; say which.
        if not pipeline.events_for_post():
            console.print(
                f"[yellow]too little to post[/] (fewer than {s.post_min_events} events within "
                f"{s.post_max_window_days} days) — the site is still up to date"
            )
            return
        console.print(f"[red]no carousel manifest in {cards}[/] — run 'equalnash build' first")
        raise SystemExit(1)
    if manifest.get("day") != today:
        console.print(
            f"[red]the deployed carousel is from {manifest.get('day')}, not {today}[/] — "
            "run 'equalnash build' and 'equalnash deploy' before publishing"
        )
        raise SystemExit(1)

    posts = _manifest_rows(manifest)
    if not posts:
        console.print("[yellow]the manifest carries no carousel to post[/]")
        return

    if validate and not skip_instagram:
        from .publish import validate_instagram_carousel

        slides = [sl for post in posts for sl in post["slides"]]
        console.print("[blue]asking Instagram to accept each slide (nothing is posted)[/]")
        bad = 0
        for name, result in validate_instagram_carousel(slides):
            if result == "ok":
                console.print(f"  [green]ok[/]   {name}")
            else:
                bad += 1
                console.print(f"  [red]FAIL[/] {name} — {result}")
        console.print(
            f"[{'red' if bad else 'green'}]{len(slides) - bad}/{len(slides)} slides accepted[/]"
            + ("; containers expire on their own in 24h" if not bad else "")
        )
        return

    # The gate. On a posting day the post is emailed and nothing is sent until
    # a reply says APPROVE. EN_REQUIRE_APPROVAL=false turns this off once the
    # pipeline has earned it; --skip-approval is a one-off override.
    if s.require_approval and not skip_approval and not dry_run:
        from . import approval
        from .duplicates import probable_duplicates

        ap = db.get_approval(today)
        if ap is None:
            flags = probable_duplicates(pipeline.upcoming())
            ref = approval.request(day=today, manifest=manifest, flags=flags)
            if ref is None:
                console.print("[red]could not send the approval email; nothing posted[/]")
                raise SystemExit(1)
            console.print(
                f"[blue]approval requested[/] - emailed {s.approver_email} (ref {ref}); "
                f"{len(flags)} possible duplicate(s) flagged"
            )
            return
        if ap["decision"] == "skip":
            console.print(f"[yellow]held[/] - skipped by reply (ref {ap['ref']})")
            return
        if ap["decision"] != "approve":
            console.print(f"[yellow]waiting for a reply[/] (ref {ap['ref']})")
            return
        console.print(f"[green]approved[/] by {ap['decided_by']} (ref {ap['ref']})")

    _post_now(posts, today, skip_instagram, skip_facebook, dry_run)


def _manifest_rows(manifest: dict) -> list[dict]:
    """The manifest's carousels with their event rows looked up, dropping any
    that has nothing left to post."""
    from .carousel import manifest_posts

    by_id = {e["id"]: e for e in pipeline.all_events()}
    posts = []
    for post in manifest_posts(manifest):
        post["rows"] = [by_id[i] for i in post.get("events") or [] if i in by_id]
        if post["rows"] and post.get("slides"):
            posts.append(post)
    return posts


def _publish_key(day: str, post: dict) -> str:
    """One publication record per carousel. A single-carousel day keeps the
    plain day as its key, which is what every record before Dec 24 2026 used."""
    return day if post.get("parts", 1) == 1 else f"{day}/{post['part']}"


def _post_now(posts, today, skip_instagram, skip_facebook, dry_run) -> None:
    """Send what the manifest describes. Idempotent per carousel.

    The master switch is checked here, at the last step, and not only in the
    daily runner. The approval checker reaches this from its own timer, so an
    APPROVE reply while EN_PUBLISH_ENABLED is still false must land on this
    line and go no further.
    """
    from .publish import publish_facebook_roundup, publish_instagram_carousel
    from .sending import Busy, sending

    if not dry_run and not get_settings().publish_enabled:
        console.print(
            "[yellow]publishing is off[/] (EN_PUBLISH_ENABLED is not true) - nothing sent"
        )
        return

    try:
        with sending():
            _send_posts(
                posts,
                today,
                skip_instagram,
                skip_facebook,
                dry_run,
                publish_facebook_roundup,
                publish_instagram_carousel,
            )
    except Busy:
        console.print("[yellow]another sender is running[/] - leaving it to finish")


def _send_posts(
    posts, today, skip_instagram, skip_facebook, dry_run, publish_facebook_roundup, publish_carousel
) -> None:
    if not skip_instagram:
        for post in posts:
            label = (
                f"instagram {post['part']}/{post['parts']}" if post["parts"] > 1 else "instagram"
            )
            if dry_run and post["parts"] > 1:
                print(f"--- {label} ---")
            media = publish_carousel(
                post["rows"],
                slides=post["slides"],
                caption=post["caption"],
                publish_key=_publish_key(today, post),
                dry_run=dry_run,
            )
            if not dry_run:
                if media:
                    console.print(f"[green]{label}[/] {media} ({len(post['slides'])} slides)")
                else:
                    console.print(f"[yellow]{label}: already posted today[/]")

    if not skip_facebook and not get_settings().publish_facebook:
        if not dry_run:
            console.print("[blue]facebook posting is off[/] (EN_PUBLISH_FACEBOOK)")
        skip_facebook = True
    if not skip_facebook:
        # One Facebook post for the day: it is text with a link, so it has no
        # ten-slide limit and the whole set reads better as one list.
        rows = [r for post in posts for r in post["rows"]]
        post = publish_facebook_roundup(rows, publish_key=today, dry_run=dry_run)
        if not dry_run:
            if post:
                console.print(f"[green]facebook[/] {post}")
            else:
                console.print("[yellow]facebook: already posted today, or no page configured[/]")


def _resolve_event(events: list[dict], prefix: str, role: str) -> dict:
    matches = [e for e in events if e["id"].startswith(prefix)]
    if not matches:
        console.print(f"[red]no event matching {prefix} ({role})[/]")
        raise SystemExit(1)
    if len(matches) > 1:
        console.print(f"[red]{prefix} matches {len(matches)} events ({role}) - be more specific[/]")
        raise SystemExit(1)
    return matches[0]


def _describe(e: dict) -> str:
    when = e["starts_at"][:10] if e["all_day"] else e["starts_at"].replace("T", " ")
    who = ", ".join("@" + a for a in e["accounts"][:3])
    return f"{when}  {e['title'][:48]}  [{e['venue'][:28]}]  {who}"


@cli.command()
@click.argument("keep")
@click.argument("drop")
@click.option("--dry-run", is_flag=True, help="Show both events and stop")
def merge(keep: str, drop: str, dry_run: bool) -> None:
    """Fold DROP into KEEP: one gathering that was stored as two events.

    For the cases the matcher cannot decide on its own. The two seen first, on
    2026-12-21: an organizer announced a service for Wednesday and then posted
    twice more moving it to Thursday, which to the matcher is two events a day
    apart; and one citywide day of prayer announced under two titles that
    shared too few words. KEEP's date and title survive. DROP's posts move over
    so every account that announced it stays credited, and DROP's details fill
    any gaps in KEEP.
    """
    events = db.list_events(publishable_only=False)
    k = _resolve_event(events, keep, "keep")
    d = _resolve_event(events, drop, "drop")
    if k["id"] == d["id"]:
        console.print("[red]keep and drop are the same event[/]")
        raise SystemExit(1)
    console.print(f"  keep  {k['id']}  {_describe(k)}")
    console.print(f"  drop  {d['id']}  {_describe(d)}")
    if dry_run:
        console.print("[yellow]dry run - nothing changed[/]")
        return
    db.merge_events(k["id"], d["id"])
    merged = next(e for e in db.list_events(publishable_only=False) if e["id"] == k["id"])
    console.print(f"[green]merged[/] - now {len(merged['posts'])} post(s) from {_describe(merged)}")
    console.print("[blue]the site and the next post pick it up on the next build[/]")


@cli.command()
@click.argument("event")
@click.argument("slug")
def category(event: str, slug: str) -> None:
    """Set an event's category by hand: `equalnash category 2f0d485a labor`.

    A category set here is kept: a later announcement of the same event fills
    an empty category but never overwrites one.
    """
    from .categories import SLUGS, label_for, normalize

    chosen = normalize(slug)
    if slug.strip().lower() not in SLUGS and chosen == "community" and slug.strip() != "community":
        console.print(f"[red]{slug!r} is not a category.[/] One of: " + ", ".join(SLUGS))
        raise SystemExit(1)
    ev = _resolve_event(db.list_events(publishable_only=False), event, "event")
    db.set_event_category(ev["id"], chosen)
    console.print(f"[green]{label_for(chosen)}[/]  {_describe(ev)}")


@cli.command()
@click.option("--limit", default=60, show_default=True, help="At most this many events")
@click.option("--all", "include_past", is_flag=True, help="Past events too, not only upcoming")
def categorize(limit: int, include_past: bool) -> None:
    """Give a category to events that have none, one short model call each.

    Events stored before categories existed (Dec 2026) have an empty one.
    Extraction fills the field for everything new, so this is a backfill and
    a repair tool, not part of the daily run. A failed call leaves the event
    blank for next time; nothing here can stop a build.
    """
    from . import llm
    from .categories import label_for, normalize, prompt_list
    from .llm import RouterError

    since = None if include_past else _dt.date.today().isoformat()
    rows = db.events_missing_category(since=since)[:limit]
    if not rows:
        console.print("[green]every event has a category[/]")
        return
    system = (
        "You classify Nashville community events into exactly one category. "
        f"Answer with one of: {prompt_list()}. "
        'Answer "community" when none clearly fits. Output the category only.'
    )
    done = failed = 0
    for e in rows:
        user = (
            f"TITLE: {e['title']}\nVENUE: {e.get('venue') or ''}\n"
            f"ABOUT: {e.get('description') or ''}"
        )
        try:
            raw = llm.complete(system=system, user=user, allow_escalation=False)
        except (RouterError, ValueError) as exc:
            failed += 1
            console.print(f"  [yellow]skipped[/] {e['title'][:48]}: {str(exc)[:80]}")
            continue
        slug = normalize(raw.strip().strip('"').strip("."))
        db.set_event_category(e["id"], slug)
        done += 1
        console.print(f"  {label_for(slug):18} {e['starts_at'][:10]}  {e['title'][:52]}")
    console.print(
        f"[green]{done} categorized[/]"
        + (f", [yellow]{failed} left blank[/]" if failed else "")
        + "; the site picks them up on the next build"
    )


@cli.command("stories")
@click.option("--dry-run", is_flag=True, help="Show what would be posted")
@click.option("--site-dir", default="site_output", show_default=True)
@click.option("--skip-approval", is_flag=True, help="Post without the email approval, this once")
def stories_cmd(dry_run: bool, site_dir: str, skip_approval: bool) -> None:
    """Post one story per event happening today.

    Sends exactly what ``build`` rendered and deployed this morning, read from
    the manifest. Runs every day; on a day with nothing happening it says so
    and exits. Its own switch (EN_STORIES_ENABLED) and its own approval
    (EN_STORIES_REQUIRE_APPROVAL), beside the carousel's.
    """
    from . import stories as st_mod
    from .carousel import read_manifest

    s = get_settings()
    today = _dt.date.today().isoformat()
    manifest = read_manifest(Path(site_dir) / "cards")
    if manifest is None or manifest.get("day") != today:
        if not st_mod.events_for_stories():
            console.print("[blue]nothing happening today[/] - no stories")
            return
        console.print(
            "[red]no manifest for today[/] - run 'equalnash build' and 'equalnash deploy'"
        )
        raise SystemExit(1)
    items = _story_rows(manifest)
    if not items:
        console.print("[blue]nothing happening today[/] - no stories")
        return

    if s.stories_require_approval and not skip_approval and not dry_run:
        from . import approval

        key = st_mod.approval_key(today)
        ap = db.get_approval(key)
        if ap is None:
            ref = approval.request_stories(day=today, stories=items)
            if ref is None:
                console.print("[red]could not send the stories approval email; nothing posted[/]")
                raise SystemExit(1)
            console.print(
                f"[blue]stories approval requested[/] - emailed {s.approver_email} (ref {ref}); "
                f"{len(items)} {'story' if len(items) == 1 else 'stories'}"
            )
            return
        if ap["decision"] == "skip":
            console.print(f"[yellow]stories held[/] - skipped by reply (ref {ap['ref']})")
            return
        if ap["decision"] != "approve":
            console.print(f"[yellow]stories: waiting for a reply[/] (ref {ap['ref']})")
            return
        console.print(f"[green]stories approved[/] by {ap['decided_by']} (ref {ap['ref']})")

    _post_stories_now(items, today, dry_run)


def _story_rows(manifest: dict) -> list[dict]:
    """The manifest's stories with their event rows and a printable time."""
    from .carousel import manifest_stories

    by_id = {e["id"]: e for e in pipeline.all_events()}
    out = []
    for st in manifest_stories(manifest):
        ev = by_id.get(st.get("event_id"))
        if not ev or not st.get("file"):
            continue
        st["row"] = ev
        st["when"] = "all day" if ev.get("all_day") else ev["starts_at"][11:16]
        out.append(st)
    return out


def _post_stories_now(items: list[dict], today: str, dry_run: bool) -> None:
    """Send the day's stories. Idempotent per story; the switches are
    checked here, at the last step, for the same reason as the carousel's."""
    from .publish import publish_instagram_story

    s = get_settings()
    if not dry_run and not s.publish_enabled:
        console.print(
            "[yellow]publishing is off[/] (EN_PUBLISH_ENABLED is not true) - nothing sent"
        )
        return
    if not dry_run and not s.stories_enabled:
        console.print("[yellow]stories are off[/] (EN_STORIES_ENABLED is not true) - nothing sent")
        return
    from .sending import Busy, sending

    sent = skipped = 0
    try:
        with sending():
            for st in items:
                media = publish_instagram_story(
                    st["row"], file=st["file"], day=today, dry_run=dry_run
                )
                if dry_run:
                    continue
                if media:
                    sent += 1
                    console.print(f"[green]story[/] {media}  {st['when']:8} {st['title'][:48]}")
                else:
                    skipped += 1
    except Busy:
        console.print("[yellow]another sender is running[/] - leaving it to finish")
        return
    if not dry_run:
        console.print(
            f"[green]{sent} {'story' if sent == 1 else 'stories'} posted[/]"
            + (f", {skipped} already posted today" if skipped else "")
        )


@cli.command()
@click.option("--site-dir", default="site_output", show_default=True)
@click.option("--status", "show_status", is_flag=True, help="Show today's requests and stop")
@click.option("--void", is_flag=True, help="Forget today's requests so the next run asks again")
def approvals(site_dir: str, show_status: bool, void: bool) -> None:
    """Read the inbox for replies to today's approval requests, and act on them.

    Runs every ten minutes from its own timer. Two requests can be open on a
    day, the carousel's and the stories', each with its own ref and its own
    reply. Cheap when nothing is pending: no request today, or every one
    decided, and it exits without touching the mailbox. On APPROVE it posts;
    on SKIP it records the hold.
    """
    from . import approval
    from . import stories as st_mod
    from .carousel import read_manifest

    today = _dt.date.today().isoformat()
    gates = [("post", today), ("stories", st_mod.approval_key(today))]

    if void:
        gone = [label for label, key in gates if db.delete_approval(key)]
        console.print(
            f"[yellow]voided today's {' and '.join(gone)} request(s)[/]"
            if gone
            else "[blue]nothing to void[/]"
        )
        return

    open_gates = [(label, key, db.get_approval(key)) for label, key in gates]
    open_gates = [(label, key, ap) for label, key, ap in open_gates if ap is not None]
    if not open_gates:
        console.print("[blue]no approval request today[/]")
        return

    manifest = read_manifest(Path(site_dir) / "cards")
    for label, key, ap in open_gates:
        if show_status or ap["decision"]:
            console.print(
                f"  {label:7} ref {ap['ref']}  requested {ap['requested_at'][:16]}  "
                f"decision: {ap['decision'] or 'waiting'}"
                + (f" ({ap['decided_by']}, {ap['decided_at'][:16]})" if ap["decision"] else "")
            )
            if show_status or ap["decision"] != "approve":
                continue

        if not ap["decision"]:
            try:
                decision, who = approval.check_inbox(ap["ref"], ap.get("message_id") or "")
            except Exception as exc:  # IMAP down is a retry in ten minutes, not a failure
                console.print(f"[yellow]could not read the inbox:[/] {exc}")
                return
            if not decision:
                console.print(f"[blue]{label}: still waiting[/] (ref {ap['ref']})")
                continue
            db.record_approval_decision(key, decision, who)
            console.print(f"[green]{label}: reply received[/] - {decision.upper()} from {who}")
            if decision != "approve":
                continue

        if manifest is None or manifest.get("day") != today:
            if label == "post" and db.published_on("instagram", today):
                console.print("[blue]already posted today[/]")
                continue
            console.print(
                f"[red]{label} approved, but today's manifest is missing; run build + deploy[/]"
            )
            raise SystemExit(1)

        if label == "post":
            posts = _manifest_rows(manifest)
            # Every carousel already out: nothing to do. Some out and some not
            # (the second failed on Instagram's side, say) falls through, and
            # the ones that went are skipped one by one inside _post_now.
            if posts and all(
                db.already_published("instagram", _publish_key(today, p)) for p in posts
            ):
                console.print("[blue]already posted today[/]")
                continue
            _post_now(posts, today, False, False, dry_run=False)
        else:
            items = _story_rows(manifest)
            if items and all(
                db.already_published("instagram_story", st_mod.publish_key(today, st["event_id"]))
                for st in items
            ):
                console.print("[blue]stories already posted today[/]")
                continue
            _post_stories_now(items, today, dry_run=False)


@cli.command()
def duplicates() -> None:
    """Pairs of upcoming events that are probably one gathering."""
    from .duplicates import probable_duplicates

    flags = probable_duplicates(pipeline.upcoming())
    if not flags:
        console.print("[green]no probable duplicates among upcoming events[/]")
        return
    for f in flags:
        console.print(f"  {f.a['starts_at'][:10]}  {f.a['title'][:50]}")
        console.print(f"  {f.b['starts_at'][:10]}  {f.b['title'][:50]}")
        console.print(f"      [yellow]{f.reason}[/]")
        console.print(f"      {f.command()}")
        console.print()
    console.print(f"[blue]{len(flags)} pair(s). Keep the one with the right date.[/]")


@cli.command()
@click.option("--apply", is_flag=True, help="Write the merges (default is a dry run)")
def remerge(apply: bool) -> None:
    """Re-apply the current dedup rules to events already stored.

    Useful after the matching rules change: deduplication otherwise only runs
    at extraction time, so existing rows keep the behaviour they were created
    with.
    """
    pairs = pipeline.remerge(apply=apply)
    if not pairs:
        console.print("[green]no duplicates under the current rules[/]")
        return
    for keep, drop in pairs:
        console.print(f"[yellow]merge[/] {drop['starts_at'][:16]} '{drop['title'][:44]}'")
        console.print(f"       into {keep['starts_at'][:16]} '{keep['title'][:44]}'")
    verb = "merged" if apply else "would merge (dry run; pass --apply)"
    console.print(f"[blue]{len(pairs)} pair(s) {verb}[/]")


@cli.command()
@click.option("--limit", default=25, show_default=True)
def submissions(limit: int) -> None:
    """Pull event submissions posted with the submission hashtags."""
    stats = pipeline.submissions(limit=limit)
    tags = ", ".join("#" + t for t in stats["tags"])
    console.print(
        f"[green]submissions[/] {tags} -> {stats['posts']} post(s), "
        f"{stats['candidates']} candidate(s), {stats['pending']} awaiting review "
        f"({stats['errors']} errors"
        + (f", {stats['skipped_own']} of our own skipped" if stats.get("skipped_own") else "")
        + ")"
    )
    if stats["pending"]:
        if pipeline.notify_if_review_needed():
            console.print("[blue]review email sent[/]")
        else:
            console.print("[yellow]no SMTP configured — run 'equalnash review'[/]")


@cli.command()
def review() -> None:
    """Show submissions waiting for a decision."""
    pending = db.pending_events()
    if not pending:
        console.print("[green]nothing waiting for review[/]")
        return
    for e in pending:
        when = e["starts_at"][:10] if e["all_day"] else e["starts_at"].replace("T", " ")
        console.print(f"\n[bold]{e['title']}[/]")
        console.print(f"  id         {e['id']}")
        console.print(f"  when       {when}")
        console.print(f"  venue      {e['venue'] or '-'}")
        console.print(f"  address    {e['address'] or '-'}")
        console.print(f"  cost       {e['cost'] or '-'}")
        console.print(f"  confidence {e['confidence']:.2f}")
        if e.get("description"):
            console.print(f"  about      {e['description'][:160]}")
        for p in e.get("posts", []):
            console.print(f"  source     {p.get('permalink', '-')}")
    console.print(
        f"\n[blue]{len(pending)} waiting[/] — 'equalnash approve <id>' or 'equalnash reject <id>'"
    )


@cli.command()
@click.argument("event_id")
def approve(event_id: str) -> None:
    """Publish a submitted event."""
    matches = [e for e in db.pending_events() if e["id"].startswith(event_id)]
    if not matches:
        console.print(f"[red]no pending event matching {event_id}[/]")
        raise SystemExit(1)
    if len(matches) > 1:
        console.print(f"[red]{event_id} matches {len(matches)} events — be more specific[/]")
        raise SystemExit(1)
    db.set_event_status(matches[0]["id"], "approved")
    console.print(f"[green]approved[/] {matches[0]['title']} — live on the next build")


@cli.command()
@click.argument("event_id")
def reject(event_id: str) -> None:
    """Decline a submitted event. It is kept, never shown, never re-offered."""
    matches = [e for e in db.pending_events() if e["id"].startswith(event_id)]
    if not matches:
        console.print(f"[red]no pending event matching {event_id}[/]")
        raise SystemExit(1)
    if len(matches) > 1:
        console.print(f"[red]{event_id} matches {len(matches)} events — be more specific[/]")
        raise SystemExit(1)
    db.set_event_status(matches[0]["id"], "rejected")
    console.print(f"[yellow]rejected[/] {matches[0]['title']}")
