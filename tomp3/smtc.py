"""Read Windows' System Media Transport Controls - what is playing, right now.

SMTC is the same source the media flyout uses when you tap a play/pause key,
so anything that shows up there shows up here: browsers, Spotify, VLC, etc.
No hooking and no audio-device polling.
"""
from __future__ import annotations

import datetime as _dt
import time as _time
from dataclasses import dataclass, asdict

from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as _Mgr,
)

# The projection hands back a real Python enum, so read its name rather than
# hardcoding ordinals - PLAYING is 4 and PAUSED is 5, which is easy to get
# backwards and fails silently (every playing track reads as paused).
_STATUS_FALLBACK = {
    0: "closed",
    1: "opened",
    2: "changing",
    3: "stopped",
    4: "playing",
    5: "paused",
}


def _status_name(raw) -> str:
    name = getattr(raw, "name", None)
    if name:
        return name.lower()
    try:
        return _STATUS_FALLBACK.get(int(raw), "unknown")
    except (TypeError, ValueError):
        return "unknown"


def _seconds(value) -> float:
    """TimeSpan -> float seconds. PyWinRT gives timedelta; be tolerant anyway."""
    if value is None:
        return 0.0
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    try:
        # Raw WinRT TimeSpan is 100-nanosecond ticks.
        return float(value) / 1e7
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class NowPlaying:
    app_id: str
    status: str
    title: str
    artist: str
    album: str
    position: float
    duration: float
    thumbnail: bool
    updated_at: float = 0.0   # epoch seconds of the position snapshot

    @property
    def key(self) -> tuple[str, str, str]:
        """Identity of a *track*, for change detection across polls."""
        return (self.app_id, self.title, self.artist)

    @property
    def live_position(self) -> float:
        """Position right now, not when the app last pushed an update.

        SMTC's position is a snapshot stamped with last_updated_time; apps
        refresh it on seek and every few seconds at best. Reading it raw
        makes a playing track look frozen, so extrapolate while playing.
        """
        if not self.is_playing or not self.updated_at:
            return self.position
        drifted = self.position + max(0.0, _time.time() - self.updated_at)
        return min(drifted, self.duration) if self.duration else drifted

    @property
    def is_playing(self) -> bool:
        return self.status == "playing"

    @property
    def label(self) -> str:
        if self.title and self.artist:
            return f"{self.title} - {self.artist}"
        return self.title or self.artist or "(no metadata)"

    def to_dict(self) -> dict:
        return asdict(self)


async def _read_session(session) -> NowPlaying | None:
    try:
        app_id = session.source_app_user_model_id or ""
    except OSError:
        return None

    status = "unknown"
    try:
        status = _status_name(session.get_playback_info().playback_status)
    except (OSError, TypeError, ValueError, AttributeError):
        pass

    title = artist = album = ""
    thumbnail = False
    try:
        props = await session.try_get_media_properties_async()
        if props is not None:
            title = props.title or ""
            artist = props.artist or ""
            album = props.album_title or ""
            thumbnail = props.thumbnail is not None
    except OSError:
        # Some sessions refuse property reads while they're tearing down.
        pass

    position = duration = updated_at = 0.0
    try:
        tl = session.get_timeline_properties()
        position = _seconds(tl.position)
        duration = _seconds(tl.end_time)
        stamp = getattr(tl, "last_updated_time", None)
        if isinstance(stamp, _dt.datetime):
            updated_at = stamp.timestamp()
    except (OSError, AttributeError, ValueError, OverflowError):
        pass

    return NowPlaying(
        app_id=app_id,
        status=status,
        title=title.strip(),
        artist=artist.strip(),
        album=album.strip(),
        position=position,
        duration=duration,
        thumbnail=thumbnail,
        updated_at=updated_at,
    )


class Smtc:
    """Holds the session manager open so polling stays cheap."""

    def __init__(self) -> None:
        self._mgr = None

    async def _manager(self):
        if self._mgr is None:
            self._mgr = await _Mgr.request_async()
        return self._mgr

    async def snapshot(self) -> list[NowPlaying]:
        """Every media session Windows currently knows about."""
        mgr = await self._manager()
        out: list[NowPlaying] = []
        try:
            sessions = list(mgr.get_sessions())
        except OSError:
            return out
        for s in sessions:
            np = await _read_session(s)
            if np is not None:
                out.append(np)
        return out

    async def best_playing(self, prefer_key=None) -> NowPlaying | None:
        """The one session worth reporting, chosen stably.

        Browsers churn their session list hard - a YouTube hover preview
        registers its own session, so two or three can exist at once and
        appear and vanish within a second. Taking the first playing entry
        makes the pet flip between them at random, so:

        1. keep reporting the session we were already on, if it is still
           playing - continuity beats recency;
        2. otherwise trust Windows' own idea of the current session, which
           is what the media flyout shows;
        3. otherwise take whatever is playing.

        get_current_session() is also consulted when the enumeration comes
        back empty, since the two are populated independently.
        """
        sessions = await self.snapshot()
        playing = [s for s in sessions if s.is_playing]

        if prefer_key is not None:
            for s in playing:
                if s.key == prefer_key:
                    return s

        cur = await self.current()
        if cur is not None and cur.is_playing:
            return cur
        return playing[0] if playing else None

    async def current(self) -> NowPlaying | None:
        """The session Windows considers foreground, if any."""
        mgr = await self._manager()
        try:
            s = mgr.get_current_session()
        except OSError:
            return None
        return await _read_session(s) if s is not None else None
