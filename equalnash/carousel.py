"""Assemble the daily carousel: a cover slide, then one slide per event.

Instagram is an image surface first, so the post has to carry real pictures.
The organizers already make them — designed flyers with the date, time and
address set in type — and those are better than anything generated. A collage
was the obvious idea and the wrong one: four 4:5 flyers tiled into a square
makes all four unreadable. A carousel keeps each one full size.

Slide one is ours and carries the instruction, because Instagram will not let
a caption hold a working link. Slides two onward are each event's own artwork,
or a typographic slide where reuse is off or no image exists.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from pathlib import Path
from typing import Any

from .cards import render_cover, render_event_slide
from .config import get_settings
from .images import ImageError, slide_from_source
from .sources import allows_image_reuse


def _source_image(event: dict[str, Any]) -> tuple[str, str, str]:
    """``(url, account, post_id)`` of the first reusable image behind an event."""
    s = get_settings()
    if not s.reuse_source_images:
        return "", "", ""
    for post in event.get("posts", []):
        url = (post or {}).get("media_url") or ""
        account = (post or {}).get("account") or ""
        if not url:
            continue
        if account == "submitted":
            if not s.reuse_submission_images:
                continue
        elif not allows_image_reuse(account):
            continue
        return url, account, str((post or {}).get("post_id") or "")
    return "", "", ""


def _source_image_url(event: dict[str, Any]) -> tuple[str, str]:
    """``(url, account)`` of the first reusable image behind an event."""
    url, account, _ = _source_image(event)
    return url, account


def _media_cache_dir() -> Path:
    return Path(get_settings().data_dir).expanduser() / "media"


def _slide_for_post(url: str, post_id: str) -> bytes:
    """The rendered flyer slide for a post, fetched once and kept.

    Instagram serves flyers from signed CDN URLs that expire, and a busy
    account pushes an old post out of the 25-per-account refresh window, so an
    event announced early loses its picture by the time it is near: on
    2026-12-30 two January events fell back to text slides because their
    Dec 1 and Dec 11 flyers now returned 403. The daily build renders every
    upcoming event, so the first build after extraction sees a fresh URL; the
    slide it makes is kept on disk under the post id and used from then on.
    """
    path = _media_cache_dir() / f"{post_id}.jpg" if post_id else None
    if path is not None and path.exists():
        return path.read_bytes()
    data = slide_from_source(url)
    if path is not None and data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data


def build_slides(
    events: list[dict[str, Any]],
    *,
    out_dir: Path,
    day: str,
    headline: str = "",
    subtitle: str = "",
    part: int = 1,
    parts: int = 1,
) -> list[dict[str, Any]]:
    """Render every slide to ``out_dir`` and describe them in order.

    Returns ``[{"file", "kind", "account", "event_id"}]``. Writing to the site
    output is not incidental: Instagram fetches each slide from a public URL
    rather than accepting bytes, so the site must be deployed before the
    carousel can be published.

    ``part`` of ``parts`` names this carousel when the day needs more than
    one. The file names then carry the part so two carousels built the same
    day cannot overwrite each other, and the cover says which post this is.
    """
    s = get_settings()
    out_dir.mkdir(parents=True, exist_ok=True)
    shown = events[: max(0, s.carousel_max_slides - 1)]
    stem = f"{day}-p{part}" if parts > 1 else day

    cover_name = f"{stem}-00-cover.jpg"
    cover = render_cover(
        headline=headline or "Coming up in Nashville",
        subtitle=subtitle or _dt.date.fromisoformat(day).strftime("Week of %B %-d"),
        count=len(events),
        part=part,
        parts=parts,
        bottom=(
            f"Post {part} of {parts} today. Full details are in the caption below. "
            "Addresses and registration links are at the link in our bio."
            if parts > 1
            else ""
        ),
    )
    (out_dir / cover_name).write_bytes(cover)
    slides: list[dict[str, Any]] = [
        {
            "file": cover_name,
            "kind": "cover",
            "account": "",
            "event_id": "",
            "sha": hashlib.sha256(cover).hexdigest()[:16],
        }
    ]

    # One flyer, one slide. Organizers put several dates on one image, and
    # repost the same image under new captions, so two events routinely share
    # a picture. The first review of a real build (2026-12-21) had three pairs
    # of byte-identical slides in a ten-slide carousel: a reader swiping sees
    # the same picture again and assumes the post is broken. Hash the rendered
    # bytes, because two different CDN URLs can serve the same image.
    seen: dict[str, str] = {}

    for i, ev in enumerate(shown, start=1):
        name = f"{stem}-{i:02d}.jpg"
        url, account, post_id = _source_image(ev)
        kind = "source"
        data = b""
        if url:
            try:
                data = _slide_for_post(url, post_id)
            except ImageError as exc:
                # A CDN link that has expired or a format Pillow refuses is
                # not worth failing the post over; fall through to type.
                print(f"[carousel] {ev['id']}: source image unusable ({exc}); using a text slide")
                data = b""
        if data:
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                print(f"[carousel] {ev['id']}: same flyer as {seen[digest]}; using a text slide")
                data = b""
            else:
                seen[digest] = ev["id"]
        if not data:
            kind = "typographic"
            credit = ", ".join("@" + a for a in ev.get("accounts", [])[:2])
            data = render_event_slide(ev, credit=f"Announced by {credit}" if credit else "")
            account = ""
        (out_dir / name).write_bytes(data)
        slides.append(
            {
                "file": name,
                "kind": kind,
                "account": account,
                "event_id": ev["id"],
                "sha": hashlib.sha256(data).hexdigest()[:16],
            }
        )

    return slides


def user_tags_for(slides: list[dict[str, Any]]) -> list[list[dict]]:
    """Per-slide account tags.

    Tagging the organization on its own slide is both the right credit and
    useful distribution: the post lands in that account's Tagged tab. Tagging
    is undocumented for carousel children, so the client retries without tags
    if a slide is rejected.
    """
    out: list[list[dict]] = []
    for sl in slides:
        if sl["kind"] == "source" and sl["account"]:
            out.append([{"username": sl["account"], "x": 0.5, "y": 0.92}])
        else:
            out.append([])
    return out


#: Written next to the slides, deployed with them, and read back by `publish`.
#: Instagram fetches every slide from the public site, so the bytes it sees are
#: whatever `build` deployed. Re-deriving the post at publish time is therefore
#: not a safety measure but a hazard: `build` used to render slides for
#: `upcoming()` while `publish` built its caption from `events_for_post()`, two
#: different event sets written to the same filenames with the deploy in
#: between. Nothing 404s in that situation — the slides simply show the wrong
#: events under a caption naming the right ones, each tagged to the wrong
#: organization. The manifest makes "what was deployed" a recorded fact rather
#: than something each command recomputes.
MANIFEST_NAME = "manifest.json"


def write_manifest(
    cards_dir: Path,
    *,
    day: str,
    posts: list[dict[str, Any]],
    stories: list[dict[str, Any]] | None = None,
) -> Path:
    """Record exactly what this build put on the site, for `publish` and
    `stories` to send.

    ``posts`` is one entry per carousel: ``{"part", "parts", "span",
    "caption", "events": [ids], "slides": [...]}``. A day that fits in one
    carousel is a list of one. ``stories`` is one entry per day-of story:
    ``{"file", "event_id", "title", "kind", "account", "sha"}``.
    """
    cards_dir.mkdir(parents=True, exist_ok=True)
    path = cards_dir / MANIFEST_NAME
    path.write_text(
        json.dumps({"day": day, "posts": posts, "stories": stories or []}, indent=1),
        encoding="utf-8",
    )
    return path


def manifest_stories(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """The day-of stories a manifest describes; none for manifests written
    before stories existed (2027-01-01)."""
    rows = manifest.get("stories")
    return [dict(r) for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def manifest_posts(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """The carousels a manifest describes, oldest shape included.

    Manifests written before Dec 24 2026 held a single post at the top level.
    Reading them as a list of one keeps a same-day code deploy from stranding
    the approval checker in front of a manifest it cannot read.
    """
    posts = manifest.get("posts")
    if isinstance(posts, list):
        return [dict(p) for p in posts if isinstance(p, dict)]
    if manifest.get("slides"):
        return [
            {
                "part": 1,
                "parts": 1,
                "span": "",
                "caption": manifest.get("caption") or "",
                "events": manifest.get("events") or [],
                "slides": manifest.get("slides") or [],
            }
        ]
    return []


def read_manifest(cards_dir: Path) -> dict[str, Any] | None:
    """The manifest `build` wrote, or None when there is none to read."""
    path = Path(cards_dir) / MANIFEST_NAME
    if not path.exists():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None  # a corrupt manifest is a missing one: publish refuses either way
    return obj if isinstance(obj, dict) else None
