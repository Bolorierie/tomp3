"""Resolution decision logic, with the UIA layer stubbed out.

The case that matters most here is the regression: reporting a URL that has
nothing to do with the audio is worse than reporting nothing, because the
caller acts on it.
"""
import sys

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tomp3 import resolve as R  # noqa: E402
from tomp3.resolve import TabInfo  # noqa: E402

YT = "https://www.youtube.com/watch?v=A2Ojfv3ziXg"
SC_TRACK = "https://soundcloud.com/hayoung/hello-is-this-newjeans"

fails = 0


def check(label, got, want):
    global fails
    if got != want:
        fails += 1
        print(f"  FAIL {label}\n        got  {got!r}\n        want {want!r}")
    else:
        print(f"  ok   {label}")


def stub(tabs=(), bars=()):
    R.open_tabs = lambda budget=2.5, only=None, strict=True, _retry=True: list(tabs)
    R.address_bars = lambda budget=1.5, only=None: list(bars)


def bar(url, window):
    return TabInfo(url=url, title="Address and search bar", window=window,
                   process="brave.exe", depth=5)


def doc(url, title):
    return TabInfo(url=url, title=title, window=title + " - Brave",
                   process="brave.exe", depth=9)


real_open_tabs, real_address_bars = R.open_tabs, R.address_bars
try:
    print("--- the regression: wrong-track URL must not be returned ---")
    # SoundCloud is playing; the active tab (and so the omnibox and window
    # title) is an unrelated YouTube video. This previously returned the
    # YouTube URL and called it DOWNLOADABLE.
    stub(tabs=[], bars=[bar(YT, "Linkin Park - Hybrid Theory [Full Album] - YouTube - Brave")])
    res = R.resolve_url("hello is this newjeans ? - Hayoung", app_hint="brave.exe")
    check("does not borrow the unrelated URL", res.url, None)
    check("reports unresolved", res.how, "unresolved")

    print("\n--- the address bar is still used when it agrees ---")
    stub(tabs=[], bars=[bar(YT, "Linkin Park - Hybrid Theory [Full Album] - YouTube - Brave")])
    res = R.resolve_url("Linkin Park - Hybrid Theory [Full Album]", app_hint="brave.exe")
    check("matching window title is trusted", res.url, YT)
    check("credited to the address bar", res.how, "address-bar-fallback")
    check("downloadable", res.ok, True)

    print("\n--- a matching tab document still wins outright ---")
    stub(tabs=[doc(SC_TRACK, "hello is this newjeans ? by Hayoung")], bars=[])
    res = R.resolve_url("hello is this newjeans ?", app_hint="brave.exe")
    check("tab document preferred", res.url, SC_TRACK)
    check("credited to the tab match", res.how, "tab-title-match")

    print("\n--- 'any supported tab' is gone ---")
    # One perfectly downloadable tab is open, but nothing ties it to the
    # audio. Previously this was returned as a last resort.
    stub(tabs=[doc(YT, "Some Completely Unrelated Video")], bars=[])
    res = R.resolve_url("hello is this newjeans ? - Hayoung", app_hint="brave.exe")
    check("unrelated open tab is not guessed at", res.url, None)

    print("\n--- a site-root URL surfaces as coarse, not swapped out ---")
    stub(tabs=[], bars=[bar("https://soundcloud.com/",
                            "hello is this newjeans ? by Hayoung - Brave")])
    res = R.resolve_url("hello is this newjeans ?", app_hint="brave.exe")
    check("keeps the coarse URL", res.url, "https://soundcloud.com/")
    check("flagged too coarse", res.too_coarse, True)
    check("not downloadable", res.ok, False)
finally:
    R.open_tabs, R.address_bars = real_open_tabs, real_address_bars

print(f"\n{'FAILED' if fails else 'all passed'} ({fails} failures)")
sys.exit(1 if fails else 0)
