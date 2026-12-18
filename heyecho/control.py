"""Hands: mouse and keyboard, so Echo can do what you ask without you touching anything.
Real screen pixels (the process is DPI-aware). Uses Windows SendInput, no extra packages."""
import ctypes
import ctypes.wintypes as wt
import time

u32 = ctypes.windll.user32
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    u32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, data=0):
    i = INPUT(type=0)
    i.u.mi = MOUSEINPUT(0, 0, data, flags, 0, 0)
    return i


def _key(vk=0, scan=0, flags=0):
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}


def click(x, y, button="left", double=False):
    u32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    down, up = BUTTONS.get(button, BUTTONS["left"])
    for _ in range(2 if double else 1):
        _send(_mouse(down), _mouse(up))
        time.sleep(0.06)
    return f"{'double-' if double else ''}{button}-clicked at {int(x)},{int(y)}"


def scroll(x, y, amount):
    """amount: positive = up, negative = down (in wheel notches)."""
    u32.SetCursorPos(int(x), int(y))
    _send(_mouse(0x0800, ctypes.c_uint32(int(amount) * 120).value))
    return f"scrolled {amount} at {int(x)},{int(y)}"


def type_text(text):
    seq = []
    for ch in str(text):
        if ch == "\n":
            seq += [_key(0x0D), _key(0x0D, flags=0x2)]
            continue
        data = ch.encode("utf-16-le")
        for unit in (int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)):
            seq += [_key(0, unit, 0x4), _key(0, unit, 0x4 | 0x2)]     # KEYEVENTF_UNICODE
    for i in range(0, len(seq), 40):
        _send(*seq[i:i + 40])
        time.sleep(0.01)
    return f"typed {len(str(text))} characters"


VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B,
      "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
      "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "printscreen": 0x2C, "capslock": 0x14, "menu": 0x5D,
      "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}


def vk_of(name):
    n = name.strip().lower().replace(" ", "")
    if n in VK:
        return VK[n]
    if len(n) == 1:
        return u32.VkKeyScanW(ord(n)) & 0xFF
    if n.startswith("f") and n[1:].isdigit():
        return 0x6F + int(n[1:])
    raise ValueError(f"unknown key '{name}'")


def press(keys):
    """'ctrl+s', 'enter', 'alt+tab', 'win+r', 'ctrl+shift+esc'. Several presses: 'tab, tab, enter'."""
    done = []
    for combo in str(keys).split(","):
        combo = combo.strip()
        if not combo:
            continue
        vks = [vk_of(k) for k in combo.split("+")]
        downs = [_key(v, flags=0x1 if v in EXTENDED else 0) for v in vks]
        ups = [_key(v, flags=0x2 | (0x1 if v in EXTENDED else 0)) for v in reversed(vks)]
        _send(*downs)
        time.sleep(0.04)
        _send(*ups)
        time.sleep(0.12)
        done.append(combo)
    return "pressed " + ", ".join(done)
