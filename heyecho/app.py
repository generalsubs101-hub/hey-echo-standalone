"""Hey Echo standalone: wake word -> greeting -> listen -> brain -> speak, until "thank you, goodbye".

    python -m heyecho                 run (status bar, hotkey, wake word)
    python -m heyecho --text "..."    one text turn against the configured brain (add --screen to send a screenshot)
    python -m heyecho --list-models   models your key / Ollama can use
    python -m heyecho --say "..."     speak a line with the TTS voice
    python -m heyecho --hear          record one spoken turn and print the transcript
    python -m heyecho --wake          wait for "Hey Echo" once
    python -m heyecho --ui 10         show the status bar and token counter for 10 s
    python -m heyecho --settings      keys, brain and voice window
"""
import argparse
import json
import ctypes
import ctypes.wintypes as wt
import os
import re
import sys
import threading
import time
import winsound

from . import config
from .config import RUNTIME, log

CALL_FLAG = os.path.join(RUNTIME, "call-active.flag")
# Short lines, spoken in the selected voice. Made once per voice and kept in runtime/, so they play instantly.
LINES = {"greet": "At your service, sir.", "ack": "One moment, sir."}
# Hang up: "thank you, goodbye", or a short line that is only a goodbye ("goodbye", "okay, bye bye").
BYE = re.compile(r"\bthank(s| you)\W*(good ?bye|bye)\b|^\W*((ok(ay)?|alright|so|well|right)\W+)?(good ?bye|bye( bye)?|bye now)( sir| echo)?\W*$", re.I)
# Said while Echo is working:
CANCEL = re.compile(r"^\W*(ok(ay)?\W+)?(stop|cancel|never ?mind|forget (it|that)|hold on|wait|don't|leave it)\b[\w\s,.!]{0,15}\W*$", re.I)
STATUS_Q = re.compile(r"\b(what are you doing|what('?s| is) (taking|happening|going on)|are you (still )?(there|working|done|on it)"
                      r"|how long|still working|any (news|progress)|status|you there|hello\W*\??$)", re.I)
ACK_ECHO = re.compile(r"^\W*(one moment|a moment)\W*(sir)?\W*$", re.I)
ACTIVITY = {"web_search": "searching the web", "read_page": "reading a web page", "run_command": "running a command",
            "read_file": "reading a file", "write_file": "writing a file", "edit_file": "editing a file",
            "click": "clicking on the screen", "type_text": "typing", "press_keys": "pressing keys",
            "scroll": "scrolling", "open": "opening it", "point": "pointing at it", "highlight": "highlighting it"}
EYES_UP = re.compile(r"\beyes? (up|on)\b", re.I)
EYES_OFF = re.compile(r"\beyes? (off|down)\b", re.I)
PHOTO_WORDS, VIDEO_WORDS, NO_WORDS = {"photo", "picture", "snapshot"}, {"video", "live", "stream"}, {"cancel", "no", "never"}


def parse_hotkey(s):
    mods, vk = 0x4000, 0          # MOD_NOREPEAT
    for part in s.lower().replace(" ", "").split("+"):
        if part in ("ctrl", "control"):
            mods |= 0x2
        elif part == "alt":
            mods |= 0x1
        elif part == "shift":
            mods |= 0x4
        elif part == "win":
            mods |= 0x8
        elif len(part) == 1:
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            vk = 0x6F + int(part[1:])
    return mods, vk


class NoBrain:
    """Stand-in until a brain is set up: Echo still starts, and explains what to do."""

    def __init__(self, cfg, why):
        self.provider = cfg["brain"].get("provider", "?")
        self.model, self.why, self.history = "not set up", why, []
        self.used_in = self.used_out = self.used_cached = self.used_cache_write = self.searches = 0

    def turn(self, *a, **k):
        return "No brain is set up yet, sir. Open Hey Echo settings, add a key or choose Ollama, and press Save."

    def load(self):
        pass

    def reset(self):
        pass

    def normalized_coords(self):
        return False

    def cost(self, *a, **k):
        return 0.0

    def cost_label(self):
        return "no brain yet"


class App:
    def __init__(self, cfg):
        from .brain import Brain
        from .eyes import Camera, ScreenEyes
        from .voice import Ears, Mic, make_tts
        self.cfg = cfg
        try:
            self.brain = Brain(cfg)
        except Exception as e:              # no key yet / bad settings: start anyway and say how to fix it
            log(f"Brain not ready: {e}")
            self.brain = NoBrain(cfg, str(e))
        self.mic = Mic()
        self.ears = Ears(cfg, self.mic)
        self.tts = make_tts(cfg)
        self.screen = ScreenEyes(cfg)
        self.screen.normalized = self.brain.normalized_coords()
        self.camera = Camera()
        self.hotkey = threading.Event()
        self.quit = threading.Event()
        self.in_call = False
        self.loud_at = 0.0
        self.bar = self.counter = None
        self.status = ("", False)       # (text, visible) read by the UI thread
        self.watching = False
        self.barged = None
        self.hangup = False
        self.activity = ""
        self.mic_busy = threading.Event()
        self.turn_actions = []
        self.front_folder = ""
        self.seen = self.stamp()

    # ---------- status ----------
    def set_status(self, text=None):
        self.status = (text or "", bool(text))
        if text:
            log(f"status: {text}")

    def on_level(self, loud):
        self.watching = loud
        if loud:
            self.loud_at = time.time()

    # ---------- speech ----------
    def say(self, text):
        """Speaks; in a call the user can talk over Echo: it stops and their words become the next turn."""
        from .voice import BargeIn
        # "Talking…" only from the moment sound actually comes out; until then the voice is still being made.
        self.set_status("Working…")
        mon = None
        player = getattr(self.tts, "player", None)
        if self.in_call and player and self.cfg["voice"].get("barge_in", True):
            self.mic.close()                  # fresh stream: no old audio
            mon = BargeIn(self.mic, player, self.cfg["voice"].get("barge_sensitivity", 1.0))
            mon.start()
        else:
            self.mic.close()                  # never record our own voice
        self.tts.speak(text, stop=lambda: self.hotkey.is_set() or self.quit.is_set()
                       or (mon is not None and mon.fired.is_set()),
                       on_start=lambda: self.set_status("Talking…"))
        if mon:
            if mon.fired.is_set():
                time.sleep(0.1)
                self.barged = mon.audio()     # the user's first words, kept for the next turn
            mon.stop()
            mon.join(1)
            if not mon.fired.is_set():
                self.mic.close()
        self.set_status("Listening…" if self.in_call else None)

    def line_path(self, name):
        return os.path.join(RUNTIME, f"line-{name}.wav")

    def prepare_lines(self):
        """Renders the short lines in the selected voice (again whenever the voice changes)."""
        for name, text in LINES.items():
            try:
                self.tts.to_file(text, self.line_path(name))
            except Exception as e:
                log(f"line '{name}' not prepared: {e!r}")

    def line(self, name, wait=True):
        self.mic.close()
        if name != "ack":
            self.set_status("Talking…")
        path = self.line_path(name)
        if os.path.exists(path):
            winsound.PlaySound(path, winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC))
        else:
            self.tts.speak(LINES[name])

    # ---------- camera (always asks first) ----------
    def ask_camera(self, now=True):
        """Asks "Photo or video?" and does only what the user answers.
        Photo = ONE snapshot, then the camera is off again. Video = on until "eyes off" (or the call ends).
        now=False: the photo is taken with the next turn's images instead of right away."""
        self.say("Photo or video?")
        self.set_status("Listening…")
        ans = self.ears.hear_choice({"photo": PHOTO_WORDS, "video": VIDEO_WORDS, "cancel": NO_WORDS}, 7)
        log(f"Camera answer: {ans}")
        if ans == "photo":
            self.camera.start("photo")          # one-shot: turn_images takes it and switches the camera off
            imgs = self.camera.turn_images() if now else []
            return ("One webcam photo was taken for this turn; the camera is off again.", imgs, ans)
        if ans == "video":
            self.camera.start("video")
            return ("Video mode on: the webcam records 1 frame per second; a frame sheet comes with each turn "
                    "until the user says 'eyes off'.", [], ans)
        return ("The user did not choose photo or video, so the camera stays off.", [], ans)

    def execute(self, name, args):
        log(f"tool {name} {args}")
        self.activity = ACTIVITY.get(name, "working on it")
        if name not in ("point", "highlight", "web_search", "read_page", "read_file"):   # things that changed something
            self.turn_actions.append(f"{name}({json.dumps(args, ensure_ascii=False)[:160]})")
        if name == "ask_camera":            # the camera question needs the mic: pause listening-while-working
            self.mic_busy.set()
            try:
                return self._execute(name, args)
            finally:
                self.mic_busy.clear()
        return self._execute(name, args)

    def _execute(self, name, args):
        try:
            if name == "point":
                return self.screen.point(args.get("x", 0), args.get("y", 0), args.get("label", "")), []
            if name == "highlight":
                return self.screen.highlight(args.get("x", 0), args.get("y", 0), args.get("w", 100),
                                             args.get("h", 24), args.get("label", "")), []
            if name in ("click", "type_text", "press_keys", "scroll"):
                from . import control
                if name == "click":
                    X, Y = self.screen.to_screen(args.get("x", 0), args.get("y", 0))
                    out = control.click(X, Y, args.get("button") or "left", bool(args.get("double")))
                elif name == "scroll":
                    X, Y = self.screen.to_screen(args.get("x", 0), args.get("y", 0))
                    out = control.scroll(X, Y, int(float(args.get("amount", -3))))
                elif name == "type_text":
                    out = control.type_text(args.get("text", ""))
                else:
                    out = control.press(args.get("keys", ""))
                return out, self.screen.after()
            if name in ("run_command", "read_file", "write_file", "edit_file"):
                from . import shell
                if name == "run_command":
                    self.set_status("Working…")
                    return shell.run_command(args.get("command", ""), args.get("timeout") or 120, args.get("cwd")), []
                if name == "read_file":
                    return shell.read_file(args.get("path", ""), args.get("offset") or 0, args.get("limit") or 400), []
                if name == "write_file":
                    return shell.write_file(args.get("path", ""), args.get("content", "")), []
                return shell.edit_file(args.get("path", ""), args.get("old", ""), args.get("new", "")), []
            if name in ("web_search", "read_page"):
                from . import web
                out = web.search(args.get("query", "")) if name == "web_search" else web.read_page(args.get("url", ""))
                return out, []
            if name == "open":
                from .eyes import open_target
                out = open_target(args.get("target", ""), self.front_folder)
                return out, self.screen.after(1.5) if out.startswith(("opened", "started")) else []
            if name == "ask_camera":
                if self.camera.mode:
                    return f"The camera is already on ({self.camera.mode} mode).", self.camera.turn_images()
                return self.ask_camera()[:2]
            if name == "camera_off":
                self.camera.stop()
                return "Camera off.", []
        except Exception as e:
            log(f"tool {name} failed: {e!r}")
            return f"{name} failed: {e}", []
        return f"Unknown tool {name}.", []

    # ---------- one turn ----------
    def think(self, text):
        self.set_status("Working…")
        from .eyes import explorer_folder, front_title
        self.front_folder = explorer_folder()
        images = self.screen.turn_images() + self.camera.turn_images()
        if self.front_folder:
            text = f"{text}\n(Front window: File Explorer showing {self.front_folder})"
        if self.screen.note:
            text = f"{text}\n{self.screen.note}"
        ack_after = float(self.cfg["voice"].get("ack_after", 3.0))
        ack = self.line_path("ack")
        timer = threading.Timer(ack_after, lambda: os.path.exists(ack) and
                                winsound.PlaySound(ack, winsound.SND_FILENAME | winsound.SND_ASYNC))
        timer.start()          # one short acknowledgement if the brain is slow, then quiet until the answer
        listen = self.cfg["voice"].get("listen_while_working", True)
        self.turn_actions = []
        try:
            while True:
                self.activity = "thinking"
                done, cancel, result = threading.Event(), threading.Event(), {}

                def work(text=text, images=images, cancel=cancel, done=done, result=result):
                    try:
                        result["answer"] = self.brain.turn(text, images, self.execute, cancelled=cancel.is_set)
                    except Exception as e:
                        result["error"] = e
                    finally:
                        done.set()
                threading.Thread(target=work, daemon=True).start()
                heard = self.listen_while(done) if listen else None
                if heard is None:            # nobody spoke: finish as usual
                    done.wait()
                    break
                if STATUS_Q.search(heard) and len(heard.split()) <= 8:
                    # "what are you doing?": answer at once and keep working on the same task
                    self.say(f"Still on it, sir: {self.activity}.")
                    self.set_status("Working…")
                    heard = self.listen_while(done) if listen else None
                    if heard is None:
                        done.wait()
                        break
                cancel.set()                 # anything else replaces the running task
                timer.cancel()
                if BYE.search(heard):
                    log("Goodbye said while working.")
                    self.hangup = True
                    return
                if CANCEL.search(heard):
                    log(f"Cancelled by the user: {heard!r}")
                    self.say("Okay, sir.")
                    return
                log(f"User added while working: {heard!r}; restarting the task.")
                done_note = ""
                if self.turn_actions:
                    done_note = (" Actions you ALREADY carried out before they spoke: " + "; ".join(self.turn_actions)
                                 + ". Do not repeat them. If their new words change where or how (for example another"
                                 " browser or app), undo or replace what you already did, such as closing the tab or"
                                 " window you opened in the wrong place.")
                text = f"{text}\n(While you were working on that, the user said: \"{heard}\". " \
                       f"It may correct or replace the request, or it may not be meant for you at all; if it is unrelated" \
                       f" chatter, just carry on with the original request.{done_note})"
                self.turn_actions = []
                images = self.screen.turn_images() + self.camera.turn_images()
                self.set_status("Working…")
        finally:
            timer.cancel()
        if "error" in result:
            log(f"brain failed: {result['error']!r}")
            answer = "Sorry, sir, I could not reach my brain just now."
        else:
            answer = result.get("answer")
        log(f"answer: {answer!r}  tokens in={self.brain.used_in} out={self.brain.used_out}")
        if not answer:      # the turn was only an action (pointing, opening): still say something
            answer = "Done, sir."
        self.say(answer)

    def listen_while(self, done):
        """Listens while the brain works. Returns what the user said, or None once the work is done."""
        while not done.is_set() and not self.hotkey.is_set() and not self.quit.is_set():
            if self.mic_busy.is_set():
                time.sleep(0.1)
                continue
            audio = self.ears.record_turn(
                stop=lambda: done.is_set() or self.hotkey.is_set() or self.quit.is_set() or self.mic_busy.is_set(),
                on_level=self.on_level)
            if audio is None:
                continue
            text = self.ears.transcribe(audio)
            if not text or ACK_ECHO.search(text):     # silence, or our own "One moment, sir."
                continue
            log(f"heard while working: {text!r}")
            return text
        return None

    # ---------- a call ----------
    def call(self):
        self.in_call = True
        self.hotkey.clear()
        open(CALL_FLAG, "w").write(str(time.time()))
        self.brain.used_in = self.brain.used_out = self.brain.used_cached = self.brain.used_cache_write = 0
        self.brain.searches = 0
        self.screen.start()
        self.set_status("Listening…")
        log("Call started.")
        self.ears.load_stt()
        try:
            while not self.hotkey.is_set() and not self.quit.is_set():
                prefix, self.barged = self.barged, None
                audio = self.ears.record_turn(
                    stop=lambda: self.hotkey.is_set() or self.quit.is_set(),
                    on_level=self.on_level, prefix=prefix)
                if audio is None:
                    continue
                self.set_status("Working…")
                text = self.ears.transcribe(audio)
                log(f"heard: {text!r}")
                if not text:
                    self.set_status("Listening…")
                    continue
                if BYE.search(text):
                    break
                if EYES_OFF.search(text):
                    self.camera.stop()
                    self.say("Camera off, sir.")
                    continue
                if EYES_UP.search(text):
                    if self.camera.mode:
                        note = f"Camera already on ({self.camera.mode})."
                    else:
                        note, _, ans = self.ask_camera(now=False)   # the photo comes with this turn's images
                        if ans not in ("photo", "video"):
                            self.say("Camera stays off, sir.")
                            continue
                    rest = EYES_UP.sub("", text).strip(" ,.!?")
                    text = f"({note}) {rest or 'Tell me briefly what you see.'}"
                self.think(text)
                if self.hangup:
                    break
        finally:
            self.hangup = False
            self.end_call()

    def end_call(self):
        self.in_call = False
        for f in (CALL_FLAG,):
            if os.path.exists(f):
                os.remove(f)
        self.camera.stop()
        self.screen.stop()
        self.watching = False
        self.set_status(None)
        self.mic.close()
        cost = self.brain.cost() or 0.0
        self.add_today(cost)
        log(f"Call ended. tokens in={self.brain.used_in} out={self.brain.used_out} cost=${cost:.4f}")
        self.hotkey.clear()

    # ---------- main loop (worker thread) ----------
    def stamp(self):
        return tuple(os.path.getmtime(f) if os.path.exists(f) else 0
                     for f in (os.path.join(config.ROOT, "config.toml"), os.path.join(config.ROOT, ".env")))

    def reload_if_changed(self):
        """The settings window saved new keys, brain or voice: use them from this call on."""
        st = self.stamp()
        if st == self.seen:
            return
        self.seen = st
        try:
            from .brain import Brain
            from .voice import make_tts
            cfg = config.load()
            for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):   # .env wins after a save
                v = config.read_env_file().get(k)
                if v is not None:
                    os.environ[k] = v
            brain = Brain(cfg)
            brain.history = self.brain.history
            if cfg["voice"] != self.cfg["voice"]:
                self.tts = make_tts(cfg)
                self.prepare_lines()
            from .voice import clean_phrase
            new_phrase = clean_phrase(cfg["voice"].get("wake_phrase", "hey echo")) or "hey echo"
            if new_phrase != self.ears.phrase:
                self.ears.phrase = new_phrase
                log(f"Wake word is now '{new_phrase}'.")
            self.ears.conf = float(cfg["voice"].get("wake_confidence", 0.9))
            self.cfg, self.brain = cfg, brain
            self.screen.normalized = brain.normalized_coords()
            log(f"Settings reloaded. Brain: {brain.provider} / {brain.model}")
        except Exception as e:
            log(f"Settings reload failed, keeping the old ones: {e!r}")

    def run_voice(self):
        self.prepare_lines()
        log(f"Ready. Brain: {self.brain.provider} / {self.brain.model}")
        while not self.quit.is_set():
            try:
                # Also stop listening when settings change, so a new wake word works right after Save.
                woke = self.ears.wait_wake(stop=lambda: self.hotkey.is_set() or self.quit.is_set()
                                           or self.stamp() != self.seen)
                if self.quit.is_set():
                    break
                self.reload_if_changed()
                if self.hotkey.is_set() or woke:    # hotkey or wake word: same greeting, same conversation
                    self.hotkey.clear()
                    self.set_status("Starting voice…")
                    self.brain.load()
                    self.line("greet")
                    self.call()
            except Exception as e:
                log(f"voice loop error: {e!r}")
                self.mic.close()
                time.sleep(2)

    def today_file(self):
        return os.path.join(RUNTIME, "cost.json")

    def spent_today(self):
        try:
            d = json.load(open(self.today_file()))
            return float(d.get(time.strftime("%Y-%m-%d"), 0.0))
        except (OSError, ValueError):
            return 0.0

    def add_today(self, dollars):
        try:
            d = json.load(open(self.today_file()))
        except (OSError, ValueError):
            d = {}
        day = time.strftime("%Y-%m-%d")
        d[day] = round(float(d.get(day, 0.0)) + dollars, 6)
        json.dump(d, open(self.today_file(), "w"), indent=1)

    def toggle_mute(self):
        self.mic.muted = not self.mic.muted
        log("Mic muted." if self.mic.muted else "Mic unmuted.")

    def hotkey_thread(self):
        mods, vk = parse_hotkey(self.cfg["ui"].get("hotkey", "ctrl+alt+c"))
        if not ctypes.windll.user32.RegisterHotKey(None, 1, mods, vk):
            log("Hotkey is taken by another program (is the Claude-app Hey Echo running?).")
        mods, vk = parse_hotkey(self.cfg["ui"].get("mute_hotkey", "ctrl+alt+m"))
        if not ctypes.windll.user32.RegisterHotKey(None, 2, mods, vk):
            log("Mute hotkey is taken by another program.")
        msg = wt.MSG()
        while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam == 2:
                self.toggle_mute()
            elif msg.message == 0x0312:
                log("Hotkey pressed.")
                self.hotkey.set()

    def run(self):
        import tkinter as tk
        from .ui import StatusBar, TokenCounter
        root = tk.Tk()
        root.withdraw()
        ui = self.cfg["ui"]
        if ui.get("status_bar", True):
            self.bar = StatusBar(root, ui.get("bar_offset_x", 0))
            self.bar.on_mic = self.toggle_mute
        if ui.get("token_counter", True):
            self.counter = TokenCounter(root)
        threading.Thread(target=self.hotkey_thread, daemon=True).start()
        threading.Thread(target=self.run_voice, daemon=True).start()
        shown = [False]

        def tick():
            if self.bar:
                text, vis = self.status
                if vis and self.camera.mode == "video" and text.startswith(("Listening", "Working")):
                    text += "  · cam"           # the camera is recording: always visible
                self.bar.muted = self.mic.muted
                if self.mic.muted and not text.startswith(("Talking", "Working")):
                    self.bar.show("Muted")      # stays on screen while muted, even between calls
                elif vis:
                    self.bar.show(text)
                else:
                    self.bar.hide()
                # lit while speech is heard, held 0.25 s across the short gaps between words, then off
                self.bar.watching = self.in_call and not self.mic.muted and time.time() - self.loud_at < 0.25
                self.bar.tick()
            if self.counter:
                if self.in_call and not shown[0]:
                    self.counter.begin(); shown[0] = True
                elif not self.in_call and shown[0]:
                    self.counter.end(); shown[0] = False
                cost = self.brain.cost()
                if cost is not None and self.in_call and not hasattr(self, "_today0"):
                    self._today0 = self.spent_today()
                if not self.in_call and hasattr(self, "_today0"):
                    del self._today0
                self.counter.tick(self.brain.used_in, self.brain.used_out, cost,
                                  getattr(self, "_today0", 0.0) + (cost or 0.0), self.brain.cost_label())
            root.after(33, tick)
        tick()
        try:
            root.mainloop()
        finally:
            self.quit.set()


def single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "HeyEchoStandalone")
    return ctypes.windll.kernel32.GetLastError() != 183


def main():
    p = argparse.ArgumentParser(prog="heyecho")
    p.add_argument("--text")
    p.add_argument("--screen", action="store_true")
    p.add_argument("--list-models", action="store_true")
    p.add_argument("--say")
    p.add_argument("--hear", action="store_true")
    p.add_argument("--wake", action="store_true")
    p.add_argument("--ui", type=float)
    p.add_argument("--settings", action="store_true")
    a = p.parse_args()
    if a.settings:
        from .settings import main as settings_main
        settings_main(); return
    cfg = config.load()

    if a.text or a.list_models:
        from .brain import Brain
        b = Brain(cfg)
        if a.list_models:
            print("\n".join(b.list_models())); return
        imgs = []
        if a.screen:
            from .eyes import ScreenEyes
            se = ScreenEyes(cfg)
            imgs = se.turn_images()
        tools = lambda n, args: (print(f"[tool] {n} {args}") or ("done (text mode)", []))
        t = time.time()
        print(b.turn(a.text, imgs, tools))
        print(f"[{b.provider}/{b.model}] tokens in={b.used_in} out={b.used_out}  {time.time() - t:.1f}s")
        return
    if a.say:
        from .voice import make_tts
        make_tts(cfg).speak(a.say); return
    if a.hear or a.wake:
        from .voice import Ears, Mic
        ears = Ears(cfg, Mic())
        if a.wake:
            print("Say 'Hey Echo'..."); print("woke" if ears.wait_wake(lambda: False) else "stopped"); return
        print("Speak now..."); audio = ears.record_turn(lambda: False)
        t = time.time(); print(repr(ears.transcribe(audio)), f"({len(audio) / 16000:.1f}s audio, {time.time() - t:.1f}s to transcribe)")
        return
    if a.ui:
        import tkinter as tk
        from .ui import StatusBar, TokenCounter
        root = tk.Tk(); root.withdraw()
        bar, cnt = StatusBar(root, cfg["ui"].get("bar_offset_x", 0)), TokenCounter(root)
        bar.show("Listening…"); cnt.begin(); t0 = time.time()

        def tick():
            el = time.time() - t0
            bar.show(["Listening…", "Working…", "Talking…"][int(el // 3) % 3]); bar.watching = int(el) % 4 < 2
            bar.tick(); cnt.tick(int(el * 900), int(el * 120))
            root.after(33, tick) if el < a.ui else root.destroy()
        tick(); root.mainloop(); return

    if not single_instance():           # already running: the shortcut opens the settings window instead
        from .settings import main as settings_main
        settings_main(); return
    try:
        App(cfg).run()
    except Exception as e:
        log(f"fatal: {e!r}")
        raise


if __name__ == "__main__":
    main()
