"""Screenshot the bubble as it really renders, so it can be looked at.

Grabs the screen region the window occupies (rather than PrintWindow) so
what lands in the file is exactly what is composited on the desktop,
colour-key transparency included. Writes a BMP; ffmpeg turns it into a PNG.
"""
import ctypes
import os
import sys
import tempfile
import time
import tkinter as tk
from ctypes import wintypes

TMP = tempfile.mkdtemp(prefix="tomp3-shot-")
sys.path.insert(0, ".")
from tomp3 import settings as _settings  # noqa: E402
_settings.PATH = os.path.join(TMP, "prefs.json")

from pet import Pet  # noqa: E402
from tomp3.grab import Progress  # noqa: E402
from tomp3.smtc import NowPlaying  # noqa: E402
from watch import Target  # noqa: E402

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()

# Without explicit prototypes ctypes truncates 64-bit GDI handles to int and
# SelectObject raises OverflowError.
_c = ctypes.c_int
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, _c, _c]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.BitBlt.argtypes = [wintypes.HDC, _c, _c, _c, _c, wintypes.HDC, _c, _c,
                         wintypes.DWORD]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


gdi32.GetDIBits.restype = _c
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT,
                            wintypes.UINT, ctypes.c_void_p,
                            ctypes.POINTER(BITMAPINFO), wintypes.UINT]


def grab(x, y, w, h, path):
    screen = user32.GetDC(0)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    gdi32.SelectObject(mem, bmp)
    gdi32.BitBlt(mem, 0, 0, w, h, screen, x, y, 0x00CC0020)  # SRCCOPY

    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h            # negative = top-down
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)

    stride = w * 4
    rows = [buf.raw[r * stride:(r + 1) * stride] for r in range(h)][::-1]
    pixels = b"".join(rows)
    size = 54 + len(pixels)
    header = (b"BM" + size.to_bytes(4, "little") + b"\0" * 4 +
              (54).to_bytes(4, "little") + (40).to_bytes(4, "little") +
              w.to_bytes(4, "little", signed=True) +
              h.to_bytes(4, "little", signed=True) +
              (1).to_bytes(2, "little") + (32).to_bytes(2, "little") +
              b"\0" * 24)
    with open(path, "wb") as fh:
        fh.write(header + pixels)

    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(0, screen)


root = tk.Tk()
pet = Pet(root, scale=3, port=None, out_dir=TMP)
pet.root.after = lambda *a, **k: None      # freeze the animation

# Park it somewhere with room above for the bubble.
pet.x, pet.y = 420, 520
pet._place()

pet.now_playing = NowPlaying(
    app_id="brave.exe", status="playing",
    title="Bleeding Me (Copenhagen, Denmark - June 15, 2022)",
    artist="Metallica", album="", position=42.0, duration=420.0,
    thumbnail=True, updated_at=0.0)
pet.target = Target("DOWNLOADABLE", "browser",
                    url="https://www.youtube.com/watch?v=xz0FkZd1Y9w",
                    extractor="youtube")

scenes = {
    "cta": lambda: None,
    "progress": lambda: pet._on_grab(
        Progress("downloading", 0.62, "62%  2.4MB/s", title="Bleeding Me")),
    "saved": lambda: pet._on_grab(
        Progress("done", 1.0, "Metallica - Bleeding Me.mp3",
                 filename=os.path.join(TMP, "x.mp3"),
                 url="https://www.youtube.com/watch?v=xz0FkZd1Y9w",
                 title="Metallica: Bleeding Me")),
}

import tomp3.theme as theme  # noqa: E402

shots = []
for mode in ("dark", "light"):
    pet.theme_name = mode
    pet.pal = theme.PALETTES[mode]
    for name, setup in scenes.items():
        setup()
        pet.state = "idle"
        pet._tick()
        pet.bubble_open = True
        pet._draw_bubble()
        # BitBlt reads the screen, so the compositor must have actually
        # painted the new geometry first - one update() is not enough after
        # a resize, and the grab comes back as bare wallpaper.
        for _ in range(12):
            root.update()
            root.update_idletasks()
            time.sleep(0.03)
        b = pet.bubble.win
        x, y = b.winfo_rootx(), b.winfo_rooty()
        w, h = b.winfo_width(), b.winfo_height()
        # include the cat below the bubble
        out = os.path.join(TMP, f"{mode}-{name}.bmp")
        grab(x - 10, y - 6, w + 20, h + pet.size + 24, out)
        shots.append(out)
        print(f"  {mode}/{name}: {w}x{h} -> {out}")

print("\n".join(shots))
with open(os.path.join(TMP, "list.txt"), "w") as fh:
    fh.write("\n".join(shots))
print("TMPDIR=" + TMP)
root.destroy()
