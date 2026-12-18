"""On-screen pointer for Linux (Windows uses scripts/sketch.ps1): small always-on-top windows, no compositor needed.

    python -m heyecho.pointer '<json shapes>' [seconds]

Shapes (screen pixels): {"type": "point", "at": [x, y], "label": "Save"}
                        {"type": "highlight", "x": 0, "y": 0, "w": 100, "h": 24}
                        {"type": "text", "at": [x, y], "text": "Click here"}
"""
import json
import sys
import tkinter as tk

from PIL import Image, ImageDraw, ImageFont, ImageTk

ORANGE, DARK, TXT = (217, 119, 87), (31, 30, 29), (245, 244, 238)


def font(size):
    for name in ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def popup(root, img, x, y):
    """A borderless always-on-top window showing img with its top-left at (x, y)."""
    w = tk.Toplevel(root)
    w.overrideredirect(True)
    w.attributes("-topmost", True)
    photo = ImageTk.PhotoImage(img)
    lbl = tk.Label(w, image=photo, bd=0, bg="#1f1e1d")
    lbl.image = photo
    lbl.pack()
    w.geometry(f"{img.width}x{img.height}+{int(x)}+{int(y)}")
    return w


def pointer(root, x, y, label):
    """Arrow pointing up-left, its tip exactly on (x, y), with the label beside it."""
    f = font(15)
    tw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(label, font=f)) if label else 0
    W, H = 40 + (tw + 24 if label else 0), 40
    img = Image.new("RGB", (W, H), DARK)
    d = ImageDraw.Draw(img)
    d.polygon([(0, 0), (26, 10), (16, 14), (28, 30), (22, 34), (11, 19), (3, 27)], fill=ORANGE)
    if label:
        d.rounded_rectangle((34, 8, W - 2, 34), 10, fill=ORANGE)
        d.text((46, 21), label, font=f, fill=DARK, anchor="lm")
    return [popup(root, img, x, y)]


def highlight(root, x, y, w, h):
    """An orange frame around the rectangle (four thin bars, so the content stays visible)."""
    t = 4
    bars = [(x - t, y - t, w + 2 * t, t), (x - t, y + h, w + 2 * t, t), (x - t, y, t, h), (x + w, y, t, h)]
    return [popup(root, Image.new("RGB", (max(1, bw), max(1, bh)), ORANGE), bx, by) for bx, by, bw, bh in bars]


def text(root, x, y, label):
    f = font(15)
    tw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(label, font=f))
    img = Image.new("RGB", (tw + 24, 28), ORANGE)
    ImageDraw.Draw(img).text((12, 14), label, font=f, fill=DARK, anchor="lm")
    return [popup(root, img, x, y)]


def main():
    shapes = json.loads(sys.argv[1])
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 10
    root = tk.Tk()
    root.withdraw()
    for s in shapes:
        kind = s.get("type")
        if kind == "point":
            pointer(root, *s["at"], str(s.get("label", "")))
        elif kind == "highlight":
            highlight(root, s["x"], s["y"], s["w"], s["h"])
        elif kind == "text":
            text(root, *s["at"], str(s.get("text", "")))
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
