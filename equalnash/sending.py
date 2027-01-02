"""One sender at a time.

On 2027-01-01 the approval checker was run by hand at 14:58 and by its timer
at 15:00. The timer's run began while the first was still waiting for
Instagram to accept the third carousel, saw no record for it yet, and posted
it again. Two guards, either of which alone would have prevented it:

* a process lock (``sending()``), so a second sender exits instead of
  running alongside the first;
* a claim on the publication row *before* the call to Instagram
  (``db.claim_publication``), so even two concurrent senders cannot both
  believe a post is theirs to make.
"""

from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import get_settings


class Busy(RuntimeError):
    """Another sender holds the lock."""


@contextmanager
def sending() -> Iterator[None]:
    """Hold the sender lock for the block; raise :class:`Busy` if it is held."""
    path = Path(get_settings().data_dir).expanduser() / ".sending.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy("another sender is running") from exc
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
