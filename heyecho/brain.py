"""The brain: Claude (Anthropic API) or any OpenAI-compatible chat API (Gemini, Ollama, others).

Each turn sends your words plus images (screenshot, replay sheet, camera) and lets the model call
tools (point / highlight on screen, camera). Token usage is read from each API response.
History is saved as plain text in runtime/history.json; it carries over between calls until "new session" resets it.
"""
import base64
import json
import os
import re
import threading
import time

import requests

from . import system
from .config import RUNTIME, log

HISTORY = os.path.join(RUNTIME, "history.json")

SYSTEM = """You are Echo ("Hey Echo standalone"), a voice assistant running directly on the user's {os} computer, \
without the Claude app. Your brain right now is {brain}. Speak like a calm, \
capable butler (address the user as "sir"). Everything you write is read aloud by a text-to-speech voice, so:
- Keep it short: usually one or two spoken sentences, never more than three unless asked for detail. \
No markdown, lists, code blocks, emojis or URLs.
- Give only the final answer. Do not narrate what you are about to do.
Each turn you may get images: "screen now" (a screenshot of the user's screen), "screen changes" (frames \
since the last turn, oldest first) and camera images (only when the user turned the camera on).
You are a capable AI model: answer questions from your own knowledge, like any assistant would. \
For anything live or recent (weather, news, prices, scores, opening hours, today's date facts), search the web \
(web_search, then read_page if needed) and give the answer yourself in a sentence; never just open a browser for the \
user or say you can't look things up. Only open a page on screen if the user asks to see it. \
You can do everything Claude can do on a computer: run commands and scripts (run_command, {shell}), \
read, write and edit files, search the web, and control the mouse and keyboard; the user does not touch anything. \
Prefer run_command and the file tools when a task can be done that way; use the mouse and keyboard for apps. When they ask \
you to do something on the computer, do it yourself, step by step: click, type_text, press_keys, scroll, open. \
Each of these returns a fresh screenshot ("screen after"); check it, then take the next step, until the task is done. \
Use coordinates from the latest screen image. To start an app, use open (or press win, type its name, press enter). \
Before anything that cannot be undone or that others will see (sending a message or email, posting, deleting, \
buying or paying, submitting a form, closing unsaved work), stop and ask the user to confirm in one short sentence; \
do it only after they say yes in their next turn. Never type passwords, card numbers or codes; ask the user to do that. \
When done, say in one short sentence what you did. \
When you explain where something is on screen, call point (or highlight for a block of text) with \
pixel coordinates in the "screen now" image; the user sees a pointer there.
Camera: never claim you can see through the camera unless a camera image is attached. If the user wants you \
to look through the camera, call ask_camera; it asks them "Photo or video?" and does what they answer. \
Never read out passwords, codes, keys or other secrets you notice on screen."""

TOOLS = [
    {"name": "point", "description": "Show a pointer with a short label at a spot on the user's screen.",
     "parameters": {"type": "object", "properties": {"x": {"type": "number", "description": "x in the latest screen image"}, "y": {"type": "number", "description": "y in the latest screen image"},
         "label": {"type": "string", "description": "1-4 word label"}},
         "required": ["x", "y", "label"]}},
    {"name": "highlight", "description": "Marker-highlight a rectangle (a line or block of text) on the user's screen.",
     "parameters": {"type": "object", "properties": {
         "x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"},
         "label": {"type": "string"}}, "required": ["x", "y", "w", "h"]}},
    {"name": "click", "description": "Click on the user's screen. You get a fresh screenshot back.",
     "parameters": {"type": "object", "properties": {"x": {"type": "number", "description": "x in the latest screen image"}, "y": {"type": "number", "description": "y in the latest screen image"},
         "button": {"type": "string", "enum": ["left", "right", "middle"]},
         "double": {"type": "boolean", "description": "double-click"}}, "required": ["x", "y"]}},
    {"name": "type_text", "description": "Type text into whatever has keyboard focus. Click the field first. "
                                         "You get a fresh screenshot back.",
     "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "press_keys", "description": "Press keys or shortcuts, e.g. 'enter', 'ctrl+s', 'alt+tab', 'win+r', "
                                          "'ctrl+shift+esc', or several: 'tab, tab, enter'. You get a fresh screenshot back.",
     "parameters": {"type": "object", "properties": {"keys": {"type": "string"}}, "required": ["keys"]}},
    {"name": "scroll", "description": "Scroll at a spot: positive amount = up, negative = down (wheel notches, e.g. -5).",
     "parameters": {"type": "object", "properties": {"x": {"type": "number", "description": "x in the latest screen image"}, "y": {"type": "number", "description": "y in the latest screen image"},
         "amount": {"type": "number"}}, "required": ["x", "y", "amount"]}},
    {"name": "open", "description": "Open a file, folder, web page or app, like double-clicking it. Give a full path, "
                                    "a name in the folder the front File Explorer window shows, an https:// URL, or an app "
                                    "name such as " + ("notepad, calc, chrome, msedge, explorer, ms-settings:." if system.IS_WIN
                                                     else "firefox, gedit, nautilus, gnome-terminal, spotify."),
     "parameters": {"type": "object", "properties": {
         "target": {"type": "string", "description": "path, file name, or https:// URL"}}, "required": ["target"]}},
    {"name": "run_command", "description": f"Run a {system.SHELL_NAME} command on the user's {system.NAME} computer (scripts, programs, "
                                           "git, python, file operations, system info...). Returns the output and exit code.",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"},
         "timeout": {"type": "number", "description": "seconds, default 120"},
         "cwd": {"type": "string", "description": "working folder (default: the user's home folder)"}},
         "required": ["command"]}},
    {"name": "read_file", "description": "Read a text file (numbered lines).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "offset": {"type": "number"},
                                                     "limit": {"type": "number"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Create or overwrite a text file.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Replace one exact piece of text in a file (it must appear once).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old": {"type": "string"},
                                                     "new": {"type": "string"}}, "required": ["path", "old", "new"]}},
    {"name": "web_search", "description": "Search the web for live or recent information. Returns titles, links and snippets.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "read_page", "description": "Read the text of a web page (e.g. a link from web_search).",
     "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
    {"name": "ask_camera", "description": "Ask the user 'Photo or video?' and turn on the webcam the way they answer. "
                                          "Returns the photo, or starts video mode (a frame sheet each turn).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "camera_off", "description": "Turn the webcam off.", "parameters": {"type": "object", "properties": {}}},
]

# For local models that do not support tool calls: they write one line like  ACTION {"tool":"point","x":1,"y":2,"label":"Save"}
TEXT_TOOLS = ("\nIf you want to use a tool, write one line per call, exactly: ACTION {\"tool\": \"<name>\", ...arguments} "
              "using the tools run_command(command,timeout,cwd), read_file(path), write_file(path,content), edit_file(path,old,new), \
web_search(query), read_page(url), click(x,y,button,double), type_text(text), press_keys(keys), scroll(x,y,amount), point(x,y,label), \
highlight(x,y,w,h,label), open(target), ask_camera(), camera_off(). "
              "Put your spoken answer on the other lines.")
ACTION_RE = re.compile(r"^\s*ACTION\s*(\{.*\})\s*$", re.M)


class Cancelled(Exception):
    """The user spoke while Echo was working: drop this turn."""


class BusyError(RuntimeError):
    """The service is busy or rate-limited (HTTP 429/5xx): retry after a pause."""


# Dollars per million tokens: (input, output, cached input read). Override or add models in config.toml [prices].
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10), "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-sonnet-5": (2.00, 10.00, 0.20), "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50), "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    "claude-haiku-4-5": (1.00, 5.00, 0.10),
}


def b64(jpeg):
    return base64.b64encode(jpeg).decode()


class Brain:
    def __init__(self, cfg):
        b = cfg["brain"]
        self.provider = b["provider"]
        self.sub = b.get(self.provider, {})
        self.model = self.sub.get("model")
        self.max_tokens = int(b.get("max_tokens", 600))
        self.keep = int(b.get("history_turns", 20))
        self.max_steps = int(b.get("max_steps", 20))     # tool rounds per turn (each click/keypress is one)
        self.used_in = self.used_out = 0          # tokens this call (reset by the app per call)
        self.used_cached = 0                       # of used_in: read from the prompt cache (much cheaper)
        self.used_cache_write = 0                  # of used_in: written to the cache (1.25x input price)
        self.searches = 0                          # Claude web searches this call ($10 per 1,000)
        p = (cfg.get("prices") or {}).get(self.model)
        self.price = tuple(p) if p else PRICES.get(self.model)   # None = unknown price
        self.history = []
        self.text_tools = False
        self.no_images = False             # set when the model turns out to be text-only
        self._tl = threading.local()     # each turn runs in its own thread with its own cancel flag
        names = {"anthropic": "Claude (Anthropic API)", "gemini": "Google Gemini",
                 "ollama": "a local model on this laptop, through Ollama", "openai": "an OpenAI-compatible service"}
        self.system = SYSTEM.replace("{os}", system.NAME).replace("{shell}", system.SHELL_NAME).replace("{brain}", f"{names.get(self.provider, self.provider)}, model {self.model}")
        if self.provider == "anthropic":
            import anthropic
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise RuntimeError("ANTHROPIC_API_KEY is not set (put it in .env).")
            self.client = anthropic.Anthropic()
        else:
            defaults = {"ollama": "http://localhost:11434/v1",
                        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai"}
            self.base = (self.sub.get("base_url") or defaults.get(self.provider, "")).rstrip("/")
            key_env = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}.get(self.provider)
            self.key = os.environ.get(key_env, "") if key_env else "ollama"
            if key_env and not self.key:
                raise RuntimeError(f"{key_env} is not set (put it in .env).")
            if not self.base or not self.model:
                raise RuntimeError(f"Set base_url and model under [brain.{self.provider}] in config.toml.")

    def normalized_coords(self):
        """Qwen-VL models answer positions on a 0-1000 grid. config: [brain.<provider>] coords = "pixels" | "grid1000"."""
        mode = self.sub.get("coords", "auto")
        if mode == "auto":
            return self.provider in ("ollama", "openai") and "qwen" in (self.model or "").lower()
        return mode == "grid1000"

    # ---------- history ----------
    def load(self):
        try:
            self.history = json.load(open(HISTORY, encoding="utf-8"))
        except (OSError, ValueError):
            self.history = []

    def reset(self):
        if os.path.exists(HISTORY):    # keep the old chat, out of the way
            os.replace(HISTORY, os.path.join(RUNTIME, time.strftime("history-%Y%m%d-%H%M%S.json")))
        self.history = []

    def save(self):
        json.dump(self.history[-200:], open(HISTORY, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

    def recent(self):
        h = self.history[-self.keep:]
        while h and h[0]["role"] != "user":
            h = h[1:]
        return h

    # ---------- one turn ----------
    def turn(self, text, images, execute, cancelled=lambda: False):
        """text: the user's words. images: [(label, jpeg_bytes)]. execute(name, args) -> (result_text, [(label, jpeg)]).
        cancelled(): when it turns true (the user spoke again), the turn stops before its next step, nothing is
        saved and None is returned. Returns the final spoken answer."""
        self._tl.cancelled = cancelled

        def guarded(name, args):
            if cancelled():
                raise Cancelled()
            return execute(name, args)
        try:
            if self.provider == "anthropic":
                answer = self._turn_anthropic(text, images, guarded)
            else:
                answer = self._turn_openai(text, images, guarded)
        except Cancelled:
            log("Turn cancelled: the user spoke again.")
            return None
        if cancelled():
            log("Turn finished after the user spoke again: answer dropped.")
            return None
        self.history += [{"role": "user", "text": text}, {"role": "assistant", "text": answer}]
        self.save()
        return answer

    def _turn_anthropic(self, text, images, execute):
        tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                 for t in TOOLS if t["name"] not in ("web_search", "read_page")]
        tools += [{"type": "web_search_20260318", "name": "web_search", "max_uses": 3},   # Anthropic's live web search
                  {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 2}]
        msgs = [{"role": m["role"], "content": m["text"]} for m in self.recent()]
        content = []
        for label, jpg in images:
            content += [{"type": "text", "text": label},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(jpg)}}]
        content.append({"type": "text", "text": text})
        msgs.append({"role": "user", "content": content})
        for _ in range(self.max_steps):
            if getattr(self._tl, "cancelled", lambda: False)():
                raise Cancelled()
            r = self._retry(lambda: self.client.messages.create(
                model=self.model, max_tokens=self.max_tokens, system=self.system, messages=msgs, tools=tools,
                cache_control={"type": "ephemeral"}))   # Claude remembers what it already saw: repeats cost ~10%
            u = r.usage
            self.used_in += (u.input_tokens or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0) \
                + (getattr(u, "cache_creation_input_tokens", 0) or 0)
            self.used_cached += getattr(u, "cache_read_input_tokens", 0) or 0
            self.used_cache_write += getattr(u, "cache_creation_input_tokens", 0) or 0
            stu = getattr(u, "server_tool_use", None)
            self.searches += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0   # $0.01 each
            self.used_out += u.output_tokens or 0
            calls = [c for c in r.content if c.type == "tool_use"]
            said = "".join(c.text for c in r.content if c.type == "text").strip()
            if r.stop_reason == "pause_turn":       # a long server-side search: send it back to continue
                msgs.append({"role": "assistant", "content": r.content})
                continue
            if r.stop_reason != "tool_use" or not calls:
                return said
            msgs.append({"role": "assistant", "content": r.content})
            results = []
            for c in calls:
                out, imgs = execute(c.name, c.input or {})
                block = [{"type": "text", "text": out}]
                for label, jpg in imgs:
                    block += [{"type": "text", "text": label},
                              {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(jpg)}}]
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": block})
            msgs.append({"role": "user", "content": results})
        return said

    def _retry(self, call, tries=4):
        """Network hiccups (Wi-Fi dropping, waking from sleep): wait, rebuild the connection, try again."""
        for i in range(tries):
            try:
                return call()
            except Exception as e:
                name = type(e).__name__
                net = any(w in name for w in ("Connection", "Timeout", "Overloaded", "RateLimit", "InternalServer")) \
                    or isinstance(e, (requests.ConnectionError, requests.Timeout, BusyError))
                if not net or i == tries - 1:
                    raise
                log(f"brain: {name}, retrying ({i + 1}/{tries - 1})")
                time.sleep((2, 4, 8)[min(i, 2)])
                if self.provider == "anthropic":
                    import anthropic
                    self.client = anthropic.Anthropic()

    def _post(self, body):
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        def call():
            resp = requests.post(self.base + "/chat/completions", json=body, headers=headers, timeout=300)
            if resp.status_code in (429, 500, 502, 503, 504):     # busy / rate limited: worth another try
                raise BusyError(f"{self.provider} HTTP {resp.status_code}: {resp.text[:200]}")
            return resp
        r = self._retry(call)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.provider} HTTP {r.status_code}: {r.text[:400]}")
        return r.json()

    def _turn_openai(self, text, images, execute):
        system = self.system + (TEXT_TOOLS if self.text_tools else "")
        msgs = [{"role": "system", "content": system}]
        msgs += [{"role": m["role"], "content": m["text"]} for m in self.recent()]
        msgs.append(self._user_msg(text, images))
        tools = [{"type": "function", "function": t} for t in TOOLS]
        said = ""
        for _ in range(self.max_steps):
            if getattr(self._tl, "cancelled", lambda: False)():
                raise Cancelled()
            body = {"model": self.model, "messages": msgs, "max_tokens": self.max_tokens}
            if self.provider == "gemini":
                body["reasoning_effort"] = self.sub.get("reasoning_effort", "low")   # quicker spoken replies
            if not self.text_tools:
                body["tools"] = tools
            try:
                data = self._post(body)
            except RuntimeError as e:
                err = str(e).lower()
                if not self.no_images and "image" in err and any(w in err for w in ("support", "input", "vision", "modalit")):
                    # a text-only model: carry on without pictures instead of failing every turn
                    log(f"{self.model} can't take images; Echo works without screen/camera pictures with it.")
                    self.no_images = True
                    msgs = [self._strip_images(m) for m in msgs]
                    body["messages"] = msgs
                    continue
                if self.provider == "ollama" and "context size" in err and self.ollama_bigger_context():
                    body["model"] = self.model
                    continue
                if not self.text_tools and "tool" in str(e).lower() and "support" in str(e).lower():
                    log(f"{self.model} has no tool calls; using text actions instead.")
                    self.text_tools = True
                    msgs[0]["content"] = self.system + TEXT_TOOLS
                    continue
                raise
            u = data.get("usage") or {}
            self.used_in += int(u.get("prompt_tokens") or 0)
            self.used_out += int(u.get("completion_tokens") or 0)
            m = data["choices"][0]["message"]
            said = (m.get("content") or "").strip()
            calls = m.get("tool_calls") or []
            if self.text_tools:
                acts = ACTION_RE.findall(said)
                said = ACTION_RE.sub("", said).strip()
                extra = []
                for a in acts:
                    try:
                        args = json.loads(a)
                        out, imgs = execute(args.pop("tool", ""), args)
                        extra += imgs
                    except ValueError:
                        pass
                if extra:   # a photo came back: let the model look at it
                    msgs += [{"role": "assistant", "content": said or "(camera on)"}, self._user_msg("(camera photo)", extra)]
                    continue
                return said
            if not calls:
                return said
            msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
            extra = []
            for c in calls:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                out, imgs = execute(c["function"]["name"], args)
                extra += imgs
                msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": out})
            if extra:   # tool messages cannot carry images in this API: send them as a user message
                msgs.append(self._user_msg("(images from the tool above)", extra))
        return said

    def _strip_images(self, m):
        """The same message with its pictures replaced by a short note (for text-only models)."""
        if not isinstance(m.get("content"), list):
            return m
        texts = [c["text"] for c in m["content"] if c.get("type") == "text"]
        had = any(c.get("type") == "image_url" for c in m["content"])
        note = "\n(No screenshot or camera picture: the current model reads text only.)" if had else ""
        return {**m, "content": "\n".join(texts) + note}

    def _user_msg(self, text, images):
        if images and self.no_images:
            return {"role": "user", "content": text + "\n(No screenshot or camera picture: the current model reads text only.)"}
        if not images:
            return {"role": "user", "content": text}
        content = []
        for label, jpg in images:
            content += [{"type": "text", "text": label},
                        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64(jpg)}}]
        content.append({"type": "text", "text": text})
        return {"role": "user", "content": content}

    def cost(self, used_in=None, used_out=None, cached=None):
        """Dollars for this call so far, or None if the model's price is unknown. Local/free brains cost 0."""
        if self.provider == "ollama":
            return 0.0
        if not self.price:
            return 0.0 if self.provider == "gemini" else None     # Gemini key on the free tier
        pin, pout, pcache = (list(self.price) + [None])[:3]
        pcache = pin if pcache is None else pcache
        i = self.used_in if used_in is None else used_in
        o = self.used_out if used_out is None else used_out
        c = self.used_cached if cached is None else cached
        wr = self.used_cache_write if cached is None else 0
        fees = self.searches * 0.01 if self.provider == "anthropic" and used_in is None else 0.0
        return ((i - c - wr) * pin + wr * pin * 1.25 + c * pcache + o * pout) / 1e6 + fees

    def cost_label(self):
        if self.provider == "ollama":
            return "free (local)"
        if not self.price and self.provider == "gemini":
            return "free tier"
        return None

    def ollama_bigger_context(self):
        """Ollama's default memory (about 4,000 tokens) is too small for a turn with tools and a screenshot.
        Make '<model>-echo' with a bigger memory (no download: same model file) and use it from now on."""
        if self.model.endswith("-echo"):
            return False
        ctx = int(self.sub.get("num_ctx", 16384))
        name = f"{self.model}-echo"
        root = self.base[:-3] if self.base.endswith("/v1") else self.base
        try:
            r = requests.post(root + "/api/create", json={"model": name, "from": self.model,
                                                          "parameters": {"num_ctx": ctx}, "stream": False}, timeout=120)
            if r.ok:
                log(f"Ollama: made {name} with a {ctx}-token memory; using it from now on.")
                self.model = name
                return True
            log(f"Ollama: could not make {name}: {r.text[:200]}")
        except requests.RequestException as e:
            log(f"Ollama: could not make {name}: {e!r}")
        return False

    def ping(self):
        """One tiny request, no history, no images. Returns the reply text."""
        if self.provider == "anthropic":
            r = self.client.messages.create(model=self.model, max_tokens=20,
                                            messages=[{"role": "user", "content": "Reply with just: OK"}])
            return " ".join(c.text for c in r.content if c.type == "text").strip()
        data = self._post({"model": self.model, "max_tokens": 200,
                           "messages": [{"role": "user", "content": "Reply with just: OK"}]})
        return (data["choices"][0]["message"].get("content") or "").strip()

    def list_models(self):
        if self.provider == "anthropic":
            return [m.id for m in self.client.models.list()]
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        r = requests.get(self.base + "/models", headers=headers, timeout=30)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
