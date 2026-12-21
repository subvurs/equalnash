"""Typographic normalization for text we did not write.

Titles, venues and descriptions arrive from an organizer's caption by way of the
model, carrying whatever punctuation and decoration the caption had. Both
surfaces this project publishes are typographically plain by choice: the
Instagram caption because it is plain text in a screen reader's hands, and the
site because its whole visual argument is restraint. One implementation, used
by both, so they cannot drift apart.

Two rules:

* **Dashes.** En and em dashes become a spaced hyphen, EXCEPT between digits,
  where the dash is a range and a spaced hyphen would misread: "ages 7-18", not
  "ages 7 - 18". Observed in the corpus on 2026-12-20: three event titles, one
  venue ("Scarritt Bennett Center - Laskey Hall") and one age range.
* **Emoji.** Removed, along with the variation selectors and joiners that
  decorate them. The corpus carries none today, so this is insurance rather
  than a fix, and it is cheap insurance: one emoji in a title would otherwise
  be the single loudest thing on the page.

This normalizes presentation, never meaning. The stored row keeps whatever the
organizer wrote, and the post it came from is one click away on every listing.
"""

from __future__ import annotations

import re

#: Pictographs, dingbats, symbols, arrows, flags, and the invisible characters
#: that bind them together. Deliberately does not touch ordinary punctuation.
_EMOJI = re.compile(
    "["
    "\U0001f000-\U0001faff"  # pictographs, emoticons, transport, symbols, flags
    "←-⇿"  # arrows
    "⌀-⏿"  # technical (watch, hourglass, play symbols)
    "①-⓿"  # enclosed alphanumerics
    "■-➿"  # geometric shapes, misc symbols, dingbats
    "⬀-⯿"  # extra arrows and stars
    "〰〽㊗㊙"
    "︎️"  # variation selectors
    "‍"  # zero-width joiner
    "]+"
)

_RANGE_DASH = re.compile(r"(?<=\d)\s*[–—]\s*(?=\d)")
_OTHER_DASH = re.compile(r"\s*[–—]\s*")
_SPACES = re.compile(r"[ \t]{2,}")


def plain(text: str | None) -> str:
    """Normalize one string for display. Safe on None and on empty input."""
    if not text:
        return ""
    out = _EMOJI.sub("", text)
    out = _RANGE_DASH.sub("-", out)
    out = _OTHER_DASH.sub(" - ", out)
    out = _SPACES.sub(" ", out)
    # Emoji removal can leave a stranded separator at either end.
    return out.strip(" \t ")


#: Fields carrying organizer prose, normalized wherever an event is rendered.
PROSE_FIELDS = ("title", "venue", "address", "description", "cost")


def plain_event(event: dict) -> dict:
    """A copy of ``event`` with its organizer-written fields normalized."""
    out = dict(event)
    for field in PROSE_FIELDS:
        if field in out:
            out[field] = plain(out.get(field))
    return out
