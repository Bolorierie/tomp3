"""End-to-end resolution test against whatever browser tabs are really open.

Feeds resolve_url() a title the way SMTC would, and checks it finds the
matching tab, reads its URL, and reaches the right verdict.
"""
import sys
import time

sys.path.insert(0, ".")
from tomp3 import resolve as R  # noqa: E402
from watch import evaluate  # noqa: E402
from tomp3.smtc import NowPlaying  # noqa: E402

R.prime()
tabs = R.open_tabs(budget=3.0)
print(f"visible tabs: {len(tabs)}")
for t in tabs:
    print(f"  {t.process:<12} {t.title[:60]!r}")
    print(f"       {t.url[:80]}")

if not tabs:
    print("\nNo tabs visible - open a browser tab and rerun.")
    raise SystemExit(0)

print("\n--- resolve_url() against each real tab title ---")
for t in tabs:
    # Simulate what SMTC would report: the media title, without the site
    # suffix the browser appends to the tab title.
    smtc_title = t.title.split(" - ")[0][:40]
    t0 = time.monotonic()
    res = R.resolve_url(smtc_title, app_hint=t.process, budget=3.0)
    ms = (time.monotonic() - t0) * 1000
    print(f"\n  smtc title : {smtc_title!r}")
    print(f"  -> url     : {res.url}")
    print(f"  -> how     : {res.how}  ({res.candidates} tabs)  [{ms:.0f}ms]")
    print(f"  -> yt-dlp  : {res.extractor}   ok={res.ok} refused={res.refused}")

print("\n--- full evaluate() with a synthetic browser session ---")
for t in tabs:
    np = NowPlaying(
        app_id=t.process, status="playing",
        title=t.title.split(" - ")[0][:40], artist="", album="",
        position=10.0, duration=200.0, thumbnail=False, updated_at=time.time(),
    )
    tgt = evaluate(np, budget=3.0)
    print(f"  {t.process:<12} -> {tgt.verdict:<14} {tgt.extractor or '-':<12} {tgt.note}")
