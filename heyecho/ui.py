"""Status bar (top of the screen, with the glowing capsule eyes that follow the cursor and light only
while you speak, plus the mic mute button) and the token counter (bottom-right; drag it anywhere). Neither takes focus.
Everything is drawn with Pillow at 3x and scaled down, so edges stay smooth."""
import ctypes
import sys
import json
import os
import math
import random
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from . import system
from .config import RUNTIME

u32 = ctypes.windll.user32 if sys.platform == "win32" else None
KEY = "#010101"
BG_TOP, BG_BOT = (48, 48, 46), (31, 30, 29)
ORANGE, LIGHT, TAN, RED, GREY = (217, 119, 87), (240, 160, 120), (204, 160, 110), (224, 96, 80), (156, 152, 142)
TXT, DIM = (245, 244, 238), (156, 152, 142)
S = 3


def work_area(root=None):
    return system.work_area(root)


def make_overlay_window(win, key_transparent=True):
    """Borderless, always-on-top window. On Windows the KEY colour turns see-through (rounded corners);
    on Linux/X11 it stays the dark panel colour."""
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    if system.IS_WIN and key_transparent:
        win.attributes("-transparentcolor", KEY)
        win.configure(bg=KEY)
    else:
        win.configure(bg="#1f1e1d")


def font(size):
    for name in ("seguisb.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def target(msg):
    if msg.startswith("Talking"):
        return LIGHT
    if msg.startswith(("Listening", "Starting")):
        return ORANGE
    if msg.startswith("Working"):
        return TAN
    if msg.startswith("Needs"):
        return RED
    return GREY


def overlay(win, clickthrough=True):
    """No-activate, tool window (no taskbar button), always on top; click-through unless it has a button."""
    win.update_idletasks()
    if not system.IS_WIN:
        return
    h = u32.GetParent(win.winfo_id()) or win.winfo_id()
    ex = u32.GetWindowLongW(h, -20)
    u32.SetWindowLongW(h, -20, ex | 0x80000 | (0x20 if clickthrough else 0) | 0x08000000 | 0x80 | 0x8)


class StatusBar:
    W, H, R = 210, 34, 14

    def __init__(self, root, offset_x=0):
        self.dpi = system.dpi_scale()
        self.w, self.h = round(self.W * self.dpi), round(self.H * self.dpi)
        l, t, r, b = work_area(root)
        self.x = l + (r - l - self.w) // 2 + round(offset_x * self.dpi)
        self.top = t
        self.win = tk.Toplevel(root)
        make_overlay_window(self.win)
        self.win.attributes("-alpha", 0.0)
        self.label = tk.Label(self.win, bg=KEY if system.IS_WIN else "#1f1e1d", bd=0)
        self.label.pack()
        self.win.geometry(f"{self.w}x{self.h}+{self.x}+{self.top - self.h}")
        overlay(self.win, clickthrough=False)   # the mic button takes clicks
        self.msg, self.visible, self.op, self.cur = "", False, 0.0, float(-self.h)
        self.accent = list(ORANGE)
        self.watching = False
        self.muted = False
        self.on_mic = None              # called when the mic button is clicked
        self.label.bind("<Button-1>", lambda e: self.on_mic and self.mic_hit(e.x) and self.on_mic())
        self.eyes_a, self.ex, self.ey = 0.0, 0.0, 0.0
        self.next_blink, self.blink_start = time.time() + 3, -1.0
        self.t0 = time.time()
        self.font = font(round(12.6 * self.dpi * S))
        self.photo = None

    def show(self, msg):
        self.msg, self.visible = msg, True

    def hide(self):
        self.visible = False

    def tick(self):
        if not self.visible and self.op < 0.02:
            if self.op:
                self.op = 0.0
                self.win.attributes("-alpha", 0.0)
            return
        phase = (time.time() - self.t0) * 2.4
        t = target(self.msg)
        self.accent = [a + (b - a) * 0.12 for a, b in zip(self.accent, t)]
        self.op += ((0.96 if self.visible else 0.0) - self.op) * 0.2
        goal = 0 if self.visible else -self.h
        self.cur += (goal - self.cur) * 0.25
        # open quickly, and close quickly too (~0.3 s) once the user has stopped talking
        self.eyes_a += ((1.0 if self.watching else 0.0) - self.eyes_a) * (0.25 if self.watching else 0.3)
        if not self.watching and self.eyes_a < 0.03:
            self.eyes_a = 0.0
        img = self.render(phase)
        self.photo = ImageTk.PhotoImage(img)
        self.label.configure(image=self.photo)
        self.win.geometry(f"+{self.x}+{self.top + round(self.cur)}")
        self.win.attributes("-alpha", max(0.0, min(1.0, self.op)))

    def render(self, phase):
        w, h, R = self.w * S, self.h * S, round(self.R * self.dpi * S)
        acc = tuple(int(c) for c in self.accent)
        img = Image.new("RGBA", (w, h), (1, 1, 1, 255))
        # notch shape: straight sides from the top edge, rounded bottom corners
        mask = Image.new("L", (w, h), 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle((0, -R, w - 1, h - 1), R, fill=255)
        grad = Image.new("RGB", (1, h))
        for y in range(h):
            k = y / max(h - 1, 1)
            grad.putpixel((0, y), tuple(int(a + (b - a) * k) for a, b in zip(BG_TOP, BG_BOT)))
        body = grad.resize((w, h))
        # soft glow drifting left and right in the state colour
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        cx = (24 + (math.sin(phase * 1.1) + 1) / 2 * (self.W - 48)) * self.dpi * S
        ImageDraw.Draw(glow).ellipse((cx - 60 * S, -30 * S, cx + 60 * S, h + 30 * S), fill=acc + (70,))
        glow = glow.filter(ImageFilter.GaussianBlur(28 * S // 3))
        body = Image.alpha_composite(body.convert("RGBA"), glow)
        img.paste(body, (0, 0), mask)
        d = ImageDraw.Draw(img)
        # breathing border
        ba = 110 + int(90 * math.sin(phase * 1.6))
        edge = tuple(int(c * ba / 255 + 1 * (1 - ba / 255)) for c in acc)
        d.rounded_rectangle((1, -R, w - 2, h - 2), R, outline=edge, width=round(1.5 * S))
        # mic button (option A): shows the state around it, and mute when clicked
        ix, iy, u = 18 * self.dpi * S, h / 2, self.dpi * S
        self.draw_mic(d, ix, iy, u, acc, phase)
        if self.eyes_a > 0.02:
            self.draw_eyes(d, w, h, acc)
        # text, centred in the space between the icon and the eyes
        left, right = 30 * u, w - (12 + 22 * self.eyes_a) * u
        tw = d.textlength(self.msg, font=self.font)
        tx = left + (right - left - tw) / 2
        d.text((tx + S, iy + S), self.msg, font=self.font, fill=(0, 0, 0), anchor="lm")
        d.text((tx, iy), self.msg, font=self.font, fill=TXT, anchor="lm")
        return img.resize((self.w, self.h), Image.LANCZOS)

    def draw_mic(self, d, ix, iy, u, acc, phase):
        """Microphone glyph. Listening: a ring pulses out of it. Working: an arc circles it.
        Talking: sound waves beside it. Muted: red with a slash."""
        col = RED if self.muted else acc
        lw = max(1, round(1.6 * S))
        if not self.muted:
            if self.msg.startswith("Listening"):
                tt = (phase * 0.7) % 1
                rr = (7 + 5 * tt) * u
                ring = tuple(int(30 + (c - 30) * (1 - tt)) for c in acc)
                d.ellipse((ix - rr, iy - rr, ix + rr, iy + rr), outline=ring, width=round(1.2 * S))
            elif self.msg.startswith(("Working", "Starting")):
                start = (phase * 260) % 360
                d.arc((ix - 10 * u, iy - 10 * u, ix + 10 * u, iy + 10 * u), start, start + 120, fill=acc, width=round(1.6 * S))
            elif self.msg.startswith("Talking"):
                for k in range(2):
                    a = 0.5 + 0.5 * abs(math.sin(phase * 3 + k))
                    r = (8 + 3.5 * k) * u
                    c = tuple(int(30 + (x - 30) * a) for x in acc)
                    d.arc((ix - r, iy - r - 1 * u, ix + r, iy + r - 1 * u), -35, 35, fill=c, width=round(1.3 * S))
        # capsule body, cradle, stand
        d.rounded_rectangle((ix - 3 * u, iy - 7.5 * u, ix + 3 * u, iy + 2 * u), 3 * u, fill=col)
        d.arc((ix - 5.5 * u, iy - 4.5 * u, ix + 5.5 * u, iy + 5 * u), 0, 180, fill=col, width=lw)
        d.line((ix, iy + 5 * u, ix, iy + 7.5 * u), fill=col, width=lw)
        d.line((ix - 3 * u, iy + 7.5 * u, ix + 3 * u, iy + 7.5 * u), fill=col, width=lw)
        if self.muted:
            d.line((ix - 7 * u, iy - 8 * u, ix + 7 * u, iy + 8 * u), fill=(31, 30, 29), width=round(3.6 * S))
            d.line((ix - 7 * u, iy - 8 * u, ix + 7 * u, iy + 8 * u), fill=RED, width=round(1.8 * S))

    def mic_hit(self, x):
        """True if a click at window x (pixels) is on the mic button."""
        return x <= 34 * self.dpi

    def draw_eyes(self, d, w, h, acc):
        u = self.dpi * S
        cx, cy, gap = w - 22 * u, h / 2 - 1 * u, 11 * u
        px, py = self.win.winfo_pointerxy()
        dx = px - (self.x + cx / S)
        dy = py - (self.top + self.cur + cy / S)
        dist = math.hypot(dx, dy) + 0.001
        reach = min(1.0, dist / 120)
        self.ex += (dx / dist * reach - self.ex) * 0.3
        self.ey += (dy / dist * reach - self.ey) * 0.3
        now, open_ = time.time(), 1.0
        if now >= self.next_blink:
            self.blink_start = now
            self.next_blink = now + (0.3 if random.random() < 0.2 else 2.5 + random.random() * 3.5)
        bt = now - self.blink_start
        if 0 <= bt < 0.16:
            open_ = max(0.15, abs(1 - bt / 0.08))
        ew, eh = 4.2 * u, 8.4 * u * open_
        a = self.eyes_a
        bg = (40, 40, 38)
        mix = lambda c, k: tuple(int(bg[i] + (c[i] - bg[i]) * k) for i in range(3))
        for side in (-1, 1):
            ex, ey = cx + side * gap / 2 + self.ex * 3.2 * u, cy + self.ey * 2.6 * u
            for grow, ga in ((3.4, 0.14), (2.0, 0.27)):
                g = grow * u
                d.rounded_rectangle((ex - ew / 2 - g, ey - eh / 2 - g, ex + ew / 2 + g, ey + eh / 2 + g),
                                    min(ew, eh) / 2 + g, fill=mix(acc, ga * a))
            d.rounded_rectangle((ex - ew / 2, ey - eh / 2, ex + ew / 2, ey + eh / 2), min(ew, eh) / 2, fill=mix(LIGHT, a))


def short(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)


def money(x):
    """Always two decimals: $0.00, $0.13, $2.40."""
    return f"${x:.2f}"


class TokenCounter:
    W, H, MARGIN = 170, 74, 10

    def __init__(self, root):
        self.dpi = system.dpi_scale()
        self.w, self.h = round(self.W * self.dpi), round(self.H * self.dpi)
        l, t, r, b = work_area(root)
        m = round(self.MARGIN * self.dpi)
        self.win = tk.Toplevel(root)
        make_overlay_window(self.win)
        self.label = tk.Label(self.win, bg=KEY if system.IS_WIN else "#1f1e1d", bd=0)
        self.label.pack()
        self.home = (r - self.w - m, b - self.h - m)            # bottom-right corner
        self.x, self.y = self.load_pos() or self.home
        self.win.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        overlay(self.win, clickthrough=False)                 # takes the mouse so it can be dragged
        self.label.configure(cursor="fleur")
        self.label.bind("<ButtonPress-1>", self._grab)
        self.label.bind("<B1-Motion>", self._drag)
        self.label.bind("<ButtonRelease-1>", lambda e: self.save_pos())
        self.label.bind("<Double-Button-1>", lambda e: self._move(*self.home, save=True))
        self.win.withdraw()
        self.f1, self.f2 = font(round(13 * self.dpi * S)), font(round(10.5 * self.dpi * S))
        self.photo, self.start, self.samples, self.shown = None, 0, [], False
        self.used = (0, 0)

    POS = os.path.join(RUNTIME, "counter-pos.json")

    def load_pos(self):
        """Saved position, if it is still on a screen (monitors can change)."""
        try:
            x, y = json.load(open(self.POS))
            if system.IS_WIN:
                vx, vy = u32.GetSystemMetrics(76), u32.GetSystemMetrics(77)
                vw, vh = u32.GetSystemMetrics(78), u32.GetSystemMetrics(79)
            else:
                vx, vy, vw, vh = 0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            if vx <= x <= vx + vw - 40 and vy <= y <= vy + vh - 30:
                return int(x), int(y)
        except (OSError, ValueError, TypeError):
            pass
        return None

    def save_pos(self):
        try:
            json.dump([self.x, self.y], open(self.POS, "w"))
        except OSError:
            pass

    def _grab(self, e):
        self._off = (e.x_root - self.x, e.y_root - self.y)

    def _drag(self, e):
        self._move(e.x_root - self._off[0], e.y_root - self._off[1])

    def _move(self, x, y, save=False):
        self.x, self.y = int(x), int(y)
        self.win.geometry(f"+{self.x}+{self.y}")
        if save:
            self.save_pos()

    def begin(self):
        self.start, self.samples, self.used = time.time(), [(time.time(), 0)], (0, 0)
        self.win.deiconify()
        overlay(self.win, clickthrough=False)   # keep it draggable
        self.shown = True

    def end(self):
        self.win.withdraw()
        self.shown = False

    def tick(self, used_in, used_out, cost=None, today=0.0, free=None):
        if not self.shown:
            return
        now = time.time()
        total = used_in + used_out
        if total != sum(self.used):
            self.samples.append((now, total))
        self.used = (used_in, used_out)
        self.samples = [s for s in self.samples if now - s[0] < 120] or [(now, total)]
        t0, v0 = self.samples[0]
        mins = max((now - t0) / 60, 0.25)
        rate = (total - v0) / mins
        growth = (rate / total * 100) if total else 0
        el = int(now - self.start)
        w, h = self.w * S, self.h * S
        img = Image.new("RGBA", (w, h), (1, 1, 1, 255))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w - 1, h - 1), 12 * S, fill=BG_BOT + (255,), outline=ORANGE, width=S)
        u = self.dpi * S
        d.text((10 * u, 9 * u), f"{short(total)} tokens", font=self.f1, fill=TXT)
        d.text((w - 10 * u, 11 * u), f"{el // 60}:{el % 60:02d}", font=self.f2, fill=DIM, anchor="ra")
        d.text((10 * u, 27 * u), f"in {short(used_in)}  ·  out {short(used_out)}", font=self.f2, fill=LIGHT)
        d.text((10 * u, 41 * u), f"{short(int(rate))}/min  ·  +{growth:.0f}%/min", font=self.f2, fill=DIM)
        if free:
            line = free
        elif cost is None:
            line = "cost: add a price in config"
        else:
            line = f"{money(cost)} this call  ·  {money(today)} today"
        d.text((10 * u, 56 * u), line, font=self.f2, fill=TXT)
        self.photo = ImageTk.PhotoImage(img.resize((self.w, self.h), Image.LANCZOS))
        self.label.configure(image=self.photo)
