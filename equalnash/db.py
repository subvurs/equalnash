"""SQLite storage.

Four tables, in pipeline order:

``ig_posts``      raw public posts as read from Instagram, one row per media id
``events``        one row per real-world gathering, after deduplication
``event_posts``   which posts mention which event — this is what supplies the
                  @mentions on the published card, so it is a real table rather
                  than a column
``publications``  what we posted where, keyed so a re-run cannot double-post

Event ``status`` values and what they mean:

``draft``     found in a curated source (sources.py). Publishable: those
              accounts were vetted when they were added to the registry.
``pending``   arrived by hashtag submission from an account we do not know.
              Withheld from the site, the feed and the social post until a
              human approves it.
``approved``  a submission a human cleared. Publishable.
``rejected``  a submission a human declined. Kept, never shown, so the same
              post is not re-surfaced on the next run.


"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from .config import get_settings

#: Statuses whose events may appear on the site, in the feed, and in the
#: social roundup. Anything else is withheld.
PUBLISHABLE_STATUSES = ("draft", "approved")


#: Set once the schema has been ensured in this process. Migrations used to
#: live only in init_db(), which read-only paths like the site build never
#: call, so a new column was missing exactly where it was first needed.
_SCHEMA_READY = False


def get_connection(*, ensure: bool = True) -> sqlite3.Connection:
    global _SCHEMA_READY
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(s.database_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if ensure and not _SCHEMA_READY:
        conn.close()
        init_db()
        conn = sqlite3.connect(s.database_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    global _SCHEMA_READY
    _SCHEMA_READY = True
    conn = get_connection(ensure=False)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ig_posts (
            id             TEXT PRIMARY KEY,
            account        TEXT NOT NULL,
            caption        TEXT NOT NULL DEFAULT '',
            posted_at      TEXT NOT NULL,
            permalink      TEXT NOT NULL DEFAULT '',
            media_type     TEXT NOT NULL DEFAULT '',
            like_count     INTEGER DEFAULT 0,
            comments_count INTEGER DEFAULT 0,
            fetched_at     TEXT NOT NULL,
            extracted_at   TEXT,
            media_url      TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_posts_account ON ig_posts(account);
        CREATE INDEX IF NOT EXISTS idx_posts_posted  ON ig_posts(posted_at);
        CREATE INDEX IF NOT EXISTS idx_posts_todo    ON ig_posts(extracted_at);

        CREATE TABLE IF NOT EXISTS events (
            id          TEXT PRIMARY KEY,
            title       TEXT NOT NULL,
            starts_at   TEXT NOT NULL,
            ends_at     TEXT,
            all_day     INTEGER DEFAULT 0,
            venue       TEXT DEFAULT '',
            address     TEXT DEFAULT '',
            description TEXT DEFAULT '',
            cost        TEXT DEFAULT '',
            registration_url TEXT DEFAULT '',
            confidence  REAL DEFAULT 0.0,
            status      TEXT NOT NULL DEFAULT 'draft',
            category    TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_start  ON events(starts_at);
        CREATE INDEX IF NOT EXISTS idx_events_status ON events(status);

        CREATE TABLE IF NOT EXISTS event_posts (
            event_id TEXT NOT NULL,
            post_id  TEXT NOT NULL,
            account  TEXT NOT NULL,
            is_canonical INTEGER DEFAULT 0,
            PRIMARY KEY (event_id, post_id),
            FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_ep_event ON event_posts(event_id);

        CREATE TABLE IF NOT EXISTS sources (
            username    TEXT PRIMARY KEY,
            status      TEXT NOT NULL DEFAULT 'active',
            note        TEXT NOT NULL DEFAULT '',
            allow_image_reuse INTEGER NOT NULL DEFAULT 1,
            added_at    TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS approvals (
            day          TEXT PRIMARY KEY,
            ref          TEXT NOT NULL,
            requested_at TEXT NOT NULL,
            decision     TEXT,
            decided_at   TEXT,
            decided_by   TEXT DEFAULT '',
            message_id   TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS publications (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            kind         TEXT NOT NULL,
            publish_key  TEXT NOT NULL,
            target_ref   TEXT NOT NULL DEFAULT '',
            payload      TEXT NOT NULL DEFAULT '',
            published_at TEXT NOT NULL,
            UNIQUE (kind, publish_key)
        );
        """
    )
    # Migration for approvals tables created before message_id existed.
    try:
        conn.execute("ALTER TABLE approvals ADD COLUMN message_id TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already present

    # Migration for databases created before media_url existed.
    try:
        conn.execute("ALTER TABLE ig_posts ADD COLUMN media_url TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already present

    # Migration for events stored before categories existed (2026-12-30).
    # Empty means "not yet categorized"; `equalnash categorize` fills it.
    try:
        conn.execute("ALTER TABLE events ADD COLUMN category TEXT NOT NULL DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already present

    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ------------------------------------------------------------------ posts


def save_posts(posts: list[Any]) -> tuple[int, int]:
    """Upsert raw posts. Returns ``(new, updated)``.

    Captions are refreshed on re-read because organizers edit them, often to
    add or correct the time of the event.

    ``media_url`` is written on every path, including the first insert. It used
    to be set only when a post was re-read with an unchanged caption, so a
    post's flyer was missing on the day it was first seen and only appeared a
    day later; a post that fell out of the per-account fetch window before that
    second read never got one at all. Instagram's CDN URLs are signed and
    expire, so the freshest value always wins.
    """
    conn = get_connection()
    new = updated = 0
    for p in posts:
        row = conn.execute("SELECT caption FROM ig_posts WHERE id = ?", (p.id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO ig_posts (id, account, caption, posted_at, permalink, media_type,"
                " like_count, comments_count, fetched_at, media_url)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    p.id,
                    p.account,
                    p.caption,
                    p.timestamp,
                    p.permalink,
                    p.media_type,
                    p.like_count,
                    p.comments_count,
                    _now(),
                    getattr(p, "media_url", ""),
                ),
            )
            new += 1
        else:
            if row["caption"] != p.caption:
                # Caption changed: clear the extraction stamp so it is re-read.
                conn.execute(
                    "UPDATE ig_posts SET caption=?, like_count=?, comments_count=?,"
                    " fetched_at=?, media_url=?, extracted_at=NULL WHERE id=?",
                    (
                        p.caption,
                        p.like_count,
                        p.comments_count,
                        _now(),
                        getattr(p, "media_url", ""),
                        p.id,
                    ),
                )
                updated += 1
            else:
                conn.execute(
                    "UPDATE ig_posts SET like_count=?, comments_count=?, fetched_at=?,"
                    " media_url=? WHERE id=?",
                    (p.like_count, p.comments_count, _now(), getattr(p, "media_url", ""), p.id),
                )
    conn.commit()
    conn.close()
    return new, updated


def posts_needing_extraction(
    limit: int = 200, *, not_before: str | None = None
) -> list[sqlite3.Row]:
    """Unprocessed posts, newest first.

    Newest-first matters: the most recent posts are the ones most likely to
    describe an event that has not happened yet, so a run that is cut short
    still did the valuable work.
    """
    conn = get_connection()
    if not_before:
        rows = conn.execute(
            "SELECT * FROM ig_posts WHERE extracted_at IS NULL AND posted_at >= ?"
            " ORDER BY posted_at DESC LIMIT ?",
            (not_before, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ig_posts WHERE extracted_at IS NULL ORDER BY posted_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    conn.close()
    return rows


def skip_posts_older_than(cutoff: str) -> int:
    """Mark ancient unprocessed posts as done without spending a model call.

    Returns the number skipped. They stay in the table — the raw record is
    still the audit trail for anything we publish.
    """
    conn = get_connection()
    cur = conn.execute(
        "UPDATE ig_posts SET extracted_at=? WHERE extracted_at IS NULL AND posted_at < ?",
        (_now(), cutoff),
    )
    n = cur.rowcount
    conn.commit()
    conn.close()
    return n


def mark_extracted(post_ids: list[str]) -> None:
    if not post_ids:
        return
    conn = get_connection()
    conn.executemany(
        "UPDATE ig_posts SET extracted_at=? WHERE id=?", [(_now(), p) for p in post_ids]
    )
    conn.commit()
    conn.close()


# ----------------------------------------------------------------- events


def upsert_event(event: dict[str, Any], post_ids: list[tuple[str, str]]) -> str:
    """Insert or update one event and its contributing posts.

    ``post_ids`` is ``[(post_id, account), ...]``; the first is treated as
    canonical. Re-running with an overlapping set adds the new posts rather
    than replacing them, which is how a second organization's announcement
    joins an event we already knew about.
    """
    conn = get_connection()
    now = _now()
    exists = conn.execute("SELECT id FROM events WHERE id=?", (event["id"],)).fetchone()
    if exists:
        # A category set by hand (`equalnash category`) outranks the model's
        # next guess, so an update only fills an empty one.
        conn.execute(
            "UPDATE events SET title=?, starts_at=?, ends_at=?, all_day=?, venue=?, address=?,"
            " description=?, cost=?, registration_url=?, confidence=?, updated_at=?,"
            " category=CASE WHEN category='' THEN ? ELSE category END WHERE id=?",
            (
                event["title"],
                event["starts_at"],
                event.get("ends_at"),
                int(event.get("all_day", 0)),
                event.get("venue", ""),
                event.get("address", ""),
                event.get("description", ""),
                event.get("cost", ""),
                event.get("registration_url", ""),
                float(event.get("confidence", 0.0)),
                now,
                event.get("category", ""),
                event["id"],
            ),
        )
    else:
        conn.execute(
            "INSERT INTO events (id,title,starts_at,ends_at,all_day,venue,address,description,"
            " cost,registration_url,confidence,status,category,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                event["id"],
                event["title"],
                event["starts_at"],
                event.get("ends_at"),
                int(event.get("all_day", 0)),
                event.get("venue", ""),
                event.get("address", ""),
                event.get("description", ""),
                event.get("cost", ""),
                event.get("registration_url", ""),
                float(event.get("confidence", 0.0)),
                event.get("status", "draft"),
                event.get("category", ""),
                now,
                now,
            ),
        )
    for i, (pid, account) in enumerate(post_ids):
        conn.execute(
            "INSERT OR IGNORE INTO event_posts (event_id, post_id, account, is_canonical)"
            " VALUES (?,?,?,?)",
            (event["id"], pid, account, 1 if i == 0 else 0),
        )
    conn.commit()
    conn.close()
    return event["id"]


def list_events(
    *,
    since: str | None = None,
    until: str | None = None,
    status: str | None = None,
    publishable_only: bool = True,
) -> list[dict[str, Any]]:
    """Events in a window, each with the accounts that announced it.

    ``publishable_only`` defaults to True so that nothing awaiting review can
    reach the site by accident. Review tooling passes False.
    """
    conn = get_connection()
    q = "SELECT * FROM events WHERE 1=1"
    args: list[Any] = []
    if publishable_only:
        placeholders = ",".join("?" for _ in PUBLISHABLE_STATUSES)
        q += f" AND status IN ({placeholders})"
        args.extend(PUBLISHABLE_STATUSES)
    if since:
        q += " AND starts_at >= ?"
        args.append(since)
    if until:
        q += " AND starts_at <= ?"
        args.append(until)
    if status:
        q += " AND status = ?"
        args.append(status)
    q += " ORDER BY starts_at ASC"
    out = []
    for row in conn.execute(q, args).fetchall():
        ev = dict(row)
        srcs = conn.execute(
            "SELECT ep.account, ep.is_canonical, ep.post_id, p.permalink, p.posted_at,"
            " p.media_url"
            " FROM event_posts ep LEFT JOIN ig_posts p ON p.id = ep.post_id"
            " WHERE ep.event_id=? ORDER BY p.posted_at ASC, ep.account",
            (ev["id"],),
        ).fetchall()
        # One organization often posts about its own event more than once.
        # Keep every post as provenance, but credit each account once: the
        # list drives the @mentions on the published card, and Instagram
        # counts a repeated handle against the 20-mention cap.
        seen_accounts: set[str] = set()
        unique_sources = []
        for s_row in srcs:
            if s_row["account"] in seen_accounts:
                continue
            seen_accounts.add(s_row["account"])
            unique_sources.append(dict(s_row))
        ev["sources"] = unique_sources
        ev["accounts"] = [s["account"] for s in unique_sources]
        ev["posts"] = [dict(s) for s in srcs]  # every post, for the detail page
        ev["post_count"] = len(srcs)
        ev["org_count"] = len(unique_sources)
        out.append(ev)
    conn.close()
    return out


def set_event_category(event_id: str, category: str) -> None:
    conn = get_connection()
    conn.execute(
        "UPDATE events SET category=?, updated_at=? WHERE id=?", (category, _now(), event_id)
    )
    conn.commit()
    conn.close()


def events_missing_category(*, since: str | None = None) -> list[dict[str, Any]]:
    """Events stored before categories existed, or whose extraction left it
    blank. Upcoming only by default: the filter pages show what is ahead."""
    return [
        e
        for e in list_events(since=since, publishable_only=False)
        if not e.get("category") and e.get("status") != "rejected"
    ]


def set_event_status(event_id: str, status: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE events SET status=?, updated_at=? WHERE id=?", (status, _now(), event_id))
    conn.commit()
    conn.close()


# ----------------------------------------------------------- publications


def already_published(kind: str, publish_key: str) -> bool:
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM publications WHERE kind=? AND publish_key=?", (kind, publish_key)
    ).fetchone()
    conn.close()
    return row is not None


def published_on(kind: str, day: str) -> bool:
    """Whether anything of ``kind`` went out on ``day``.

    Keys are the day for a single post and ``day/N`` for the Nth carousel of a
    day that needed several; both count.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM publications WHERE kind=? AND (publish_key=? OR publish_key LIKE ?)",
        (kind, day, day + "/%"),
    ).fetchone()
    conn.close()
    return row is not None


def claim_publication(kind: str, publish_key: str) -> bool:
    """Take the row for a publication BEFORE calling Instagram.

    True if this caller now owns it; False if a row already exists, whether a
    finished publication or another sender's claim made moments ago. The
    UNIQUE (kind, publish_key) constraint is what makes this atomic. Without
    it, two senders running a few seconds apart on 2027-01-01 both found no
    record for the third carousel and both posted it.
    """
    conn = get_connection()
    cur = conn.execute(
        "INSERT OR IGNORE INTO publications (kind, publish_key, target_ref, payload, published_at)"
        " VALUES (?,?,?,?,?)",
        (kind, publish_key, "", json.dumps({"claimed": True}), _now()),
    )
    conn.commit()
    conn.close()
    return cur.rowcount == 1


def release_claim(kind: str, publish_key: str) -> None:
    """Give a claim back when the call to Instagram failed, so the next run
    may try again. Only an unfinished claim (no target_ref) is removed."""
    conn = get_connection()
    conn.execute(
        "DELETE FROM publications WHERE kind=? AND publish_key=? AND target_ref=''",
        (kind, publish_key),
    )
    conn.commit()
    conn.close()


def record_publication(kind: str, publish_key: str, target_ref: str, payload: Any = None) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO publications (kind, publish_key, target_ref, payload, published_at)"
        " VALUES (?,?,?,?,?)",
        (kind, publish_key, target_ref, json.dumps(payload) if payload is not None else "", _now()),
    )
    conn.commit()
    conn.close()


# ----------------------------------------------------------- approvals
#
# One row per posting day. The run inserts it when it emails the post for
# approval; the reply checker fills in the decision. A day with no row was
# never offered; a row with no decision is still waiting.


def get_approval(day: str) -> dict[str, Any] | None:
    conn = get_connection()
    row = conn.execute("SELECT * FROM approvals WHERE day=?", (day,)).fetchone()
    conn.close()
    return dict(row) if row else None


def record_approval_request(day: str, ref: str, message_id: str = "") -> None:
    conn = get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO approvals (day, ref, requested_at, message_id) VALUES (?,?,?,?)",
        (day, ref, _now(), message_id),
    )
    conn.commit()
    conn.close()


def record_approval_decision(day: str, decision: str, decided_by: str = "") -> None:
    conn = get_connection()
    conn.execute(
        "UPDATE approvals SET decision=?, decided_at=?, decided_by=? WHERE day=?",
        (decision, _now(), decided_by, day),
    )
    conn.commit()
    conn.close()


# ------------------------------------------------------------- sources
#
# The registry in sources.py is the built-in list; this table is what a human
# adds afterwards, so the account list can change without a code edit and a
# deploy. A row here overrides a built-in of the same name, which is how an
# account gets retired without deleting the record of it having been there.


def list_source_overrides() -> list[dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute("SELECT * FROM sources ORDER BY username").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def upsert_source(
    username: str, *, status: str = "active", note: str = "", allow_image_reuse: bool = True
) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO sources (username, status, note, allow_image_reuse, added_at)"
        " VALUES (?,?,?,?,?)"
        " ON CONFLICT(username) DO UPDATE SET status=excluded.status, note=excluded.note,"
        " allow_image_reuse=excluded.allow_image_reuse",
        (username, status, note, int(allow_image_reuse), _now()),
    )
    conn.commit()
    conn.close()


def delete_approval(day: str) -> bool:
    """Drop a day's request, e.g. one recorded by a bug. Returns whether it existed."""
    conn = get_connection()
    n = conn.execute("DELETE FROM approvals WHERE day=?", (day,)).rowcount
    conn.commit()
    conn.close()
    return n > 0


def delete_source_override(username: str) -> bool:
    """Drop an override row. Returns whether one existed."""
    conn = get_connection()
    cur = conn.execute("DELETE FROM sources WHERE username=?", (username,))
    n = cur.rowcount
    conn.commit()
    conn.close()
    return n > 0


def merge_events(keep_id: str, drop_id: str) -> None:
    """Fold ``drop_id`` into ``keep_id``: move its provenance, fill its gaps.

    Used by the re-merge pass. Provenance moves rather than being discarded,
    so the surviving event still credits every account that announced it.
    """
    conn = get_connection()
    keep = conn.execute("SELECT * FROM events WHERE id=?", (keep_id,)).fetchone()
    drop = conn.execute("SELECT * FROM events WHERE id=?", (drop_id,)).fetchone()
    if keep is None or drop is None:
        conn.close()
        return
    updates = {}
    for field in (
        "venue",
        "address",
        "description",
        "cost",
        "registration_url",
        "ends_at",
        "category",
    ):
        if not keep[field] and drop[field]:
            updates[field] = drop[field]
    # A longer description is usually the more complete announcement.
    if drop["description"] and len(drop["description"]) > len(keep["description"] or ""):
        updates["description"] = drop["description"]
    # A known clock time beats an all-day placeholder.
    if keep["all_day"] and not drop["all_day"]:
        updates["starts_at"] = drop["starts_at"]
        updates["all_day"] = 0
    if updates:
        sets = ", ".join(f"{k}=?" for k in updates)
        conn.execute(
            f"UPDATE events SET {sets}, updated_at=? WHERE id=?",
            (*updates.values(), _now(), keep_id),
        )
    conn.execute(
        "UPDATE OR IGNORE event_posts SET event_id=?, is_canonical=0 WHERE event_id=?",
        (keep_id, drop_id),
    )
    conn.execute("DELETE FROM event_posts WHERE event_id=?", (drop_id,))
    conn.execute("DELETE FROM events WHERE id=?", (drop_id,))
    conn.commit()
    conn.close()


def submission_already_seen(post_id: str) -> bool:
    """Whether a submitted post has already been through extraction.

    Stops a post that was reviewed and rejected from being re-surfaced every
    day for as long as it stays inside the hashtag's 24-hour window.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM ig_posts WHERE id=? AND extracted_at IS NOT NULL", (post_id,)
    ).fetchone()
    conn.close()
    return row is not None


def pending_events() -> list[dict[str, Any]]:
    """Submissions waiting on a human, soonest first."""
    return list_events(status="pending", publishable_only=False)


def published_media_ids() -> set[str]:
    """Media ids of posts we published ourselves.

    The caption now ends with the submission hashtag so organizations know how
    to get listed, which means our own post appears in the hashtag search we
    read submissions from. Without this the pipeline would ingest its own
    output, re-extract the events it had just announced, and file them for
    review as if a stranger had sent them.
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT target_ref FROM publications WHERE kind IN ('instagram','facebook')"
    ).fetchall()
    conn.close()
    return {r["target_ref"] for r in rows if r["target_ref"]}
