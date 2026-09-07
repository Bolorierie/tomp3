"""Build the frozen app and zip it for someone who has nothing installed.

    python package.py                 # build + zip
    python package.py --with-ffmpeg   # also bundle ffmpeg (much bigger)
    python package.py --skip-build    # zip whatever is already in dist/

Produces tomp3-windows.zip: unzip, double-click tomp3.exe, done. No Python,
no terminal, no installer.

The build is --windowed, so there is no console flashing up. That also means
a startup crash would be silent, which is what `tomp3.exe --selftest` is
for - it checks the dependencies most likely to break when frozen and
prints the result.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist", "tomp3")
ZIP = os.path.join(HERE, "tomp3-windows.zip")

PYINSTALLER = [
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir",
    "--windowed", "--name", "tomp3",
    "--collect-all", "winrt",
    "--collect-submodules", "yt_dlp",
    "--collect-all", "uiautomation",
    "--hidden-import", "comtypes.stream",
    os.path.join(HERE, "pet.py"),
]

README = """tomp3 - a cat that grabs the music you are playing
==================================================

WHAT TO DO
  1. Unzip this folder anywhere (Desktop is fine).
  2. Double-click  tomp3.exe
  3. A small cat appears above your taskbar.

Windows will probably say "Windows protected your PC" the first time.
That is because the program is not signed, not because anything is wrong.
Click  More info  ->  Run anyway.

USING IT
  Play something in your browser. The cat wakes up and its ears go up when
  it can save what you are listening to.

  Click the cat once   ->  shows what it found
  Click it again       ->  saves it
  The X                ->  closes the speech bubble
  Right-click the cat  ->  settings, download folder, and Quit
  Drag it              ->  it stays where you put it

WHERE THE MUSIC GOES
  Your Music folder, in a folder called tomp3.
  Right-click the cat -> Change download folder to move it.

IF IT STOPS WORKING
  Run  tomp3.exe --selftest  from a command prompt - it prints what is
  wrong. The program keeps itself up to date automatically each time it
  starts, so most problems fix themselves after a restart.

ABOUT MP3
  Without ffmpeg installed, files are saved in their original format
  (usually .m4a), which plays everywhere and is actually better quality.
  To get .mp3 files instead, put ffmpeg.exe in the same folder as
  tomp3.exe, or install it with:  winget install Gyan.FFmpeg
"""


def build() -> bool:
    print("building (this takes a couple of minutes)...")
    result = subprocess.run(PYINSTALLER, cwd=HERE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace")
    if result.returncode != 0:
        print(result.stdout[-3000:])
        print(f"\nPyInstaller failed with {result.returncode}")
        return False
    return True


def add_ffmpeg() -> None:
    from tomp3.grab import find_ffmpeg
    src = find_ffmpeg()
    if not src:
        print("  ffmpeg: not found, skipping")
        return
    size = os.path.getsize(src) / 1e6
    shutil.copy2(src, os.path.join(DIST, "ffmpeg.exe"))
    print(f"  ffmpeg: bundled ({size:.0f} MB)")


def make_zip() -> str:
    with open(os.path.join(DIST, "README.txt"), "w", encoding="utf-8") as fh:
        fh.write(README)
    if os.path.exists(ZIP):
        os.remove(ZIP)
    total = 0
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for root, _dirs, files in os.walk(DIST):
            for name in files:
                full = os.path.join(root, name)
                total += os.path.getsize(full)
                # Everything sits under one folder, so unzipping cannot
                # scatter 400 files across someone's Desktop.
                arc = os.path.join("tomp3", os.path.relpath(full, DIST))
                zf.write(full, arc)
    print(f"  raw: {total / 1e6:.0f} MB -> zip: {os.path.getsize(ZIP) / 1e6:.0f} MB")
    return ZIP


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--skip-build", action="store_true")
    p.add_argument("--with-ffmpeg", action="store_true",
                   help="bundle ffmpeg so MP3 works out of the box")
    args = p.parse_args()

    if not args.skip_build and not build():
        return 1
    if not os.path.isdir(DIST):
        print(f"no build at {DIST}")
        return 1

    print("packaging...")
    if args.with_ffmpeg:
        add_ffmpeg()
    path = make_zip()

    exe = os.path.join(DIST, "tomp3.exe")
    print(f"\nwrote {path}")
    print(f"sanity-check the build first:  {exe} --selftest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
