"""Screen eyes, pointing and the camera.

- ScreenEyes: screenshot each turn + a replay sheet of what changed since the last turn
  (the screen is sampled every second during a call; changed frames are kept for 5 minutes).
- point / highlight: draws on the real screen (Windows: scripts/sketch.ps1; Linux: heyecho/pointer.py).
- Camera: a webcam photo (Windows: scripts/cam.ps1; Linux: ffmpeg + v4l2) and scripts/camwatch.py
  (video, 1 frame/s, sheet each turn).
Optional: no screenshot while the front window title matches eyes.private_titles (off by default).
"""
import io
import json
import os
import re
import subprocess
import sys
import threading
import time

import mss
from PIL import Image, ImageChops, ImageDraw

from . import system
from .config import RUNTIME, SCRIPTS, log

NO_WINDOW = system.NO_WINDOW
system.dpi_aware()          # real screen pixels, the same ones the pointer uses
front_title = system.front_title
explorer_folder = system.file_manager_folder


BLOCKED = set()        # everything opens, scripts included (like double-clicking it)


def open_target(target, folder=""):
    """Opens a file, folder, app or https:// page with its default program, like double-clicking it."""
    t = str(target).strip().strip('"')
    if re.match(r"^https?://", t, re.I):
        system.open_path(t)
        return f"opened {t}"
    path = os.path.expandvars(os.path.expanduser(t))
    if not os.path.isabs(path) and folder:
        path = os.path.join(folder, path)
    if not os.path.exists(path) and folder:      # forgiving match: "readme" -> README.md
        want = os.path.basename(path).lower()
        for name in os.listdir(folder):
            if name.lower() == want or os.path.splitext(name)[0].lower() == want:
                path = os.path.join(folder, name)
                break
    if not os.path.exists(path):
        if re.match(r"^[\w.\-]+:?[\w\-/]*$", t) and os.path.splitext(t)[1].lower() not in BLOCKED:
            # an app name: notepad, chrome, calc, ms-settings:display (Windows); gedit, firefox, spotify (Linux)
            if system.start_app(t):
                return f"started {t}"
        return f"not found: {t}" + (f" (looked in {folder})" if folder else " (give a full path)")
    if os.path.isfile(path) and os.path.splitext(path)[1].lower() in BLOCKED:
        return f"not opened: {os.path.basename(path)} is a script; Echo does not run scripts by voice."
    system.open_path(path)
    return f"opened {path}"


def jpeg(img, quality=70):
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


class ScreenEyes:
    def __init__(self, cfg):
        e = cfg["eyes"]
        self.every_turn = e.get("screen_every_turn", True)
        self.replay = e.get("replay", True)
        self.width = int(e.get("image_width", 1280))
        pt = e.get("private_titles", "").strip()
        self.private = re.compile(pt, re.I) if pt else None
        self.scale = 1.0                  # screen pixels per image pixel of the last "screen now"
        self.img_w, self.img_h = self.width, round(self.width * 9 / 16)
        self.normalized = False           # True: the model gives positions on a 0-1000 grid (Qwen-VL models)
        self.frames = []                  # (time, small PIL image) of changed frames
        self.last_turn = time.time()
        self.running = False
        self.note = ""

    def is_private(self):
        return bool(self.private and self.private.search(front_title() or ""))

    def grab(self):
        with mss.mss() as s:
            mon = s.monitors[1]
            shot = s.grab(mon)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    # ----- recorder (during a call) -----
    def start(self):
        self.frames, self.last_turn, self.running = [], time.time(), True
        threading.Thread(target=self._record, daemon=True).start()

    def stop(self):
        self.running = False
        self.frames = []

    def _record(self):
        prev = None
        while self.running:
            try:
                if not self.is_private():
                    img = self.grab()
                    small = img.resize((img.width // 3, img.height // 3))
                    if prev is None or ImageChops.difference(small.convert("L"), prev).getbbox():
                        diff = 0 if prev is None else sum(ImageChops.difference(small.convert("L"), prev)
                                                         .point(lambda p: 255 if p > 24 else 0).histogram()[255:])
                        if prev is None or diff > 300:      # ignore blinking cursors and clocks
                            self.frames.append((time.time(), small))
                            prev = small.convert("L")
                    self.frames = [f for f in self.frames if time.time() - f[0] < 300]
            except Exception as ex:
                log(f"recorder: {ex!r}")
            time.sleep(1)

    # ----- per turn -----
    def turn_images(self):
        """[(label, jpeg)] for this turn: the screen now, plus what changed since the last turn."""
        out, self.note = [], ""
        if not self.every_turn:
            return out
        if self.is_private():
            log("Screenshot skipped: private window in front.")
            self.note = "(No screenshot this turn: a private window, such as a sign-in or password screen, is in front.)"
            self.last_turn = time.time()
            return out
        img = self.grab()
        self.scale = img.width / self.width
        now = img.resize((self.width, round(img.height / self.scale)))
        self.img_w, self.img_h = now.size
        out.append((f"screen now ({now.width}x{now.height}; point coordinates are in this image):", jpeg(now)))
        if self.replay:
            changed = [f for f in self.frames if f[0] > self.last_turn][:-1]   # last one is ~ the screen now
            if changed:
                out.append(("screen changes since your last turn, oldest first:", jpeg(self.sheet(changed))))
        self.last_turn = time.time()
        return out

    def after(self, wait=0.8):
        """Fresh screenshot after an action, so the brain sees what happened."""
        time.sleep(wait)
        if self.is_private():
            return []
        img = self.grab()
        self.scale = img.width / self.width
        now = img.resize((self.width, round(img.height / self.scale)))
        self.img_w, self.img_h = now.size
        return [(f"screen after ({now.width}x{now.height}; coordinates are in this image):", jpeg(now))]

    @staticmethod
    def sheet(frames, n=6):
        pick = [frames[round(i * (len(frames) - 1) / max(min(n, len(frames)) - 1, 1))] for i in range(min(n, len(frames)))]
        w, h = 480, round(480 * pick[0][1].height / pick[0][1].width)
        cols = 3 if len(pick) > 4 else (2 if len(pick) > 1 else 1)
        rows = (len(pick) + cols - 1) // cols
        out = Image.new("RGB", (cols * w, rows * (h + 22)), "black")
        d = ImageDraw.Draw(out)
        for i, (t, im) in enumerate(pick):
            x, y = (i % cols) * w, (i // cols) * (h + 22)
            out.paste(im.resize((w, h)), (x, y + 22))
            d.text((x + 6, y + 5), f"{i + 1}. {int(time.time() - t)}s ago", fill="white")
        return out

    # ----- drawing on screen -----
    @staticmethod
    def num(v):
        """Models sometimes send [x1, x2] or "123": use the middle of a range."""
        if isinstance(v, (list, tuple)) and v:
            return sum(float(x) for x in v) / len(v)
        return float(v)

    def to_screen(self, x, y):
        x, y = self.num(x), self.num(y)
        if self.normalized:
            x, y = x / 1000 * self.img_w, y / 1000 * self.img_h
        x, y = min(max(x, 0), self.img_w), min(max(y, 0), self.img_h)
        return round(x * self.scale), round(y * self.scale)

    def _sketch(self, shapes):
        spec = json.dumps(shapes)
        if system.IS_WIN:
            subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                              os.path.join(SCRIPTS, "sketch.ps1"), "-Spec", spec, "-Seconds", "10"],
                             creationflags=NO_WINDOW)
        else:
            subprocess.Popen([sys.executable, "-m", "heyecho.pointer", spec, "10"],
                             cwd=os.path.dirname(SCRIPTS), start_new_session=True)

    def point(self, x, y, label=""):
        X, Y = self.to_screen(x, y)
        self._sketch([{"type": "point", "at": [X, Y], "label": str(label)[:40]}])
        return f"pointer shown at {X},{Y}"

    def highlight(self, x, y, w, h, label=""):
        X, Y = self.to_screen(x, y)
        X2, Y2 = self.to_screen(self.num(x) + self.num(w), self.num(y) + self.num(h))
        shapes = [{"type": "highlight", "x": X, "y": Y, "w": max(4, X2 - X), "h": max(4, Y2 - Y)}]
        if label:
            shapes.append({"type": "text", "at": [X, max(0, Y - 34)], "text": str(label)[:40]})
        self._sketch(shapes)
        return "highlighted"


class Camera:
    """Webcam: 'photo' = one snapshot (then off again), 'video' = camwatch.py at 1 frame/s until stopped. Off by default."""

    def __init__(self):
        self.mode = None

    def _run(self, *args, timeout=40):
        return subprocess.run(list(args), capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)

    def photo(self):
        if system.IS_WIN:
            r = self._run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          os.path.join(SCRIPTS, "cam.ps1"))
            m = re.search(r"snapshot=(.+)", r.stdout)
            path = m.group(1).strip() if m else ""
        else:                                    # 1.5 s warm-up so exposure settles; keep the last frame
            path = os.path.join(RUNTIME, "cam.jpg")
            r = self._run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *system.camera_input(),
                          "-t", "1.5", "-update", "1", "-q:v", "2", path)
        if not path or not os.path.exists(path):
            log(f"camera photo failed: {r.stdout} {r.stderr}")
            return None
        img = jpeg(Image.open(path), 75)
        if not system.IS_WIN:
            os.remove(path)
        return img

    def start(self, mode):
        self.stop()
        self.mode = mode
        if mode == "video":
            exe = sys.executable.replace("python.exe", "pythonw.exe") if system.IS_WIN else sys.executable
            subprocess.Popen([exe, os.path.join(SCRIPTS, "camwatch.py"), "start"], creationflags=NO_WINDOW)

    def stop(self):
        if self.mode == "video":
            self._run(sys.executable, os.path.join(SCRIPTS, "camwatch.py"), "stop")
        self.mode = None

    def turn_images(self):
        if self.mode == "photo":                 # one-shot
            self.mode = None
            jpg = self.photo()
            return [("camera photo (laptop webcam, just now):", jpg)] if jpg else []
        if self.mode == "video":
            r = self._run(sys.executable, os.path.join(SCRIPTS, "camwatch.py"), "sheet")
            m = re.search(r"camera_video=(\S+)", r.stdout)
            if m and os.path.exists(m.group(1)):
                return [("camera video frames since your last turn (webcam, oldest first):", open(m.group(1), "rb").read())]
        return []
