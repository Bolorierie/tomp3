"""The desktop pet: a cat that reacts to what's playing.

    python pet.py                 # remembers where you left it
    python pet.py --scale 3       # bigger
    python pet.py --cat siamese   # pick a cat
    python pet.py --no-bridge     # UI Automation only

Click the cat once to see what it found, again to grab it - so nothing
downloads unseen. The bubble stays until you press its X. Right-click
for format, quality and the download folder. Drag it anywhere.

Two threads, deliberately: Tk owns the main thread and must never block,
while a resolution can take the better part of a second. The watcher runs
its asyncio loop on a worker thread and posts results through a queue that
Tk drains on its own timer. Nothing touches a Tk object off the main thread.
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk

from tomp3 import settings, sprites, updater
from tomp3.bridge import Bridge, DEFAULT_PORT, synth_now_playing
from tomp3.bubble import Bubble
from tomp3.grab import DEFAULT_OUT, GrabOptions, Grabber
from tomp3.library import Library
from tomp3.smtc import Smtc
from tomp3.theme import palette, system_theme
from tomp3.tracker import Tracker
from watch import evaluate

KEY = "#ff00ff"          # colour-key: painted transparent, also click-through
POLL_S = 1.0
ANIM_MS = 180
TASKBAR_PAD = 4
THEME_EVERY = 22         # animation ticks between theme re-reads (~4s)
PLEASED_TICKS = 14       # how long the happy hop lasts (~2.5s)
# SMTC drops a session, or reports it as "changing", for a poll or two while
# a browser switches tabs. Believing the first empty snapshot puts the cat to
# sleep mid-song, so a stop has to be sustained before it counts.
STOP_AFTER = 3
DWELL_TICKS = 4          # ~0.7s of hovering to wake a click-through cat

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20

PERKY = {"DOWNLOADABLE"}

# The raw verdict is an implementation detail. This is what the cat says.
EXCUSES = {
    "MISMATCH": "this tab is playing a preview, not the page it's on",
    "TOO_COARSE": "can't tell which track from this page - open it directly",
    "NO_URL": "can't read this tab's address yet",
    "UNSUPPORTED": "nothing can grab this site",
    "DRM": "protected stream - can't be saved",
    "LOCAL": "this one's already a file on your disk",
}


# --------------------------------------------------------------------------
# where the desktop ends (excluding the taskbar)
# --------------------------------------------------------------------------
class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def work_area() -> tuple[int, int, int, int]:
    """Usable desktop rect, so the cat sits on the taskbar not behind it."""
    r = _RECT()
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
        if r.right > r.left and r.bottom > r.top:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1040


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor_pos() -> tuple[int, int]:
    pt = _POINT()
    try:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    except Exception:
        return -1, -1
    return pt.x, pt.y


# --------------------------------------------------------------------------
# worker: the watcher, off the main thread
# --------------------------------------------------------------------------
def _worker(out: queue.Queue, stop: threading.Event, port: int | None) -> None:
    async def loop():
        bridge = None
        if port is not None:
            bridge = Bridge(port=port)
            if not bridge.start():
                # Degrading to UI Automation silently is how a port collision
                # looks like a broken extension. Say so.
                out.put(("bridge", None, bridge.error))
                bridge = None

        smtc = Smtc()
        tracker = Tracker()
        attached = False
        had_track = False
        empty_polls = 0
        last_key = None
        try:
            while not stop.is_set():
                if bridge is not None:
                    now_attached = bridge.connected
                    if now_attached and not attached:
                        tracker.retry_now()   # the answer may be better now
                    attached = now_attached

                try:
                    np = await smtc.best_playing(prefer_key=last_key)
                except Exception:
                    np = None
                if np is None:
                    # Brave withdraws its media session after a few seconds
                    # while the audio keeps going, so SMTC saying "nothing"
                    # is not evidence of silence. The extension sees the
                    # audible tab regardless.
                    np = synth_now_playing(bridge)

                if np is None:
                    empty_polls += 1
                    if had_track and empty_polls >= STOP_AFTER:
                        had_track = False
                        last_key = None
                        out.put(("stopped", None, None))
                else:
                    empty_polls = 0
                    had_track = True
                    last_key = np.key
                    if tracker.due(np):
                        try:
                            tgt = evaluate(np, bridge=bridge)
                        except Exception as exc:
                            tracker.record(np, "ERROR")
                            out.put(("error", np, str(exc)))
                        else:
                            # Retry quietly; only speak when it changes.
                            if tracker.record(np, tgt.verdict):
                                out.put(("track", np, tgt))
                tracker.keep_only([np.key] if np is not None else [])
                await asyncio.sleep(POLL_S)
        finally:
            if bridge is not None:
                bridge.stop()

    try:
        asyncio.run(loop())
    except Exception as exc:            # a dead worker must not fail silently
        out.put(("fatal", None, str(exc)))


# --------------------------------------------------------------------------
# the pet
# --------------------------------------------------------------------------
class Pet:
    def __init__(self, root: tk.Tk, scale: int, port: int | None,
                 breed: str | None = None, out_dir: str | None = None) -> None:
        self.root = root
        self.prefs = settings.load()
        self.scale = scale
        self.breed = breed or self.prefs.get("breed") or sprites.DEFAULT_BREED
        self.bridge_error: str | None = None
        self.size = sprites.SIZE * scale
        self.bar_h = max(4, scale * 2)

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", KEY)
        root.config(bg=KEY)

        self.canvas = tk.Canvas(root, width=self.size, height=self.size + self.bar_h,
                                bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack()

        self.frames = self._load_frames()
        self.item = self.canvas.create_image(0, 0, anchor="nw",
                                             image=self.frames[("idle", "r")][0])
        top_y = self.size + 1
        self.bar_bg = self.canvas.create_rectangle(
            0, top_y, self.size, top_y + self.bar_h - 2, fill=KEY, outline=KEY)
        self.bar_fg = self.canvas.create_rectangle(
            0, top_y, 0, top_y + self.bar_h - 2, fill=KEY, outline=KEY)

        self.left, self.top, self.right, self.bottom = work_area()
        self.x, self.y = self._restore_position()
        self._place()

        self.state = "sleep"
        self.facing = "r"
        self.frame = 0
        self.walk_left = 0
        self.step = 2
        self.since_walk = 0
        self.pleased_left = 0

        self.now_playing = None
        self.target = None
        self.grab = None

        self.theme_name = system_theme()
        self.pal = palette(self.theme_name)
        self._theme_countdown = THEME_EVERY
        self.bubble = Bubble(root, KEY, on_close=self._close_bubble,
                             on_cancel=self._cancel_grab,
                             on_grab=self._start_grab)
        try:
            self.bubble.opacity = max(0.4, min(1.0, float(self.prefs.get("opacity", 0.95))))
        except (TypeError, ValueError):
            self.bubble.opacity = 0.95
        self._opacity_var = tk.StringVar(value=f"{self.bubble.opacity:.2f}")
        self.bubble_open = False
        self._dwell = 0
        self._click_through = False

        self._drag_from = None
        self._moved = 0
        self.canvas.bind("<Button-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", self._menu)

        self.q: queue.Queue = queue.Queue()
        out_dir = out_dir or self.prefs.get("out_dir") or DEFAULT_OUT
        self.library = Library(out_dir)
        self.grabber = Grabber(self.q, GrabOptions(
            out_dir=out_dir,
            audio_format=self.prefs.get("audio_format", "mp3"),
            quality=self.prefs.get("quality", "192")))
        self._fmt_var = tk.StringVar(value=self.grabber.options.audio_format)
        self._rate_var = tk.StringVar(value=self.grabber.options.quality)

        self.stop = threading.Event()
        self.thread = threading.Thread(target=_worker, args=(self.q, self.stop, port),
                                       daemon=True, name="tomp3-watcher")
        self.thread.start()

        self._tick()
        self._drain()

    # -- sprites ----------------------------------------------------------
    def _load_frames(self) -> dict:
        """Real pack if installed, else the procedural cat. Both directions."""
        root_dir = os.path.dirname(os.path.abspath(__file__))
        out: dict = {}
        for state, count in sprites.STATES.items():
            files = sprites.pack_frames(root_dir, state)
            if files:
                imgs = [tk.PhotoImage(file=p) for p in files]
                imgs = [i.zoom(self.scale) if self.scale > 1 else i for i in imgs]
                out[(state, "r")] = imgs
                out[(state, "l")] = imgs      # Tk cannot mirror a file image
            else:
                grids = [sprites.cat(state, f, self.breed) for f in range(count)]
                out[(state, "r")] = [g.to_photo(tk, KEY, self.scale) for g in grids]
                out[(state, "l")] = [g.flipped().to_photo(tk, KEY, self.scale)
                                     for g in grids]
        return out

    # -- geometry ---------------------------------------------------------
    def _restore_position(self) -> tuple[int, int]:
        """Where we were last time, if it is still on a screen."""
        floor = self.bottom - self.size - self.bar_h - TASKBAR_PAD
        x, y = self.prefs.get("x"), self.prefs.get("y")
        if isinstance(x, int) and isinstance(y, int):
            # A monitor may have been unplugged since; clamp back into view.
            if self.left - 20 <= x <= self.right and self.top - 20 <= y <= self.bottom:
                return (max(self.left, min(x, self.right - self.size)),
                        max(self.top, min(y, floor)))
        return (self.left + self.right) // 2, floor

    def _place(self) -> None:
        self.root.geometry(
            f"{self.size}x{self.size + self.bar_h}+{int(self.x)}+{int(self.y)}")

    def _save_prefs(self) -> None:
        settings.save({
            "x": int(self.x), "y": int(self.y),
            "breed": self.breed, "scale": self.scale,
            "audio_format": self.grabber.options.audio_format,
            "quality": self.grabber.options.quality,
            "out_dir": self.grabber.options.out_dir,
            "opacity": round(self.bubble.opacity, 2),
        })

    # -- progress strip ---------------------------------------------------
    def _show_progress(self, fraction: float) -> None:
        top_y = self.size + 1
        w = max(2, int(self.size * max(0.0, min(1.0, fraction))))
        self.canvas.itemconfig(self.bar_bg, fill=self.pal["track"],
                               outline=self.pal["track"])
        self.canvas.coords(self.bar_fg, 0, top_y, w, top_y + self.bar_h - 2)
        self.canvas.itemconfig(self.bar_fg, fill=self.pal["accent"],
                               outline=self.pal["accent"])

    def _hide_progress(self) -> None:
        self.canvas.itemconfig(self.bar_bg, fill=KEY, outline=KEY)
        self.canvas.itemconfig(self.bar_fg, fill=KEY, outline=KEY)

    # -- animation --------------------------------------------------------
    def _tick(self) -> None:
        self._theme_countdown -= 1
        if self._theme_countdown <= 0:
            self._theme_countdown = THEME_EVERY
            current = system_theme()
            if current != self.theme_name:
                self.theme_name, self.pal = current, palette(current)
                if self.bubble_open:
                    self._draw_bubble()

        if self.pleased_left > 0:
            self.pleased_left -= 1
            if self.pleased_left == 0:
                self.state = "alert" if self._perky() else "idle"

        frames = self.frames.get((self.state, self.facing)) \
            or self.frames[("idle", self.facing)]
        self.frame = (self.frame + 1) % len(frames)
        self.canvas.itemconfig(self.item, image=frames[self.frame])

        if self.walk_left > 0:
            self.walk_left -= 1
            dx = self.step if self.facing == "r" else -self.step
            self.x += dx
            if self.x < self.left:
                self.x, self.facing = self.left, "r"
            elif self.x > self.right - self.size:
                self.x, self.facing = self.right - self.size, "l"
            self._place()
            if self.bubble_open:
                self._draw_bubble()
            if self.walk_left == 0:
                self.state = "alert" if self._perky() else "idle"
        elif self.state in ("idle", "alert"):
            self.since_walk += 1
            if self.since_walk > 40:
                self.since_walk = 0
                self.facing = "l" if self.facing == "r" else "r"
                self.walk_left = 18
                self.state = "walk"

        self._update_click_through()
        self.root.after(ANIM_MS, self._tick)

    # -- state ------------------------------------------------------------
    def _already(self):
        if not (self.target and self.target.url):
            return None
        return self.library.have(self.target.url)

    def _perky(self) -> bool:
        if not (self.target and self.target.verdict in PERKY):
            return False
        return self._already() is None

    # -- downloads --------------------------------------------------------
    def _on_grab(self, p) -> None:
        self.grab = p
        if p.status in ("queued", "downloading", "converting"):
            self.state, self.walk_left = "busy", 0
            self._show_progress(p.fraction)
        else:
            if p.status == "done" and p.url:
                self.library.add(p.url, p.filename, p.title, time.time())
                self.state, self.walk_left = "pleased", 0
                self.pleased_left = PLEASED_TICKS
            else:
                self.state = "alert" if self._perky() else "idle"
            self._hide_progress()
        if self.bubble_open:
            self._draw_bubble()

    def _set_format(self, name: str) -> None:
        self.grabber.options.audio_format = name
        self._fmt_var.set(name)
        self._save_prefs()

    def _set_quality(self, kbps: str) -> None:
        self.grabber.options.quality = kbps
        self._rate_var.set(kbps)
        self._save_prefs()

    def _open_folder(self) -> None:
        path = self.grabber.options.out_dir
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)
        except Exception as exc:
            print(f"pet: cannot open {path}: {exc}", file=sys.stderr)

    def _set_opacity(self, value: float) -> None:
        self.bubble.opacity = value
        self._opacity_var.set(f"{value:.2f}")
        self._save_prefs()
        if self.bubble_open:
            # Re-aim the fade at the new target so it takes effect now.
            self.bubble._fade(value)

    def _choose_folder(self) -> None:
        from tkinter import filedialog
        path = filedialog.askdirectory(
            initialdir=self.grabber.options.out_dir,
            title="Where should grabbed audio go?")
        if not path:
            return
        path = os.path.normpath(path)
        self.grabber.options.out_dir = path
        # The index describes a folder's contents, so it moves with it.
        self.library = Library(path)
        self._save_prefs()
        if self.bubble_open:
            self._draw_bubble()

    def _start_grab(self, force: bool = False) -> bool:
        tgt = self.target
        if not (tgt and tgt.verdict == "DOWNLOADABLE" and tgt.url):
            return False
        if not force and self._already() is not None:
            return False
        title = self.now_playing.label if self.now_playing else ""
        return self.grabber.submit(tgt.url, title)

    # -- watcher events ---------------------------------------------------
    def _drain(self) -> None:
        try:
            while True:
                kind, np, payload = self.q.get_nowait()
                if kind == "stopped":
                    self.now_playing, self.target = None, None
                    if self.pleased_left == 0:
                        self.state, self.walk_left = "sleep", 0
                elif kind == "track":
                    self.now_playing, self.target = np, payload
                    if self.state == "sleep":
                        self.state = "idle"
                    if payload and payload.verdict in PERKY and self.pleased_left == 0 \
                            and not self.grabber.busy:
                        self.state, self.walk_left = "alert", 0
                elif kind == "grab":
                    self._on_grab(payload)
                    continue
                elif kind == "bridge":
                    self.bridge_error = payload
                elif kind in ("error", "fatal"):
                    print(f"pet: worker {kind}: {payload}", file=sys.stderr)
                if self.bubble_open:
                    self._draw_bubble()
        except queue.Empty:
            pass
        self.root.after(250, self._drain)

    # -- interaction ------------------------------------------------------
    def _press(self, ev) -> None:
        self._drag_from = (ev.x_root - self.x, ev.y_root - self.y)
        self._moved = 0

    def _drag(self, ev) -> None:
        if not self._drag_from:
            return
        ox, oy = self._drag_from
        nx, ny = ev.x_root - ox, ev.y_root - oy
        self._moved += abs(nx - self.x) + abs(ny - self.y)
        self.x, self.y = nx, ny
        self._place()
        if self.bubble_open:
            self._draw_bubble()

    def _release(self, ev) -> None:
        was_drag = self._moved > 4
        self._drag_from = None
        if was_drag:
            self._save_prefs()          # remember where it was put down
            return
        # Two steps, deliberately. The first click shows what the cat found;
        # a second click, with the bubble already up, grabs it. So nothing
        # downloads that you have not been shown first - and only the X
        # dismisses the bubble, never a stray click.
        if not self.bubble_open:
            self.bubble_open = True
            self._draw_bubble()
            return
        if self._perky() and not self.grabber.busy:
            self._start_grab()
            self._draw_bubble()

    def _menu(self, ev) -> None:
        m = tk.Menu(self.root, tearoff=0)
        label = self.now_playing.label if self.now_playing else "nothing playing"
        m.add_command(label=label[:60], state="disabled")
        m.add_separator()

        have = self._already()
        grabbable = bool(self.target and self.target.verdict == "DOWNLOADABLE"
                         and self.target.url and not self.grabber.busy)
        if have is not None:
            m.add_command(label="Grab again (already saved)",
                          command=lambda: self._start_grab(force=True),
                          state="normal" if grabbable else "disabled")
        else:
            m.add_command(label="Grab this track", command=self._start_grab,
                          state="normal" if grabbable else "disabled")

        fmt = tk.Menu(m, tearoff=0)
        for name in ("mp3", "m4a", "opus", "original"):
            fmt.add_radiobutton(
                label="keep original" if name == "original" else name,
                value=name, variable=self._fmt_var,
                command=lambda n=name: self._set_format(n))
        m.add_cascade(label="Format", menu=fmt)

        rate = tk.Menu(m, tearoff=0)
        for kbps in ("128", "192", "256", "320"):
            rate.add_radiobutton(label=f"{kbps} kbps", value=kbps,
                                 variable=self._rate_var,
                                 command=lambda k=kbps: self._set_quality(k))
        m.add_cascade(label="MP3 quality", menu=rate)

        cats = tk.Menu(m, tearoff=0)
        for name in sorted(sprites.BREEDS):
            cats.add_command(label=name, command=lambda n=name: self._set_breed(n))
        m.add_cascade(label="Cat", menu=cats)

        opa = tk.Menu(m, tearoff=0)
        for pct in (100, 90, 80, 70, 60, 50):
            opa.add_radiobutton(label=f"{pct}%", value=f"{pct / 100:.2f}",
                                variable=self._opacity_var,
                                command=lambda v=pct / 100: self._set_opacity(v))
        m.add_cascade(label="Bubble opacity", menu=opa)

        m.add_command(label="Open download folder", command=self._open_folder)
        m.add_command(label="Change download folder…",
                      command=self._choose_folder)
        m.add_command(label=f"library: {len(self.library)} tracks", state="disabled")
        m.add_separator()
        if self.bridge_error:
            m.add_command(label="extension bridge unavailable", state="disabled")
        m.add_command(label="Quit", command=self._quit)
        try:
            m.tk_popup(ev.x_root, ev.y_root)
        finally:
            m.grab_release()

    def _set_breed(self, name: str) -> None:
        self.breed = name
        self.frames = self._load_frames()
        self._save_prefs()

    # -- bubble -----------------------------------------------------------
    def _sections(self) -> list[tuple]:
        """Ordered blocks: what was saved, what is playing, what you can do.

        Deliberately no URL and no raw verdict - the bubble is for the person
        looking at the cat, not for debugging the resolver. watch.py is where
        that detail belongs.
        """
        out: list[tuple] = []
        g = self.grab

        if g is not None and not g.finished:
            out.append(("title", g.title or "grabbing"))
            out.append(("progress", {"fraction": g.fraction, "text": g.detail}))
            return out

        if g is not None and g.status == "done":
            out.append(("saved", g.detail))
        elif g is not None and g.status == "cancelled":
            out.append(("note", "stopped - nothing saved"))
        elif g is not None and g.status == "error":
            out.append(("note", f"couldn't save it: {g.detail}"))

        np = self.now_playing
        if np is None:
            out.append(("sub", "nothing playing"))
        else:
            out.append(("title", np.title or np.label))
            # On a browser session SMTC's "artist" is the uploader - a
            # channel name, not a musician - and it is noise next to a title
            # that usually already names the artist. Real players report a
            # real artist, so keep it for those.
            browser = bool(self.target and self.target.kind == "browser")
            if np.artist and not browser:
                out.append(("sub", np.artist))
            have = self._already()
            verdict = self.target.verdict if self.target else None
            if have is not None and not (g and g.status == "done"):
                out.append(("saved", os.path.basename(have.path)))
            elif self._perky() and not self.grabber.busy:
                out.append(("cta", "grab it"))
            elif verdict in EXCUSES:
                out.append(("note", EXCUSES[verdict]))

        if self.bridge_error:
            out.append(("note", "browser extension not connected"))
        return out

    def _draw_bubble(self) -> None:
        self.bubble.show(self._sections(),
                         anchor_x=self.x + self.size // 2,
                         anchor_y=self.y + 2,
                         pal=self.pal,
                         bounds=(self.left, self.top, self.right, self.bottom))

    # -- click-through ----------------------------------------------------
    def _hwnd(self) -> int:
        try:
            return int(self.root.wm_frame(), 16)
        except Exception:
            try:
                return int(self.root.winfo_id())
            except Exception:
                return 0

    def _set_click_through(self, on: bool) -> None:
        """Let clicks fall through to whatever is behind the cat.

        Only while asleep, and only until the cursor dwells on it - a fully
        click-through pet cannot be right-clicked, so there would be no way
        to reach the Quit menu without killing the process.
        """
        if on == self._click_through:
            return
        hwnd = self._hwnd()
        if not hwnd:
            return
        try:
            u = ctypes.windll.user32
            ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ex = (ex | WS_EX_TRANSPARENT) if on else (ex & ~WS_EX_TRANSPARENT)
            u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
            self._click_through = on
        except Exception:
            pass

    def _update_click_through(self) -> None:
        if self.state != "sleep" or self.bubble_open:
            self._dwell = 0
            self._set_click_through(False)
            return
        mx, my = cursor_pos()
        over = (self.x <= mx <= self.x + self.size
                and self.y <= my <= self.y + self.size)
        # Dwell, not mere presence: a cursor crossing the cat on its way to
        # a taskbar button should not make it solid again.
        self._dwell = self._dwell + 1 if over else 0
        self._set_click_through(self._dwell < DWELL_TICKS)

    def _close_bubble(self) -> None:
        self.bubble_open = False
        self.bubble.hide()

    def _cancel_grab(self) -> None:
        if not self.grabber.cancel():
            return
        # The worker emits "cancelled" once it unwinds; until then show that
        # the click registered rather than leaving the bar sitting there.
        self._hide_progress()

    # -- shutdown ---------------------------------------------------------
    def _quit(self) -> None:
        self._save_prefs()
        self.stop.set()
        self.grabber.stop()
        self.root.after(50, self.root.destroy)


def selftest() -> int:
    """Prove the parts most likely to break in a frozen build still work.

    PyWinRT, comtypes/uiautomation and yt-dlp's extractors are all things
    PyInstaller can bundle incompletely in ways that only show up at
    runtime - and in a --windowed build there is no console to show the
    traceback when they do.
    """
    import asyncio as _a
    ok = True
    lines = []

    def say(text):
        # A --windowed build has no stdout, and that is exactly the build
        # where a startup failure is invisible - so the report goes to a
        # file beside the exe as well as to the console.
        lines.append(text)
        print(text)

    def check(label, fn):
        nonlocal ok
        try:
            say(f"  ok   {label}: {fn()}")
        except Exception as exc:
            ok = False
            say(f"  FAIL {label}: {type(exc).__name__}: {exc}")

    say("tomp3 selftest")
    check("tkinter", lambda: tk.TkVersion)
    check("sprites", lambda: f"{len(sprites.STATES)} states, "
                             f"{len(sprites.cat('idle', 0).px)} rows")

    def smtc_probe():
        from tomp3.smtc import Smtc
        return f"{len(_a.run(Smtc().snapshot()))} media sessions"
    check("PyWinRT / SMTC", smtc_probe)

    def ytdlp_probe():
        from tomp3.resolve import ytdlp_extractor
        import yt_dlp
        got = ytdlp_extractor("https://www.youtube.com/watch?v=aaaaaaaaaaa")
        return f"v{yt_dlp.version.__version__}, extractor={got}"
    check("yt-dlp", ytdlp_probe)

    def uia_probe():
        from tomp3 import resolve as R
        import time as _t
        return f"{len(R.browser_windows(_t.monotonic() + 2.0))} browser windows"
    check("uiautomation / COM", uia_probe)

    def ffmpeg_probe():
        import shutil as _s
        found = _s.which("ffmpeg") or _s.which(
            os.path.join(os.path.dirname(sys.executable), "ffmpeg.exe"))
        if not found:
            raise RuntimeError("not found on PATH or beside the exe")
        return found
    check("ffmpeg", ffmpeg_probe)
    say("")
    say("PASS" if ok else "FAIL")

    report = os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                          "selftest.txt")
    try:
        with open(report, "w", encoding="utf-8") as fh:
            fh.write(os.linesep.join(lines) + os.linesep)
        print(f"(also written to {report})")
    except OSError:
        pass
    return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    prefs = settings.load()
    p.add_argument("--scale", type=int, default=prefs.get("scale", 2),
                   help="sprite upscale (default 2)")
    p.add_argument("--cat", default=None, choices=sorted(sprites.BREEDS),
                   help="which drawn cat (remembered between runs)")
    p.add_argument("--no-bridge", action="store_true", help="UI Automation only")
    p.add_argument("--no-update", action="store_true",
                   help="skip the background yt-dlp update check")
    p.add_argument("--selftest", action="store_true",
                   help="check the risky dependencies work, then exit")
    p.add_argument("--bridge-port", type=int, default=DEFAULT_PORT)
    p.add_argument("--out", default=None,
                   help=f"where grabbed audio lands (remembered; default {DEFAULT_OUT})")
    args = p.parse_args()

    if args.selftest:
        return selftest()

    # Before anything imports yt_dlp: prefer a newer copy fetched on an
    # earlier run. Then look for a newer one still, for the next run - a
    # frozen build cannot pip install, and stale yt-dlp is how this stops
    # working on someone else's machine.
    if not args.no_update:
        updater.activate()
        updater.refresh()

    root = tk.Tk()
    root.title("tomp3")
    pet = Pet(root, scale=max(1, args.scale),
              port=None if args.no_bridge else args.bridge_port,
              breed=args.cat, out_dir=args.out)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pet.stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
