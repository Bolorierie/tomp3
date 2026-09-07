"""Pixel sprites for the pet: a real sprite pack if one is present, else a
procedurally drawn cat in one of several breeds.

The cat is composed from shapes on a 32x32 grid rather than hand-placed
pixels, so a frame is a function of a few parameters - tail sway, ear angle,
blink, leg phase - and animation is just changing the arguments. Colour and
a couple of shape knobs live in Breed, so a new cat is a table entry rather
than new art. The whole silhouette gets a 1px outline last, which is what
makes it read as pixel art instead of a pile of blobs.

Everything renders to a Tk PhotoImage upscaled by an integer factor with
nearest-neighbour (PhotoImage.zoom), so it stays crisp. Colour-key
transparency needs hard edges, which pixel art has by construction.

    python -m tomp3.sprites              # print every frame as text
    python -m tomp3.sprites --sheet x.png  # contact sheet of all breeds
"""
from __future__ import annotations

import math
import os

LINE = "#2b1d16"
SIZE = 32


class Breed:
    """Colours and shape knobs for one cat."""

    __slots__ = ("name", "fur", "dark", "belly", "eye", "nose", "points",
                 "patches", "chunk", "blurb")

    def __init__(self, name, fur, dark, belly, eye, nose="#e56b8a",
                 points=False, patches=(), chunk=0.0, blurb=""):
        self.name = name
        self.fur = fur          # main coat
        self.dark = dark        # tail, shading, and the points on a siamese
        self.belly = belly      # chest, muzzle, paws
        self.eye = eye          # iris
        self.nose = nose
        self.points = points    # dark ears/tail/legs regardless of body colour
        self.patches = patches  # ((cx, cy, r, colour), ...) daubed on the coat
        self.chunk = chunk      # extra body radius
        self.blurb = blurb


BREEDS: dict[str, Breed] = {
    "ginger": Breed(
        "ginger", "#e8a05c", "#c97f3e", "#f7dcc0", "#4a7c3f",
        blurb="orange tabby, the default"),
    "tuxedo": Breed(
        "tuxedo", "#33302e", "#1e1c1b", "#f2efe8", "#c8b45e",
        blurb="black with a white chest and paws"),
    "grey": Breed(
        "grey", "#8f9aa6", "#6b757f", "#d9dee4", "#d19a3f", chunk=1.0,
        blurb="chunky blue-grey shorthair, amber eyes"),
    "siamese": Breed(
        "siamese", "#e8dcc4", "#5a4636", "#f6efe1", "#5fa8d8", points=True,
        blurb="cream with dark points and blue eyes"),
    "calico": Breed(
        "calico", "#f2ece2", "#c9c2b6", "#faf6ef", "#4a7c3f",
        patches=((19, 9, 4.5, "#e8a05c"), (10, 22, 5.0, "#3a3330"),
                 (21, 26, 3.5, "#e8a05c")),
        blurb="white with ginger and black patches"),
    "void": Breed(
        "void", "#2a2730", "#1a181e", "#3a3644", "#7fd66a",
        blurb="solid black, big green eyes"),
}
DEFAULT_BREED = "ginger"


class Grid:
    """A tiny indexed bitmap. None means transparent."""

    __slots__ = ("w", "h", "px")

    def __init__(self, w: int = SIZE, h: int = SIZE) -> None:
        self.w, self.h = w, h
        self.px: list[list[str | None]] = [[None] * w for _ in range(h)]

    def set(self, x, y, color) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[int(y)][int(x)] = color

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.px[int(y)][int(x)]
        return None

    def disc(self, cx, cy, rx, ry, color, only_on=None) -> None:
        """Filled ellipse. only_on restricts it to already-painted pixels."""
        for y in range(self.h):
            for x in range(self.w):
                dx = (x + 0.5 - cx) / max(rx, 0.001)
                dy = (y + 0.5 - cy) / max(ry, 0.001)
                if dx * dx + dy * dy <= 1.0:
                    if only_on is None or self.px[y][x] in only_on:
                        self.set(x, y, color)

    def rect(self, x0, y0, x1, y1, color) -> None:
        for y in range(int(y0), int(y1) + 1):
            for x in range(int(x0), int(x1) + 1):
                self.set(x, y, color)

    def tri(self, p0, p1, p2, color) -> None:
        xs, ys = [p0[0], p1[0], p2[0]], [p0[1], p1[1], p2[1]]

        def side(ax, ay, bx, by, px, py):
            return (bx - ax) * (py - ay) - (by - ay) * (px - ax)

        for y in range(int(min(ys)), int(max(ys)) + 1):
            for x in range(int(min(xs)), int(max(xs)) + 1):
                cx, cy = x + 0.5, y + 0.5
                d0, d1, d2 = (side(*p0, *p1, cx, cy), side(*p1, *p2, cx, cy),
                              side(*p2, *p0, cx, cy))
                if (d0 >= 0 and d1 >= 0 and d2 >= 0) or (d0 <= 0 and d1 <= 0 and d2 <= 0):
                    self.set(x, y, color)

    def outline(self, color: str = LINE) -> None:
        """Ring the whole silhouette in one pass, so it reads as one creature."""
        edge = []
        for y in range(self.h):
            for x in range(self.w):
                if self.px[y][x] is not None:
                    continue
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if self.get(x + dx, y + dy) not in (None, color):
                        edge.append((x, y))
                        break
        for x, y in edge:
            self.set(x, y, color)

    def flipped(self) -> "Grid":
        g = Grid(self.w, self.h)
        for y in range(self.h):
            g.px[y] = list(reversed(self.px[y]))
        return g

    def blit(self, other: "Grid", ox: int, oy: int) -> None:
        for y in range(other.h):
            for x in range(other.w):
                c = other.px[y][x]
                if c is not None:
                    self.set(ox + x, oy + y, c)

    def to_photo(self, tk_module, key: str, scale: int = 2):
        rows = ["{" + " ".join(self.px[y][x] or key for x in range(self.w)) + "}"
                for y in range(self.h)]
        img = tk_module.PhotoImage(width=self.w, height=self.h)
        img.put(" ".join(rows))
        return img.zoom(scale) if scale > 1 else img

    def to_text(self) -> str:
        out = []
        for row in self.px:
            out.append("".join(" " if c is None else ("#" if c == LINE else "o")
                               for c in row))
        return "\n".join(out)


# --- the cat ---------------------------------------------------------------
def _body(g, b, bob=0):
    g.disc(13, 23 + bob, 8 + b.chunk, 7.5 + b.chunk, b.fur)
    g.disc(14, 26 + bob, 7, 4.5, b.belly)


def _head(g, b, bob=0, ear_up=0.0):
    hy = 12 + bob
    g.disc(20, hy, 7 + b.chunk * 0.5, 6.2 + b.chunk * 0.5, b.fur)
    lift = int(round(ear_up * 3))
    ear = b.dark if b.points else b.fur
    g.tri((15, hy - 4), (16, hy - 9 - lift), (20, hy - 4), ear)
    g.tri((22, hy - 4), (26, hy - 9 - lift), (26, hy - 3), ear)
    if b.points:
        g.disc(21, hy + 2, 5, 3.5, b.dark)      # mask over the muzzle


def _face(g, b, bob=0, blink=False, wide=False, happy=False):
    hy = 12 + bob
    for ex in (18, 23):
        if happy:
            # Closed, upturned: the ^^ that reads as pleased at this size.
            g.set(ex - 1, hy, LINE)
            g.set(ex, hy - 1, LINE)
            g.set(ex + 1, hy, LINE)
        elif blink:
            g.rect(ex - 1, hy, ex + 1, hy, LINE)
        elif wide:
            g.rect(ex - 1, hy - 1, ex + 1, hy + 1, "#ffffff")
            g.set(ex, hy - 1, b.eye)
            g.set(ex, hy, LINE)
            g.set(ex, hy + 1, b.eye)
        else:
            g.set(ex, hy - 1, b.eye)
            g.set(ex, hy, LINE)
    g.set(20, hy + 3, b.nose)
    g.set(21, hy + 3, b.nose)


def _tail(g, b, sway=0.0, up=False):
    color = b.dark
    steps = 10
    for i in range(steps + 1):
        t = i / steps
        if up:
            x = 6 - 3.0 * t + math.sin(t * 2.4 + sway) * 1.2
            y = 25 - 14.0 * t
        else:
            x = 7 - 6.0 * t + math.sin(t * 2.2 + sway) * 2.0
            y = 25 - 6.0 * t * t
        r = 1.9 - 0.6 * t
        g.disc(x, y, r, r, color)


def _legs_sit(g, b, bob=0):
    g.disc(17, 29 + bob, 3, 2.2, b.dark if b.points else b.belly)
    g.disc(22, 29 + bob, 3, 2.2, b.dark if b.points else b.belly)


def _legs_walk(g, b, phase):
    """Legs must stay under the body (x roughly 5..21) or the outline pass
    rings a stray one as its own object - a paw floating in mid-air."""
    paw = b.dark if b.points else b.belly
    swing = (0, 2, 0, -2)[phase % 4]
    g.disc(10 + swing, 29, 2.4, 2.2, b.dark)
    g.disc(15 - swing, 29, 2.4, 2.2, paw)
    g.disc(19 + swing, 29, 2.4, 2.2, paw)


def _curled(g, b, breathe):
    g.disc(15, 24 - breathe, 11 + b.chunk, 6.5 + breathe * 0.5 + b.chunk, b.fur)
    g.disc(22, 24, 6, 5, b.fur)
    g.tri((19, 20), (20, 15), (24, 20), b.dark if b.points else b.fur)
    g.disc(8, 22, 5.5, 3, b.dark)
    g.rect(20, 24, 23, 24, LINE)


def _patches(g, b):
    """Daub colour onto the coat only - never onto empty space."""
    coat = {b.fur, b.belly}
    for cx, cy, r, color in b.patches:
        g.disc(cx, cy, r, r, color, only_on=coat)


def cat(state: str, frame: int = 0, breed: str | Breed = DEFAULT_BREED) -> Grid:
    """One frame of the cat, in the given state and breed."""
    b = breed if isinstance(breed, Breed) else BREEDS.get(breed, BREEDS[DEFAULT_BREED])
    g = Grid()
    if state == "sleep":
        _curled(g, b, frame % 2)
        _patches(g, b)
    elif state == "walk":
        bob = frame % 2
        _body(g, b, bob); _tail(g, b, frame * 0.9)
        _head(g, b, bob); _patches(g, b); _face(g, b, bob); _legs_walk(g, b, frame)
    elif state == "alert":
        _body(g, b); _tail(g, b, frame * 1.4, up=True)
        _head(g, b, ear_up=1.0); _patches(g, b); _face(g, b, wide=True); _legs_sit(g, b)
    elif state == "pleased":
        hop = (0, -2, -3, -1)[frame % 4]
        _body(g, b, bob=hop)
        _tail(g, b, sway=frame * 2.2, up=True)
        _head(g, b, bob=hop, ear_up=0.7)
        _patches(g, b)
        _face(g, b, bob=hop, happy=True)
        _legs_sit(g, b, bob=hop)
    elif state == "busy":
        bob = frame % 2
        _body(g, b, bob); _tail(g, b, frame * 1.6, up=True)
        _head(g, b, bob); _patches(g, b); _face(g, b, bob); _legs_walk(g, b, frame)
        g.disc(28, 20 + bob, 3.2, 1.8, "#7fc9d6")
    else:
        bob = frame % 2
        _body(g, b, bob); _tail(g, b, frame * 0.7)
        _head(g, b, bob); _patches(g, b)
        _face(g, b, bob, blink=(frame == 3)); _legs_sit(g, b, bob)
    g.outline()
    return g


STATES = {"sleep": 2, "idle": 4, "alert": 2, "walk": 4, "busy": 4, "pleased": 4}


# --- real sprite pack ------------------------------------------------------
def pack_dir(root: str) -> str:
    return os.path.join(root, "assets", "cat")


def pack_frames(root: str, state: str) -> list[str]:
    """Frame files for a state: assets/cat/<state>/*.png|gif, sorted."""
    d = os.path.join(pack_dir(root), state)
    if not os.path.isdir(d):
        return []
    files = [f for f in os.listdir(d) if f.lower().endswith((".png", ".gif"))]
    return [os.path.join(d, f) for f in sorted(files)]


def have_pack(root: str) -> bool:
    return any(pack_frames(root, s) for s in STATES)


# --- contact sheet ---------------------------------------------------------
SHEET_STATES = ("sleep", "idle", "alert", "walk")


def contact_sheet(pad: int = 2) -> Grid:
    """Every breed as a row, every showcase state as a column."""
    cols, rows = len(SHEET_STATES), len(BREEDS)
    cell = SIZE + pad
    sheet = Grid(cols * cell + pad, rows * cell + pad)
    for r, name in enumerate(BREEDS):
        for c, state in enumerate(SHEET_STATES):
            sheet.blit(cat(state, 1, name), pad + c * cell, pad + r * cell)
    return sheet


def write_sheet(path: str, scale: int = 5) -> str:
    """Save the contact sheet as a PNG. Tk 8.6 writes PNG with no extra deps."""
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    try:
        sheet = contact_sheet()
        img = sheet.to_photo(tk, "#141414", scale)
        img.write(path, format="png")
    finally:
        root.destroy()
    return path


if __name__ == "__main__":
    import sys
    if "--sheet" in sys.argv:
        out = sys.argv[sys.argv.index("--sheet") + 1]
        print("wrote", write_sheet(out))
    else:
        for name, b in BREEDS.items():
            print(f"=== {name}: {b.blurb}")
            print(cat("idle", 1, name).to_text())
