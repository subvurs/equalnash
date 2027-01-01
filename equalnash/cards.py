"""Render the carousel slides Instagram publishes.

Instagram will not accept raw bytes, it fetches each image from a public URL,
and it only accepts JPEG. So every slide is written into the site output,
deployed with the site, and only then referenced by the publish call. That
ordering is why ``run_daily.sh`` deploys before it publishes.

These are set in the same register as the website: a Nashville show bill. Flat
ink on cream stock, condensed wood-type caps, bands of colour with the type
knocked out of them, and the date larger than anything else on the slide. The
slides carried the earlier restrained design long after the site had moved on,
which left the account's face on Instagram looking nothing like the page it
sends people to.

Type is whatever condensed face the machine has. The box that renders these in
production has Liberation Sans Narrow Bold; a Mac has Impact and Arial Narrow
Bold. There is no webfont to fetch and no network call here.

A single square roundup card was the original design and is gone: the carousel
of the organizers' own flyers replaced it, and nothing published the card.
"""

from __future__ import annotations

import datetime as _dt
import io
from pathlib import Path
from typing import Any

#: Portrait slot, matching what organizers already draw their flyers for.
SLIDE_W, SLIDE_H = 1080, 1350
MARGIN = 76

# The same four inks as the site, in the same roles.
STOCK = (243, 232, 210)
INK = (21, 17, 13)
RED = (194, 48, 29)
MUTED_ON_INK = (196, 184, 160)  # cream pulled back, for a credit line on the ink
BLUE = (20, 80, 110)
MUTED = (93, 82, 67)

#: Condensed and heavy, in the order a machine is likely to have one. The last
#: entries are the plain bold faces every box has, so a slide always renders.
_POSTER_FACES = (
    "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf",
    "/usr/share/fonts/opentype/urw-base35/NimbusSansNarrow-Bold.otf",
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)

_GROT_FACES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_GROT_REGULAR = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _font(size: int, faces: tuple[str, ...] = _POSTER_FACES):
    from PIL import ImageFont

    for path in faces:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _tracked(draw, xy, text: str, font, fill, tracking: int = 0) -> int:
    """Draw text with letter spacing. Returns the width drawn.

    Pillow has no tracking, and tracked uppercase is half the vocabulary of a
    bill, so the characters are placed one at a time.
    """
    x, y = xy
    if not tracking:
        draw.text((x, y), text, font=font, fill=fill)
        return int(draw.textlength(text, font=font))
    start = x
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking
    return int(x - start - tracking)


def _tight(draw, x: int, y: int, text: str, font, fill) -> tuple[int, int]:
    """Draw a line with the font's internal leading removed.

    Returns ``(width, height)`` of the ink actually laid down. Stacking display
    type by point size looks right until the size changes between lines: a word
    cut to fill the measure is a different size on every line, so advancing by
    `size * a_guess` had NASHVILLE printing through the bottom of EQUAL and the
    date through the bottom of the count. Measure, then advance.
    """
    bbox = draw.textbbox((0, 0), text, font=font)
    draw.text((x - bbox[0], y - bbox[1]), text, font=font, fill=fill)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _ink_size(draw, text: str, font) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _tracked_width(draw, text: str, font, tracking: int) -> int:
    if not text:
        return 0
    return int(sum(draw.textlength(c, font=font) for c in text) + tracking * (len(text) - 1))


def _font_to_width(draw, text: str, target: int, *, biggest: int, smallest: int = 22, faces=None):
    """The largest size at which ``text`` fits ``target`` pixels on one line.

    Wood type was cut in fixed sizes and the compositor picked the one that
    filled the measure. Same decision, made by bisection.
    """
    faces = faces or _POSTER_FACES
    lo, hi, best = smallest, biggest, _font(smallest, faces)
    while lo <= hi:
        mid = (lo + hi) // 2
        f = _font(mid, faces)
        if draw.textlength(text, font=f) <= target:
            best, lo = f, mid + 1
        else:
            hi = mid - 1
    return best


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    """Greedy wrap measured in pixels rather than characters."""
    lines: list[str] = []
    current = ""
    for word in (text or "").split():
        trial = f"{current} {word}".strip()
        if not current or draw.textlength(trial, font=font) <= max_w:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _when(event: dict[str, Any]) -> str:
    start = event["starts_at"]
    d = _dt.date.fromisoformat(start[:10])
    label = d.strftime("%a %b %-d")
    if event.get("all_day"):
        return label
    hh, mm = start[11:13], start[14:16]
    h = int(hh)
    ampm = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{label}, {h12}:{mm}{ampm}" if mm != "00" else f"{label}, {h12}{ampm}"


def _encode(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90, optimize=True)
    return buf.getvalue()


def render_cover(
    *,
    headline: str,
    subtitle: str,
    count: int,
    bottom: str = "",
    part: int = 1,
    parts: int = 1,
) -> bytes:
    """Slide one of the carousel, set as the head of a bill.

    Carries the instruction a reader needs, because Instagram will not let a
    caption hold a working link: the detail lives in the caption below and
    behind the bio link. Portrait, because the first slide sets the aspect
    ratio every other slide is cropped to, and the organizers' flyers are 4:5.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (SLIDE_W, SLIDE_H), INK)
    draw = ImageDraw.Draw(img)
    measure = SLIDE_W - MARGIN * 2

    f_billing = _font(27, _GROT_FACES)
    w = _tracked_width(draw, "NASHVILLE, TENNESSEE", f_billing, 11)
    _tracked(draw, ((SLIDE_W - w) // 2, 74), "NASHVILLE, TENNESSEE", f_billing, STOCK, 11)

    # The wordmark, a word per line, each cut to fill the measure.
    y = 142
    for word, colour in (("EQUAL", STOCK), ("NASHVILLE", RED)):
        f = _font_to_width(draw, word, measure, biggest=250)
        wd, _ = _ink_size(draw, word, f)
        _, h = _tight(draw, (SLIDE_W - wd) // 2, y, word, f, colour)
        y += h + 16

    # Red band carrying what this is.
    band_top = y + 22
    draw.rectangle([(0, band_top), (SLIDE_W, band_top + 74)], fill=RED)
    f_head = _font(34, _GROT_FACES)
    head = (headline or "Coming up in Nashville").upper()
    w = _tracked_width(draw, head, f_head, 7)
    _tracked(draw, (max(MARGIN, (SLIDE_W - w) // 2), band_top + 21), head, f_head, STOCK, 7)

    # What this post holds and when, as two lines of the same size in the same
    # ink. The count used to be a 250px numeral with the date range under it
    # in 44px red tracking, which on a dark ground was the hardest thing on
    # the slide to read, and the dates are the one fact a reader needs since
    # every cover otherwise looks alike. Cut to the measure together, so the
    # longer line sets the size for both.
    y = band_top + 140
    first = f"{count} EVENT" if count == 1 else f"{count} EVENTS"
    # On a day of several carousels the part goes on the same line as the
    # count, at the same size: two covers with the same count and span read
    # as one post otherwise, and the "Post 1 of 2" in the body text below
    # is too small to settle it.
    if parts > 1:
        first += f" ({part} OF {parts})"
    second = (subtitle or "").strip().upper()
    if second and " TO " in second and not second.startswith(("FROM", "THIS")):
        second = "FROM " + second
    lines = [first, second] if second else [first]
    fonts = [_font_to_width(draw, line, measure, biggest=118) for line in lines]
    f_line = min(fonts, key=lambda f: f.size)
    for line in lines:
        _, h = _tight(draw, MARGIN, y, line, f_line, STOCK)
        y += h + 22
    y += 12

    draw.rectangle([(MARGIN, y), (SLIDE_W - MARGIN, y + 7)], fill=RED)

    msg = bottom or (
        "Full details are in the caption below. "
        "Addresses and registration links are at the link in our bio."
    )
    f_body = _font(37, _GROT_REGULAR)
    yy = y + 46
    for line in _wrap(draw, msg, f_body, measure)[:4]:
        draw.text((MARGIN, yy), line, font=f_body, fill=STOCK)
        yy += 50

    # Cream footer band with the instruction knocked out of it.
    draw.rectangle([(0, SLIDE_H - 104), (SLIDE_W, SLIDE_H)], fill=STOCK)
    f_swipe = _font(32, _GROT_FACES)
    w = _tracked_width(draw, "SWIPE FOR EACH EVENT", f_swipe, 10)
    _tracked(draw, ((SLIDE_W - w) // 2, SLIDE_H - 70), "SWIPE FOR EACH EVENT", f_swipe, INK, 10)

    return _encode(img)


def render_event_slide(event: dict[str, Any], *, credit: str = "") -> bytes:
    """Fallback slide for an event with no usable source image.

    Also the slide used when an organization has asked not to be reposted: the
    facts of a public event are not anyone's property, the artwork is.

    Composed in two passes. The first measures every line, the second places
    them centred in the space between the date band and the credit band. Laying
    them out top-down instead left half the slide empty cream, which on a bill
    reads as a printing error rather than as restraint.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (SLIDE_W, SLIDE_H), STOCK)
    draw = ImageDraw.Draw(img)
    measure = SLIDE_W - MARGIN * 2

    head_h, credit_h = 200, 112
    top, bottom = head_h, SLIDE_H - (credit_h if credit else 0)

    # Pass one: choose sizes and measure.
    title = (event.get("title") or "").upper()
    f_title = _font(100)
    lines = _wrap(draw, title, f_title, measure)
    while len(lines) > 4 and f_title.size > 46:
        f_title = _font(f_title.size - 6)
        lines = _wrap(draw, title, f_title, measure)
    lines = lines[:5]

    block: list[tuple[str, Any, tuple[int, int, int], int]] = []
    for line in lines:
        block.append((line, f_title, INK, 18))
    if block:
        block[-1] = (*block[-1][:3], 40)

    if event.get("venue"):
        f_venue = _font(46, _GROT_FACES)
        venue_lines = _wrap(draw, event["venue"].upper(), f_venue, measure)[:2]
        for i, line in enumerate(venue_lines):
            block.append((line, f_venue, BLUE, 16 if i < len(venue_lines) - 1 else 22))
    if event.get("address"):
        f_addr = _font(38, _GROT_REGULAR)
        for line in _wrap(draw, event["address"], f_addr, measure)[:2]:
            block.append((line, f_addr, MUTED, 14))

    total = 0
    heights = []
    for text, font, _colour, gap in block:
        _, h = _ink_size(draw, text, font)
        heights.append(h)
        total += h + gap
    total -= block[-1][3] if block else 0

    # Pass two: place.
    y = top + max(40, (bottom - top - total) // 2)
    for (text, font, colour, gap), h in zip(block, heights, strict=True):
        _tight(draw, MARGIN, y, text, font, colour)
        y += h + gap

    # Date band across the head, type knocked out of the ink.
    draw.rectangle([(0, 0), (SLIDE_W, head_h - 10)], fill=INK)
    when = _when(event).upper()
    f_when = _font_to_width(draw, when, measure, biggest=80)
    _, when_h = _ink_size(draw, when, f_when)
    _tight(draw, MARGIN, (head_h - 10 - when_h) // 2, when, f_when, STOCK)
    draw.rectangle([(0, head_h - 10), (SLIDE_W, head_h)], fill=RED)

    if credit:
        draw.rectangle([(0, SLIDE_H - credit_h), (SLIDE_W, SLIDE_H)], fill=INK)
        f_credit = _font(34, _GROT_FACES)
        bbox = draw.textbbox((0, 0), credit.upper(), font=f_credit)
        _tracked(
            draw,
            (MARGIN, SLIDE_H - credit_h + (credit_h - (bbox[3] - bbox[1])) // 2 - bbox[1]),
            credit.upper(),
            f_credit,
            STOCK,
            6,
        )

    return _encode(img)


STORY_W, STORY_H = 1080, 1920


def render_story(
    event: dict[str, Any],
    *,
    slide: bytes,
    credit: str = "",
    host: str = "",
    show_title: bool = True,
    show_venue: bool = True,
) -> bytes:
    """A day-of story: the event's own slide framed by "today", the title, and
    where to find the details.

    Stories through the API carry no caption, no tag and no link sticker, so
    this image is the whole message. The middle is the same 1080x1350 slide
    the carousel uses (the organizer's flyer, or the text slide), which is
    why it looks like the rest of the account. Above it: TODAY and the time,
    then the title. Below it: the venue, the credit, and the site on a cream
    band, the same band the cover ends on. When the middle is the text slide,
    which already sets the title, venue and address, the frame repeats
    neither (``show_title`` / ``show_venue``) and carries only the credit.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (STORY_W, STORY_H), INK)
    draw = ImageDraw.Draw(img)
    measure = STORY_W - MARGIN * 2
    top_h = 330  # the slide sits at y=330..1680

    f_brand = _font(26, _GROT_FACES)
    brand = "EQUAL NASHVILLE"
    w = _tracked_width(draw, brand, f_brand, 10)
    _tracked(draw, ((STORY_W - w) // 2, 44), brand, f_brand, STOCK, 10)

    # TODAY in red, the time in cream, one line.
    when = "" if event.get("all_day") else _when(event).split(", ", 1)[-1].upper()
    label = "TODAY" + (f" {when}" if when else "")
    # With no title under it (the text slide carries its own) TODAY fills
    # the band instead of leaving it half empty.
    f_when = _font_to_width(draw, label, measure, biggest=96 if show_title else 150)
    tw, th = _ink_size(draw, "TODAY", f_when)
    _tight(draw, MARGIN, 96, "TODAY", f_when, RED)
    if when:
        gap = int(draw.textlength(" ", font=f_when))
        _tight(draw, MARGIN + tw + gap, 96, when, f_when, STOCK)
    y = 96 + th + 22

    if show_title:
        title = (event.get("title") or "").upper()
        f_title = _font(62)
        lines = _wrap(draw, title, f_title, measure)
        while len(lines) > 2 and f_title.size > 36:
            f_title = _font(f_title.size - 4)
            lines = _wrap(draw, title, f_title, measure)
        for line in lines[:2]:
            _, h = _tight(draw, MARGIN, y, line, f_title, STOCK)
            y += h + 10

    # The slide, exactly as the carousel shows it.
    try:
        middle = Image.open(io.BytesIO(slide)).convert("RGB")
    except Exception as exc:  # a corrupt cached slide must not lose the story
        raise ValueError(f"unreadable slide for story: {exc}") from exc
    if middle.size != (SLIDE_W, SLIDE_H):
        middle = middle.resize((SLIDE_W, SLIDE_H))
    img.paste(middle, (0, top_h))
    draw.rectangle([(0, top_h - 8), (STORY_W, top_h)], fill=RED)

    y = top_h + SLIDE_H + 26
    if show_venue and event.get("venue"):
        f_venue = _font(34, _GROT_FACES)
        venue = _wrap(draw, str(event["venue"]).upper(), f_venue, measure)[:1][0]
        _, h = _tight(draw, MARGIN, y, venue, f_venue, STOCK)
        y += h + 14
    if credit:
        f_credit = _font(26 if show_venue else 30, _GROT_FACES)
        line = credit.upper()
        while _tracked_width(draw, line, f_credit, 5) > measure and len(line) > 12:
            line = line[:-4].rstrip() + "..."
        bbox = draw.textbbox((0, 0), line, font=f_credit)
        _tracked(draw, (MARGIN, y - bbox[1]), line, f_credit, MUTED_ON_INK, 5)

    band_h = 92
    draw.rectangle([(0, STORY_H - band_h), (STORY_W, STORY_H)], fill=STOCK)
    foot = f"DETAILS AT {host.upper()}" if host else "FULL DETAILS AT THE LINK IN OUR BIO"
    f_foot = _font(30, _GROT_FACES)
    w = _tracked_width(draw, foot, f_foot, 9)
    bbox = draw.textbbox((0, 0), foot, font=f_foot)
    _tracked(
        draw,
        ((STORY_W - w) // 2, STORY_H - band_h + (band_h - (bbox[3] - bbox[1])) // 2 - bbox[1]),
        foot,
        f_foot,
        INK,
        9,
    )
    return _encode(img)


OG_W, OG_H = 1200, 630


def render_og(*, tagline: str) -> bytes:
    """The card a link to the site unfurls into, on Facebook or anywhere else.

    1200 by 630 is what Facebook and most everything else want. Set as the head
    of the bill: the wordmark reversed out of ink, the tagline knocked out of a
    red band. Static rather than the day's cover, so a shared link never points
    at an image that has since been rebuilt under a new name.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (OG_W, OG_H), INK)
    draw = ImageDraw.Draw(img)
    margin = 72
    measure = OG_W - margin * 2

    f_billing = _font(24, _GROT_FACES)
    w = _tracked_width(draw, "NASHVILLE, TENNESSEE", f_billing, 10)
    _tracked(draw, ((OG_W - w) // 2, 48), "NASHVILLE, TENNESSEE", f_billing, STOCK, 10)

    y = 96
    for word, colour in (("EQUAL", STOCK), ("NASHVILLE", RED)):
        f = _font_to_width(draw, word, measure, biggest=190)
        wd, _ = _ink_size(draw, word, f)
        _, h = _tight(draw, (OG_W - wd) // 2, y, word, f, colour)
        y += h + 14

    band_top = min(y + 18, OG_H - 150)
    draw.rectangle([(0, band_top), (OG_W, band_top + 64)], fill=RED)
    f_tag = _font(27, _GROT_FACES)
    tag = tagline.upper()
    w = _tracked_width(draw, tag, f_tag, 5)
    while w > measure and f_tag.size > 16:
        f_tag = _font(f_tag.size - 2, _GROT_FACES)
        w = _tracked_width(draw, tag, f_tag, 5)
    _tracked(draw, ((OG_W - w) // 2, band_top + 18), tag, f_tag, STOCK, 5)

    draw.rectangle([(0, OG_H - 70), (OG_W, OG_H)], fill=STOCK)
    f_url = _font(26, _GROT_FACES)
    w = _tracked_width(draw, "EQUALNASHVILLE.COM", f_url, 8)
    _tracked(draw, ((OG_W - w) // 2, OG_H - 49), "EQUALNASHVILLE.COM", f_url, INK, 8)
    return _encode(img)
