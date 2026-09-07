"""A speech bubble for the pet: rounded, dotted, tailed, sectioned, themed.

Drawn on a canvas rather than built from widgets, because the shape matters -
a Label gives you a square-cornered rectangle with no tail, which floating
over the desktop reads as an error dialog rather than as the cat speaking.

Body and tail are a single closed polygon so the dashed border runs round
the whole outline without restarting at a seam.

Colour-key transparency means no anti-aliasing, so the curves are genuinely
stepped. That is the same bargain the cat makes. Window opacity is separate
and adjustable - it is real alpha, and it composites fine alongside the
colour key.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

PAD_X, PAD_Y = 14, 12
GAP = 7
RULE_GAP = 6
RADIUS = 14
CORNER_STEPS = 7         # points per corner arc; plenty at this radius
DASH = (4, 3)            # on/off pixels of the dotted border
TAIL_W, TAIL_H = 24, 16
MAX_W = 330
BAR_H = 6
CLOSE_R = 8              # the X button's hit circle
BTN_PAD = 7

UI_FAMILY = "Segoe UI"
MONO_FAMILY = "Consolas"     # filenames and percentages, where digits align


def _wrap(text, fnt, maxw):
    lines, cur = [], ""
    for word in str(text).split():
        trial = f"{cur} {word}".strip()
        if not cur or fnt.measure(trial) <= maxw:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


class Bubble:
    """One reusable bubble window. show() to (re)draw, hide() to close."""

    def __init__(self, master: tk.Misc, key: str,
                 on_close=None, on_cancel=None, on_grab=None) -> None:
        self.key = key
        self.on_close = on_close
        self.on_cancel = on_cancel
        self.on_grab = on_grab
        self._fade_job = None
        self._alpha = 0.0
        self.opacity = 1.0          # settable; the fade aims here
        self.win = tk.Toplevel(master)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", key)
        self.win.config(bg=key)
        self.cv = tk.Canvas(self.win, bg=key, highlightthickness=0, bd=0)
        self.cv.pack()

        self.family = UI_FAMILY
        self.f_title = tkfont.Font(family=UI_FAMILY, size=10, weight="bold")
        self.f_body = tkfont.Font(family=UI_FAMILY, size=9)
        self.f_cta = tkfont.Font(family=UI_FAMILY, size=9, weight="bold")
        self.f_small = tkfont.Font(family=MONO_FAMILY, size=8)
        self.visible = False

        self.cv.tag_bind("close", "<Button-1>", self._closed)
        self.cv.tag_bind("cancel", "<Button-1>", self._cancelled)
        self.cv.tag_bind("grab", "<Button-1>", self._grabbed)
        for tag in ("close", "cancel", "grab"):
            self.cv.tag_bind(tag, "<Enter>",
                             lambda e: self.cv.config(cursor="hand2"))
            self.cv.tag_bind(tag, "<Leave>",
                             lambda e: self.cv.config(cursor=""))

    def _closed(self, _ev=None):
        if self.on_close:
            self.on_close()
        else:
            self.hide()

    def _cancelled(self, _ev=None):
        if self.on_cancel:
            self.on_cancel()

    def _grabbed(self, _ev=None):
        if self.on_grab:
            self.on_grab()

    # -- fade -------------------------------------------------------------
    def _fade(self, target: float, on_done=None) -> None:
        """Ease alpha toward target. Cancels any fade already in flight."""
        if self._fade_job is not None:
            try:
                self.win.after_cancel(self._fade_job)
            except tk.TclError:
                pass
            self._fade_job = None

        def step():
            gap = target - self._alpha
            if abs(gap) < 0.06:
                self._alpha = target
                self._apply_alpha()
                self._fade_job = None
                if on_done:
                    on_done()
                return
            self._alpha += gap * 0.34      # ease-out, ~5 frames
            self._apply_alpha()
            self._fade_job = self.win.after(16, step)

        step()

    def _apply_alpha(self) -> None:
        try:
            self.win.attributes("-alpha", max(0.0, min(1.0, self._alpha)))
        except tk.TclError:
            pass

    # -- shape ------------------------------------------------------------
    @staticmethod
    def _outline_path(x0, y0, x1, y1, tail_x, r=RADIUS):
        """One closed path: rounded box with the tail spliced into its base.

        A dashed border has to be drawn as a single polygon. Body and tail as
        separate shapes would each start their own dash pattern and leave a
        visible join, and the two-pass fill trick that hid that seam for the
        cloud cannot work here - it relies on painting over the outline,
        which is the very thing a dotted border needs to keep.

        Explicit arc points rather than Tk's smooth=True, because smoothing
        applies to every point and would round the tail into a blob.
        """
        import math

        def arc(cx, cy, a0, a1):
            pts = []
            for i in range(CORNER_STEPS + 1):
                a = math.radians(a0 + (a1 - a0) * i / CORNER_STEPS)
                pts.extend([cx + r * math.cos(a), cy + r * math.sin(a)])
            return pts

        half = TAIL_W / 2
        pts = []
        pts += arc(x0 + r, y0 + r, 180, 270)      # top-left
        pts += arc(x1 - r, y0 + r, 270, 360)      # top-right
        pts += arc(x1 - r, y1 - r, 0, 90)         # bottom-right
        pts += [tail_x + half, y1,                # down into the tail...
                tail_x, y1 + TAIL_H,
                tail_x - half, y1]                # ...and back up
        pts += arc(x0 + r, y1 - r, 90, 180)       # bottom-left
        return pts

    def _pill(self, x0, y0, x1, y1, fill, tag):
        """A rounded capsule: centre bar plus a disc capping each end.

        All three shapes share one fill and carry no outline, so they read as
        a single rounded button with no seam where they meet - the same
        reason the dashed bubble outline had to be one polygon.
        """
        r = (y1 - y0) / 2
        self.cv.create_rectangle(x0 + r, y0, x1 - r, y1,
                                 fill=fill, outline=fill, tags=tag)
        self.cv.create_oval(x0, y0, x0 + 2 * r, y1,
                            fill=fill, outline=fill, tags=tag)
        self.cv.create_oval(x1 - 2 * r, y0, x1, y1,
                            fill=fill, outline=fill, tags=tag)

    def _paint(self, path, pal):
        """One filled polygon with a dashed outline."""
        self.cv.create_polygon(path, fill=pal["bg"], outline=pal["edge"],
                               width=1, dash=DASH, joinstyle="round")

    # -- layout -----------------------------------------------------------
    def _measure(self, sections, pal):
        inner = MAX_W - 2 * PAD_X
        first = inner - 2 * CLOSE_R - 6      # leave room for the X
        blocks, width = [], 0
        for idx, (kind, payload) in enumerate(sections):
            limit = first if idx == 0 else inner
            if kind == "progress":
                lines = [(payload.get("text", ""), self.f_small, pal["dim"])]
                height = self.f_small.metrics("linespace") + BAR_H + 6
            elif kind == "saved":
                lines = [(f"✓  {payload}", self.f_small, pal["good"])]
                height = self.f_small.metrics("linespace")
            elif kind == "title":
                lines = [(t, self.f_title, pal["fg"])
                         for t in _wrap(payload, self.f_title, limit)]
                height = len(lines) * self.f_title.metrics("linespace")
            elif kind == "sub":
                lines = [(t, self.f_body, pal["dim"])
                         for t in _wrap(payload, self.f_body, limit)]
                height = len(lines) * self.f_body.metrics("linespace")
            elif kind == "cta":
                # Drawn as a button, because styled text that happens to be
                # clickable reads as an instruction to click the text.
                lines = [(payload, self.f_cta, pal["bg"])]
                height = self.f_cta.metrics("linespace") + 2 * BTN_PAD
            else:
                lines = [(t, self.f_body, pal["warn"])
                         for t in _wrap(payload, self.f_body, limit)]
                height = len(lines) * self.f_body.metrics("linespace")
            for text, fnt, _ in lines:
                extra = 2 * CLOSE_R + 6 if idx == 0 else 0
                width = max(width, fnt.measure(text) + extra)
            blocks.append((kind, lines, height, payload))
        return blocks, min(max(width, 150), inner)

    def show(self, sections, anchor_x, anchor_y, pal, bounds=None) -> None:
        sections = [s for s in sections if s[1] not in (None, "")]
        if not sections:
            self.hide()
            return

        blocks, text_w = self._measure(sections, pal)
        rules = max(0, len(blocks) - 1)
        body_h = (sum(b[2] for b in blocks) + rules * (2 * RULE_GAP + 1)
                  + rules * GAP)
        cw = text_w + 2 * PAD_X
        ch = body_h + 2 * PAD_Y

        w = cw
        h = ch
        total_h = h + TAIL_H

        self.cv.config(width=w, height=total_h)
        self.cv.delete("all")

        tail_x = max(RADIUS + TAIL_W, min(w - RADIUS - TAIL_W, w // 2))
        self._paint(self._outline_path(1, 1, w - 1, h - 1, tail_x), pal)

        # Close button, top-right, inside the cloud.
        cx, cy = w - PAD_X - CLOSE_R + 2, PAD_Y + CLOSE_R - 2
        self.cv.create_oval(cx - CLOSE_R, cy - CLOSE_R, cx + CLOSE_R, cy + CLOSE_R,
                            fill=pal["track"], outline=pal["rule"], tags="close")
        for dx, dy in ((-1, -1), (-1, 1)):
            self.cv.create_line(cx + dx * 3, cy + dy * 3, cx - dx * 3, cy - dy * 3,
                                fill=pal["dim"], width=2, tags="close")

        y = PAD_Y
        left = PAD_X
        right = w - PAD_X
        for i, (kind, lines, height, payload) in enumerate(blocks):
            if i:
                y += RULE_GAP
                self.cv.create_line(left, y, right, y, fill=pal["rule"])
                y += RULE_GAP
            if kind == "progress":
                # Bar, then the detail text with a cancel pill beside it.
                cancel_w = self.f_small.measure("cancel") + 2 * BTN_PAD
                bar_w = right - left
                self.cv.create_rectangle(left, y, left + bar_w, y + BAR_H,
                                         fill=pal["track"], outline=pal["track"])
                frac = max(0.0, min(1.0, float(payload.get("fraction", 0.0))))
                if frac > 0:
                    self.cv.create_rectangle(
                        left, y, left + int(bar_w * frac), y + BAR_H,
                        fill=pal["accent"], outline=pal["accent"])
                y += BAR_H + 6
                row_h = self.f_small.metrics("linespace")
                self._pill(right - cancel_w, y - 2, right, y + row_h + 1,
                           pal["track"], "cancel")
                self.cv.create_text(right - cancel_w / 2, y + row_h / 2,
                                    text="cancel", font=self.f_small,
                                    fill=pal["warn"], tags="cancel")
            elif kind == "cta":
                label = str(payload)
                bw = self.f_cta.measure(label) + 4 * BTN_PAD
                bh = self.f_cta.metrics("linespace") + 2 * BTN_PAD
                self._pill(left, y, left + bw, y + bh, pal["accent"], "grab")
                self.cv.create_text(left + bw / 2, y + bh / 2, text=label,
                                    font=self.f_cta, fill=pal["bg"], tags="grab")
                y += bh + (GAP if i < len(blocks) - 1 else 0)
                continue

            for text, fnt, colour in lines:
                self.cv.create_text(left, y, text=text, anchor="nw",
                                    font=fnt, fill=colour)
                y += fnt.metrics("linespace")
            y += GAP if i < len(blocks) - 1 else 0

        bx = int(anchor_x - tail_x)
        by = int(anchor_y - total_h)
        if bounds:
            bleft, btop, bright, _ = bounds
            bx = max(bleft, min(bx, bright - w))
            by = max(btop, by)
        self.win.geometry(f"{w}x{total_h}+{bx}+{by}")
        if not self.visible:
            # Start transparent so the first paint does not flash at full
            # opacity before the fade begins.
            self._alpha = 0.0
            self._apply_alpha()
            self.win.deiconify()
            self.visible = True
            self._fade(self.opacity)
        else:
            self.win.deiconify()        # a redraw while already up
        self.win.lift()

    def hide(self) -> None:
        if not self.visible:
            self.win.withdraw()
            return
        self.visible = False
        self._fade(0.0, on_done=self.win.withdraw)

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except tk.TclError:
            pass
