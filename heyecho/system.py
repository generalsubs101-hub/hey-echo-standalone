"""Everything that differs between Windows and Linux lives here, so the rest of Echo is the same on both.

Windows: Win32 APIs (as before). Linux: X11 desktops (Ubuntu, Mint, Fedora on Xorg...), using xdotool,
xdg-open, pynput and ffmpeg/v4l2. On Wayland, screen capture and mouse/keyboard control are limited by the
desktop itself; log in with an "Xorg" / "X11" session for full features.
"""
import os
import shutil
import subprocess
import sys

IS_WIN = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
NAME = "Windows" if IS_WIN else "Linux"
NO_WINDOW = 0x08000000 if IS_WIN else 0          # subprocess creationflags: no console window flashes

if IS_WIN:
    import ctypes
    import ctypes.wintypes as wt
    u32 = ctypes.windll.user32


def dpi_aware():
    """Work in real screen pixels (Windows scales coordinates otherwise; Linux/X11 already does)."""
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            u32.SetProcessDPIAware()


def dpi_scale():
    if IS_WIN:
        return u32.GetDpiForSystem() / 96 if hasattr(u32, "GetDpiForSystem") else 1.0
    try:
        return float(os.environ.get("GDK_SCALE", "1"))
    except ValueError:
        return 1.0


def work_area(root=None):
    """(left, top, right, bottom) of the usable desktop (without the taskbar on Windows)."""
    if IS_WIN:
        r = wt.RECT()
        u32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)
        return r.left, r.top, r.right, r.bottom
    if root is not None:
        return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    try:
        out = subprocess.run(["xdotool", "getdisplaygeometry"], capture_output=True, text=True).stdout.split()
        return 0, 0, int(out[0]), int(out[1])
    except Exception:
        return 0, 0, 1920, 1080


def front_title():
    """Title of the window in front."""
    if IS_WIN:
        h = u32.GetForegroundWindow()
        n = u32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(h, buf, n + 1)
        return buf.value
    try:
        return subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True, text=True,
                              timeout=2).stdout.strip()
    except Exception:
        return ""


def file_manager_folder():
    """Folder shown in the front File Explorer window (Windows), or '' (not available on Linux)."""
    if not IS_WIN:
        return ""
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        front = u32.GetForegroundWindow()
        for w in win32com.client.Dispatch("Shell.Application").Windows():
            try:
                if int(w.HWND) == front:
                    return w.Document.Folder.Self.Path
            except Exception:
                pass
    except Exception:
        pass
    return ""


def open_path(target):
    """Opens a file, folder or URL with its default app."""
    if IS_WIN:
        os.startfile(target)
    else:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


def start_app(name):
    """Starts an app by name (notepad, chrome, gedit, firefox, ms-settings:...). True if it started."""
    if IS_WIN:
        r = subprocess.run(["cmd", "/c", "start", "", name], capture_output=True, text=True, creationflags=NO_WINDOW)
        return r.returncode == 0 and not r.stderr.strip()
    exe = shutil.which(name)
    if exe:
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    if shutil.which("gtk-launch"):          # desktop app id, e.g. "org.gnome.TextEditor" or "spotify"
        r = subprocess.run(["gtk-launch", name], capture_output=True, text=True)
        return r.returncode == 0
    return False


def shell_command(command):
    """argv to run one shell command: PowerShell on Windows, bash on Linux."""
    if IS_WIN:
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command]
    return ["bash", "-lc", command]


SHELL_NAME = "PowerShell" if IS_WIN else "bash"


# ---------- one copy of Echo at a time ----------
_lock = None


def single_instance(root_dir):
    """True if this is the only running Echo (keeps a lock until exit)."""
    global _lock
    if IS_WIN:
        ctypes.windll.kernel32.CreateMutexW(None, False, "HeyEchoStandalone")
        return ctypes.windll.kernel32.GetLastError() != 183
    import fcntl
    _lock = open(os.path.join(root_dir, "runtime", "heyecho.lock"), "w")
    try:
        fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def app_running(root_dir):
    if IS_WIN:
        h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, "HeyEchoStandalone")
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
            return True
        return False
    import fcntl
    path = os.path.join(root_dir, "runtime", "heyecho.lock")
    if not os.path.exists(path):
        return False
    with open(path, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
            return False
        except OSError:
            return True


# ---------- global hotkeys ----------
def run_hotkeys(bindings, on_press, log=print):
    """bindings: {id: "ctrl+alt+c"}. Calls on_press(id) when pressed. Blocks (run it in a thread)."""
    if IS_WIN:
        from .app import parse_hotkey
        for hid, combo in bindings.items():
            mods, vk = parse_hotkey(combo)
            if not u32.RegisterHotKey(None, hid, mods, vk):
                log(f"Hotkey {combo} is taken by another program.")
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:
                on_press(int(msg.wParam))
        return
    try:
        from pynput import keyboard
    except ImportError:
        log("Hotkeys need pynput (pip install pynput).")
        return

    def fmt(combo):
        keys = []
        for k in combo.lower().replace(" ", "").split("+"):
            keys.append(f"<{'cmd' if k == 'win' else k}>" if len(k) > 1 else k)
        return "+".join(keys)
    hk = {fmt(c): (lambda hid=hid: on_press(hid)) for hid, c in bindings.items()}
    try:
        with keyboard.GlobalHotKeys(hk) as h:
            h.join()
    except Exception as e:
        log(f"Hotkeys not available here ({e!r}); on Wayland use an X11 session.")


# ---------- camera (ffmpeg input) ----------
def camera_input():
    """ffmpeg arguments that read the laptop webcam."""
    if IS_WIN:
        import re
        out = subprocess.run(["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                             capture_output=True, text=True, creationflags=NO_WINDOW).stderr
        m = re.search(r'"([^"]+)"\s*\(video\)', out)
        return ["-f", "dshow", "-i", f"video={m.group(1) if m else 'Integrated Camera'}"]
    dev = os.environ.get("HEYECHO_CAMERA", "/dev/video0")
    return ["-f", "v4l2", "-i", dev]
