"""Turn "something is playing in a browser" into an actual URL.

SMTC gives a title and an app id, never a URL. yt-dlp needs a URL. This
module bridges the gap by reading the browser's UI Automation tree: every
open tab exposes a Document node whose Name is the page title and whose
ValuePattern is the page URL. Match the SMTC title against those names and
you have the tab that is making noise - which is not necessarily the tab
that is on screen.

The tree walk is bounded three ways (depth, node count, wall clock) because
a full UIA descent on a browser with many tabs is slow enough to stall a
1 Hz poll loop.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import uiautomation as auto

# A UIA search that blocks for 10s (the library default) would freeze the
# watcher; we do our own bounded walks instead.
auto.SetGlobalSearchTimeout(1)

CHROMIUM_CLASS = "Chrome_WidgetWin_1"
FIREFOX_CLASS = "MozillaWindowClass"
BROWSER_CLASSES = {CHROMIUM_CLASS, FIREFOX_CLASS}

# Chrome_WidgetWin_1 is the Chromium *toolkit* class, so every Electron app
# on the machine answers to it too - Claude, Docker Desktop, Slack, VS Code.
# Walking those wastes the UIA budget, so real browsers get an allowlist.
KNOWN_BROWSERS = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
    "opera_gx.exe", "vivaldi.exe", "librewolf.exe", "waterfox.exe",
    "floorp.exe", "zen.exe", "thorium.exe", "arc.exe", "chromium.exe",
    "iexplore.exe", "yandex.exe", "duckduckgo.exe",
}

# SMTC reports Firefox under an opaque AUMID rather than an exe name.
AUMID_PROCESS = {
    "308046b0af4a39cb": "firefox.exe",
}

_URL_RE = re.compile(r"^(https?://|www\.)", re.I)


# --------------------------------------------------------------------------
# process name for a window, without pulling in psutil
# --------------------------------------------------------------------------
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@lru_cache(maxsize=256)
def process_name(pid: int) -> str:
    if not pid:
        return ""
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        size = wt.DWORD(260)
        buf = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
    finally:
        _kernel32.CloseHandle(h)
    return ""


# --------------------------------------------------------------------------
# title matching
# --------------------------------------------------------------------------
def _norm(s: str) -> str:
    """Fold a title down to comparable characters, in any script.

    NFKD splits accents off their base letters and str.isalnum() then drops
    the combining marks, so "Bjork" matches "Björk". Filtering on isalnum
    rather than an [a-z0-9] class is what keeps Cyrillic, CJK, Arabic and
    Greek titles intact - a regex class would erase them to nothing and
    every non-English track would silently fail to resolve.
    """
    folded = unicodedata.normalize("NFKD", s or "").casefold()
    return "".join(ch for ch in folded if ch.isalnum())


# CJK titles carry far more meaning per character, so the anti-noise floor
# that suits Latin text would reject legitimately short ones.
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯]")


def _floor(s: str) -> int:
    return 2 if _CJK.search(s) else 4


def titles_conflict(smtc_title: str, doc_title: str) -> bool:
    """Do these two actively disagree, as opposed to being uncomparable?

    Distinct from `not titles_match(...)`, which is also true when one side
    is too short to judge. Only a positive conflict - both titles legible,
    neither containing the other - should be allowed to veto a resolution.
    """
    a, b = _norm(smtc_title), _norm(doc_title)
    if len(a) < _floor(a) or len(b) < _floor(b):
        return False          # cannot tell, so do not claim a conflict
    return not (a in b or b in a)


def titles_match(smtc_title: str, doc_title: str) -> bool:
    """Is this tab plausibly the one SMTC is reporting?

    Browser tab titles carry a site suffix the media session does not:
    "Song Name - YouTube" vs "Song Name". Containment either way, with a
    length floor so short titles do not match everything. Bias is toward
    missing a match rather than making a wrong one - a false match means
    capturing the wrong track, which is worse than reporting nothing.
    """
    a, b = _norm(smtc_title), _norm(doc_title)
    if len(a) < _floor(a) or len(b) < _floor(b):
        return False
    return a in b or b in a


# --------------------------------------------------------------------------
# bounded UIA tree walk
# --------------------------------------------------------------------------
@dataclass
class TabInfo:
    url: str
    title: str
    window: str
    process: str
    depth: int


def _walk(root, deadline: float, max_depth: int = 16, max_nodes: int = 6000):
    """Breadth-first over the UIA tree, bounded. Yields (control, depth)."""
    frontier = [(root, 0)]
    seen = 0
    while frontier:
        if time.monotonic() > deadline or seen > max_nodes:
            return
        ctrl, depth = frontier.pop(0)
        seen += 1
        yield ctrl, depth
        if depth >= max_depth:
            continue
        try:
            frontier.extend((c, depth + 1) for c in ctrl.GetChildren())
        except Exception:
            continue


def _value_of(ctrl) -> str:
    try:
        return ctrl.GetValuePattern().Value or ""
    except Exception:
        return ""


def browser_windows(deadline: float, only: str | None = None,
                    strict: bool = True) -> list:
    """Top-level browser windows, cheapest possible enumeration.

    ``only`` restricts to one process (the browser SMTC named), which is
    both more correct and much faster than walking every Chromium window.
    ``strict`` drops Electron apps that share the Chromium window class.
    """
    out = []
    want = (only or "").lower().replace(".exe", "")
    try:
        desktop = auto.GetRootControl()
        for child in desktop.GetChildren():
            if time.monotonic() > deadline:
                break
            try:
                if child.ClassName not in BROWSER_CLASSES or not child.Name:
                    continue
                proc = process_name(child.ProcessId).lower()
                if strict and proc not in KNOWN_BROWSERS:
                    continue
                if want and want not in proc:
                    continue
                out.append(child)
            except Exception:
                continue
    except Exception:
        pass
    return out


def prime(budget: float = 1.5) -> int:
    """Nudge Chromium into building its web-content accessibility tree.

    Chromium exposes tab Documents only once a client has walked the tree,
    and the build lands a beat later - so the first resolution after start
    would otherwise come back empty. Call this once at startup and the
    tree is warm by the time a track actually changes.
    """
    return len(open_tabs(budget=budget, _retry=False))


def open_tabs(budget: float = 2.5, only: str | None = None,
              strict: bool = True, _retry: bool = True) -> list[TabInfo]:
    """Every tab UIA will show us, across matching browser windows."""
    deadline = time.monotonic() + budget
    tabs: list[TabInfo] = []
    for win in browser_windows(deadline, only=only, strict=strict):
        try:
            wname, pid = win.Name, win.ProcessId
        except Exception:
            continue
        proc = process_name(pid)
        for ctrl, depth in _walk(win, deadline):
            try:
                if ctrl.ControlTypeName != "DocumentControl":
                    continue
                url = _value_of(ctrl)
                if not url or not _URL_RE.match(url):
                    continue
                tabs.append(TabInfo(url=url, title=ctrl.Name or "",
                                    window=wname, process=proc, depth=depth))
            except Exception:
                continue
    # De-dupe on URL, keep the shallowest sighting.
    best: dict[str, TabInfo] = {}
    for t in tabs:
        if t.url not in best or t.depth < best[t.url].depth:
            best[t.url] = t

    # A cold accessibility tree returns nothing on the first walk but is
    # ready moments later - the walk itself is what triggers the build.
    if not best and _retry:
        time.sleep(0.4)
        return open_tabs(budget=budget, only=only, strict=strict, _retry=False)

    return list(best.values())


def address_bars(budget: float = 1.5, only: str | None = None) -> list[TabInfo]:
    """Fallback: the omnibox of each browser window (active tab only).

    This reads native browser chrome rather than web content, so unlike
    tab Documents it works against a cold accessibility tree.
    """
    deadline = time.monotonic() + budget
    out: list[TabInfo] = []
    for win in browser_windows(deadline, only=only):
        try:
            wname, proc = win.Name, process_name(win.ProcessId)
        except Exception:
            continue
        for ctrl, depth in _walk(win, deadline, max_depth=12, max_nodes=1500):
            try:
                if ctrl.ControlTypeName != "EditControl":
                    continue
                val = _value_of(ctrl)
                if not val:
                    continue
                if not _URL_RE.match(val):
                    # Omnibox often hides the scheme: "youtube.com/watch?v=..."
                    if "." not in val.split("/")[0] or " " in val.strip():
                        continue
                    val = "https://" + val
                out.append(TabInfo(url=val, title=ctrl.Name or "",
                                   window=wname, process=proc, depth=depth))
                break  # one address bar per window is enough
            except Exception:
                continue
    return out


# --------------------------------------------------------------------------
# URL canonicalisation
# --------------------------------------------------------------------------
_YT_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com",
             "music.youtube.com", "youtu.be", "www.youtu.be"}

# Params that turn one video into a playlist, or are pure tracking noise.
# 't' goes too: a link opened at a timestamp should still capture the whole
# track, since "grab what's playing" means the track, not the rest of it.
_DROP = {"list", "start_radio", "index", "pp", "si", "feature",
         "ab_channel", "t", "time_continue", "rv"}


def canonicalize(url: str) -> tuple[str, str]:
    """Reduce a URL to the single item that is actually playing.

    A YouTube autoplay mix carries &list=RD... which makes yt-dlp match its
    *playlist* extractor and pull the entire radio - dozens of tracks from
    one click. Stripping those params keeps one press to one file.

    Returns (url, note); note is empty when nothing changed.
    """
    if not url:
        return url, ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url, ""

    host = parts.netloc.lower()
    if host not in _YT_HOSTS:
        return url, ""

    # Only touch single-video URLs. A real /playlist?list=X page has no v
    # param, and stripping list there would leave a broken URL.
    is_watch = parts.path == "/watch" and "v=" in parts.query
    is_short = host.endswith("youtu.be") and len(parts.path.strip("/")) > 4
    if not (is_watch or is_short):
        return url, ""

    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k not in _DROP]
    if len(kept) == len(parse_qsl(parts.query, keep_blank_values=True)):
        return url, ""

    cleaned = urlunsplit((parts.scheme, parts.netloc, parts.path,
                          urlencode(kept), ""))
    return cleaned, "stripped playlist/tracking params - single track only"


# --------------------------------------------------------------------------
# yt-dlp support check (pure local regex match, no network)
# --------------------------------------------------------------------------
# yt-dlp ships extractors whose whole job is to match a URL and then refuse
# it: KnownDRM covers Spotify/Netflix/Tidal and friends. A hit from one of
# these is a real answer ("yt-dlp knows this site and will not touch it"),
# so we keep the name but never treat it as downloadable.
REFUSING_EXTRACTORS = {"DRM", "Piracy", "Liability"}

# Extractors that yield a *collection*, not a track. Grabbing one of these
# pulls an entire channel or artist catalogue from a single click - the same
# failure as the playlist bug, with a far bigger blast radius. canonicalize()
# only rescues YouTube /watch URLs; a channel or artist page has no single
# track to reduce to, so the honest answer is that the URL is too coarse.
_COLLECTION_SUFFIXES = (":tab", ":user", ":playlist", ":channel", ":album",
                        ":set", ":series", ":show", ":favorites", ":search",
                        ":uploads", ":course")
_COLLECTION_NAMES = {"youtube:tab", "soundcloud:user", "soundcloud:set"}


def is_collection(extractor: str | None) -> bool:
    if not extractor:
        return False
    name = extractor.lower()
    return name in _COLLECTION_NAMES or name.endswith(_COLLECTION_SUFFIXES)


@lru_cache(maxsize=1)
def _extractors():
    from yt_dlp.extractor import gen_extractor_classes
    return [ie for ie in gen_extractor_classes() if ie.IE_NAME != "generic"]


@lru_cache(maxsize=512)
def ytdlp_extractor(url: str) -> str | None:
    """Name of the yt-dlp extractor that claims this URL, or None."""
    if not url:
        return None
    for ie in _extractors():
        try:
            if ie.suitable(url):
                return ie.IE_NAME
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------
# the actual resolution
# --------------------------------------------------------------------------
def is_site_root(url: str) -> bool:
    """Is this a bare origin rather than a link to a specific thing?

    Single-page apps decouple playback from navigation: play a track from
    the SoundCloud feed and the tab title becomes the track while the URL
    stays "https://soundcloud.com/". The tab is right, the URL is just too
    coarse to download - a materially different failure from an
    unsupported site, and worth telling the user apart.
    """
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return bool(parts.netloc) and parts.path.strip("/") == "" and not parts.query


@dataclass
class Resolution:
    url: str | None
    how: str            # which strategy found it
    extractor: str | None
    candidates: int     # tabs considered
    note: str = ""      # anything done to the URL, or why it is unusable
    mismatch: bool = False   # the tab is playing something other than its page

    @property
    def ok(self) -> bool:
        """Resolved to a URL yt-dlp will actually attempt."""
        return bool(self.url and self.extractor and not self.too_coarse
                    and not self.mismatch
                    and self.extractor not in REFUSING_EXTRACTORS)

    @property
    def refused(self) -> bool:
        """yt-dlp recognises the site and declines it (DRM, etc.)."""
        return self.extractor in REFUSING_EXTRACTORS

    @property
    def too_coarse(self) -> bool:
        """Found a tab, but its URL names more than the one track playing.

        Two shapes of the same problem: a bare site root (single-page app
        that never navigated) and a collection page (channel, artist, album,
        playlist). Both would hand the caller something it cannot grab as
        one file.
        """
        if not self.url:
            return False
        return is_site_root(self.url) or is_collection(self.extractor)


def process_for_app(app_id: str) -> str | None:
    """SMTC app id -> the exe name to look for among browser windows."""
    key = (app_id or "").lower()
    for aumid, proc in AUMID_PROCESS.items():
        if aumid in key:
            return proc
    # Browsers report wildly varied ids: plain "chrome.exe", but also Brave's
    # "Brave.G77M5NHOGJ5OQQ2KDWLQ57QMVU". Look for a known browser name
    # *inside* the id, longest first so opera_gx beats opera.
    for browser in sorted(KNOWN_BROWSERS, key=len, reverse=True):
        if browser.replace(".exe", "") in key:
            return browser
    return None


# SMTC names a browser; the extension lives in exactly one. Compare families
# so Chrome's audible tab cannot answer for audio coming out of Firefox.
_FAMILY = {
    "firefox.exe": "firefox", "librewolf.exe": "firefox",
    "waterfox.exe": "firefox", "floorp.exe": "firefox",
    "zen.exe": "firefox", "msedge.exe": "edge",
    "opera.exe": "opera", "opera_gx.exe": "opera",
}


def browser_family(process: str | None) -> str:
    return _FAMILY.get((process or "").lower(), "chromium")


def resolve_via_bridge(smtc_title: str, bridge, app_hint: str = "") -> Resolution | None:
    """Ask the browser extension, if it is connected.

    Strictly better than the UIA path when available: the browser reports
    which tab is audible as fact, so there is nothing to infer, and a site
    adapter may have recovered a per-track URL that no amount of window
    inspection could reach. Returns None to mean "cannot answer" so the
    caller falls through to UIA rather than failing.
    """
    if bridge is None or not bridge.connected:
        return None

    # The extension sees one browser. If SMTC says a different one is
    # playing, whatever this extension reports belongs to something else.
    want = browser_family(process_for_app(app_hint))
    if app_hint and want != getattr(bridge, "browser", want):
        return None

    tabs = bridge.audible_tabs()
    if not tabs:
        return None

    if len(tabs) == 1:
        # One audible tab identifies the right TAB - but not what that tab is
        # playing. Hover a YouTube thumbnail and its preview plays a different
        # video with no navigation, so the page URL points somewhere else
        # entirely: title says Jeremih, URL says Megadeth. Returning the tab
        # URL there means grabbing the wrong track, so a positive title
        # conflict vetoes it.
        chosen, how = tabs[0], "extension:only-audible-tab"
        if not chosen.precise and titles_conflict(smtc_title, chosen.title):
            return Resolution(
                chosen.url, "extension:title-conflict", None, len(tabs),
                note="this tab is playing something other than the page it is "
                     "on - an inline preview or embedded player",
                mismatch=True)
    else:
        matched = [t for t in tabs if titles_match(smtc_title, t.title)]
        if len(matched) != 1:
            return None  # genuinely ambiguous - let UIA have a go
        chosen, how = matched[0], "extension:title-match"

    if chosen.precise:
        how = f"extension:{chosen.site or 'adapter'}"

    url, note = canonicalize(chosen.best_url)
    if bridge.age > 35:
        # Older than one heartbeat cycle; surface it rather than hide it.
        note = (note + "; " if note else "") + f"report {bridge.age:.0f}s old"
    return Resolution(url, how, ytdlp_extractor(url), len(tabs), note=note)


def resolve_url(smtc_title: str, app_hint: str = "", budget: float = 2.5,
                bridge=None) -> Resolution:
    """Find the URL of the tab that matches this SMTC title."""
    # The extension knows what the browser knows; only fall back to reading
    # the accessibility tree when it cannot answer.
    via_bridge = resolve_via_bridge(smtc_title, bridge, app_hint=app_hint)
    if via_bridge is not None and via_bridge.url:
        return via_bridge

    # Walking only the browser SMTC named is both faster and less ambiguous;
    # if the hint is unrecognised, fall back to walking every browser.
    only = process_for_app(app_hint)
    tabs = open_tabs(budget=budget, only=only)
    if not tabs and only:
        tabs = open_tabs(budget=budget, only=None)

    matched = [t for t in tabs if titles_match(smtc_title, t.title)]

    # Two different tabs both containing the title is ambiguous - "Sunflower"
    # matches both the original and a cover. The bridge path already refuses
    # to guess in that situation; without the same rule here, UIA tree order
    # silently decides which track you get.
    if len({t.url for t in matched}) > 1:
        matched = []

    if matched:
        # Shallowest node is the most likely real document.
        best = min(matched, key=lambda t: t.depth)
        url, note = canonicalize(best.url)
        return Resolution(url, "tab-title-match", ytdlp_extractor(url),
                          len(tabs), note=note)

    # Nothing matched by title: fall back to whatever the omnibox says.
    # Only accept extractors yt-dlp will actually attempt, so a Spotify tab
    # sitting in the background never becomes the fallback answer.
    # The omnibox only ever shows the *active* tab, which need not be the one
    # making noise. The window title is the active tab's page title, so it is
    # the only available evidence that this URL relates to what is playing -
    # without checking it, a SoundCloud track gets reported as whatever
    # YouTube video happens to be sitting in another tab.
    for bar in address_bars(only=only):
        if not titles_match(smtc_title, bar.window):
            continue
        # Title agrees, so this window really is the one playing. Return what
        # it has and let the verdict logic classify it - a site-root URL
        # should surface as TOO_COARSE, not be silently swapped for another.
        url, note = canonicalize(bar.url)
        return Resolution(url, "address-bar-fallback", ytdlp_extractor(url),
                          len(tabs), note=note)

    # There was a third strategy here - "any open tab yt-dlp would accept" -
    # deliberately removed. It picked an arbitrary supported tab with no
    # evidence tying it to the audio, which is how a wrong URL gets reported
    # as DOWNLOADABLE. Reporting nothing is strictly better than reporting
    # the wrong track with confidence.

    return Resolution(None, "unresolved", None, len(tabs))
