"""Source images: fetch an organizer's own flyer and normalize it for a slide.

Organizations do not post snapshots, they post designed flyers — 4:5 portrait,
with the date, time and address set in type. That is the real event image, and
it is better than anything we could generate. It is also why a collage was the
wrong idea: four flyers tiled into one square makes all four unreadable.

So the carousel reuses each organizer's own artwork, one slide per event,
credited by @mention in the caption and tagged on the image where Instagram
allows it. Reuse is a deliberate choice with a cost — it republishes someone
else's work — and is governed by ``reuse_source_images`` in config and by the
per-source ``allow_image_reuse`` flag. An organization that would rather not
be reposted gets a typographic slide instead, built from the facts, which are
not anyone's property.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request

#: Instagram's portrait slot, and what the flyers are already drawn for.
SLIDE_W, SLIDE_H = 1080, 1350
MAX_BYTES = 8 * 1024 * 1024


class ImageError(RuntimeError):
    pass


def fetch(url: str, *, timeout: float = 30.0) -> bytes:
    """Download one image. Raises :class:`ImageError` on anything unusable."""
    if not url.startswith("https://"):
        raise ImageError(f"refusing non-https image url: {url[:60]}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise ImageError(f"could not fetch image: {exc}") from exc
    if not data:
        raise ImageError("empty image response")
    if len(data) > MAX_BYTES:
        raise ImageError("image larger than 8MB")
    return data


def normalize(data: bytes, *, bg: tuple[int, int, int] = (250, 249, 246)) -> bytes:
    """Fit onto a 1080x1350 JPEG canvas without cropping.

    Fit rather than fill, deliberately. A flyer carries its address along the
    bottom edge and its organization mark at the top; cropping to fill would
    cut off exactly the parts that make it useful. Letterboxing on a matching
    background costs nothing by comparison.
    """
    from PIL import Image

    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:  # Pillow raises a wide range on malformed input
        raise ImageError(f"unreadable image: {exc}") from exc

    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    elif im.mode == "L":
        im = im.convert("RGB")

    scale = min(SLIDE_W / im.width, SLIDE_H / im.height)
    new_size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
    im = im.resize(new_size, Image.LANCZOS)

    canvas = Image.new("RGB", (SLIDE_W, SLIDE_H), bg)
    canvas.paste(im, ((SLIDE_W - im.width) // 2, (SLIDE_H - im.height) // 2))

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue()


def slide_from_source(url: str) -> bytes:
    """Fetch and normalize in one step."""
    return normalize(fetch(url))
