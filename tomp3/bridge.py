"""Local endpoint the browser extension reports audible tabs to.

UI Automation can only ever see what the browser painted: the tab URL. That
is enough for YouTube, useless for a single-page app where playback is
decoupled from navigation. The extension sees the browser's own state -
which tab is audible, and (via a site adapter) which item that tab is
actually playing - so it answers both questions UIA cannot.

The extension pushes; this holds the latest push in memory and hands it to
the resolver. Reports older than STALE_AFTER are ignored, so a closed
browser stops answering rather than answering wrongly.

Security: bound to 127.0.0.1 only, and every request must carry an
extension Origin. Browsers set Origin themselves and page JavaScript cannot
forge it, so a malicious web page cannot post fake tabs here even though it
can reach the port. A local *process* could, but anything running locally
already has better options than lying to a media watcher.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# A browser reported by the extension, mapped to an exe name the rest of the
# code already classifies as a browser.
_FAMILY_EXE = {
    "firefox": "firefox.exe", "edge": "msedge.exe",
    "opera": "opera.exe", "chromium": "chrome.exe",
}

# Tab titles carry the site; the media title does not.
_SITE_SUFFIXES = (" - YouTube", " - YouTube Music", " | SoundCloud",
                  " - SoundCloud", " on Vimeo", " - Twitch")


def tab_title_to_track(title: str) -> str:
    for suffix in _SITE_SUFFIXES:
        if title.endswith(suffix):
            return title[: -len(suffix)].strip()
    return title.strip()


def synth_now_playing(bridge):
    """Build a NowPlaying from the extension when SMTC has gone quiet.

    Brave hands its media session to Windows and then withdraws it after a
    few seconds while the audio carries on, so SMTC alone cannot be trusted
    to know something is playing. The extension is not affected: an audible
    tab is audible whether or not a media session exists. It cannot supply
    artist, album or duration - only the title and the URL, which is exactly
    what grabbing needs.
    """
    from tomp3.smtc import NowPlaying

    if bridge is None or not bridge.connected:
        return None
    tabs = bridge.audible_tabs()
    if len(tabs) != 1:
        return None            # ambiguous, and nothing here can break the tie
    tab = tabs[0]
    if not tab.title:
        return None
    return NowPlaying(
        app_id=_FAMILY_EXE.get(getattr(bridge, "browser", ""), "chrome.exe"),
        status="playing",
        title=tab_title_to_track(tab.title),
        artist="", album="", position=0.0, duration=0.0,
        thumbnail=False, updated_at=0.0,
    )


class _Server(ThreadingHTTPServer):
    """HTTP server that actually refuses an occupied port.

    Python's HTTPServer sets allow_reuse_address = 1. On Linux that only
    bypasses TIME_WAIT, but on Windows SO_REUSEADDR lets a second process
    bind a port that is already LISTENING - so two bridges both "start"
    successfully, the extension's reports reach whichever one the OS picks,
    and the other waits forever for an extension that is talking to someone
    else. It then silently degrades to UI Automation, which looks like the
    extension being broken rather than a port collision.
    """

    allow_reuse_address = False
    daemon_threads = True


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Is something already listening? Belt to allow_reuse_address's braces."""
    try:
        with socket.socket() as s:
            s.settimeout(0.3)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False

DEFAULT_PORT = 8899

# An MV3 service worker is killed after ~30s idle and only wakes on events,
# so the extension cannot heartbeat faster than chrome.alarms allows (30s
# floor). This window has to clear that with room to spare; the resolver
# guards against the resulting slack by cross-checking the reported tab
# title against what SMTC says is playing.
STALE_AFTER = 90.0
_ALLOWED_ORIGIN_PREFIXES = ("chrome-extension://", "moz-extension://",
                            "safari-web-extension://")


@dataclass(frozen=True)
class BridgeTab:
    url: str                # the tab's own URL
    title: str
    audible: bool
    active: bool
    muted: bool = False
    precise: str = ""       # site adapter's exact item URL, if it found one
    site: str = ""          # which adapter reported `precise`

    @property
    def best_url(self) -> str:
        """The most specific URL we have for what this tab is playing."""
        return self.precise or self.url


class Bridge:
    """Holds the newest extension report. Thread-safe."""

    def __init__(self, port: int = DEFAULT_PORT) -> None:
        self.port = port
        self._lock = threading.Lock()
        self._tabs: list[BridgeTab] = []
        self._browser: str = "chromium"
        self._at: float = 0.0
        self._seen_extension = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.error: str = ""

    # -- state ------------------------------------------------------------
    def _store(self, payload: dict) -> int:
        browser = str(payload.get("browser") or "").strip().lower() or "chromium"
        tabs = []
        for raw in payload.get("tabs", []) or []:
            url = (raw.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            tabs.append(BridgeTab(
                url=url,
                title=(raw.get("title") or "").strip(),
                audible=bool(raw.get("audible")),
                active=bool(raw.get("active")),
                muted=bool(raw.get("muted")),
                precise=(raw.get("precise") or "").strip(),
                site=(raw.get("site") or "").strip(),
            ))
        with self._lock:
            self._tabs = tabs
            self._browser = browser
            self._at = time.time()
            self._seen_extension = True
        return len(tabs)

    @property
    def browser(self) -> str:
        """Which browser family the extension is installed in."""
        with self._lock:
            return self._browser

    @property
    def connected(self) -> bool:
        """Has the extension reported recently?"""
        with self._lock:
            return self._seen_extension and (time.time() - self._at) < STALE_AFTER

    @property
    def age(self) -> float:
        """Seconds since the last report; inf if the extension never spoke."""
        with self._lock:
            return (time.time() - self._at) if self._seen_extension else float("inf")

    def audible_tabs(self) -> list[BridgeTab]:
        """Tabs currently making noise, newest report only."""
        with self._lock:
            fresh = (time.time() - self._at) < STALE_AFTER
            tabs = list(self._tabs) if fresh else []
        return [t for t in tabs if t.audible and not t.muted]

    # -- server -----------------------------------------------------------
    def start(self) -> bool:
        """Start serving in a daemon thread. False if the port is taken."""
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass  # the watcher owns stdout

            def _origin_ok(self) -> bool:
                origin = self.headers.get("Origin", "")
                return origin.startswith(_ALLOWED_ORIGIN_PREFIXES)

            def _send(self, code: int, body: bytes = b"", ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                origin = self.headers.get("Origin", "")
                if origin.startswith(_ALLOWED_ORIGIN_PREFIXES):
                    self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def do_OPTIONS(self):
                self._send(204)

            def do_GET(self):
                if self.path.rstrip("/") in ("/health", ""):
                    self._send(200, json.dumps({
                        "ok": True,
                        "connected": bridge.connected,
                        "tabs": len(bridge.audible_tabs()),
                    }).encode())
                else:
                    self._send(404, b'{"error":"not found"}')

            def do_POST(self):
                if self.path.rstrip("/") != "/report":
                    return self._send(404, b'{"error":"not found"}')
                if not self._origin_ok():
                    return self._send(403, b'{"error":"extension origin required"}')
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if length <= 0 or length > 1_000_000:
                        return self._send(400, b'{"error":"bad length"}')
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(payload, dict):
                        raise ValueError("expected object")
                except (ValueError, json.JSONDecodeError):
                    return self._send(400, b'{"error":"bad json"}')
                count = bridge._store(payload)
                self._send(200, json.dumps({"ok": True, "tabs": count}).encode())

        if port_in_use(self.port):
            self.error = (f"port {self.port} is already serving - another watcher "
                          f"or pet is running, and the extension is reporting to it")
            return False
        try:
            self._server = _Server(("127.0.0.1", self.port), Handler)
        except OSError as exc:
            self.error = f"port {self.port} unavailable: {exc}"
            return False
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True, name="tomp3-bridge")
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
