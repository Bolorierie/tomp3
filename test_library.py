"""The grabbed-track index: persistence, disk truth, and bad input."""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tomp3.library import FILENAME, Library  # noqa: E402

fails = []


def check(label, got, want):
    ok = got == want
    if not ok:
        fails.append(label)
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        print(f"        got {got!r} want {want!r}")


tmp = tempfile.mkdtemp(prefix="tomp3-lib-")
try:
    URL = "https://www.youtube.com/watch?v=xz0FkZd1Y9w"
    song = os.path.join(tmp, "Metallica - Bleeding Me.mp3")
    open(song, "w").close()

    print("--- basics ---")
    lib = Library(tmp)
    check("starts empty", len(lib), 0)
    check("unknown url -> nothing", lib.have(URL), None)

    lib.add(URL, song, "Metallica: Bleeding Me", 1788740000.0)
    check("after add -> one entry", len(lib), 1)
    check("have() finds it", lib.have(URL).title, "Metallica: Bleeding Me")

    print("\n--- survives a restart ---")
    lib2 = Library(tmp)
    check("reloaded from disk", len(lib2), 1)
    check("same path", lib2.have(URL).path, song)

    print("\n--- disk is the truth, not the index ---")
    os.remove(song)
    check("file gone -> have() is None", lib2.have(URL), None)
    check("but the entry is still recorded", lib2.get(URL) is not None, True)
    open(song, "w").close()
    check("file back -> grabbable again reverses", lib2.have(URL) is not None, True)

    print("\n--- bad input ---")
    with open(os.path.join(tmp, FILENAME), "a", encoding="utf-8") as fh:
        fh.write("this is not json\n")
        fh.write('{"no_url_field": true}\n')
        fh.write("\n")
        fh.write(json.dumps({"url": "https://x/y", "path": song, "title": "ok"}) + "\n")
    lib3 = Library(tmp)
    check("corrupt lines skipped, good ones kept", len(lib3), 2)

    print("\n--- later line wins ---")
    lib3.add(URL, song, "renamed", 1788750000.0)
    check("in-memory updated", lib3.have(URL).title, "renamed")
    check("and after reload", Library(tmp).have(URL).title, "renamed")

    print("\n--- unwritable index must not raise ---")
    ro = Library(os.path.join(tmp, "nested", "deep"))
    ro.add("https://a/b", "nope.mp3", "x", 0.0)
    check("add on a fresh dir works", ro.have("https://a/b") is None, True)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all passed'}")
sys.exit(1 if fails else 0)
