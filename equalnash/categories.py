"""The fixed list of event categories.

Fixed on purpose. The extractor is asked to pick one of these for every event
it finds; a free-text category would give a different spelling for every
caption and nothing to filter on. The list is short enough to fit on one chip
row and broad enough that a Nashville community event lands somewhere.
``community`` is the catch-all and the fallback for anything the model names
that is not on the list.

Slugs are URL segments (``/category/<slug>.html``) and database values, so
they never change once events carry them; labels are what the site prints and
may be reworded freely.
"""

from __future__ import annotations

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("mutual-aid", "Mutual aid"),
    ("labor", "Labor"),
    ("faith", "Faith"),
    ("immigration", "Immigration"),
    ("lgbtq", "LGBTQ"),
    ("housing", "Housing"),
    ("voting", "Voting and civic"),
    ("justice", "Justice"),
    ("arts", "Arts and culture"),
    ("youth", "Youth and family"),
    ("health", "Health"),
    ("environment", "Environment"),
    ("education", "Education"),
    ("community", "Community"),
)

FALLBACK = "community"

_LABELS = dict(CATEGORIES)
SLUGS: tuple[str, ...] = tuple(s for s, _ in CATEGORIES)


def label_for(slug: str) -> str:
    """Printable name for a slug; the fallback's name for anything unknown."""
    return _LABELS.get(slug or "", _LABELS[FALLBACK])


def normalize(value: object) -> str:
    """Coerce whatever a model or a person typed into a slug on the list.

    Accepts the slug, the label, or a few obvious variants ("LGBTQ+",
    "Mutual Aid", "civic"). Anything else becomes the fallback rather than an
    empty value, so every event has exactly one category and the filter pages
    between them cover the whole calendar.
    """
    if not isinstance(value, str):
        return FALLBACK
    v = value.strip().lower().replace("_", "-").replace(" ", "-").rstrip("+")
    if v in _LABELS:
        return v
    by_label = {lab.lower().replace(" ", "-"): s for s, lab in CATEGORIES}
    if v in by_label:
        return by_label[v]
    aliases = {
        "mutualaid": "mutual-aid",
        "aid": "mutual-aid",
        "worker": "labor",
        "workers": "labor",
        "union": "labor",
        "religion": "faith",
        "religious": "faith",
        "church": "faith",
        "worship": "faith",
        "immigrant": "immigration",
        "immigrants": "immigration",
        "refugee": "immigration",
        "lgbt": "lgbtq",
        "lgbtqia": "lgbtq",
        "queer": "lgbtq",
        "pride": "lgbtq",
        "tenant": "housing",
        "tenants": "housing",
        "homeless": "housing",
        "homelessness": "housing",
        "civic": "voting",
        "vote": "voting",
        "election": "voting",
        "elections": "voting",
        "policing": "justice",
        "police": "justice",
        "criminal-justice": "justice",
        "racial-justice": "justice",
        "civil-rights": "justice",
        "art": "arts",
        "culture": "arts",
        "music": "arts",
        "family": "youth",
        "kids": "youth",
        "children": "youth",
        "students": "education",
        "school": "education",
        "schools": "education",
        "climate": "environment",
        "wellness": "health",
        "healthcare": "health",
        "mental-health": "health",
        "general": "community",
        "other": "community",
    }
    return aliases.get(v, FALLBACK)


def prompt_list() -> str:
    """The list as the extraction prompt states it."""
    return ", ".join(f'"{s}"' for s in SLUGS)
