#!/usr/bin/env bash
# One-command setup for Hey Echo standalone on Linux (Ubuntu, Debian, Mint, Fedora, Arch; X11 session).
#   ./install.sh              install packages and models, add menu + desktop + sign-in entries, start Hey Echo
#   ./install.sh --ollama     also install Ollama and download the local vision model (about 2 GB)
#   ./install.sh --uninstall  stop Hey Echo and remove its menu, desktop and sign-in entries (your files stay)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS="$HOME/.local/share/applications"
AUTOSTART="$HOME/.config/autostart"
DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
PY="$ROOT/.venv/bin/python"

stop_echo() { pkill -f "$ROOT/run.pyw" 2>/dev/null || true; }

if [[ "${1:-}" == "--uninstall" ]]; then
    stop_echo
    rm -f "$APPS/hey-echo.desktop" "$APPS/hey-echo-settings.desktop" "$AUTOSTART/hey-echo.desktop" \
          "$DESKTOP/hey-echo.desktop" "$DESKTOP/hey-echo-settings.desktop"
    echo "Stopped Hey Echo and removed its entries."
    exit 0
fi

# 1. System packages: Python with Tk, audio, ffmpeg (camera, Edge voice), eSpeak (fallback voice), xdotool (windows)
echo "Installing system packages (asks for your password)..."
if command -v apt-get >/dev/null; then
    sudo apt-get update -qq
    sudo apt-get install -y python3 python3-venv python3-tk python3-dev build-essential portaudio19-dev ffmpeg espeak-ng \
        xdotool xdg-utils curl unzip
elif command -v dnf >/dev/null; then
    sudo dnf install -y python3 python3-tkinter python3-devel portaudio-devel ffmpeg espeak-ng xdotool \
        xdg-utils curl unzip gcc
elif command -v pacman >/dev/null; then
    sudo pacman -S --needed --noconfirm python tk portaudio ffmpeg espeak-ng xdotool xdg-utils curl unzip
else
    echo "Unknown package manager: install python3 (with tkinter), portaudio, ffmpeg, espeak-ng and xdotool yourself."
fi

# 2. Python packages in a private environment (.venv)
echo "Installing Python packages..."
python3 -m venv "$ROOT/.venv"
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet -r "$ROOT/requirements.txt"

# 3. Models: wake word (40 MB), natural voice (350 MB). Speech-to-text downloads itself below.
mkdir -p "$ROOT/models/kokoro" "$ROOT/runtime"
if [[ ! -d "$ROOT/models/vosk-model-small-en-us-0.15" ]]; then
    echo "Downloading the wake-word model..."
    curl -L -o /tmp/vosk.zip https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
    unzip -q /tmp/vosk.zip -d "$ROOT/models" && rm /tmp/vosk.zip
fi
KOKORO=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
    [[ -f "$ROOT/models/kokoro/$f" ]] || { echo "Downloading the voice ($f)..."; curl -L -o "$ROOT/models/kokoro/$f" "$KOKORO/$f"; }
done
echo "Preparing speech-to-text..."
"$PY" -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')"

# 4. Optional: Ollama + local vision model
if [[ "${1:-}" == "--ollama" ]]; then
    command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
    ollama pull qwen3-vl:2b-instruct
fi

# 5. Keys file
[[ -f "$ROOT/.env" ]] || cp "$ROOT/.env.example" "$ROOT/.env"

# 6. App menu, desktop icons and start at sign-in
mkdir -p "$APPS" "$AUTOSTART"
entry() {   # name, args, comment
    cat <<EOF
[Desktop Entry]
Type=Application
Name=$1
Comment=$3
Exec="$PY" "$ROOT/run.pyw" $2
Path=$ROOT
Icon=$ROOT/assets/heyecho.png
Terminal=false
Categories=Utility;
EOF
}
entry "Hey Echo" "" "Voice assistant" > "$APPS/hey-echo.desktop"
entry "Hey Echo settings" "--settings" "Keys, brain, voice and wake word" > "$APPS/hey-echo-settings.desktop"
cp "$APPS/hey-echo.desktop" "$AUTOSTART/hey-echo.desktop"
if [[ -d "$DESKTOP" ]]; then
    for f in hey-echo.desktop hey-echo-settings.desktop; do
        cp "$APPS/$f" "$DESKTOP/$f"; chmod +x "$DESKTOP/$f"
        gio set "$DESKTOP/$f" metadata::trusted true 2>/dev/null || true
    done
fi
chmod +x "$APPS"/hey-echo*.desktop

# 7. Start
stop_echo
nohup "$PY" "$ROOT/run.pyw" >/dev/null 2>&1 &
nohup "$PY" "$ROOT/run.pyw" --settings >/dev/null 2>&1 &
echo
echo "Done. In the settings window: add a key (or pick Ollama), choose a voice, Save."
echo 'Then say "Hey Echo" or press Ctrl+Alt+C.'
if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
    echo
    echo "Note: you are on Wayland. Screen eyes, hotkeys and mouse/keyboard control need an X11 session:"
    echo "log out, pick 'Ubuntu on Xorg' (or your desktop's X11 option) at the login screen, and log in again."
fi
