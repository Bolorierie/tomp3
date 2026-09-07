"""Bridge endpoint + bridge-backed resolution, without needing a browser.

Posts the exact JSON the extension sends, then checks the resolver reaches
the right verdict - including the SoundCloud case the extension exists for.
"""
import json
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tomp3.bridge import Bridge  # noqa: E402
from tomp3.resolve import resolve_via_bridge  # noqa: E402
from tomp3.smtc import NowPlaying  # noqa: E402
from watch import evaluate  # noqa: E402

PORT = 8912
EXT_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        print(f"        got  {got!r}")
        print(f"        want {want!r}")


def post(tabs, origin=EXT_ORIGIN):
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/report",
        data=json.dumps({"v": 1, "tabs": tabs}).encode(),
        headers={"Content-Type": "application/json", "Origin": origin},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, None


bridge = Bridge(port=PORT)
if not bridge.start():
    print(f"could not start bridge: {bridge.error}")
    raise SystemExit(1)

try:
    print("--- endpoint ---")
    check("no report yet -> not connected", bridge.connected, False)

    status, body = post([{
        "url": "https://www.youtube.com/watch?v=Y9KC7uhMY9s&list=RDY9KC7uhMY9s",
        "title": "Marvin Gaye - What's Going On - YouTube",
        "audible": True, "active": True, "muted": False,
    }])
    check("accepts extension origin", status, 200)
    check("stored one tab", body and body.get("tabs"), 1)
    check("now connected", bridge.connected, True)

    status, _ = post([], origin="https://evil.example.com")
    check("rejects a web page origin", status, 403)
    check("rejected post did not clobber state", len(bridge.audible_tabs()), 1)

    print("\n--- resolution via bridge ---")
    res = resolve_via_bridge("Marvin Gaye \"What's Going On\"", bridge)
    check("single audible tab needs no title match", res.how,
          "extension:only-audible-tab")
    check("playlist params stripped", res.url,
          "https://www.youtube.com/watch?v=Y9KC7uhMY9s")
    check("single-video extractor, not the playlist one", res.extractor, "youtube")
    check("downloadable", res.ok, True)

    print("\n--- the SoundCloud case ---")
    # Tab URL is the site root; only the adapter knows the track.
    post([{
        "url": "https://soundcloud.com/",
        "title": "JUSTIN TIMBERLAKE - SUMMER LOVE (KAI WACHI REMIX)",
        "audible": True, "active": True, "muted": False,
        "precise": "https://soundcloud.com/kaiwachi/summer-love-remix",
        "site": "soundcloud",
    }])
    np = NowPlaying(
        app_id="Brave.G77M5NHOGJ5OQQ2KDWLQ57QMVU", status="playing",
        title="JUSTIN TIMBERLAKE - SUMMER LOVE (KAI WACHI REMIX)",
        artist="KAI WACHI", album="", position=1.0, duration=158.0,
        thumbnail=True, updated_at=time.time(),
    )
    tgt = evaluate(np, bridge=bridge)
    check("adapter URL used, not the site root", tgt.url,
          "https://soundcloud.com/kaiwachi/summer-love-remix")
    check("credited to the adapter", tgt.how, "extension:soundcloud")
    check("extractor found", tgt.extractor, "soundcloud")
    check("was TOO_COARSE, now DOWNLOADABLE", tgt.verdict, "DOWNLOADABLE")

    print("\n--- YouTube hover preview: right tab, wrong track ---")
    # Hovering a sidebar thumbnail plays that video inline with no
    # navigation, so SMTC reports the preview while the tab URL still points
    # at the page you are actually on.
    MEGADETH = "https://www.youtube.com/watch?v=ivqKTwmCmks"
    post([{"url": MEGADETH, "title": "Trust - Megadeth - YouTube",
           "audible": True, "active": True, "muted": False}])
    np = NowPlaying(
        app_id="Brave.G77M5NHOGJ5OQQ2KDWLQ57QMVU", status="playing",
        title="Jeremih - No More (Full EP) - iTunesOn", artist="", album="",
        position=1.0, duration=100.0, thumbnail=True, updated_at=time.time())
    tgt = evaluate(np, bridge=bridge)
    check("preview -> not reported downloadable", tgt.verdict, "MISMATCH")
    check("preview -> credited to the conflict", tgt.how, "extension:title-conflict")

    # The same tab, actually playing its own page, must still work.
    np_ok = NowPlaying(
        app_id="Brave.G77M5NHOGJ5OQQ2KDWLQ57QMVU", status="playing",
        title="Trust - Megadeth", artist="Megadeth", album="",
        position=1.0, duration=100.0, thumbnail=True, updated_at=time.time())
    tgt_ok = evaluate(np_ok, bridge=bridge)
    check("same tab playing its own page -> downloadable",
          tgt_ok.verdict, "DOWNLOADABLE")
    check("and it is the right url", tgt_ok.url, MEGADETH)

    # An unreadable tab title must not be treated as a conflict - we simply
    # cannot tell, and vetoing on that would break ordinary resolution.
    post([{"url": MEGADETH, "title": "", "audible": True, "active": True}])
    tgt_blank = evaluate(np, bridge=bridge)
    check("no tab title -> no false conflict", tgt_blank.verdict, "DOWNLOADABLE")

    print("\n--- muted and ambiguous cases ---")
    post([{"url": "https://soundcloud.com/a/b", "title": "x", "audible": True,
           "muted": True, "active": True}])
    check("muted tabs are not audible", bridge.audible_tabs(), [])

    post([
        {"url": "https://www.youtube.com/watch?v=aaaaaaaaaaa",
         "title": "First Track Title - YouTube", "audible": True, "active": True},
        {"url": "https://www.youtube.com/watch?v=bbbbbbbbbbb",
         "title": "Second Track Title - YouTube", "audible": True, "active": False},
    ])
    res = resolve_via_bridge("Second Track Title", bridge)
    check("two audible tabs -> disambiguated by title", res.url,
          "https://www.youtube.com/watch?v=bbbbbbbbbbb")
    check("credited to title match", res.how, "extension:title-match")
    res = resolve_via_bridge("Something Else Entirely", bridge)
    check("ambiguous -> defers to UIA", res, None)

finally:
    bridge.stop()

print(f"\n{'FAILED' if fails else 'all passed'} ({fails} failures)")
sys.exit(1 if fails else 0)
