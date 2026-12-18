# Hey Echo standalone: a Jarvis-style voice assistant with your own brain

Say **"Hey Echo"** or press **Ctrl+Alt+C**, and Echo answers by voice. It sees your screen while you talk, points at the things it explains, and can look through your webcam when you ask.

This is the standalone version of [hey-echo-claude-voice](https://github.com/generalsubs101-hub/hey-echo-claude-voice). It does **not** need the Claude desktop app. The voice loop runs itself, and you choose the brain:

| Brain | Cost | Needs |
|---|---|---|
| **Claude** (Anthropic API) | paid per use | `ANTHROPIC_API_KEY` |
| **Google Gemini** | free tier | `GEMINI_API_KEY` from [aistudio.google.com/apikey](https://aistudio.google.com/apikey) |
| **Ollama** (local) | free, offline | [Ollama](https://ollama.com) and a vision model, e.g. `qwen3-vl:2b-instruct` |
| **Other** | depends | any OpenAI-compatible `/v1/chat/completions` server |

Runs on **Windows 10/11** and **Linux** (X11 desktops: Ubuntu, Debian, Mint, Fedora, Arch).

## Settings window

![Settings window](docs/settings.png)

Open it from the **Hey Echo settings** icon on your desktop or in the Start menu, or with `python -m heyecho --settings`. Clicking **Hey Echo** while it is already running also opens it.

- Paste a key into each brain you want, then press **Use** on the one Echo should run on. The pill shows **Running** for the active brain, **Ready** for the others that have a key, **No key**, **Offline** (Ollama not started) or **No model**.
- **Test all** sends one tiny message to every brain that has a key and shows how fast it replied.
- **Voice**: pick the engine and the voice from the dropdowns, then **Preview**.
- **Wake word**: type your own ("hey jarvis", "okay computer"). Save checks that the offline wake model knows each word; the new word works right away.
- **Save** writes keys to `.env` and the choices to `config.toml`. A running Echo picks them up before its next call.

Keys stay in `.env` on your computer. `.env` is in `.gitignore` and is never committed.

## Voices

| Engine | Sound | Cost |
|---|---|---|
| **Kokoro** (default) | natural human voices, British and American | free, offline |
| **AI butler (JARVIS-style)** | Kokoro's British male voice with a light "AI" effect (crisp tone, faint metallic shimmer, small-room echo). A style, not a copy of any actor's voice. | free, offline |
| **Edge neural** | Microsoft's natural voices | free, needs internet |
| **Windows voice** | built-in, robotic | free, always works; also the fallback |

Every line, including the greeting "At your service, sir.", is spoken in the voice you pick. The short fixed lines ("At your service, sir.", "One moment, sir.") are prepared once per voice, so they play instantly.

## What it does

| Feature | How |
|---|---|
| **Wake word** | Say "Hey Echo" (offline, Vosk), or your own phrase set in the settings window. Echo answers "At your service, sir." in the voice you picked. If the wake model is unsure, the speech-to-text model double-checks. |
| **Interrupt it** | Talk over Echo and it stops at once; your words become the next turn. It tells its own voice coming back from the speakers apart from yours. Tune with `barge_sensitivity`. |
| **Memory** | Echo keeps the conversation going between calls (history in `runtime/history.json`). To start fresh, delete that file. |
| **Mute** | Click the mic at the left of the status bar, or press Ctrl+Alt+M. Muted: red mic, "Muted" stays on screen, the microphone is released (the Windows mic light goes off) and Echo can't be woken until you unmute. |
| **Hotkey** | Ctrl+Alt+C starts a call, just like the wake word ("At your service, sir."). Press it again to hang up. |
| **Hang up by voice** | Say *"thank you, goodbye"*, or just *"goodbye"*. |
| **Listening** | Your turn ends after a short pause. Speech-to-text is offline (faster-whisper). |
| **Screen eyes** | Every turn sends the screen now, plus a sheet of what changed since your last turn (sampled each second, kept 5 minutes). Echo sees every window. To hide some, list title words in `private_titles` in `config.toml`. |
| **Does the work** | Like Claude in the app: runs commands and scripts (PowerShell), reads, writes and edits files, searches the web, and clicks, types and presses keys on your screen until the job is done. Before anything that can't be undone or that others will see (deleting, sending, buying, submitting) it asks out loud and waits for your "yes". |
| **Point while talking** | Echo draws a pointer or a highlight on the exact spot it explains. |
| **Eyes up (webcam)** | Say *"Eyes up"*. Echo always asks **"Photo or video?"** first and turns on nothing until you answer. Photo = a fresh snapshot each turn; video = 1 frame per second, a frame sheet each turn. *"Eyes off"* stops it. Needs ffmpeg. |
| **Status bar** | A pill at the top of the screen: *Starting voice… / Listening… / Working… / Talking…*. Two small glowing orange eyes in its right corner light up only while you speak, follow your mouse and blink. |
| **Token counter** | Bottom-right during a call: tokens used (input and output, read from each API response), call time, tokens per minute. |
| **Quiet while thinking** | If the brain takes more than 3 s, one short "One moment, sir.", then silence until the answer. |

## How it works

```mermaid
flowchart LR
    A([You say 'Hey Echo']) --> B["'At your service, sir.'"]
    B --> R[Same conversation<br/>history kept]
    H([Ctrl+Alt+C]) --> B
    R --> L
    N --> L
    L[Listen until you pause<br/>speech-to-text] --> T[Brain: your words +<br/>screen now + changes + camera]
    T -- tools --> P[Point / highlight<br/>'Photo or video?']
    T --> S[Speak the answer]
    S --> L
    L -- "'thank you, goodbye'" --> X([Call ends: camera off,<br/>wake word listening again])

    classDef you fill:#5aa9f5,stroke:#2f7fd0,color:#0b1b2b
    classDef echo fill:#f28c5b,stroke:#d0683a,color:#2b1408
    classDef auto fill:#e3e3e3,stroke:#9a9a9a,color:#1a1a1a
    class A,H you
    class B,S echo
    class R,L,T,P,X auto
```

**Blue** = what you say or press, **orange** = Echo speaking, **gray** = automatic steps.

## Install

1. Install **Python 3.11+** from python.org. Tick **"Add to PATH"**.
2. Clone and run the installer:

```powershell
git clone https://github.com/generalsubs101-hub/hey-echo-standalone.git
cd hey-echo-standalone
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Add `-Ollama` to also install Ollama and download the local vision model (about 2 GB).

The installer installs the Python packages and ffmpeg, downloads the wake-word, voice and speech-to-text models, adds a sign-in shortcut and Start menu entries, starts Echo and opens the settings window.

To remove it, run `.\install.ps1 -Uninstall`.

### Linux

```bash
git clone https://github.com/generalsubs101-hub/hey-echo-standalone.git
cd hey-echo-standalone
./install.sh            # add --ollama for the free local brain
```

The installer installs the system packages it needs (Python with Tk, PortAudio, ffmpeg, eSpeak NG, xdotool), puts the Python packages in a private `.venv`, downloads the models, adds **Hey Echo** and **Hey Echo settings** to your app menu and desktop, starts Echo at sign-in, and opens the settings window. Remove it with `./install.sh --uninstall`.

What is different on Linux:

| | Linux |
|---|---|
| Session | Use an **X11 / Xorg** session. On Wayland the desktop blocks screenshots, global hotkeys and mouse/keyboard control (pick "Ubuntu on Xorg" at the login screen). |
| Commands | `run_command` uses **bash** instead of PowerShell. |
| System voice | **eSpeak NG** instead of the Windows voice (Kokoro and Edge voices are the same). |
| Pointer | A small orange arrow and frame windows instead of the full-screen sketch. |
| Camera | `/dev/video0` through ffmpeg (set `HEYECHO_CAMERA=/dev/video2` for another camera). |
| Status bar | Square corners (rounded see-through corners need Windows). |
| File manager | Echo does not read the folder open in Files/Nautilus; say the full path or folder name. |

### Setting up each brain

- **Claude**: create a key at [console.anthropic.com](https://console.anthropic.com), paste it in the settings window. Default model `claude-sonnet-5-5`; any Claude model with vision works.
- **Gemini**: create a free key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey), paste it. Run `python -m heyecho --list-models` to see the model names your key can use.
- **Ollama**: install from [ollama.com](https://ollama.com) (or `install.ps1 -Ollama`), then `ollama pull qwen3-vl:2b-instruct`. Bigger models (`qwen3-vl:4b-instruct`, `:8b`) see better but answer slower on a laptop without a GPU. Models without tool calls still work: Echo falls back to text actions for pointing.

## Files

| Path | Role |
|---|---|
| `heyecho/app.py` | The call loop: wake, greet, listen, think, speak, hang up; hotkey |
| `heyecho/brain.py` | Claude, Gemini, Ollama and OpenAI-compatible brains, tools, history, token usage |
| `heyecho/voice.py` | Wake word, turn taking, speech-to-text, voices (Kokoro, Edge, Windows) |
| `heyecho/eyes.py` | Screenshots, change replay, privacy check, pointing, camera, speak-up watcher |
| `heyecho/ui.py` | Status bar with the eyes, token counter |
| `heyecho/settings.py` | Settings window |
| `heyecho/system.py` | Everything that differs between Windows and Linux |
| `heyecho/pointer.py` | On-screen pointer on Linux |
| `install.sh` | Linux installer |
| `scripts/sketch.ps1` | Draws the on-screen pointers and highlights |
| `scripts/cam.ps1`, `scripts/camwatch.py` | Webcam photo, and video mode |
| `config.default.toml` | Default settings. Copied to `config.toml` (your own, not committed) on first run |
| `.env.example` | Template for your keys |

## Handy commands

```powershell
python -m heyecho --settings          # settings window
python -m heyecho --text "hello"      # one text turn with the current brain (add --screen to send a screenshot)
python -m heyecho --list-models       # models your key or Ollama can use
python -m heyecho --say "Good evening, sir."   # hear the current voice
python -m heyecho --hear              # say something, see the transcript
python -m heyecho --wake              # wait for "Hey Echo" once
python -m heyecho --ui 10             # preview the status bar and token counter
```

Logs are in `runtime/heyecho.log`. Your settings live in `config.toml` and your keys in `.env`; neither is committed.

## Privacy

- Screenshots and camera images go only to the brain you chose. With Ollama nothing leaves your computer.
- Echo sees every window by default; `private_titles` in `config.toml` can hide windows whose titles match. Echo never reads passwords or codes aloud.
- The camera never turns on before you answer "Photo or video?".
- History, logs and camera frames stay in `runtime/` (git-ignored).

## License

MIT
