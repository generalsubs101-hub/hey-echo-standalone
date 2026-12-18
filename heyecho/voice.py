"""Ears and mouth: wake word (Vosk, offline), turn taking (energy VAD), speech to text
(faster-whisper, offline) and text to speech behind a small swappable interface."""
import json
import re
import shutil
import os
import threading
import time
from collections import deque

import numpy as np
try:
    import pyaudiowpatch as pyaudio          # Windows build of PyAudio
except ImportError:
    import pyaudio                           # Linux / macOS
from vosk import KaldiRecognizer, Model, SetLogLevel

from . import system
from .config import ROOT, log

RATE = 16000
VOSK_MODEL = os.path.join(ROOT, "models", "vosk-model-small-en-us-0.15")

# Everyday words in the wake grammar, so ordinary speech is not forced into the wake phrase.
FILLER = ["hey", "hi", "hello", "okay", "the", "a", "and", "i", "you", "it", "is", "what", "this", "that",
          "go", "yes", "no", "check", "call", "phone", "claude", "eco", "let", "get", "can", "do"]
GREETINGS = {"hey", "hi", "hello", "ok", "okay", "a"}


def clean_phrase(phrase):
    return " ".join("".join(c if c.isalnum() or c == "'" else " " for c in str(phrase).lower()).split())


def wake_grammar(phrase):
    """The phrase, look-alike decoys (so 'hi echo' isn't taken for 'hey echo'), its words alone, and filler."""
    words = phrase.split()
    decoys = [f"{g} {' '.join(words[1:])}" for g in ("hi", "a") if words[0] in GREETINGS and len(words) > 1]
    return json.dumps(list(dict.fromkeys([phrase] + decoys + words + FILLER + ["[unk]"])))


def unknown_words(model, phrase):
    """Words of the phrase the offline wake model does not know (they could never be heard)."""
    import vosk
    return [w for w in phrase.split() if vosk._c.vosk_model_find_word(model._handle, w.encode()) < 0]
ANSWER_GRAMMAR = json.dumps([
    "new", "new one", "new session", "fresh", "start over",
    "same", "same session", "same one", "resume", "continue", "last", "latest", "current", "old",
    "photo", "picture", "snapshot", "video", "live", "stream", "cancel", "no", "never mind",
    "the", "a", "one", "session", "please", "sir", "[unk]",
])


class Mic:
    """One shared 16 kHz mono input stream, opened on demand."""

    def __init__(self):
        SetLogLevel(-1)
        self.pa = pyaudio.PyAudio()
        self.stream = None
        self.muted = False

    def open(self):
        if not self.stream:
            self.stream = self.pa.open(format=pyaudio.paInt16, channels=1, rate=RATE, input=True, frames_per_buffer=480)
        return self.stream

    def close(self):
        if self.stream:
            self.stream.stop_stream(); self.stream.close(); self.stream = None

    def read(self, frames=480):
        """Reads the mic; if the device vanished (sleep, unplugged headset), reopens it instead of dying.
        While muted the device is released (Windows' mic-in-use light goes off) and silence is returned."""
        if self.muted:
            self.close()
            time.sleep(frames / RATE)
            return b"\0" * (frames * 2)
        try:
            return self.open().read(frames, exception_on_overflow=False)
        except OSError as e:
            log(f"Mic read failed ({e}); reopening.")
            self.stream = None
            time.sleep(1)
            try:
                self.pa.terminate()
            except Exception:
                pass
            self.pa = pyaudio.PyAudio()
            return b"\0" * (frames * 2)


class Ears:
    def __init__(self, cfg, mic):
        v = cfg["voice"]
        self.mic = mic
        self.phrase = clean_phrase(v.get("wake_phrase", "hey echo")) or "hey echo"
        self.conf = float(v.get("wake_confidence", 0.9))
        self.answer_seconds = float(v.get("answer_seconds", 6))
        self.silence_end = float(v.get("silence_end", 0.9))
        self.max_turn = float(v.get("max_turn_seconds", 30))
        self.vosk = Model(VOSK_MODEL)
        self.stt_name = v.get("stt_model", "base.en")
        # Words the speech model should expect (helps with names and technical words).
        self.hint = v.get("stt_hint", "")
        self.stt = None

    def load_stt(self):
        if self.stt is None:
            from faster_whisper import WhisperModel
            self.stt = WhisperModel(self.stt_name, device="cpu", compute_type="int8")
            log(f"Speech-to-text ready ({self.stt_name}).")
        return self.stt

    def wait_wake(self, stop):
        """Blocks until the wake phrase is heard (True) or stop() becomes true (False)."""
        grammar = wake_grammar(self.phrase)
        rec = KaldiRecognizer(self.vosk, RATE, grammar)
        rec.SetWords(True)
        recent = deque(maxlen=12)           # last 3 s of audio, for a second opinion
        dead, opened = 0, time.time()
        while not stop():
            data = self.mic.read(4000)
            if self.mic.muted:              # muted: hear nothing, and forget anything half-heard before the mute
                rec = KaldiRecognizer(self.vosk, RATE, grammar)
                rec.SetWords(True)
                recent.clear()
                continue
            recent.append(data)
            # Watchdog: after sleep the stream can deliver pure zeros forever; reopen it (and every 15 min).
            dead = dead + 1 if not any(data) and not self.mic.muted else 0
            if dead >= 20 or time.time() - opened > 900:
                log("Mic looked dead (silence after sleep?); reopening." if dead >= 20 else "Mic refreshed.")
                self.mic.close()
                dead, opened = 0, time.time()
                rec = KaldiRecognizer(self.vosk, RATE, grammar)
                rec.SetWords(True)
                continue
            if rec.AcceptWaveform(data):
                res = json.loads(rec.Result())
                words = res.get("result") or []
                text = " ".join(w["word"] for w in words)
                if self.phrase in text:
                    conf = min((w["conf"] for w in words if w["word"] in self.phrase.split()), default=0)
                    if conf >= self.conf:
                        log(f"Wake: '{text}' conf={conf:.2f}")
                        return True
                    if conf >= 0.3 and self.second_opinion(b"".join(recent)):
                        log(f"Wake: '{text}' conf={conf:.2f}, confirmed by speech-to-text")
                        return True
                    log(f"Wake ignored (low confidence {conf:.2f}): '{text}'")
        return False

    def second_opinion(self, raw):
        """Whisper re-listens to the last seconds when the wake word was heard but unsure."""
        try:
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            segs, _ = self.load_stt().transcribe(audio, language="en", beam_size=1, vad_filter=True,
                                                 initial_prompt=self.phrase.title())
            heard = clean_phrase(" ".join(s.text for s in segs))
            words = self.phrase.split()
            first = "(hey|hi|hello|a|ok|okay)" if words[0] in GREETINGS else re.escape(words[0])
            pattern = r"\b" + r"\s+".join([first] + [re.escape(w) for w in words[1:]]) + r"\b"
            ok = bool(re.search(pattern, heard))
            log(f"Wake second opinion: '{heard.strip()}' -> {'yes' if ok else 'no'}")
            return ok
        except Exception as e:
            log(f"Wake second opinion failed: {e!r}")
            return False

    def hear_choice(self, words_map, seconds=None):
        """Short spoken answer from a fixed vocabulary. words_map: {result: {words}}. None if nothing matched."""
        rec = KaldiRecognizer(self.vosk, RATE, ANSWER_GRAMMAR)
        until = time.time() + (seconds or self.answer_seconds)
        while time.time() < until:
            data = self.mic.read(4000)
            done = rec.AcceptWaveform(data)
            text = json.loads(rec.Result())["text"] if done else json.loads(rec.PartialResult())["partial"]
            heard = set(text.split())
            for result, words in words_map.items():
                if heard & words:
                    return result
        return None

    def record_turn(self, stop, on_level=None, prefix=None):
        """Waits for speech, records until a pause. Returns int16 numpy audio, or None if stop() fired.
        prefix: audio already captured when the user talked over Echo; recording just carries on from it."""
        pre = deque(maxlen=12)                # 0.36 s before speech starts
        noise = []
        frames, speaking, quiet, started = [], False, 0.0, None
        if prefix is not None and len(prefix):
            noise = [150.0] * 15
            frames, speaking, started = [prefix], True, time.time()
        while not stop():
            buf = np.frombuffer(self.mic.read(480), dtype=np.int16)
            rms = float(np.sqrt(np.mean(buf.astype(np.float32) ** 2)))
            if len(noise) < 15:
                noise.append(rms)
                continue
            floor = float(np.median(noise))
            loud = rms > max(floor * 3.0, 350)
            if on_level:
                on_level(loud)
            if not speaking:
                pre.append(buf)
                if loud:
                    speaking, started, frames = True, time.time(), list(pre)
                else:
                    noise = (noise + [rms])[-100:]   # follow the room's noise level
                continue
            frames.append(buf)
            quiet = 0.0 if loud else quiet + 0.03
            if quiet >= self.silence_end or time.time() - started > self.max_turn:
                if on_level:
                    on_level(False)
                audio = np.concatenate(frames)
                if len(audio) < RATE * 0.35:      # a click or a cough
                    speaking, frames, quiet = False, [], 0.0
                    continue
                return audio
        if on_level:
            on_level(False)
        return None

    def transcribe(self, audio):
        segs, _ = self.load_stt().transcribe(audio.astype(np.float32) / 32768.0, language="en", beam_size=1,
                                             vad_filter=True, condition_on_previous_text=False,
                                             initial_prompt=self.hint or None)
        return " ".join(s.text.strip() for s in segs).strip()


class SapiTTS:
    """Windows built-in voice (offline, free). Implements speak(text, stop) and stop()."""

    def __init__(self, cfg):
        v = cfg["voice"]
        self.want, self.rate = v.get("sapi_voice", "David"), int(v.get("sapi_rate", 1))
        self.voice = None

    def _voice(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        if self.voice is None:
            v = win32com.client.Dispatch("SAPI.SpVoice")
            for t in v.GetVoices():
                if self.want.lower() in t.GetDescription().lower():
                    v.Voice = t
            v.Rate = self.rate
            self.voice = v
        return self.voice

    def speak(self, text, stop=lambda: False, on_start=None):
        v = self._voice()
        if on_start:
            on_start()
        v.Speak(text, 1 | 2)                    # async, purge anything still playing
        while not v.WaitUntilDone(100):
            if stop():
                v.Speak("", 2)
                return

    def to_file(self, text, path):
        import win32com.client
        v = self._voice()
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(path, 3)
        old = v.AudioOutputStream
        v.AudioOutputStream = stream
        v.Speak(text)
        stream.Close()
        v.AudioOutputStream = old


class Player:
    """One continuous output stream: sentences flow without gaps or clicks, stop() cuts within ~50 ms,
    and the level of what is playing is kept so barge-in can tell Echo's own voice from the user's."""

    def __init__(self):
        self.pa = pyaudio.PyAudio()
        self.stream, self.sr = None, None
        self.levels = deque(maxlen=400)     # (time, rms 0..1) of audio sent to the speakers
        self.on_start = None                # called once, when the first sound of a reply reaches the speakers

    def _open(self, sr):
        if self.stream is None or self.sr != sr:
            self.close()
            self.stream = self.pa.open(format=pyaudio.paFloat32, channels=1, rate=sr, output=True,
                                       frames_per_buffer=1024)
            self.sr = sr
        return self.stream

    def close(self):
        if self.stream:
            try:
                self.stream.stop_stream(); self.stream.close()
            except Exception:
                pass
        self.stream = None

    def play(self, audio, sr, stop=lambda: False):
        """Plays float32 audio; returns False if stop() cut it short."""
        a = np.asarray(audio, np.float32).copy()
        f = min(len(a) // 4, int(sr * 0.008))          # 8 ms fades: no clicks at sentence edges
        if f:
            a[:f] *= np.linspace(0, 1, f, dtype=np.float32)
            a[-f:] *= np.linspace(1, 0, f, dtype=np.float32)
        try:
            s = self._open(sr)
        except OSError as e:
            log(f"Speaker not available: {e}")
            return True
        step = int(sr * 0.05)
        for i in range(0, len(a), step):
            if stop():
                return False
            chunk = a[i:i + step]
            try:
                if self.on_start:
                    cb, self.on_start = self.on_start, None
                    cb()
                s.write(chunk.tobytes())
            except OSError:
                self.close()
                return True
            self.levels.append((time.time(), float(np.sqrt(np.mean(chunk ** 2))) if len(chunk) else 0.0))
        return True

    def recent_level(self, window=0.35):
        now = time.time()
        return max((l for t, l in self.levels if now - t <= window), default=0.0)


class BargeIn(threading.Thread):
    """Listens while Echo talks. Fires when the mic is clearly louder than Echo's own echo for ~0.3 s:
    the user is talking over it. Keeps that audio so the user's words are not lost."""

    def __init__(self, mic, player, sensitivity=1.0):
        super().__init__(daemon=True)
        self.mic, self.player = mic, player
        self.sens = max(0.3, float(sensitivity))
        self.fired = threading.Event()
        self.running = True
        self.frames = deque(maxlen=60)       # last 1.8 s before firing
        self.after = []                      # everything after firing
        self.t0 = time.time()

    def run(self):
        ratios, loud_run, floor = [], 0, []
        while self.running:
            buf = np.frombuffer(self.mic.read(480), dtype=np.int16)
            if self.fired.is_set():
                self.after.append(buf)
                continue
            self.frames.append(buf)
            rms = float(np.sqrt(np.mean(buf.astype(np.float32) ** 2)))
            play = self.player.recent_level()
            if time.time() - self.t0 < 0.6:          # learn how loud our own voice comes back through the mic
                if play > 0.01:
                    ratios.append(rms / play)
                else:
                    floor.append(rms)
                continue
            k = float(np.median(ratios)) if ratios else 3000.0
            base = float(np.median(floor)) if floor else 150.0
            expected = k * play
            loud = rms > max(expected * 2.2 / self.sens, base * 3.5, 600 / self.sens)
            loud_run = loud_run + 1 if loud else max(0, loud_run - 1)
            if loud_run >= 10:                       # ~0.3 s of clear speech over Echo
                self.fired.set()
                log(f"Barge-in: mic {rms:.0f} vs expected echo {expected:.0f}")

    def stop(self):
        self.running = False

    def audio(self):
        keep = list(self.frames)[-25:]               # 0.75 s before firing + all after
        return np.concatenate(keep + self.after) if keep or self.after else None


_player = None


def play_file(path, wait=True, stop=lambda: False):
    """Plays a sound file through the shared player (both systems). wait=False plays it in the background."""
    import soundfile as sf
    global _player
    if _player is None:
        _player = Player()
    a, sr = sf.read(path, dtype="float32")
    if a.ndim > 1:
        a = a.mean(1)
    if wait:
        return _player.play(a, sr, stop=stop)
    threading.Thread(target=_player.play, args=(a, sr), kwargs={"stop": stop}, daemon=True).start()
    return True


def sentences(text):
    import re
    parts = re.split(r"(?<=[.!?;:])\s+", text.strip())
    out = []
    for p in parts:          # glue very short bits to the previous sentence so the voice flows
        if out and len(p) < 25:
            out[-1] += " " + p
        elif p:
            out.append(p)
    return out


class KokoroTTS:
    """Natural neural voice, free and offline (Kokoro, ~120 MB in models/kokoro). Speaks sentence by sentence:
    the next sentence is made while the current one plays, so the first words come quickly."""

    def __init__(self, cfg):
        from kokoro_onnx import Kokoro
        v = cfg["voice"]
        d = os.path.join(ROOT, "models", "kokoro")
        # Full-quality model (clearer, no garbled words); the small int8 one is a fallback for slow machines.
        name = v.get("kokoro_model", "kokoro-v1.0.onnx")
        if not os.path.exists(os.path.join(d, name)):
            name = "kokoro-v1.0.int8.onnx"
        self.k = Kokoro(os.path.join(d, name), os.path.join(d, "voices-v1.0.bin"))
        self.voice = v.get("kokoro_voice", "bm_george")
        self.speed = float(v.get("kokoro_speed", 1.0))
        self.effect = None
        if self.voice == "butler_ai":       # "AI butler (JARVIS-style)": British male + light AI effect
            self.voice, self.effect, self.speed = "bm_george", "butler_ai", self.speed * 1.05
        self.lang = "en-gb" if self.voice[:1] == "b" else "en-us"
        self.n = 0
        self.player = Player()

    @staticmethod
    def butler_ai(x, sr):
        """Subtle 'AI assistant' colour: crisper top end, faint metallic comb, small room echo."""
        x = x.astype(np.float32)
        try:                                        # gentle high-pass: thinner, crisper voice
            from scipy.signal import lfilter
            hp = lfilter([0.97, -0.97], [1, -0.97], x).astype(np.float32)
        except ImportError:
            hp = np.concatenate([[0], np.diff(x)]).astype(np.float32)
        x = 0.55 * x + 0.65 * hp

        def delay(sig, ms, gain):
            d = int(sr * ms / 1000)
            out = np.zeros(len(sig) + d, np.float32); out[d:] = sig * gain
            return out
        y = np.zeros(len(x) + int(sr * 0.2), np.float32)
        for ms, g in ((0, 1.0), (6.5, 0.28), (23, 0.18), (41, 0.11), (67, 0.06), (97, 0.03)):
            dd = delay(x, ms, g); y[:len(dd)] += dd
        y /= max(1e-6, float(np.max(np.abs(y)))) / 0.9
        return y

    def _audio(self, text):
        audio, sr = self.k.create(text, voice=self.voice, speed=self.speed, lang=self.lang)
        if self.effect == "butler_ai":
            audio = self.butler_ai(audio, sr)
        return audio, sr

    def _make(self, text):
        import soundfile as sf
        audio, sr = self._audio(text)
        self.n += 1
        path = os.path.join(ROOT, "runtime", f"tts-{self.n % 4}.wav")
        sf.write(path, audio, sr)
        return path, len(audio) / sr

    def speak(self, text, stop=lambda: False, on_start=None):
        import queue
        import threading
        self.player.on_start = on_start
        q = queue.Queue(maxsize=2)

        def make():
            for s in sentences(text):
                if stop():
                    break
                try:
                    q.put(self._audio(s))
                except Exception as e:
                    log(f"TTS failed on a sentence: {e!r}")
            q.put(None)
        threading.Thread(target=make, daemon=True).start()
        while True:
            item = q.get()
            if item is None or not self.player.play(*item, stop=stop):
                return

    def to_file(self, text, path):
        import shutil
        shutil.copy(self._make(text)[0], path)


class EdgeTTS:
    """Microsoft Edge neural voices: free, very natural, needs internet (and ffmpeg to decode)."""

    def __init__(self, cfg):
        import edge_tts  # noqa: F401  (fail early if missing)
        self.voice = cfg["voice"].get("edge_voice", "en-GB-RyanNeural")
        self.n = 0
        self.player = Player()

    def _make(self, text):
        import asyncio
        import subprocess
        import edge_tts
        self.n += 1
        mp3 = os.path.join(ROOT, "runtime", f"edge-{self.n % 4}.mp3")
        wav = os.path.join(ROOT, "runtime", f"tts-{self.n % 4}.wav")
        asyncio.run(edge_tts.Communicate(text, self.voice).save(mp3))
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", mp3, wav], check=True,
                       creationflags=system.NO_WINDOW)
        import soundfile as sf
        return wav, sf.info(wav).duration

    def speak(self, text, stop=lambda: False, on_start=None):
        """Fetches the next sentence while the current one plays, so there are no pauses between them."""
        import queue
        import threading
        import soundfile as sf
        self.player.on_start = on_start
        q = queue.Queue(maxsize=2)

        def make():
            for s in sentences(text):
                if stop():
                    break
                try:
                    a, sr = sf.read(self._make(s)[0], dtype="float32")
                    q.put((a.mean(1) if a.ndim > 1 else a, sr))
                except Exception as e:
                    log(f"Edge voice failed on a sentence: {e!r}")
            q.put(None)
        threading.Thread(target=make, daemon=True).start()
        while True:
            item = q.get()
            if item is None or not self.player.play(*item, stop=stop):
                return

    def to_file(self, text, path):
        import shutil
        shutil.copy(self._make(text)[0], path)


class EspeakTTS:
    """Linux system voice (eSpeak NG): robotic but always there. Same speak/to_file as the others."""

    def __init__(self, cfg):
        if not shutil.which("espeak-ng") and not shutil.which("espeak"):
            raise RuntimeError("espeak-ng is not installed (sudo apt install espeak-ng)")
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        v = cfg["voice"].get("sapi_voice", "en-gb")          # the settings window saves the system voice here
        self.voice = v if v and " " not in v and v[:2].islower() else "en-gb"
        self.player = Player()
        self.n = 0

    def _make(self, text):
        import subprocess
        self.n += 1
        path = os.path.join(ROOT, "runtime", f"tts-{self.n % 4}.wav")
        subprocess.run([self.exe, "-v", self.voice, "-s", "165", "-w", path, text], check=True)
        return path

    def speak(self, text, stop=lambda: False, on_start=None):
        import soundfile as sf
        self.player.on_start = on_start
        for s in sentences(text):
            if stop():
                return
            a, sr = sf.read(self._make(s), dtype="float32")
            if not self.player.play(a, sr, stop=stop):
                return

    def to_file(self, text, path):
        shutil.copy(self._make(text), path)


def make_tts(cfg):
    """voice.tts = "kokoro" (natural, offline, default), "edge" (natural, online) or "sapi" (the system voice:
    Windows voice on Windows, eSpeak on Linux). Falls back to the system voice if the chosen one cannot start."""
    kind = cfg["voice"].get("tts", "kokoro")
    try:
        if kind == "kokoro":
            return KokoroTTS(cfg)
        if kind == "edge":
            return EdgeTTS(cfg)
    except Exception as e:
        log(f"TTS '{kind}' unavailable ({e!r}); using the system voice.")
    return SapiTTS(cfg) if system.IS_WIN else EspeakTTS(cfg)
