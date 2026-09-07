"""Decides when a playing track needs resolving again, and when to say so.

The naive rule - resolve once per track, then cache - is wrong here, because
the first answer is often the worst one. Resolution quality improves in the
seconds after a track starts: the browser extension may still be waking up,
and Chromium may not have built its accessibility tree yet. Caching a
NO_URL from the first attempt leaves the pet insisting it cannot see a
perfectly grabbable track until you skip to the next one.

So verdicts are split. Settled ones will not change on their own and are
cached. Provisional ones are retried on a slow cadence, a bounded number of
times, and only *announced* when the answer actually changes - so retrying
costs a UIA walk, not a wall of duplicate output.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

# These will not improve by asking again: DRM is DRM, a local file is local,
# and a downloadable URL is already the best answer available.
SETTLED = {"DOWNLOADABLE", "DRM", "LOCAL"}

RETRY_AFTER = 3.0      # seconds between attempts on a provisional verdict
MAX_TRIES = 6          # ~18s of trying, which comfortably covers a cold start


@dataclass
class _Seen:
    status: str
    verdict: str
    tries: int
    last_try: float


class Tracker:
    """Per-session resolve bookkeeping. Single-threaded use."""

    def __init__(self, retry_after: float = RETRY_AFTER,
                 max_tries: int = MAX_TRIES) -> None:
        self.retry_after = retry_after
        self.max_tries = max_tries
        self._seen: dict[tuple, _Seen] = {}

    def due(self, np, now: float | None = None) -> bool:
        """Should this session be resolved right now?"""
        now = time.time() if now is None else now
        prev = self._seen.get(np.key)
        if prev is None or prev.status != np.status:
            return True                      # new track, or play/pause flipped
        if prev.verdict in SETTLED:
            return False
        if prev.tries >= self.max_tries:
            return False                     # gave it a fair go
        return (now - prev.last_try) >= self.retry_after

    def record(self, np, verdict: str, now: float | None = None) -> bool:
        """Store the outcome. True if this is news worth announcing."""
        now = time.time() if now is None else now
        prev = self._seen.get(np.key)
        tries = 1 if prev is None or prev.status != np.status else prev.tries + 1
        changed = prev is None or prev.status != np.status or prev.verdict != verdict
        self._seen[np.key] = _Seen(np.status, verdict, tries, now)
        return changed

    def retry_now(self) -> None:
        """Make every provisional entry due again.

        Called when something happened that plausibly changes the answer -
        the extension attaching is the case that matters - so the pet
        corrects itself immediately instead of waiting out the cadence.
        """
        for entry in self._seen.values():
            if entry.verdict not in SETTLED:
                entry.last_try = 0.0
                entry.tries = 0

    def keep_only(self, keys) -> None:
        """Forget sessions that have gone away, so a replay re-announces."""
        alive = set(keys)
        for key in [k for k in self._seen if k not in alive]:
            del self._seen[key]

    def verdict_of(self, np) -> str | None:
        entry = self._seen.get(np.key)
        return entry.verdict if entry else None

    def __len__(self) -> int:
        return len(self._seen)
