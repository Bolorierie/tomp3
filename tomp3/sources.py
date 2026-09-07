"""Classify a Windows media session by the app that owns it.

SMTC reports a SourceAppUserModelId, which is either a bare exe name
("chrome.exe", "Spotify.exe"), a packaged-app AUMID
("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App"), or an opaque hex AUMID
(Firefox ships as "308046B0AF4A39CB"). Substring matching on the
lowercased id handles all three without a table per packaging format.
"""
from __future__ import annotations

from enum import Enum


class Kind(str, Enum):
    BROWSER = "browser"   # URL may be resolvable -> yt-dlp can maybe take it
    LOCAL = "local"       # local player -> the file is already on disk
    DRM = "drm"           # protected stream -> metadata only, no capture
    UNKNOWN = "unknown"   # playing, but we don't know what this app is


# Order matters: checked top to bottom, first hit wins.
_TOKENS: list[tuple[str, Kind]] = [
    # --- protected streaming apps: detectable, never downloadable -------
    ("spotify", Kind.DRM),
    ("applemusic", Kind.DRM),
    ("itunes", Kind.DRM),
    ("tidal", Kind.DRM),
    ("deezer", Kind.DRM),
    ("amazonmusic", Kind.DRM),
    ("qobuz", Kind.DRM),
    ("napster", Kind.DRM),
    ("pandora", Kind.DRM),
    ("netflix", Kind.DRM),
    ("primevideo", Kind.DRM),
    ("disney", Kind.DRM),
    ("audible", Kind.DRM),
    # --- browsers -------------------------------------------------------
    ("chrome", Kind.BROWSER),
    ("msedge", Kind.BROWSER),
    ("firefox", Kind.BROWSER),
    ("librewolf", Kind.BROWSER),
    ("waterfox", Kind.BROWSER),
    ("floorp", Kind.BROWSER),
    ("zen.exe", Kind.BROWSER),
    ("brave", Kind.BROWSER),
    ("opera", Kind.BROWSER),
    ("vivaldi", Kind.BROWSER),
    ("thorium", Kind.BROWSER),
    ("arc.exe", Kind.BROWSER),
    ("308046b0af4a39cb", Kind.BROWSER),  # Mozilla Firefox AUMID
    # --- local players --------------------------------------------------
    ("vlc", Kind.LOCAL),
    ("mpv", Kind.LOCAL),
    ("mpc-hc", Kind.LOCAL),
    ("mpc-be", Kind.LOCAL),
    ("potplayer", Kind.LOCAL),
    ("foobar2000", Kind.LOCAL),
    ("musicbee", Kind.LOCAL),
    ("aimp", Kind.LOCAL),
    ("winamp", Kind.LOCAL),
    ("wmplayer", Kind.LOCAL),
    ("zunemusic", Kind.LOCAL),   # Win11 "Media Player"; Groove streaming is dead
    ("zunevideo", Kind.LOCAL),
    ("kodi", Kind.LOCAL),
    ("audacity", Kind.LOCAL),
]

# Why a DRM app can't be captured, shown to the user once per track.
DRM_REASON = "encrypted stream (Widevine/FairPlay) - metadata only"


def classify(app_id: str) -> Kind:
    """Map a SourceAppUserModelId to a Kind."""
    needle = (app_id or "").lower()
    if not needle:
        return Kind.UNKNOWN
    for token, kind in _TOKENS:
        if token in needle:
            return kind
    return Kind.UNKNOWN


def pretty_app(app_id: str) -> str:
    """Shorten an AUMID to something readable in a log line."""
    if not app_id:
        return "?"
    # Packaged apps: "Publisher.AppName_hash!Entry" -> "AppName"
    if "!" in app_id:
        head = app_id.split("!", 1)[0]
        head = head.split("_", 1)[0]
        return head.split(".")[-1] or head
    return app_id
