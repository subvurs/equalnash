"""Publishing: deploy the site, post the card to Instagram, post to Facebook.

Instagram and Facebook need different things from the same roundup:

* Instagram cannot carry a clickable URL in a caption, but @mentions ARE
  clickable and notify the account. So the caption credits each organization
  by handle and sends readers to the bio link.
* A Facebook Page post takes a real link and renders a preview, so it points
  straight at the site.

Both are idempotent on a publish key (the roundup date), so a re-run cannot
double-post.
"""

from __future__ import annotations

import datetime as _dt
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import db
from .config import get_settings
from .meta_client import MetaClient, MetaError
from .meta_client import _post as _meta_post
from .sources import is_submission
from .text import plain

IG_CAPTION_LIMIT = 2200
IG_MENTION_LIMIT = 20

#: An "@" on its own is not a mention; titles and addresses carry them too.
_MENTION_RE = re.compile(r"(?<![\w.])@([A-Za-z0-9_.]+)")

#: Shown at the foot of every post so organizations know how to get listed.
#: Must match one of ``submission_hashtags`` in config.
SUBMISSION_PROMPT_TAG = "#equalnashville"

#: Deliberately promises a review and not a listing. Every submission goes to
#: a human, and some will not fit: wrong city, not a public event, no date,
#: or simply more than a post can carry. Telling an organization we "will
#: include it" and then not doing so is a promise we cannot keep.
SUBMISSION_PROMPT = f"Organizing something? Tag {SUBMISSION_PROMPT_TAG} and we will review it."


def _when_phrase(event: dict[str, Any]) -> str:
    d = _dt.date.fromisoformat(event["starts_at"][:10])
    label = d.strftime("%a %b %-d")
    if event.get("all_day"):
        return label
    h, m = int(event["starts_at"][11:13]), event["starts_at"][14:16]
    ampm = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{label} {h12}:{m}{ampm}" if m != "00" else f"{label} {h12}{ampm}"


def _tidy(text: str) -> str:
    """Normalize text we did not write. See :mod:`equalnash.text`.

    Titles come from an organizer's caption by way of the model and arrive with
    whatever punctuation and decoration the caption had. This used to handle
    dashes only, and only here; the site needed the same treatment, so there is
    now one implementation that both call.
    """
    return plain(text)


def _date_line(event: dict[str, Any]) -> str:
    """The emphasis line: short, upper case, on its own.

    Instagram captions are plain text. The usual way to bold a line is to
    substitute Unicode mathematical alphanumerics, which look bold and are a
    documented WCAG failure (F87): screen readers announce them character by
    character as "mathematical bold capital S". One of the organizations this
    account exists to amplify is a disability coalition, so the emphasis here
    is structural instead - its own line, upper case, nothing else on it.
    """
    d = _dt.date.fromisoformat(event["starts_at"][:10])
    label = d.strftime("%a %b %-d").upper()
    if event.get("all_day"):
        return label
    h, m = int(event["starts_at"][11:13]), event["starts_at"][14:16]
    ampm = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    clock = f"{h12}:{m}{ampm}" if m != "00" else f"{h12}{ampm}"
    return f"{label}, {clock}"


def _split_near_far(
    events: list[dict[str, Any]], *, near_days: int, today: _dt.date
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cut = (today + _dt.timedelta(days=near_days)).isoformat()
    return (
        [e for e in events if e["starts_at"][:10] <= cut],
        [e for e in events if e["starts_at"][:10] > cut],
    )


def _event_block(ev: dict[str, Any], handles: list[str]) -> list[str]:
    lines = [_date_line(ev), _tidy(ev["title"])]
    where = _tidy(ev.get("venue", ""))
    credit = f"via {', '.join(handles[:2])}" if handles else ""
    if where and credit:
        lines.append(f"{where}, {credit}")
    elif where or credit:
        lines.append(where or credit)
    lines.append("")
    return lines


def _later_heading(far: list[dict[str, Any]], *, today: _dt.date) -> str:
    """Heading for the events beyond the near window.

    "LATER THIS MONTH" was wrong whenever a post reached into the next month to
    fill itself, which is the normal case: the December 20 preview headed a run
    of January 10-16 events "LATER THIS MONTH". Name the months instead.
    """
    months = sorted({e["starts_at"][:7] for e in far})
    first = _dt.date.fromisoformat(far[0]["starts_at"][:10])
    last = _dt.date.fromisoformat(far[-1]["starts_at"][:10])
    if len(months) == 1:
        if months[0] == f"{today:%Y-%m}":
            return "LATER THIS MONTH"
        return f"IN {first:%B}".upper()
    return f"{first:%B} INTO {last:%B}".upper()


def build_instagram_caption(
    events: list[dict[str, Any]], *, site_url: str, part: int = 1, parts: int = 1
) -> str:
    """Caption crediting each organizer by @handle.

    Mentions are the one clickable thing Instagram allows in a caption, and
    they notify the account, so this is attribution and reach at once. Capped
    at Instagram's limit of 20 mentions.

    Imminent events are separated from later ones under their own headings. A
    single undifferentiated list headed "coming up" reads as though everything
    is this week, which is not true when the post reaches a month out to fill
    itself.

    The footer is budgeted before the events, not appended after them. It used
    to be appended and the whole caption then truncated from the end, which
    dropped the "not the organizers" disclaimer first — and that exact string is
    also ``submissions.OWN_CAPTION_MARKER``, the backup guard against the
    pipeline ingesting its own posts through the submission hashtag. Truncation
    must never be able to remove it.
    """
    from .config import get_settings

    s = get_settings()
    today = _dt.date.today()
    near, far = _split_near_far(events, near_days=s.post_min_window_days, today=today)

    footer = [
        "Full details, addresses and registration links: link in bio.",
        "",
        "We are not the organizers. Please confirm details with the organization before you go.",
        "",
        SUBMISSION_PROMPT,
    ]
    # When the day needs several carousels, each says so, so a reader who
    # lands on one knows to look for the others.
    header = [
        "Community events in Nashville" + (f" ({part} of {parts})." if parts > 1 else "."),
        "",
    ]
    budget = IG_CAPTION_LIMIT - len("\n".join(header + footer)) - 2

    used: list[str] = []

    def handles_for(ev: dict[str, Any]) -> list[str]:
        out = []
        for acct in ev.get("accounts", []):
            # A submission has no handle. "@submitted" is a live, unrelated
            # Instagram account, so mentioning it would tag and notify a
            # stranger for somebody else's event.
            if is_submission(acct):
                continue
            if acct not in used and len(used) < IG_MENTION_LIMIT:
                used.append(acct)
            if acct in used:
                out.append("@" + acct)
        return out

    body: list[str] = []

    def add(block: list[str]) -> bool:
        """Append a block only if the footer still fits afterwards."""
        if len("\n".join(body + block)) > budget:
            return False
        body.extend(block)
        return True

    if near:
        if far:
            add(["THIS WEEK", ""])
        for ev in near:
            if not add(_event_block(ev, handles_for(ev))):
                break
    if far:
        if add([_later_heading(far, today=today), ""]):
            for ev in far:
                if not add(_event_block(ev, handles_for(ev))):
                    break

    return "\n".join(header + body + footer)


def build_facebook_message(events: list[dict[str, Any]]) -> str:
    """Facebook takes a real link, so the message can point straight at it."""
    from .config import get_settings

    lines = ["Community events coming up in Nashville.", ""]
    for ev in events:
        lines.append(_date_line(ev))
        lines.append(_tidy(ev["title"]))
        where = _tidy(ev.get("venue", ""))
        if where:
            lines.append(where)
        lines.append("")
    host = get_settings().site_url.split("://", 1)[-1].strip("/")
    lines += [
        f"Full details and links at {host}.",
        "",
        "We are not the organizers. Please confirm details with the organization before you go.",
        "",
        SUBMISSION_PROMPT,
    ]
    return "\n".join(lines)


@dataclass(frozen=True)
class Check:
    """One pre-flight number against the limit Instagram enforces."""

    label: str
    value: int
    limit: int

    @property
    def ok(self) -> bool:
        return self.value <= self.limit


def preflight(slides: list[dict[str, Any]], caption: str) -> list[Check]:
    """The numbers worth knowing before a post goes out.

    These used to sit in a panel on the public preview page, where they asked a
    reader who came to see what was on to parse Instagram's API limits instead.
    They belong where the operator already is: the daily run prints them and
    says so loudly when one is breached. A number nobody reads is not a check.
    """
    shas = [s["sha"] for s in slides if s.get("sha")]
    repeated = len(shas) - len(set(shas))
    return [
        Check("slides", len(slides), 10),
        Check("caption characters", len(caption), IG_CAPTION_LIMIT),
        Check("mentions", len(_MENTION_RE.findall(caption)), IG_MENTION_LIMIT),
        # Limit zero: a carousel that shows the same picture twice looks broken.
        Check("repeated images", repeated, 0),
    ]


def deploy_site(site_dir: Path | str, *, repo_url: str, branch: str = "gh-pages") -> str:
    """Force-push the built site to a Pages branch. Returns the commit sha.

    Orphan-style: each deploy fully replaces the branch, the same pattern the
    Curator uses for its manifest. History of the site is not interesting; the
    database is the record.
    """
    site = Path(site_dir)
    if not (site / "index.html").exists():
        raise RuntimeError(f"no index.html in {site}; build the site first")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "site"
        work.mkdir()
        subprocess.run(["cp", "-R", f"{site}/.", str(work)], check=True)
        env_git = ["git", "-C", str(work)]
        subprocess.run([*env_git, "init", "-q", "-b", branch], check=True)
        subprocess.run([*env_git, "add", "-A"], check=True)
        subprocess.run(
            [
                *env_git,
                "-c",
                "user.email=equalnash@local",
                "-c",
                "user.name=Equal Nashville",
                "commit",
                "-q",
                "-m",
                f"site: {_dt.datetime.now().isoformat(timespec='seconds')}",
            ],
            check=True,
        )
        subprocess.run([*env_git, "push", "-q", "--force", repo_url, branch], check=True)
        sha = subprocess.run(
            [*env_git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()
    return sha


def _client() -> MetaClient:
    s = get_settings()
    return MetaClient(
        token=s.meta_page_token,
        ig_user_id=s.ig_user_id,
        page_id=s.fb_page_id,
        version=s.graph_version,
    )


def validate_instagram_carousel(slides: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Ask Instagram to accept each slide without publishing anything.

    Creating a child container is the only way to learn whether Instagram will
    take an image: it fetches the URL, checks the format and the aspect ratio,
    and either returns a container id or an error. The containers are never
    assembled into a post and expire by themselves in 24 hours, so this is a
    genuine pre-flight rather than a half-published post.

    Returns ``[(file, "ok" | error message)]``.
    """
    s = get_settings()
    base = f"{s.site_url.rstrip('/')}/cards"
    client = _client()
    results: list[tuple[str, str]] = []
    for sl in slides:
        url = f"{base}/{sl['file']}"
        try:
            obj = _meta_post(
                f"{client.v}/{client.ig_user_id}/media",
                {"image_url": url, "is_carousel_item": "true", "access_token": client.token},
            )
            results.append((sl["file"], "ok" if obj.get("id") else "no container id"))
        except MetaError as exc:
            results.append((sl["file"], f"{exc.code}: {exc}"[:140]))
    return results


def publish_instagram_carousel(
    events: list[dict[str, Any]],
    *,
    slides: list[dict[str, Any]],
    caption: str,
    publish_key: str,
    dry_run: bool = False,
) -> str | None:
    """Publish the cover-plus-flyers carousel.

    Slides must already be live on the site: Instagram fetches each by URL.
    Falls back to a single-image post when only the cover exists, since a
    carousel needs at least two items.

    ``caption`` and ``slides`` both come from the manifest `build` wrote beside
    the deployed slides. They are not recomputed here: the images Instagram
    fetches are the deployed ones, so anything recomputed at publish time can
    only disagree with them.
    """
    s = get_settings()
    if db.already_published("instagram", publish_key):
        return None
    base = f"{s.site_url.rstrip('/')}/cards"
    urls = [f"{base}/{sl['file']}" for sl in slides]
    if dry_run:
        print(caption)
        print()
        for sl, u in zip(slides, urls, strict=True):
            tag = f" (tagging @{sl['account']})" if sl["account"] else ""
            print(f"  slide {sl['kind']:12} {u}{tag}")
        return None

    # Claim the row first. A second sender arriving while Instagram is still
    # processing this one finds the claim and leaves it alone.
    if not db.claim_publication("instagram", publish_key):
        return None
    client = _client()
    from .carousel import user_tags_for

    try:
        if len(urls) >= 2:
            media_id = client.publish_carousel(
                image_urls=urls, caption=caption, user_tags=user_tags_for(slides)
            )
        else:
            media_id = client.publish_instagram(image_url=urls[0], caption=caption)
    except Exception:
        db.release_claim("instagram", publish_key)
        raise
    db.record_publication(
        "instagram",
        publish_key,
        media_id,
        {"events": [e["id"] for e in events], "slides": [sl["file"] for sl in slides]},
    )
    return media_id


def publish_instagram_story(
    event: dict[str, Any], *, file: str, day: str, dry_run: bool = False
) -> str | None:
    """Publish one day-of story. Idempotent per event per day."""
    from .stories import publish_key

    s = get_settings()
    key = publish_key(day, event["id"])
    if db.already_published("instagram_story", key):
        return None
    url = f"{s.site_url.rstrip('/')}/cards/{file}"
    if dry_run:
        who = ", ".join(
            "@" + a for a in (event.get("accounts") or []) if a and not is_submission(a)
        )
        print(
            f"  story {event['starts_at'][11:16] or 'all day':9} {event['title'][:48]}  {url}"
            + (f"  mentions {who}" if who else "")
        )
        return None
    # Mention every organization that announced it, so they are notified
    # and can reshare. A submission has no handle to mention.
    tags = [{"username": a} for a in (event.get("accounts") or []) if a and not is_submission(a)][
        :IG_MENTION_LIMIT
    ]
    if not db.claim_publication("instagram_story", key):
        return None
    try:
        media_id = _client().publish_story(image_url=url, user_tags=tags or None)
    except Exception:
        db.release_claim("instagram_story", key)
        raise
    db.record_publication("instagram_story", key, media_id, {"event": event["id"], "file": file})
    return media_id


def publish_facebook_roundup(
    events: list[dict[str, Any]], *, publish_key: str, dry_run: bool = False
) -> str | None:
    """Post the roundup to the Facebook Page with a real link to the site."""
    s = get_settings()
    if not s.fb_page_id:
        return None
    if db.already_published("facebook", publish_key):
        return None
    message = build_facebook_message(events)
    if dry_run:
        print(message)
        return None
    if not db.claim_publication("facebook", publish_key):
        return None
    try:
        post_id = _client().publish_facebook(message=message, link=s.site_url)
    except Exception:
        db.release_claim("facebook", publish_key)
        raise
    db.record_publication("facebook", publish_key, post_id, {"events": [e["id"] for e in events]})
    return post_id
