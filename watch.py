"""Headless media watcher: what is playing, and could we capture it?

Phase 1 of the desktop-pet project. No UI, no downloading - this exists to
answer one question before any sprite gets drawn: on this machine, with
these browsers, can we reliably turn "audio is playing" into "a URL yt-dlp
will accept"? If that works, the pet is decoration on top. If it does not,
better to find out in 200 lines.

    python watch.py                 # follow along, human-readable
    python watch.py --once          # single snapshot, then exit
    python watch.py --probe         # dump every tab UIA can see
    python watch.py --json          # one JSON object per line, for the pet
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass, asdict

from tomp3 import resolve as R
from tomp3.bridge import Bridge, DEFAULT_PORT
from tomp3.smtc import Smtc, NowPlaying
from tomp3.tracker import Tracker
from tomp3.sources import Kind, classify, pretty_app, DRM_REASON

# ---------------------------------------------------------------------------
# presentation
# ---------------------------------------------------------------------------
# The Windows console is cp1252 by default, which cannot encode most of the
# world's track titles - Cyrillic, CJK, or an emoji in a YouTube title would
# each raise UnicodeEncodeError and kill the watcher mid-poll.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# A --windowed frozen build has no console, so sys.stdout is None outright -
# not a stream that merely isn't a terminal. Reaching for .isatty() there
# raises during import and the app dies before it draws anything, with the
# traceback going nowhere. print() itself is safe: CPython returns early
# when the target stream is None.
_COLOR = bool(getattr(sys.stdout, "isatty", lambda: False)())


def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


DIM, BOLD = "2", "1"
GREEN, YELLOW, RED, BLUE, GREY = "32", "33", "31", "36", "90"


def hhmmss(seconds: float) -> str:
    if seconds <= 0:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ---------------------------------------------------------------------------
# verdict: what could we actually do with this?
# ---------------------------------------------------------------------------
@dataclass
class Target:
    verdict: str        # DOWNLOADABLE / DRM / LOCAL / NO_URL / UNSUPPORTED / UNKNOWN
    kind: str
    url: str | None = None
    extractor: str | None = None
    how: str | None = None
    note: str = ""
    tabs_seen: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


VERDICT_COLOR = {
    "DOWNLOADABLE": GREEN,
    "LOCAL": BLUE,
    "DRM": YELLOW,
    "NO_URL": RED,
    "TOO_COARSE": YELLOW,
    "MISMATCH": YELLOW,
    "UNSUPPORTED": YELLOW,
    "UNKNOWN": GREY,
}


def evaluate(np: NowPlaying, do_resolve: bool = True, budget: float = 2.5,
             bridge=None) -> Target:
    kind = classify(np.app_id)

    if kind is Kind.DRM:
        return Target("DRM", kind.value, note=DRM_REASON)

    if kind is Kind.LOCAL:
        return Target("LOCAL", kind.value,
                      note="already on disk - this is an ffmpeg convert, not a download")

    if kind is Kind.BROWSER:
        if not do_resolve:
            return Target("UNKNOWN", kind.value, note="resolution skipped (--no-resolve)")
        res = R.resolve_url(np.title, app_hint=pretty_app(np.app_id),
                            budget=budget, bridge=bridge)
        if res.refused:
            return Target("DRM", kind.value, url=res.url, extractor=res.extractor,
                          how=res.how, tabs_seen=res.candidates,
                          note="yt-dlp recognises this site and refuses it")
        if res.ok:
            return Target("DOWNLOADABLE", kind.value, url=res.url,
                          extractor=res.extractor, how=res.how,
                          tabs_seen=res.candidates, note=res.note)
        if res.mismatch:
            return Target("MISMATCH", kind.value, url=res.url, how=res.how,
                          tabs_seen=res.candidates, note=res.note)
        if res.too_coarse:
            return Target("TOO_COARSE", kind.value, url=res.url, how=res.how,
                          extractor=res.extractor, tabs_seen=res.candidates,
                          note="single-page app: found the right tab, but its "
                               "URL is the site root, not this track")
        if res.url:
            return Target("UNSUPPORTED", kind.value, url=res.url, how=res.how,
                          tabs_seen=res.candidates,
                          note="URL found, but no yt-dlp extractor claims it")
        return Target("NO_URL", kind.value, how=res.how, tabs_seen=res.candidates,
                      note="browser is playing but no tab URL could be read")

    return Target("UNKNOWN", kind.value, note=f"unrecognised app: {np.app_id}")


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------
def print_event(np: NowPlaying, tgt: Target, elapsed: float) -> None:
    stamp = time.strftime("%H:%M:%S")
    icon = "|>" if np.is_playing else "||"
    head = f"{c(GREY, stamp)}  {icon} {c(BOLD, pretty_app(np.app_id)):<22} {np.label}"
    print(head)

    bits = [tgt.kind]
    if np.duration:
        bits.append(f"{hhmmss(np.live_position)} / {hhmmss(np.duration)}")
    if np.album:
        bits.append(np.album)
    if np.thumbnail:
        bits.append("cover art")
    print(f"          {c(DIM, ' | '.join(bits))}")

    if tgt.url:
        url = tgt.url if len(tgt.url) <= 96 else tgt.url[:93] + "..."
        print(f"          url      {url}")
    if tgt.how:
        seen = f"  ({tgt.tabs_seen} tabs seen)" if tgt.tabs_seen else ""
        print(f"          {c(DIM, 'via      ' + tgt.how + seen)}")
    if tgt.extractor:
        print(f"          yt-dlp   {tgt.extractor}")
    if tgt.note:
        print(f"          {c(DIM, tgt.note)}")

    print(f"          {c(VERDICT_COLOR.get(tgt.verdict, GREY), tgt.verdict)}"
          f"{c(DIM, f'   [{elapsed*1000:.0f}ms]')}")
    print()


def print_json(np: NowPlaying, tgt: Target, elapsed: float) -> None:
    now = np.to_dict()
    # asdict() serialises declared fields only, so the useful derived values
    # are absent - including live_position, without which a consumer draws a
    # progress bar from a snapshot that was taken once and never moves.
    now["live_position"] = round(np.live_position, 2)
    now["is_playing"] = np.is_playing
    now["label"] = np.label
    print(json.dumps({
        "ts": time.time(),
        "event": "track",
        "now_playing": now,
        "target": tgt.to_dict(),
        "resolve_ms": round(elapsed * 1000),
    }, ensure_ascii=False), flush=True)


def print_json_stop() -> None:
    """Playback ended.

    Without this the feed's last word is a DOWNLOADABLE track, and a consumer
    keeps offering it long after the tab was closed.
    """
    print(json.dumps({"ts": time.time(), "event": "stopped"}), flush=True)


# ---------------------------------------------------------------------------
# probe: what does UIA actually see?
# ---------------------------------------------------------------------------
def probe(budget: float) -> None:
    print(c(BOLD, "UIA probe - browser windows and readable tabs\n"))

    t0 = time.monotonic()
    everything = R.browser_windows(time.monotonic() + 2.0, strict=False)
    wins = R.browser_windows(time.monotonic() + 2.0)
    # Each call returns fresh wrapper objects, so identity has to come from
    # the native handle rather than the Python object.
    real = {w.NativeWindowHandle for w in wins}
    print(f"chromium-class windows: {len(everything)}  ({len(wins)} real browsers)")
    for w in everything:
        try:
            proc = R.process_name(w.ProcessId)
            # Pad before colouring - escape codes count toward str width.
            is_real = w.NativeWindowHandle in real
            tag = c(GREEN, "browser ") if is_real else c(GREY, "electron")
            print(f"  {tag}  {proc:<20} {w.Name[:60]}")
        except Exception as exc:
            print(f"  <unreadable: {exc}>")

    print()
    print(c(DIM, "priming accessibility tree..."))
    R.prime()
    t1 = time.monotonic()
    tabs = R.open_tabs(budget=budget)
    walk_ms = (time.monotonic() - t1) * 1000
    print(f"document nodes with URLs: {len(tabs)}   {c(DIM, f'[{walk_ms:.0f}ms]')}")
    for t in sorted(tabs, key=lambda x: x.depth):
        ex = R.ytdlp_extractor(t.url) or "-"
        mark = c(GREEN, "yes") if ex not in ("-",) and ex not in R.REFUSING_EXTRACTORS \
            else c(YELLOW, ex) if ex != "-" else c(GREY, "no ")
        print(f"  d{t.depth:<3} {mark:<14} {t.process:<14} {t.url[:78]}")
        if t.title:
            print(f"       {c(DIM, t.title[:96])}")

    print()
    bars = R.address_bars()
    print(f"address bars readable: {len(bars)}")
    for b in bars:
        print(f"  {b.process:<14} {b.url[:78]}")

    print(f"\n{c(DIM, f'total {(time.monotonic()-t0)*1000:.0f}ms')}")
    if not tabs:
        print(c(YELLOW, "\nNo tab URLs readable. Chromium builds its accessibility tree "
                        "lazily -\nopen a tab, let it settle, and try again."))


# ---------------------------------------------------------------------------
# main loop
# ---------------------------------------------------------------------------
# The extension's fastest tick is a 5s setInterval, so this has to clear
# that with a little slack. Only paid at startup, and only until it attaches.
ATTACH_TIMEOUT = 7.0


async def await_extension(bridge, timeout: float) -> float:
    """Block until the extension reports, or give up. Returns seconds waited."""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if bridge.connected:
            break
        await asyncio.sleep(0.15)
    return time.monotonic() - start

async def run(args: argparse.Namespace) -> int:
    smtc = Smtc()
    emit = print_json if args.json else print_event
    tracker = Tracker()
    empty_polls = 0
    idle_announced = False

    bridge = None
    if not args.no_bridge:
        bridge = Bridge(port=args.bridge_port)
        if not bridge.start():
            if not args.json:
                print(c(YELLOW, f"bridge: {bridge.error}"))
                print(c(DIM, "continuing with UI Automation only"))
            bridge = None
        else:
            if not args.json:
                print(c(DIM, f"bridge listening on 127.0.0.1:{args.bridge_port}"))
            # The extension cannot know the watcher just (re)started, so the
            # first track can resolve before any report lands and fall back
            # to the slower UIA path. Worth waiting for - but only when
            # something is already playing. With the browser silent the MV3
            # service worker is asleep and will not report for up to 30s,
            # and waiting achieves nothing: it wakes the moment a tab turns
            # audible, which is exactly when the answer starts mattering.
            # Any session at all is not the same as something playing: a
            # paused Spotify would make every startup stall for the full
            # timeout waiting on an extension that has no reason to wake.
            playing_now = any(s.is_playing for s in await smtc.snapshot())
            if playing_now:
                waited = await await_extension(bridge, ATTACH_TIMEOUT)
                if not args.json:
                    print(c(GREEN, f"extension attached in {waited:.1f}s")
                          if bridge.connected else
                          c(DIM, "extension not reporting - UI Automation fallback"))
            elif not args.json:
                print(c(DIM, "extension attaches when playback starts"))

    if args.once:
        # Filter exactly as the loop does. Without this, --once reports every
        # session Windows knows about - including a paused Spotify - and a
        # consumer taking the first line gets whichever WinRT happened to
        # list first.
        sessions = [s for s in await smtc.snapshot()
                    if s.status in ("playing", "paused")]
        if not args.all:
            sessions = [s for s in sessions if s.is_playing]
        if not sessions:
            if args.json:
                print_json_stop()
            else:
                print(c(DIM, "nothing playing"))
            return 0
        for np in sessions:
            t0 = time.monotonic()
            try:
                tgt = evaluate(np, do_resolve=not args.no_resolve,
                               budget=args.budget, bridge=bridge)
            except Exception as exc:
                print(c(RED, f"resolve failed: {exc}"), file=sys.stderr)
                continue
            emit(np, tgt, time.monotonic() - t0)
        return 0

    # Warm the browser accessibility tree before the first real resolution,
    # otherwise track #1 of the session resolves against a cold tree.
    if not args.no_resolve:
        primed = R.prime()
        if not args.json:
            print(c(DIM, f"primed accessibility tree ({primed} tabs visible)"))

    if not args.json:
        print(c(DIM, f"watching (poll {args.interval}s) - ctrl-c to stop\n"))

    attached = bridge.connected if bridge is not None else False

    while True:
        # A browser opening or closing mid-run silently changes which
        # resolution path is in use; say so rather than leaving the user to
        # infer it from the `via` line.
        if bridge is not None:
            now_attached = bridge.connected
            if now_attached != attached:
                if now_attached:
                    # The answer may well be better now, so let anything
                    # provisional be asked again immediately.
                    tracker.retry_now()
                if not args.json:
                    print(c(DIM, f"{time.strftime('%H:%M:%S')}  extension "
                                 f"{'attached' if now_attached else 'went quiet'}\n"))
            attached = now_attached

        try:
            sessions = await smtc.snapshot()
        except Exception as exc:
            print(c(RED, f"snapshot failed: {exc}"), file=sys.stderr)
            await asyncio.sleep(args.interval)
            continue

        live = [s for s in sessions if s.status in ("playing", "paused")]
        if not args.all:
            live = [s for s in live if s.is_playing]

        if not live:
            # Same grace period as the pet: a tab switch empties the session
            # list for a beat, and announcing a stop there is just wrong.
            empty_polls += 1
            if not idle_announced and len(tracker) and empty_polls >= 3:
                if args.json:
                    print_json_stop()
                elif not args.json:
                    print(c(DIM, f"{time.strftime('%H:%M:%S')}  "
                                 f"-- nothing playing --\n"))
            idle_announced = True
        else:
            empty_polls = 0
            idle_announced = False

        for np in live:
            # The tracker decides this, not a plain "have I seen this track"
            # check: a provisional verdict earns a few more attempts, because
            # the first answer is often taken before the extension has woken
            # or Chromium has built its accessibility tree.
            if not tracker.due(np):
                continue
            t0 = time.monotonic()
            try:
                tgt = evaluate(np, do_resolve=not args.no_resolve,
                               budget=args.budget, bridge=bridge)
            except Exception as exc:
                # Previously only snapshot() was guarded, so a COM error or a
                # bad extractor import here killed the watcher outright.
                print(c(RED, f"resolve failed: {exc}"), file=sys.stderr)
                tracker.record(np, "ERROR")
                continue
            # Retry quietly; speak only when the answer actually changes.
            if tracker.record(np, tgt.verdict):
                emit(np, tgt, time.monotonic() - t0)

        tracker.keep_only(s.key for s in live)

        await asyncio.sleep(args.interval)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--interval", type=float, default=1.0, help="poll seconds (default 1.0)")
    p.add_argument("--budget", type=float, default=2.5, help="UIA walk budget seconds")
    p.add_argument("--once", action="store_true", help="one snapshot, then exit")
    p.add_argument("--all", action="store_true", help="include paused sessions")
    p.add_argument("--json", action="store_true", help="JSON lines output")
    p.add_argument("--no-resolve", action="store_true", help="skip URL resolution")
    p.add_argument("--probe", action="store_true", help="dump what UIA can see, then exit")
    p.add_argument("--no-bridge", action="store_true",
                   help="don't listen for the browser extension (UIA only)")
    p.add_argument("--bridge-port", type=int, default=DEFAULT_PORT,
                   help=f"port the extension reports to (default {DEFAULT_PORT})")
    args = p.parse_args()

    if args.probe:
        probe(args.budget)
        return 0

    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
