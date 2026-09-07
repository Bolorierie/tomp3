"""Import the app with no console attached, the way a double-click does.

Run under pythonw.exe, sys.stdout and sys.stderr are None rather than
streams that merely aren't terminals. Anything reaching for a method on
them raises during import, and in a --windowed build the traceback goes
nowhere - the app just fails to appear.

Running the test suite through a pipe does NOT catch this: a pipe is a
perfectly good stdout. Only a genuinely detached process reproduces it.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHONW = os.path.join(HERE, ".venv", "Scripts", "pythonw.exe")
REPORT = os.path.join(HERE, "_noconsole_result.txt")

PROBE = r'''
import sys, traceback
report = sys.argv[1]
lines = []
lines.append("sys.stdout is None: %r" % (sys.stdout is None,))
lines.append("sys.stderr is None: %r" % (sys.stderr is None,))
ok = True
for mod in ("watch", "tomp3.smtc", "tomp3.resolve", "tomp3.bridge",
            "tomp3.grab", "tomp3.bubble", "tomp3.sprites", "pet"):
    try:
        __import__(mod)
        lines.append("  ok   import %s" % mod)
    except Exception:
        ok = False
        lines.append("  FAIL import %s" % mod)
        lines.append(traceback.format_exc())
# print() must be a no-op, not a crash, when the stream is None.
try:
    print("this goes nowhere")
    print("so does this", file=sys.stderr)
    lines.append("  ok   print() with no console is harmless")
except Exception:
    ok = False
    lines.append("  FAIL print() raised")
    lines.append(traceback.format_exc())
lines.append("PASS" if ok else "FAIL")
open(report, "w", encoding="utf-8").write(chr(10).join(lines) + chr(10))
'''


def main() -> int:
    if not os.path.isfile(PYTHONW):
        print(f"no pythonw at {PYTHONW}")
        return 1
    if os.path.exists(REPORT):
        os.remove(REPORT)

    subprocess.run([PYTHONW, "-c", PROBE, REPORT], cwd=HERE, timeout=180)

    if not os.path.exists(REPORT):
        print("FAIL: the detached process wrote nothing - it died on import")
        return 1
    with open(REPORT, encoding="utf-8") as fh:
        out = fh.read()
    print(out)
    os.remove(REPORT)
    return 0 if out.rstrip().endswith("PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
