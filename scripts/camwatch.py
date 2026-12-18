"""Camera video mode for Hey Echo standalone calls ("Eyes up" -> video).

  pythonw camwatch.py start   keep the laptop webcam on: 1 frame/s into cam/live/ (last 5 min kept)
  python  camwatch.py stop    turn it off ("Eyes off"); it also stops by itself when the call ends
  python  camwatch.py sheet   grid of frames since the last sheet -> cam/recent.jpg (prints path + count)
  python  camwatch.py running exit code 0 if video mode is on
"""
import glob
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CAM = os.path.join(HERE, "cam")
LIVE = os.path.join(CAM, "live")
PID = os.path.join(CAM, "camwatch.pid")
STOP = os.path.join(CAM, "camwatch.stop")
LAST = os.path.join(LIVE, ".last")
SHEET = os.path.join(CAM, "recent.jpg")
# Stops by itself when the call ends (the app removes runtime/call-active.flag).
WATCH_FLAG = os.path.join(os.path.dirname(HERE), "runtime", "call-active.flag")
KEEP = 300          # seconds of frames kept
NO_WINDOW = 0x08000000


def running():
    try:
        pid = int(open(PID).read().strip())
    except (OSError, ValueError):
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    return str(pid) in out


def camera_name():
    out = subprocess.run(["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                         capture_output=True, text=True, creationflags=NO_WINDOW).stderr
    m = re.search(r'"([^"]+)"\s*\(video\)', out)
    return m.group(1) if m else "HP True Vision HD Camera"


def clear_frames():
    for f in glob.glob(os.path.join(LIVE, "*.jpg")) + [LAST]:
        try:
            os.remove(f)
        except OSError:
            pass


def start():
    if running():
        print("already on"); return
    os.makedirs(LIVE, exist_ok=True)
    clear_frames()
    for f in (STOP,):
        if os.path.exists(f):
            os.remove(f)
    open(PID, "w").write(str(os.getpid()))
    open(LAST, "w").write(str(time.time()))
    ff = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "dshow", "-i", f"video={camera_name()}",
                           "-vf", "fps=1,scale=640:-2", "-q:v", "4", "-strftime", "1",
                           os.path.join(LIVE, "%Y%m%d-%H%M%S.jpg")],
                          stdin=subprocess.PIPE, creationflags=NO_WINDOW)
    try:
        while ff.poll() is None and not os.path.exists(STOP) and os.path.exists(WATCH_FLAG):
            now = time.time()
            for f in glob.glob(os.path.join(LIVE, "*.jpg")):
                if now - os.path.getmtime(f) > KEEP:
                    os.remove(f)
            time.sleep(2)
    finally:
        try:
            ff.stdin.write(b"q"); ff.stdin.flush(); ff.wait(5)
        except Exception:
            ff.kill()
        clear_frames()
        for f in (PID, STOP):
            if os.path.exists(f):
                os.remove(f)


def stop():
    if running():
        open(STOP, "w").write("stop")
    print("off")


def sheet():
    from PIL import Image, ImageDraw
    try:
        since = float(open(LAST).read())
    except (OSError, ValueError):
        since = 0
    frames = sorted(f for f in glob.glob(os.path.join(LIVE, "*.jpg")) if os.path.getmtime(f) > since)
    if not frames:     # nothing new: show the latest frame
        frames = sorted(glob.glob(os.path.join(LIVE, "*.jpg")))[-1:]
    if not frames:
        return
    n = min(6, len(frames))
    pick = [frames[round(i * (len(frames) - 1) / max(n - 1, 1))] for i in range(n)]
    cols = 3 if n > 4 else (2 if n > 1 else 1)
    rows = (n + cols - 1) // cols
    w, h = 640, 480
    out = Image.new("RGB", (cols * w, rows * (h + 28)), "black")
    d = ImageDraw.Draw(out)
    now = time.time()
    for i, f in enumerate(pick):
        im = Image.open(f).convert("RGB").resize((w, h))
        x, y = (i % cols) * w, (i // cols) * (h + 28)
        out.paste(im, (x, y + 28))
        d.text((x + 8, y + 6), f"{i + 1}. {int(now - os.path.getmtime(f))}s ago", fill="white")
    out.save(SHEET, quality=80)
    open(LAST, "w").write(str(now))
    print(f"camera_video={SHEET} frames={n} span={int(now - os.path.getmtime(pick[0]))}s")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    elif cmd == "sheet":
        sheet()
    elif cmd == "running":
        sys.exit(0 if running() else 1)
    else:
        print(__doc__)
