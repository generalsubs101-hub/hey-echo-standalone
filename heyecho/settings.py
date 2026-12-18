"""Settings window: paste API keys, pick the brain and the voice, test, save.

    python -m heyecho --settings

Keys are saved to .env (git-ignored, stays on this computer); the chosen brain, models and voice go to
config.toml. A running Hey Echo picks up the changes before its next call.
"""
import ctypes
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk

import requests

from . import config, system
from .config import ROOT

ENV = os.path.join(ROOT, ".env")
TOML = os.path.join(ROOT, "config.toml")

BG, CARD, ON, LINE = "#1f1e1d", "#2a2927", "#33302b", "#3d3a36"
TXT, DIM, ORANGE = "#f5f4ee", "#9c988e", "#d97757"
PILLS = {"Running": ("#1f3d2b", "#7fd39a"), "Active": ("#1f3d2b", "#7fd39a"), "Ready": ("#3a3936", "#c9c5bb"),
         "No key": ("#3f3420", "#e8b860"), "No model": ("#3f3420", "#e8b860"),
         "Offline": ("#43221f", "#f0907f"), "Not set": ("#43221f", "#f0907f"), "Testing…": ("#2b3346", "#9cb8f0"),
         "Failed": ("#43221f", "#f0907f")}

BRAINS = [  # id, title, key env var, has base url, key hint
    ("anthropic", "Claude (Anthropic API)", "ANTHROPIC_API_KEY", False, "console.anthropic.com → API keys"),
    ("gemini", "Google Gemini", "GEMINI_API_KEY", False, "Free key at aistudio.google.com/apikey"),
    ("ollama", "Ollama (local, offline)", None, True, "No key needed · free · runs on this laptop"),
    ("openai", "Other OpenAI-compatible", "OPENAI_API_KEY", True, "Any server with /v1/chat/completions"),
]
KOKORO_VOICES = ["butler_ai", "bm_george", "bm_lewis", "bm_fable", "bm_daniel", "bf_emma", "bf_isabella", "bf_alice", "bf_lily",
                 "am_michael", "am_adam", "am_eric", "am_liam", "am_onyx", "am_echo", "am_fenrir", "am_puck",
                 "af_heart", "af_bella", "af_nicole", "af_sarah", "af_sky", "af_nova", "af_river", "af_jessica"]
EDGE_VOICES = ["en-GB-RyanNeural", "en-GB-ThomasNeural", "en-GB-SoniaNeural", "en-GB-LibbyNeural",
               "en-US-AndrewNeural", "en-US-BrianNeural", "en-US-GuyNeural", "en-US-ChristopherNeural",
               "en-US-AvaNeural", "en-US-EmmaNeural", "en-US-JennyNeural", "en-US-AriaNeural",
               "en-AU-WilliamNeural", "en-AU-NatashaNeural", "en-IE-ConnorNeural", "en-IN-PrabhatNeural"]
ACCENT = {"b": "British", "a": "American"}


def kokoro_label(v):
    if v == "butler_ai":
        return "★ JARVIS · AI butler voice"
    return f"{v[3:].title()} ({ACCENT[v[0]]} {'male' if v[1] == 'm' else 'female'})"


def edge_label(v):
    parts = v.split("-")
    return f"{parts[2].replace('Neural', '')} ({parts[0]}-{parts[1]})"


ENGINES = [("kokoro", "Kokoro · natural, offline, free"), ("edge", "Edge neural · natural, online, free"),
           ("sapi", ("Windows voice" if system.IS_WIN else "eSpeak voice") + " · robotic, always works")]
PREVIEW = "Good afternoon, sir. This is how I will sound."


# ---------- file editing that keeps comments and other lines ----------
def set_env(key, value):
    lines = open(ENV, encoding="utf-8").read().splitlines() if os.path.exists(ENV) else []
    for i, l in enumerate(lines):
        if re.match(rf"\s*{re.escape(key)}\s*=", l):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    open(ENV, "w", encoding="utf-8").write("\n".join(lines) + "\n")


def read_env():
    out = {}
    if os.path.exists(ENV):
        for l in open(ENV, encoding="utf-8"):
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def set_toml(text, section, key, value):
    """Sets key = "value" inside [section], keeping the line's comment; adds it if missing."""
    val = f'"{value}"' if isinstance(value, str) else str(value)
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if l.strip() == f"[{section}]"), None)
    if start is None:
        return text.rstrip("\n") + f"\n\n[{section}]\n{key} = {val}\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    for i in range(start + 1, end):
        m = re.match(rf"(\s*{re.escape(key)}\s*=\s*)(\"[^\"]*\"|[^#\s]+)(\s*)(#.*)?$", lines[i])
        if m:
            new = m.group(1) + val
            if m.group(4):     # keep the comment in its column
                col = len(m.group(1)) + len(m.group(2)) + len(m.group(3))
                new += " " * max(1, col - len(new)) + m.group(4)
            lines[i] = new
            return "\n".join(lines)
    lines.insert(start + 1, f"{key} = {val}")
    return "\n".join(lines)


def app_running():
    return system.app_running(ROOT)


def sapi_voices():
    if not system.IS_WIN:                      # Linux system voice: eSpeak NG
        return ["en-gb", "en-us", "en-gb-scotland", "en-029", "en-gb-x-rp"]
    try:
        import win32com.client
        return [t.GetDescription() for t in win32com.client.Dispatch("SAPI.SpVoice").GetVoices()]
    except Exception:
        return ["Microsoft David Desktop"]


# ---------- window ----------
class Settings:
    def __init__(self):
        self.cfg = config.load()
        self.env = read_env()
        self.root = tk.Tk()
        self.root.title("Hey Echo settings")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TXT, arrowcolor=TXT,
                     bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, selectbackground=CARD, selectforeground=TXT)
        st.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", TXT)])
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", TXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ORANGE)
        self.f = ("Segoe UI", 10)
        self.fb = ("Segoe UI Semibold", 10)
        self.active = tk.StringVar(value=self.cfg["brain"]["provider"])
        self.show = False
        self.rows = {}
        self.results = {}       # brain id -> (ok, text)
        pad = dict(padx=16)

        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", pady=(14, 8), **pad)
        self.dot = tk.Label(head, text="●", bg=BG, fg="#7fd39a", font=self.f)
        self.dot.pack(side="left")
        self.headline = tk.Label(head, bg=BG, fg=TXT, font=self.f)
        self.headline.pack(side="left", padx=6)
        self.count = tk.Label(head, bg=BG, fg=DIM, font=self.f)
        self.count.pack(side="right")

        tk.Label(self.root, text="Brain", bg=BG, fg=DIM, font=self.fb, anchor="w").pack(fill="x", **pad)
        for bid, title, keyvar, has_url, hint in BRAINS:
            self.rows[bid] = self.brain_row(bid, title, keyvar, has_url, hint)

        tk.Label(self.root, text="Voice", bg=BG, fg=DIM, font=self.fb, anchor="w").pack(fill="x", pady=(12, 0), **pad)
        self.voice_row()

        tk.Label(self.root, text="Wake word", bg=BG, fg=DIM, font=self.fb, anchor="w").pack(fill="x", pady=(12, 0), **pad)
        self.wake_row()

        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", pady=14, **pad)
        self.btn(foot, "Show keys", self.toggle_keys).pack(side="left")
        self.btn(foot, "Test all", self.test_all).pack(side="left", padx=8)
        self.btn(foot, "Save", self.save, primary=True).pack(side="right")
        self.btn(foot, "Close", self.root.destroy).pack(side="right", padx=8)
        self.msg = tk.Label(self.root, bg=BG, fg=DIM, font=("Segoe UI", 9), anchor="w")
        self.msg.pack(fill="x", padx=16, pady=(0, 10))
        self.refresh()
        # Background work never touches the window directly (Tk allows that only from its own thread):
        # it puts updates on this queue, and the window applies them.
        self.ui_q = queue.Queue()
        self.root.after(100, self.drain)
        url, model = self.rows["ollama"]["url"].get(), self.rows["ollama"]["model"].get()
        threading.Thread(target=self.check_ollama, args=(url, model), daemon=True).start()

    def drain(self):
        while not self.ui_q.empty():
            try:
                self.ui_q.get_nowait()()
            except Exception:
                pass
        self.root.after(100, self.drain)

    # ----- widgets -----
    def btn(self, parent, text, cmd, primary=False):
        return tk.Button(parent, text=text, command=cmd, font=self.f, relief="flat", cursor="hand2", padx=12, pady=3,
                         bg=ORANGE if primary else CARD, fg="#1f1e1d" if primary else TXT,
                         activebackground="#e8916f" if primary else LINE, activeforeground=TXT, bd=0)

    def entry(self, parent, value, width, secret=False, hint=""):
        e = tk.Entry(parent, font=self.f, width=width, bg=CARD, fg=TXT, insertbackground=TXT, relief="flat",
                     highlightthickness=1, highlightbackground=LINE, highlightcolor=ORANGE,
                     show="•" if secret else "")
        e.insert(0, value or "")
        if hint:   # grey placeholder text drawn over the empty box
            ph = tk.Label(parent, text=hint, bg=CARD, fg="#6f6b63", font=self.f, cursor="xterm")
            ph.bind("<Button-1>", lambda ev: e.focus_set())

            def upd(ev=None):
                if e.get():
                    ph.place_forget()
                else:
                    ph.place(in_=e, x=4, rely=0.5, anchor="w")
            e.bind("<KeyRelease>", upd, add="+")
            e.bind("<FocusOut>", upd, add="+")
            e.after(50, upd)
        return e

    def brain_row(self, bid, title, keyvar, has_url, hint):
        sub = self.cfg["brain"].get(bid, {})
        fr = tk.Frame(self.root, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        fr.pack(fill="x", padx=16, pady=4)
        top = tk.Frame(fr, bg=CARD)
        top.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(top, text=title, bg=CARD, fg=TXT, font=self.fb).pack(side="left")
        pill = tk.Label(top, font=("Segoe UI", 9), padx=10)
        pill.pack(side="right")
        mid = tk.Frame(fr, bg=CARD)
        mid.pack(fill="x", padx=10)
        row = {"frame": fr, "top": top, "mid": mid, "pill": pill, "keyvar": keyvar}
        if keyvar:
            row["key"] = self.entry(mid, self.env.get(keyvar, ""), 34, secret=True,
                                    hint={"anthropic": "sk-ant-…", "gemini": "AIza…"}.get(bid, "API key"))
            row["key"].pack(side="left", padx=(0, 6))
        if has_url:
            default = "http://localhost:11434/v1" if bid == "ollama" else ""
            row["url"] = self.entry(mid, sub.get("base_url", default), 26 if keyvar else 34, hint="https://…/v1")
            row["url"].pack(side="left", padx=(0, 6))
        row["model"] = self.entry(mid, sub.get("model", ""), 22, hint="model name")
        row["model"].pack(side="left", padx=(0, 6))
        use = self.btn(mid, "Use", lambda b=bid: self.use(b))
        use.pack(side="right")
        row["use"] = use
        row["hint"] = tk.Label(fr, text=hint, bg=CARD, fg=DIM, font=("Segoe UI", 9), anchor="w")
        row["hint"].pack(fill="x", padx=10, pady=(4, 8))
        for w in ("key", "url", "model"):
            if w in row:
                row[w].bind("<KeyRelease>", lambda e: self.refresh(), add="+")
        return row

    def voice_row(self):
        v = self.cfg["voice"]
        fr = tk.Frame(self.root, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        fr.pack(fill="x", padx=16, pady=4)
        mid = tk.Frame(fr, bg=CARD)
        mid.pack(fill="x", padx=10, pady=10)
        names = [n for _, n in ENGINES]
        cur = v.get("tts", "kokoro")
        self.engine = ttk.Combobox(mid, values=names, state="readonly", width=34, font=self.f)
        self.engine.set(dict(ENGINES).get(cur, names[0]))
        self.engine.pack(side="left", padx=(0, 6))
        self.voice = ttk.Combobox(mid, state="readonly", width=28, font=self.f, height=30)   # whole list, no scrolling
        self.voice.pack(side="left", padx=(0, 6))
        self.btn(mid, "▶ Preview", self.preview).pack(side="right")
        self.saved_voice = {"kokoro": v.get("kokoro_voice", "bm_george"), "edge": v.get("edge_voice", "en-GB-RyanNeural"),
                            "sapi": v.get("sapi_voice", "David")}
        self.engine.bind("<<ComboboxSelected>>", lambda e: self.fill_voices())
        self.voice.bind("<<ComboboxSelected>>", lambda e: self.saved_voice.__setitem__(self.engine_id(), self.voice_id()))
        self.fill_voices()

    def wake_row(self):
        fr = tk.Frame(self.root, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        fr.pack(fill="x", padx=16, pady=4)
        mid = tk.Frame(fr, bg=CARD)
        mid.pack(fill="x", padx=10, pady=(10, 4))
        self.wake = self.entry(mid, self.cfg["voice"].get("wake_phrase", "hey echo"), 34, hint="hey echo")
        self.wake.pack(side="left", padx=(0, 6))
        tk.Label(mid, text="say it to start a call  ·  Ctrl+Alt+C also works", bg=CARD, fg=DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=6)
        self.wake_hint = tk.Label(fr, text="Two words work best, e.g. hey jarvis, okay computer, hello friday.",
                                  bg=CARD, fg=DIM, font=("Segoe UI", 9), anchor="w")
        self.wake_hint.pack(fill="x", padx=10, pady=(0, 8))

    def check_wake(self, phrase):
        """Returns an error text, or '' if the offline wake model knows every word."""
        from .voice import VOSK_MODEL, clean_phrase, unknown_words
        from vosk import Model, SetLogLevel
        p = clean_phrase(phrase)
        if not p:
            return "Type a wake word first."
        if len(p.split()) > 4:
            return "Keep the wake word short: one to four words."
        if not hasattr(self, "_vosk"):
            SetLogLevel(-1)
            self._vosk = Model(VOSK_MODEL)
        bad = unknown_words(self._vosk, p)
        if bad:
            return f"Not in the wake word dictionary: {', '.join(bad)}. Try a common English word."
        return ""

    def engine_id(self):
        return next(k for k, n in ENGINES if n == self.engine.get())

    def fill_voices(self):
        eid = self.engine_id()
        ids = {"kokoro": KOKORO_VOICES, "edge": EDGE_VOICES, "sapi": sapi_voices()}[eid]
        label = {"kokoro": kokoro_label, "edge": edge_label, "sapi": lambda v: v.replace("Microsoft ", "")}[eid]
        self.voice_ids = {label(v): v for v in ids}
        self.voice["values"] = list(self.voice_ids)
        want = self.saved_voice[eid].lower()
        self.voice.set(next((l for l, v in self.voice_ids.items() if want in v.lower()), list(self.voice_ids)[0]))

    def voice_id(self):
        return self.voice_ids.get(self.voice.get(), self.voice.get())

    # ----- status -----
    def status(self, bid):
        row = self.rows[bid]
        if bid in self.results and self.results[bid][0] is None:
            return "Testing…"
        if bid == self.active.get():
            if bid in self.results and not self.results[bid][0]:
                return "Failed"
            if bid == "ollama" and getattr(self, "ollama_state", "Ready") != "Ready":
                return self.ollama_state
            return "Running" if app_running() else "Active"
        if bid in self.results and not self.results[bid][0]:
            return "Failed"
        if bid == "ollama":
            return getattr(self, "ollama_state", "Ready")
        if bid == "openai" and not (row["url"].get().strip() and row["model"].get().strip()):
            return "Not set"
        return "Ready" if row["key"].get().strip() else "No key"

    def refresh(self):
        ready = 0
        for bid, title, *_ in BRAINS:
            row = self.rows[bid]
            s = self.status(bid)
            bg, fg = PILLS[s]
            row["pill"].configure(text=s, bg=bg, fg=fg)
            on = bid == self.active.get()
            color = ON if on else CARD
            for w in (row["frame"], row["top"], row["mid"], row["hint"]):
                w.configure(bg=color)
            row["frame"].configure(highlightbackground=ORANGE if on else LINE)
            for w in row["top"].winfo_children():
                if w is not row["pill"]:
                    w.configure(bg=color)
            row["use"].configure(text="In use" if on else "Use")
            if s in ("Running", "Active", "Ready"):
                ready += 1
        a = self.active.get()
        title = dict((b[0], b[1]) for b in BRAINS)[a].split(" (")[0]
        model = self.rows[a]["model"].get().strip()
        verb = "Running on" if app_running() else "Will run on"
        self.headline.configure(text=f"{verb} {title} · {model}")
        self.dot.configure(fg="#7fd39a" if app_running() else DIM)
        self.count.configure(text=f"{ready} brain{'s' if ready != 1 else ''} ready")

    def check_ollama(self, url, model):
        url = url.strip().rstrip("/")
        base = url[:-3] if url.endswith("/v1") else url
        try:
            tags = requests.get(base + "/api/tags", timeout=3).json().get("models", [])
            names = {m["name"] for m in tags} | {m["name"].split(":")[0] for m in tags}
            model = model.strip()
            self.ollama_state = "Ready" if model in names else "No model"
            hint = "Model downloaded · free · runs on this laptop" if model in names else \
                f"Ollama is on, but the model is missing: run  ollama pull {model}"
        except requests.RequestException:
            self.ollama_state = "Offline"
            hint = "Ollama is not running. Install it from ollama.com, then start it."
        self.ui_q.put(lambda: (self.rows["ollama"]["hint"].configure(text=hint), self.refresh()))

    # ----- actions -----
    def use(self, bid):
        self.active.set(bid)
        self.refresh()

    def toggle_keys(self):
        self.show = not self.show
        for row in self.rows.values():
            if "key" in row:
                row["key"].configure(show="" if self.show else "•")

    def brain_cfg(self, bid):
        row = self.rows[bid]
        cfg = {"brain": {"provider": bid, "max_tokens": 200, bid: {"model": row["model"].get().strip()}}}
        if "url" in row:
            cfg["brain"][bid]["base_url"] = row["url"].get().strip()
        if row.get("keyvar"):
            os.environ[row["keyvar"]] = row["key"].get().strip()
        return cfg

    def test_all(self):
        todo = [b for b, *_ in BRAINS if self.status(b) not in ("No key", "Not set", "Offline", "No model")]
        if not todo:
            self.msg.configure(text="Add a key (or start Ollama) first.")
            return
        for bid in todo:
            self.results[bid] = (None, "")
        self.refresh()
        self.msg.configure(text="Testing…")
        for bid in todo:
            threading.Thread(target=self.test_one, args=(bid, self.brain_cfg(bid)), daemon=True).start()

    def test_one(self, bid, cfg):
        from .brain import Brain
        t = time.time()
        try:
            reply = Brain(cfg).ping()
            res = (True, f"Test: replied in {time.time() - t:.1f} s ({reply[:30]!r})")
        except Exception as e:
            res = (False, "Test failed: " + re.sub(r"\s+", " ", str(e))[:110])
        self.results[bid] = res

        def show():
            self.rows[bid]["hint"].configure(text=res[1], fg="#7fd39a" if res[0] else "#f0907f")
            if res[0]:
                self.results.pop(bid, None)
            self.refresh()
            self.msg.configure(text="")
        self.ui_q.put(show)

    def preview(self):
        from .voice import make_tts
        eid, name = self.engine_id(), self.voice_id()
        cfg = {"voice": {"tts": eid, "kokoro_voice": name, "edge_voice": name,
                         "sapi_voice": name.replace("Microsoft ", "").split(" ")[0]}}
        self.msg.configure(text=f"Playing {name}…")

        def run():
            try:
                make_tts(cfg).speak(PREVIEW)
                txt = ""
            except Exception as e:
                txt = f"Preview failed: {e}"
            self.ui_q.put(lambda: self.msg.configure(text=txt))
        threading.Thread(target=run, daemon=True).start()

    def save(self):
        from .voice import clean_phrase
        err = self.check_wake(self.wake.get())
        if err:
            self.wake_hint.configure(text=err, fg="#f0907f")
            self.msg.configure(text="Not saved: fix the wake word.")
            return
        self.wake_hint.configure(text=f'Wake word: "{clean_phrase(self.wake.get())}". Two words work best.', fg=DIM)
        for bid, row in self.rows.items():
            if row.get("keyvar"):
                set_env(row["keyvar"], row["key"].get().strip())
        text = open(TOML, encoding="utf-8").read()
        text = set_toml(text, "brain", "provider", self.active.get())
        for bid, row in self.rows.items():
            text = set_toml(text, f"brain.{bid}", "model", row["model"].get().strip())
            if "url" in row:
                text = set_toml(text, f"brain.{bid}", "base_url", row["url"].get().strip())
        eid = self.engine_id()
        text = set_toml(text, "voice", "tts", eid)
        voice = self.voice_id()
        key = {"kokoro": "kokoro_voice", "edge": "edge_voice", "sapi": "sapi_voice"}[eid]
        text = set_toml(text, "voice", key, voice.replace("Microsoft ", "").split(" ")[0] if eid == "sapi" else voice)
        text = set_toml(text, "voice", "wake_phrase", clean_phrase(self.wake.get()))
        open(TOML, "w", encoding="utf-8").write(text)
        self.msg.configure(text="Saved. Hey Echo uses it from the next call." if app_running() else "Saved.")
        self.refresh()


def main():
    Settings().root.mainloop()
