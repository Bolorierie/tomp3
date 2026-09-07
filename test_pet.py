"""Pet behaviour: animation, downloads, library, bubble content, prefs.

Leaves no window open and touches neither the real settings file nor the
real music library - both are redirected to temp paths before the Pet is
built, since Pet reads settings during __init__.
"""
import os
import shutil
import sys
import tempfile
import tkinter as tk

sys.path.insert(0, ".")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

TMP = tempfile.mkdtemp(prefix="tomp3-test-")

from tomp3 import settings as _settings  # noqa: E402
_settings.PATH = os.path.join(TMP, "prefs.json")   # before Pet() reads it

from pet import Pet  # noqa: E402
from tomp3.grab import Progress  # noqa: E402
from tomp3.library import Library  # noqa: E402
from tomp3.smtc import NowPlaying  # noqa: E402
from tomp3.theme import PALETTES, palette  # noqa: E402
from watch import Target  # noqa: E402

fails = []


def want(label, got, expect):
    ok = got == expect
    if not ok:
        fails.append(f"{label}: got {got!r} want {expect!r}")
    print(f"  {'ok  ' if ok else 'FAIL'} {label}")


root = tk.Tk()
pet = Pet(root, scale=2, port=None, out_dir=TMP)

print("frames built:")
for (state, facing), imgs in sorted(pet.frames.items()):
    print(f"  {state:<8} {facing}  {len(imgs)} frames  "
          f"{imgs[0].width()}x{imgs[0].height()}px")
want("pleased state exists", ("pleased", "r") in pet.frames, True)

real_after = pet.root.after
pet.root.after = lambda *a, **k: None       # stop _tick rescheduling itself


def drive(n):
    for _ in range(n):
        pet._tick()


print("\nanimation:")
for state in sorted(("sleep", "idle", "alert", "walk", "busy", "pleased")):
    pet.state, pet.walk_left, pet.pleased_left = state, 0, 0
    drive(5)
    print(f"  ok   {state} renders")

pet.x = (pet.left + pet.right) // 2
start = pet.x
pet.state, pet.walk_left, pet.facing = "walk", 20, "r"
drive(20)
want("walking moves the cat", int(pet.x - start), 40)

span = (pet.right - pet.left) // pet.step + 50
pet.state, pet.walk_left, pet.facing = "walk", span, "r"
drive(span)
want("stays inside the work area", pet.left <= pet.x <= pet.right - pet.size, True)

pet.state, pet.walk_left, pet.since_walk = "idle", 0, 0
drive(45)
want("wanders on its own", pet.state == "walk" or pet.walk_left > 0, True)

pet.state, pet.walk_left, pet.since_walk = "sleep", 0, 0
at = pet.x
drive(60)
want("stays put asleep", pet.x == at and pet.walk_left == 0, True)

# --- downloads --------------------------------------------------------------
print("\ndownloads:")
pet.library = Library(TMP)
pet.grabber.options.out_dir = TMP
submitted = []
pet.grabber.submit = lambda url, title="": (submitted.append(url) or True)

URL = "https://www.youtube.com/watch?v=xz0FkZd1Y9w"
pet.now_playing = NowPlaying(
    app_id="brave.exe", status="playing", title="Bleeding Me", artist="Metallica",
    album="", position=1.0, duration=200.0, thumbnail=False, updated_at=0.0)

want("no target -> refuses", pet._start_grab(), False)
pet.target = Target("TOO_COARSE", "browser", url="https://soundcloud.com/")
want("TOO_COARSE -> not perky", pet._perky(), False)

pet.target = Target("DOWNLOADABLE", "browser", url=URL, extractor="youtube")
want("DOWNLOADABLE -> perky", pet._perky(), True)
want("grab allowed", pet._start_grab(), True)

pet._on_grab(Progress("downloading", 0.4, "40%", title="Bleeding Me"))
want("downloading -> busy", pet.state, "busy")
want("progress bar shown", pet.canvas.itemcget(pet.bar_fg, "fill") != "#ff00ff", True)

saved = os.path.join(TMP, "Bleeding Me.mp3")
open(saved, "w").close()
pet._on_grab(Progress("done", 1.0, "Bleeding Me.mp3", filename=saved,
                      url=URL, title="Metallica: Bleeding Me"))
want("done -> pleased hop", pet.state, "pleased")
want("done -> hop is timed", pet.pleased_left > 0, True)
want("done -> bar hidden", pet.canvas.itemcget(pet.bar_fg, "fill"), "#ff00ff")
want("done -> recorded in library", len(pet.library), 1)
want("done -> no longer perky", pet._perky(), False)

drive(20)   # let the hop expire
want("hop settles by itself", pet.state in ("idle", "alert"), True)
want("plain grab now refused", pet._start_grab(), False)
want("forced re-grab allowed", pet._start_grab(force=True), True)

# --- bubble sections --------------------------------------------------------
# --- cancel -----------------------------------------------------------------
print("\ncancel:")
from tomp3.grab import Grabber  # noqa: E402

fresh = Grabber(pet.q)
want("nothing running -> cancel is a no-op", fresh.cancel(), False)
fresh._active = "https://example.com/x"          # pretend one is in flight
want("running -> cancel accepted", fresh.cancel(), True)
want("the running url is flagged",
     fresh._cancel_wanted("https://example.com/x"), True)
want("a different url is not", fresh._cancel_wanted("https://other/y"), False)

pet._on_grab(Progress("downloading", 0.3, "30%", title="Something"))
want("mid-download -> busy", pet.state, "busy")
pet._on_grab(Progress("cancelled", 0.0, "cancelled", title="Something"))
want("cancelled -> leaves busy", pet.state != "busy", True)
want("cancelled -> bar hidden", pet.canvas.itemcget(pet.bar_fg, "fill"), "#ff00ff")
want("cancelled -> says so, without claiming a save",
     any("stopped" in str(v) for _, v in pet._sections()), True)
want("cancelled counts as finished",
     Progress("cancelled", 0.0, "").finished, True)

# Put the finished-download state back for the bubble tests below.
pet._on_grab(Progress("done", 1.0, "Bleeding Me.mp3", filename=saved,
                      url=URL, title="Metallica: Bleeding Me"))

print("\nbubble content:")
blob = " ".join(str(v) for _, v in pet._sections())
want("no URL leaks into the bubble", "http" in blob, False)
want("no raw verdict leaks either", "DOWNLOADABLE" in blob, False)

# The three-section case: something was saved, and a *different* track is
# now playing that could also be grabbed.
pet.target = Target("DOWNLOADABLE", "browser",
                    url="https://www.youtube.com/watch?v=different11",
                    extractor="youtube")
want("saved / track / action are separate sections",
     [k for k, _ in pet._sections()], ["saved", "title", "cta"])

# YouTube's "artist" is the uploader, and the user does not want it.
want("channel name is not shown for a browser source",
     "sub" in [k for k, _ in pet._sections()], False)
pet.target = Target("LOCAL", "local")
want("a real artist is kept for local files",
     "sub" in [k for k, _ in pet._sections()], True)
pet.target = Target("DOWNLOADABLE", "browser",
                    url="https://www.youtube.com/watch?v=different11",
                    extractor="youtube")

os.remove(saved)
pet.grab = None
kinds = [k for k, _ in pet._sections()]
want("file gone -> asks again", "cta" in kinds, True)

pet.target = Target("MISMATCH", "browser", url=URL)
notes = [v for k, v in pet._sections() if k == "note"]
want("mismatch explained in plain words",
     any("preview" in str(n) for n in notes), True)
want("mismatch never says MISMATCH",
     any("MISMATCH" in str(n) for n in notes), False)

pet.now_playing = None
pet.target = None
want("idle bubble says nothing playing",
     any("nothing playing" in str(v) for _, v in pet._sections()), True)

# --- theme ------------------------------------------------------------------
print("\ntheme:")
want("light and dark both defined", sorted(PALETTES), ["dark", "light"])
want("same keys in both", set(PALETTES["dark"]), set(PALETTES["light"]))
want("palette() returns a dict", isinstance(palette("light"), dict), True)
want("pet picked one up", pet.theme_name in ("light", "dark"), True)

# --- bubble window ----------------------------------------------------------
pet.root.after = real_after
pet.now_playing = NowPlaying(
    app_id="brave.exe", status="playing", title="Some Track", artist="Someone",
    album="", position=1.0, duration=100.0, thumbnail=False, updated_at=0.0)
pet.bubble_open = True
pet._draw_bubble()
root.update()
want("bubble opens", pet.bubble.visible, True)
w, h = pet.bubble.win.winfo_width(), pet.bubble.win.winfo_height()
want("bubble has real size", w > 40 and h > 20, True)
pet._close_bubble()
root.update()
want("bubble closes", pet.bubble.visible, False)

# --- the two-step click ----------------------------------------------------
print("")
print("click behaviour:")


def click():
    pet._moved = 0
    pet._drag_from = None
    pet._release(None)


pet._close_bubble()
pet.target = Target("DOWNLOADABLE", "browser",
                    url="https://www.youtube.com/watch?v=twostep111",
                    extractor="youtube")
pet.grab = None
before = len(submitted)

click()
want("first click shows the bubble", pet.bubble_open, True)
want("            and grabs nothing", len(submitted), before)

click()
want("second click grabs it", len(submitted), before + 1)
want("            and leaves the bubble up", pet.bubble_open, True)

want("only the X closes it", pet.bubble_open, True)
pet._close_bubble()
want("X closes it", pet.bubble_open, False)

# Nothing grabbable: clicking twice must still not download.
pet._close_bubble()
pet.target = Target("TOO_COARSE", "browser", url="https://soundcloud.com/")
before = len(submitted)
click()
click()
want("un-grabbable track never downloads", len(submitted), before)
want("            but still shows the bubble", pet.bubble_open, True)
pet._close_bubble()

want("hover-to-peek is gone", hasattr(pet, "_hover_in"), False)
want("auto-hide is gone", hasattr(pet, "_arm_autohide"), False)

pet.target = Target("DOWNLOADABLE", "browser",
                    url="https://www.youtube.com/watch?v=different11",
                    extractor="youtube")

# --- click-through when asleep ----------------------------------------------
print("\nclick-through:")
pet._close_bubble()
pet.state = "sleep"
pet.x, pet.y = 10, 10
import tomp3 as _pkg  # noqa: E402
import pet as _petmod  # noqa: E402

_petmod.cursor_pos = lambda: (5000, 5000)      # cursor far away
pet._dwell = 0
pet._update_click_through()
want("asleep + cursor away -> clicks pass through", pet._click_through, True)

_petmod.cursor_pos = lambda: (pet.x + 5, pet.y + 5)   # cursor on the cat
for _ in range(_petmod.DWELL_TICKS):
    pet._update_click_through()
want("dwelling on it makes it solid again", pet._click_through, False)

pet.state = "alert"
pet._update_click_through()
want("awake is always solid", pet._click_through, False)

pet.state = "sleep"
_petmod.cursor_pos = lambda: (5000, 5000)
pet._dwell = 0
pet._update_click_through()
pet.bubble_open = True
pet._update_click_through()
want("an open bubble keeps it solid", pet._click_through, False)
pet.bubble_open = False

# --- prefs ------------------------------------------------------------------
print("\nprefs:")
pet.x, pet.y = 123, 456
pet._set_format("opus")
saved_prefs = _settings.load()
want("format persisted", saved_prefs["audio_format"], "opus")
want("position persisted", (saved_prefs["x"], saved_prefs["y"]), (123, 456))
pet._set_breed("siamese")
want("breed persisted", _settings.load()["breed"], "siamese")
want("breed actually redrew", ("pleased", "r") in pet.frames, True)

pet.stop.set()
root.destroy()
shutil.rmtree(TMP, ignore_errors=True)

for f in fails:
    print("  " + f)
print("\nok" if not fails else "\nFAILED")
sys.exit(1 if fails else 0)
