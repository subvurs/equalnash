"""One-time repair for events whose year was inferred forward (2026-12-20).

The extraction prompt used to tell the model to pick the year that kept a date
in the future. A caption saying "November 18", posted on November 19, became
2027-11-18: a finished event listed as upcoming, 364 days out. The guard in
extract.py now prevents this, but rows already written need correcting, and
re-running 550 model calls to fix four of them would be wasteful.

Applies the same rule as the live guard: if an event is more than
YEAR_SUSPECT_DAYS after the post that announced it, and pulling the year back
lands it within the accepted window of that post, the earlier date is the real
one. Prints every change; --apply to write.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from equalnash.extract import _SHIFT_MAX, _SHIFT_MIN, YEAR_SUSPECT_DAYS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/equalnash.db")
    ap.add_argument("--apply", action="store_true", help="write the corrections")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    fixed = 0
    for e in conn.execute("SELECT * FROM events ORDER BY starts_at"):
        row = conn.execute(
            "SELECT MIN(p.posted_at) AS first_post FROM event_posts ep"
            " JOIN ig_posts p ON p.id = ep.post_id WHERE ep.event_id = ?",
            (e["id"],),
        ).fetchone()
        if not row or not row["first_post"]:
            continue
        posted = _dt.date.fromisoformat(row["first_post"][:10])
        start = _dt.date.fromisoformat(e["starts_at"][:10])
        if (start - posted).days <= YEAR_SUSPECT_DAYS:
            continue
        try:
            shifted = start.replace(year=start.year - 1)
        except ValueError:
            shifted = start - _dt.timedelta(days=365)
        if not (_SHIFT_MIN <= (shifted - posted).days <= _SHIFT_MAX):
            continue

        new_start = e["starts_at"].replace(e["starts_at"][:10], shifted.isoformat(), 1)
        new_end = (
            e["ends_at"].replace(
                e["ends_at"][:10],
                (_dt.date.fromisoformat(e["ends_at"][:10]).replace(year=shifted.year)).isoformat(),
                1,
            )
            if e["ends_at"]
            else None
        )
        print(f"{e['starts_at'][:10]} -> {shifted}   {e['title'][:52]}")
        print(f"    announced {posted} by the first post, now {(shifted - posted).days:+}d from it")
        if args.apply:
            conn.execute(
                "UPDATE events SET starts_at=?, ends_at=?, updated_at=? WHERE id=?",
                (new_start, new_end, _dt.datetime.now(_dt.UTC).isoformat(), e["id"]),
            )
        fixed += 1

    if args.apply:
        conn.commit()
    conn.close()
    print(f"\n{fixed} event(s) {'corrected' if args.apply else 'would be corrected (dry run)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
