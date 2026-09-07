"""Light/dark palettes that follow the Windows app theme.

Windows exposes the user's choice at
HKCU\\...\\Themes\\Personalize\\AppsUseLightTheme. There is no notification
API worth wiring up for a tool this size, so the pet re-reads it on a slow
timer and repaints when it changes - switching themes takes effect within a
few seconds rather than instantly, which is fine for a desktop pet.

Two palettes, same keys, so callers never branch on the theme themselves.
"""
from __future__ import annotations

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

PALETTES = {
    "dark": {
        "bg": "#1b1a18",          # bubble fill
        "edge": "#3a352f",        # bubble border
        "fg": "#f3ece1",          # primary text
        "dim": "#9a9086",         # secondary text
        "rule": "#2e2a25",        # section divider
        "accent": "#e8a05c",      # calls to action, progress
        "good": "#7fbf6a",        # saved
        "warn": "#d8a13c",        # can't grab this one
        "track": "#2a2622",       # progress trough
    },
    "light": {
        "bg": "#fbf7f0",
        "edge": "#ddd3c4",
        "fg": "#2b2620",
        "dim": "#7a7268",
        "rule": "#ebe3d6",
        "accent": "#c2691a",
        "good": "#3f7d2c",
        "warn": "#9a6a10",
        "track": "#ece5d8",
    },
}


def system_theme(default: str = "dark") -> str:
    """'light' or 'dark', per the Windows apps setting."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as k:
            light, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return "light" if int(light) else "dark"
    except (ImportError, OSError, ValueError, TypeError):
        return default


def palette(name: str | None = None) -> dict:
    return PALETTES.get(name or system_theme(), PALETTES["dark"])
