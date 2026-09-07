"""Keep yt-dlp current in a frozen build.

yt-dlp is the part that actually talks to YouTube, and it needs updating
every few weeks as sites change. A PyInstaller build pins whatever version
it was frozen with, so without this the app works for a month and then
quietly stops - on someone else's machine, where nobody can pip install a
fix.

The trick is that a wheel is a zip of importable packages, so a newer
yt-dlp can simply be unpacked into a writable cache and put ahead of the
bundled copy on sys.path. Nothing is compiled and nothing is installed.

Deliberately split in two:

  activate()  runs at startup, is offline, and only ever prepends a version
              already sitting in the cache.
  refresh()   runs on a background thread and downloads for *next* launch.

Swapping a module that is already imported is not safe, so an update never
takes effect in the session that fetched it. That also means a bad download
cannot break the running app.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
import zipfile

PYPI = "https://pypi.org/pypi/yt-dlp/json"
CACHE = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                     "tomp3", "ytdlp")
TIMEOUT = 20


def parse_version(text: str) -> tuple:
    """yt-dlp uses date versions like 2026.08.19. Tolerate anything odd."""
    parts = []
    for chunk in str(text).split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def cached_versions(cache: str = CACHE) -> list[tuple[tuple, str]]:
    """(version, path) for every unpacked copy, newest first."""
    out = []
    try:
        for name in os.listdir(cache):
            path = os.path.join(cache, name)
            if os.path.isdir(path) and os.path.isdir(os.path.join(path, "yt_dlp")):
                out.append((parse_version(name), path))
    except OSError:
        pass
    return sorted(out, reverse=True)


def activate(bundled: str | None = None, cache: str = CACHE) -> str | None:
    """Put the newest cached yt-dlp ahead of the bundled one on sys.path.

    Returns the version activated, or None if the bundled copy already wins.
    Must run before anything imports yt_dlp.
    """
    have = cached_versions(cache)
    if not have:
        return None
    newest, path = have[0]
    if bundled and newest <= parse_version(bundled):
        return None
    if path not in sys.path:
        sys.path.insert(0, path)
    return ".".join(str(n) for n in newest)


def latest_version() -> tuple[str, str] | None:
    """(version, wheel_url) from PyPI, or None if it cannot be reached."""
    try:
        with urllib.request.urlopen(PYPI, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        version = data["info"]["version"]
        for item in data["urls"]:
            if item.get("packagetype") == "bdist_wheel":
                return version, item["url"]
    except Exception:
        pass
    return None


def fetch(version: str, url: str, cache: str = CACHE) -> bool:
    """Download and unpack one wheel into the cache. Atomic-ish."""
    target = os.path.join(cache, version)
    if os.path.isdir(os.path.join(target, "yt_dlp")):
        return True                       # already have it
    staging = target + ".part"
    try:
        os.makedirs(cache, exist_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
        with tempfile.NamedTemporaryFile(suffix=".whl", delete=False) as tmp:
            wheel = tmp.name
        with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
            with open(wheel, "wb") as fh:
                shutil.copyfileobj(resp, fh)
        # Unpack to staging first: a half-extracted directory that activate()
        # could pick up next launch would be worse than no update at all.
        with zipfile.ZipFile(wheel) as zf:
            zf.extractall(staging)
        os.remove(wheel)
        if not os.path.isdir(os.path.join(staging, "yt_dlp")):
            shutil.rmtree(staging, ignore_errors=True)
            return False
        shutil.rmtree(target, ignore_errors=True)
        os.replace(staging, target)
        return True
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        return False


def prune(keep: int = 2, cache: str = CACHE) -> None:
    """Keep only the newest few, so the cache cannot grow without bound."""
    for _, path in cached_versions(cache)[keep:]:
        shutil.rmtree(path, ignore_errors=True)


def refresh(current: str | None = None, cache: str = CACHE,
            on_done=None) -> threading.Thread:
    """Check PyPI and fetch a newer yt-dlp on a background thread.

    Never raises and never blocks startup - no network is a normal state,
    not an error, and the app works fine on whatever it already has.
    """
    def run():
        got = None
        # Read the live version here rather than at call time: activate()
        # has already run, so this reflects what will actually be used, and
        # importing yt_dlp is slow enough to belong off the startup path.
        cur = current
        if cur is None:
            try:
                from yt_dlp.version import __version__ as cur  # noqa: F811
            except Exception:
                cur = None
        latest = latest_version()
        if latest:
            version, url = latest
            newer = not cur or parse_version(version) > parse_version(cur)
            have = any(v == parse_version(version) for v, _ in cached_versions(cache))
            if newer and not have and fetch(version, url, cache):
                got = version
                prune(cache=cache)
        if on_done:
            try:
                on_done(got)
            except Exception:
                pass

    t = threading.Thread(target=run, daemon=True, name="tomp3-ytdlp-update")
    t.start()
    return t
