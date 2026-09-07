"""What has already been grabbed, so the cat stops offering it back.

Keyed on the canonical URL, which is stable for a given track once
resolve.canonicalize() has stripped the playlist and tracking noise - the
same video reached from a mix, a search result, or a direct link all reduce
to the same key.

Stored as JSON Lines next to the audio rather than in the project: the index
describes the contents of one folder, so pointing --out somewhere else
should find that folder's own history. Append-only, so a crash mid-write
costs at most the last line, and a corrupt line is skipped rather than
taking the whole file down with it.

Presence in the index is not proof the file is still there - people move and
delete things - so every lookup re-checks the path on disk. A track whose
file has gone becomes grabbable again.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass

FILENAME = ".tomp3-library.jsonl"


@dataclass
class Entry:
    url: str
    path: str
    title: str = ""
    at: float = 0.0        # epoch seconds, supplied by the caller

    @property
    def exists(self) -> bool:
        return bool(self.path) and os.path.exists(self.path)


class Library:
    """Index of grabbed tracks. Safe to call from any thread."""

    def __init__(self, out_dir: str) -> None:
        self.out_dir = out_dir
        self.path = os.path.join(out_dir, FILENAME)
        self._lock = threading.Lock()
        self._by_url: dict[str, Entry] = {}
        self.load()

    # -- reading ----------------------------------------------------------
    def load(self) -> int:
        """Read the index. Missing file is normal; bad lines are skipped."""
        found: dict[str, Entry] = {}
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw = json.loads(line)
                        if isinstance(raw, dict) and raw.get("url"):
                            e = Entry(url=raw["url"], path=raw.get("path", ""),
                                      title=raw.get("title", ""),
                                      at=float(raw.get("at") or 0.0))
                            found[e.url] = e     # later lines win
                    except (ValueError, TypeError):
                        continue                  # one bad line, not the file
        except OSError:
            pass
        with self._lock:
            self._by_url = found
        return len(found)

    def get(self, url: str) -> Entry | None:
        with self._lock:
            return self._by_url.get(url)

    def have(self, url: str) -> Entry | None:
        """The entry only if its file is still on disk."""
        e = self.get(url)
        return e if (e is not None and e.exists) else None

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_url)

    # -- writing ----------------------------------------------------------
    def add(self, url: str, path: str, title: str = "", at: float = 0.0) -> Entry:
        e = Entry(url=url, path=path, title=title, at=at)
        with self._lock:
            self._by_url[url] = e
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(asdict(e), ensure_ascii=False) + "\n")
        except OSError:
            pass          # an unwritable index must not break the download
        return e
