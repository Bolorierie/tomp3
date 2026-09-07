"""Log raw SMTC snapshots, so tab-switch behaviour can be observed not guessed.

    .venv/Scripts/python devsmtc.py

Prints every media session Windows reports, twice a second, with the raw
playback-status value. Switch tabs while it runs and the output shows
exactly what SMTC does - whether the session vanishes, changes status, gets
a new title, or is replaced by a different one.

Only lines that differ from the previous poll are printed, so the log is a
record of changes rather than a wall of repeats.
"""
import asyncio
import sys
import time

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from winrt.windows.media.control import (  # noqa: E402
    GlobalSystemMediaTransportControlsSessionManager as Mgr,
)

STATUS = {0: "CLOSED", 1: "OPENED", 2: "CHANGING", 3: "STOPPED",
          4: "PLAYING", 5: "PAUSED"}


async def main():
    mgr = await Mgr.request_async()
    print("watching SMTC - switch tabs now, ctrl-c to stop\n")
    print(f"{'time':<12} {'n':<3} {'status':<9} {'app':<28} title")
    print("-" * 100)
    last = None
    t0 = time.time()
    while True:
        rows = []
        try:
            sessions = list(mgr.get_sessions())
        except Exception as exc:
            rows.append(("!", "ERROR", str(exc)[:40], ""))
            sessions = []

        for s in sessions:
            try:
                app = s.source_app_user_model_id or "?"
            except Exception:
                app = "<unreadable>"
            try:
                raw = int(s.get_playback_info().playback_status)
                status = f"{STATUS.get(raw, '?')}({raw})"
            except Exception as exc:
                status = f"ERR:{type(exc).__name__}"
            title = ""
            try:
                props = await s.try_get_media_properties_async()
                if props is not None:
                    title = (props.title or "")[:44]
            except Exception as exc:
                title = f"<props {type(exc).__name__}>"
            rows.append((len(sessions), status, app[:28], title))

        key = repr(rows)
        if key != last:
            last = key
            stamp = f"+{time.time() - t0:6.1f}s"
            if not rows:
                print(f"{stamp:<12} 0   -- no sessions --", flush=True)
            for n, status, app, title in rows:
                print(f"{stamp:<12} {n:<3} {status:<9} {app:<28} {title}", flush=True)
            print(flush=True)
        await asyncio.sleep(0.5)


try:
    asyncio.run(main())
except KeyboardInterrupt:
    print("\nstopped")
