"""Thin Meta Graph API client: read other accounts, publish to ours.

Written so it can be lifted into a shared package later — the Quantum Curator
will want the publishing half for its own Page. Nothing in here knows about
events or Nashville.

Reading uses ``business_discovery``, which only returns Instagram *professional*
accounts and only their public posts. Publishing uses the two-step container
flow. Both run on the Page access token, which does not expire; Meta's separate
data-access clock does, and :func:`data_access_status` is what surfaces that
before it breaks something.
"""

from __future__ import annotations

import datetime as _dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

GRAPH = "https://graph.facebook.com"


class MetaError(RuntimeError):
    """Any non-success response from the Graph API."""

    def __init__(self, message: str, *, code: int | None = None, subcode: int | None = None):
        super().__init__(message)
        self.code = code
        self.subcode = subcode


@dataclass
class IGPost:
    """One public post read from another account."""

    id: str
    account: str
    caption: str
    timestamp: str
    permalink: str
    media_type: str = ""
    like_count: int = 0
    comments_count: int = 0
    #: The organizer's own artwork. Instagram serves these from a signed CDN
    #: URL that expires, so the stored value is refreshed on every read of the
    #: post and the carousel falls back to a typographic slide when a fetch
    #: fails. It is NOT re-fetched at publish time — `carousel` reads whatever
    #: the last successful read stored.
    media_url: str = ""


def _still_image(m: dict) -> str:
    """The URL of a picture for this post, never a video file.

    For a Reel or video, ``media_url`` is the mp4 and ``thumbnail_url`` is the
    poster frame; the carousel can only use the latter. Found on 2026-12-30
    when a Reel's event fell back to a text slide because the "image" was a
    video. Images and albums keep ``media_url`` (an album's is its first
    picture), with the thumbnail as the fallback either way.
    """
    kind = (m.get("media_type") or "").upper()
    if kind == "VIDEO":
        return m.get("thumbnail_url") or ""
    return m.get("media_url") or m.get("thumbnail_url") or ""


@dataclass
class AccountRead:
    username: str
    ok: bool
    followers: int = 0
    media_count: int = 0
    posts: list[IGPost] = field(default_factory=list)
    error: str = ""
    error_code: int | None = None


def _get(path: str, params: dict[str, str], *, timeout: float = 30.0) -> dict[str, Any]:
    url = f"{GRAPH}/{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise MetaError(f"network failure calling Graph API: {exc}") from exc
    # Graph occasionally returns a JSON document with trailing bytes; decode the
    # first complete object rather than failing the whole run on it.
    try:
        obj, _ = json.JSONDecoder().raw_decode(body)
    except ValueError as exc:
        raise MetaError(f"non-JSON response from Graph API: {body[:200]}") from exc
    if isinstance(obj, dict) and "error" in obj:
        e = obj["error"]
        raise MetaError(
            str(e.get("message", "unknown Graph error")),
            code=e.get("code"),
            subcode=e.get("error_subcode"),
        )
    return obj


def _post(path: str, params: dict[str, str], *, timeout: float = 60.0) -> dict[str, Any]:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{GRAPH}/{path}", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise MetaError(f"network failure calling Graph API: {exc}") from exc
    try:
        obj, _ = json.JSONDecoder().raw_decode(body)
    except ValueError as exc:
        raise MetaError(f"non-JSON response from Graph API: {body[:200]}") from exc
    if isinstance(obj, dict) and "error" in obj:
        e = obj["error"]
        raise MetaError(
            str(e.get("message", "unknown Graph error")),
            code=e.get("code"),
            subcode=e.get("error_subcode"),
        )
    return obj


class MetaClient:
    def __init__(self, *, token: str, ig_user_id: str, page_id: str = "", version: str = "v21.0"):
        if not token:
            raise MetaError("no Meta page token configured")
        self.token = token
        self.ig_user_id = ig_user_id
        self.page_id = page_id
        self.v = version

    # ---------------------------------------------------------------- read

    def read_account(self, username: str, *, limit: int = 25) -> AccountRead:
        """Public posts for one professional account.

        A missing or personal account is reported, not raised: one bad handle
        in a 22-account list must not end the run.
        """
        fields = (
            f"business_discovery.username({username})"
            "{username,followers_count,media_count,"
            f"media.limit({limit})"
            "{id,caption,timestamp,permalink,media_type,like_count,comments_count,"
            "media_url,thumbnail_url}}"
        )
        try:
            obj = _get(
                f"{self.v}/{self.ig_user_id}",
                {"fields": fields, "access_token": self.token},
            )
        except MetaError as exc:
            return AccountRead(username=username, ok=False, error=str(exc), error_code=exc.code)

        bd = obj.get("business_discovery") or {}
        posts = [
            IGPost(
                id=str(m.get("id", "")),
                account=username,
                caption=m.get("caption") or "",
                timestamp=m.get("timestamp") or "",
                permalink=m.get("permalink") or "",
                media_type=m.get("media_type") or "",
                like_count=int(m.get("like_count") or 0),
                comments_count=int(m.get("comments_count") or 0),
                media_url=_still_image(m),
            )
            for m in (bd.get("media") or {}).get("data", [])
        ]
        return AccountRead(
            username=bd.get("username") or username,
            ok=True,
            followers=int(bd.get("followers_count") or 0),
            media_count=int(bd.get("media_count") or 0),
            posts=posts,
        )

    # ------------------------------------------------------------- publish

    def publish_instagram(
        self, *, image_url: str, caption: str, user_tags: list[dict] | None = None
    ) -> str:
        """Two-step feed publish. Returns the published media id.

        ``image_url`` must be a public JPEG; Instagram fetches it rather than
        accepting bytes. ``user_tags`` are ``{"username", "x", "y"}`` dicts.
        """
        params = {"image_url": image_url, "caption": caption, "access_token": self.token}
        if user_tags:
            params["user_tags"] = json.dumps(user_tags)
        container = _post(f"{self.v}/{self.ig_user_id}/media", params)
        creation_id = container.get("id")
        if not creation_id:
            raise MetaError(f"no container id returned: {container}")

        # Containers are not instantly ready; poll briefly before publishing.
        for _ in range(10):
            status = _get(
                f"{self.v}/{creation_id}",
                {"fields": "status_code", "access_token": self.token},
            )
            if status.get("status_code") == "FINISHED":
                break
            if status.get("status_code") == "ERROR":
                raise MetaError(f"container {creation_id} failed processing")
            time.sleep(3)

        published = _post(
            f"{self.v}/{self.ig_user_id}/media_publish",
            {"creation_id": str(creation_id), "access_token": self.token},
        )
        media_id = published.get("id")
        if not media_id:
            raise MetaError(f"publish returned no media id: {published}")
        return str(media_id)

    def publish_story(self, *, image_url: str, user_tags: list[dict] | None = None) -> str:
        """Publish one image as a story. Returns the published media id.

        Same two-step container flow as a feed post with ``media_type=STORIES``.
        Stories take no caption and no stickers (link, poll, location) through
        the API, but they do take ``user_tags``: "mentioning users without a
        sticker is supported", coordinates optional. That mention is what
        notifies the organization, so it is always sent. Everything else a
        viewer needs is drawn on the image.
        """
        params = {"media_type": "STORIES", "image_url": image_url, "access_token": self.token}
        if user_tags:
            params["user_tags"] = json.dumps(user_tags)
        container = _post(f"{self.v}/{self.ig_user_id}/media", params)
        creation_id = container.get("id")
        if not creation_id:
            raise MetaError(f"no story container id returned: {container}")
        for _ in range(10):
            status = _get(
                f"{self.v}/{creation_id}",
                {"fields": "status_code", "access_token": self.token},
            )
            if status.get("status_code") == "FINISHED":
                break
            if status.get("status_code") == "ERROR":
                raise MetaError(f"story container {creation_id} failed processing")
            time.sleep(3)
        published = _post(
            f"{self.v}/{self.ig_user_id}/media_publish",
            {"creation_id": str(creation_id), "access_token": self.token},
        )
        media_id = published.get("id")
        if not media_id:
            raise MetaError(f"story publish returned no media id: {published}")
        return str(media_id)

    def publish_carousel(
        self, *, image_urls: list[str], caption: str, user_tags: list[list[dict]] | None = None
    ) -> str:
        """Publish a carousel. Returns the published media id.

        Instagram crops every slide to the aspect ratio of the FIRST one, so
        the cover is rendered 4:5 to match the organizers' flyers rather than
        letting a square cover crop the tops and bottoms off all of them.

        ``user_tags`` is per-child and best-effort: tagging is not documented
        for carousel children, so a child that is rejected with tags is
        retried without them rather than losing the post.
        """
        if not 2 <= len(image_urls) <= 10:
            raise MetaError(f"carousel needs 2-10 items, got {len(image_urls)}")

        children: list[str] = []
        for i, url in enumerate(image_urls):
            params = {
                "image_url": url,
                "is_carousel_item": "true",
                "access_token": self.token,
            }
            tags = user_tags[i] if user_tags and i < len(user_tags) else None
            if tags:
                params["user_tags"] = json.dumps(tags)
            try:
                child = _post(f"{self.v}/{self.ig_user_id}/media", params)
            except MetaError:
                if not tags:
                    raise
                params.pop("user_tags")
                child = _post(f"{self.v}/{self.ig_user_id}/media", params)
            cid = child.get("id")
            if not cid:
                raise MetaError(f"carousel child {i} returned no id: {child}")
            children.append(str(cid))

        parent = _post(
            f"{self.v}/{self.ig_user_id}/media",
            {
                "media_type": "CAROUSEL",
                "children": ",".join(children),
                "caption": caption,
                "access_token": self.token,
            },
        )
        creation_id = parent.get("id")
        if not creation_id:
            raise MetaError(f"carousel parent returned no id: {parent}")

        for _ in range(20):
            status = _get(
                f"{self.v}/{creation_id}",
                {"fields": "status_code", "access_token": self.token},
            )
            if status.get("status_code") == "FINISHED":
                break
            if status.get("status_code") == "ERROR":
                raise MetaError(f"carousel container {creation_id} failed processing")
            time.sleep(3)

        published = _post(
            f"{self.v}/{self.ig_user_id}/media_publish",
            {"creation_id": str(creation_id), "access_token": self.token},
        )
        media_id = published.get("id")
        if not media_id:
            raise MetaError(f"carousel publish returned no media id: {published}")
        return str(media_id)

    def publish_facebook(self, *, message: str, link: str = "") -> str:
        """Post to the Facebook Page. Returns the post id.

        Kept deliberately simple: unlike Instagram, a Page post takes a real
        clickable link, so the roundup can point straight at the site.
        """
        if not self.page_id:
            raise MetaError("no page_id configured for Facebook publishing")
        params = {"message": message, "access_token": self.token}
        if link:
            params["link"] = link
        obj = _post(f"{self.v}/{self.page_id}/feed", params)
        post_id = obj.get("id")
        if not post_id:
            raise MetaError(f"facebook publish returned no id: {obj}")
        return str(post_id)

    # --------------------------------------------------------------- token

    def data_access_status(self) -> tuple[bool, int, str]:
        """``(ok, days_remaining, human_message)`` for Meta's data-access clock.

        The Page token itself never expires, but data access runs on a separate
        ~90-day timer. When it lapses the token still reports valid while data
        calls start failing, which is exactly the kind of silent death worth a
        line in the daily mail.
        """
        obj = _get(
            f"{self.v}/debug_token",
            {"input_token": self.token, "access_token": self.token},
        )
        d = obj.get("data") or {}
        expires = d.get("data_access_expires_at")
        if not expires:
            return True, 10**6, "data access: no expiry reported"
        when = _dt.datetime.fromtimestamp(int(expires), _dt.UTC)
        days = (when - _dt.datetime.now(_dt.UTC)).days
        msg = f"Instagram data access expires {when:%Y-%m-%d} ({days} days)"
        return days > 0, days, msg
