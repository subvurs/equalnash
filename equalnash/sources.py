"""The account registry.

Curated by hand on 2026-12-19 from @equalnash's following list, then screened
against the Graph API. Status reflects what `business_discovery` actually
returned, not what the account looks like in the app:

Notes are a plain descriptor of what an organization does, and nothing more.
They used to carry our own assessment of each account, including how often it
posts and in one case whether to trust it, which is a fair working judgment and
not something to publish in a public repository about somebody else.

* ``active``     — readable and posted within the last 45 days
* ``dormant``    — readable but long silent; kept so it is not re-added by
                   mistake, and so a revival is noticed
* ``unreadable`` — `business_discovery` returns "Invalid user id", which means
                   the handle is not a professional account, was renamed, or
                   does not exist

Only ``active`` accounts are polled. Promoting an account is a one-word edit.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Stored as the account on an event that arrived by hashtag. Instagram's
#: hashtag search returns no username, so there is no handle to record and this
#: placeholder stands in its place. It is NOT a real account: instagram.com has
#: a live, unrelated user at /submitted/, so it must never be rendered as a
#: handle or mentioned in a caption.
SUBMISSION_ACCOUNT = "submitted"

#: What a submission is credited as, in place of a handle we were never given.
SUBMISSION_CREDIT = "Submitted via #equalnashville"


@dataclass(frozen=True)
class Source:
    username: str
    status: str  # active | dormant | unreadable
    note: str = ""
    #: Whether their own flyer may be reused as a carousel slide. Set False
    #: if an organization asks not to be reposted; their events still appear,
    #: on a typographic slide built from the facts.
    allow_image_reuse: bool = True

    @property
    def is_active(self) -> bool:
        return self.status == "active"


SOURCES: tuple[Source, ...] = (
    # --- active -----------------------------------------------------------
    Source("musiccitymigrawatch", "active", "immigration rapid response"),
    Source("tnimmigrant", "active", "TIRRC main account"),
    Source("tnjfon", "active", "Justice for Our Neighbors; legal clinics"),
    Source("mhrc_nashville", "active", "Metro Human Relations Commission"),
    Source("standupnashville", "active", "labor and housing coalition"),
    Source("nicenashville", "active", "Nashville Immigrant and Community Empowerment"),
    Source("tndisability", "active", "disability coalition"),
    Source("hrc_nash", "active", "LGBTQ advocacy"),
    Source("workersdignityproject", "active", "workers' rights"),
    Source("conexionamericas", "active", "Latino family services"),
    Source("bittersoutherner", "active", "regional magazine"),
    Source("tnjustice", "active", "TN Justice Center"),
    Source("amactn", "active", "education advocacy"),
    Source("opentablenashville", "active", "houselessness outreach"),
    Source("thenashvillefoodproject", "active", "food security; volunteer shifts"),
    Source("fiskjlc", "active", "Fisk John Lewis Center; panels and forums"),
    Source("apimidtn", "active", "API Middle TN; socials and markets"),
    Source("oasiscenternashville", "active", "youth services"),
    Source("noah.nashville", "active", "NOAH coalition"),
    Source("tirrcvotes", "active", "TIRRC civic engagement arm"),
    Source("nashvillemlkday", "active", "MLK Day organizing"),
    Source("tnrights", "active", "ACLU of Tennessee"),
    # --- dormant ----------------------------------------------------------
    Source("housingforalltn", "dormant", "last post 2026-10-28"),
    Source("noah_action", "dormant", "last post 2021-06-01"),
    Source("nashvillecommunitygardens", "dormant", "last post 2024-02-01; 4 posts total"),
    Source("nashville_api_aa", "dormant", "last post 2021-03-20"),
    Source("blm_nashville", "dormant", "last post 2022-06-09"),
    Source("nlc_nashville", "dormant", "last post 2023-04-25"),
    # --- unreadable -------------------------------------------------------
    Source("nashvilleprotests", "unreadable", "code 110; not a professional account or renamed"),
    Source("nashimmigrants", "unreadable", "code 110"),
    Source("tnnaacp3", "unreadable", "code 110"),
    Source("tnequality", "unreadable", "code 110; worth finding the current handle"),
    Source("tnnaacpycd", "unreadable", "code 110"),
    Source("sunrisemvmttn", "unreadable", "code 110; worth finding the current handle"),
)


def all_sources() -> list[Source]:
    """The built-in registry with any database overrides applied.

    ``SOURCES`` above is the list this project shipped with. Everything added
    afterwards lives in the database, so the account list can change without a
    code edit and a deploy, and so a human can do it without going through a
    developer. A row in the database wins over a built-in of the same name,
    which is how an account is retired without losing the record that it was
    once read.

    Falls back to the built-in list alone if the database cannot be reached:
    the daily fetch must not fail because of a registry lookup, and the
    built-ins are a safe, known-good set.
    """
    from . import db

    try:
        overrides = {row["username"]: row for row in db.list_source_overrides()}
    except Exception as exc:  # a registry lookup must never stop the pipeline
        print(f"[sources] could not read overrides ({exc}); using the built-in list")
        return list(SOURCES)

    merged: dict[str, Source] = {s.username: s for s in SOURCES}
    for name, row in overrides.items():
        merged[name] = Source(
            username=name,
            status=row["status"],
            note=row["note"],
            allow_image_reuse=bool(row["allow_image_reuse"]),
        )
    return sorted(merged.values(), key=lambda s: (s.status != "active", s.username))


def builtin_usernames() -> set[str]:
    return {s.username for s in SOURCES}


def active_sources() -> list[Source]:
    return [s for s in all_sources() if s.is_active]


def by_status(status: str) -> list[Source]:
    return [s for s in all_sources() if s.status == status]


def is_submission(account: str) -> bool:
    return account == SUBMISSION_ACCOUNT


def credit_for(account: str) -> dict[str, str]:
    """How to name and link an account that announced an event.

    A submission has no handle, so it gets a label and no profile link. Linking
    one anyway sent readers to instagram.com/submitted/, which belongs to
    somebody who has nothing to do with Nashville.
    """
    if is_submission(account):
        return {"label": SUBMISSION_CREDIT, "profile": ""}
    return {"label": "@" + account, "profile": f"https://www.instagram.com/{account}/"}


def allows_image_reuse(username: str) -> bool:
    """Whether this account's artwork may be reused. Unknown accounts: no."""
    for s in all_sources():
        if s.username == username:
            return s.allow_image_reuse
    return False
