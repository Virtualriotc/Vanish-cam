#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

WITH_VOICE_AI=0
WITH_BLACKHOLE=0
NO_LAUNCH=0

for arg in "$@"; do
  case "$arg" in
    --voice-ai) WITH_VOICE_AI=1 ;;
    --with-blackhole|--with-mic) WITH_BLACKHOLE=1 ;;
    --full|--with-voice) WITH_VOICE_AI=1; WITH_BLACKHOLE=1 ;;
    --no-launch) NO_LAUNCH=1 ;;
    -h|--help)
      cat <<'EOF'
Usage: ./scripts/install_mac.sh [OPTIONS]

Options:
  --with-blackhole   Install BlackHole 2ch virtual mic via Homebrew (prompts for password once)
  --voice-ai         Download SHA-256 verified MeanVC2-ONNX int8 streaming AI voice models (no PyTorch)
  --full             Install everything: OBS Virtual Cam + BlackHole 2ch + ffmpeg + Streaming AI Voice Models
  --no-launch        Build & install VanishCam.app without opening the app window (ideal for scripts/agents)
EOF
      exit 0
      ;;
    *) echo "Unknown option: $arg (use --help)" >&2; exit 1 ;;
  esac
done

if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: 'uv' is required. Install with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
  echo "ERROR: Xcode Command Line Tools required. Install with: xcode-select --install" >&2
  exit 1
fi

if [[ "$WITH_BLACKHOLE" -eq 1 ]]; then
  echo "==> 0/4 Checking Virtual Camera (OBS), Virtual Mic (BlackHole 2ch) & ffmpeg..."
  if command -v brew >/dev/null 2>&1; then
    if [[ "$WITH_VOICE_AI" -eq 1 ]] && [[ ! -d "/Applications/OBS.app" ]] && [[ ! -d "$HOME/Applications/OBS.app" ]]; then
      echo "Installing OBS Studio (virtual camera driver)..."
      brew install --cask obs || true
    fi
    if [[ ! -d "/Library/Audio/Plug-Ins/HAL/BlackHole2ch.driver" ]]; then
      echo "Installing BlackHole 2ch (macOS admin password required once)..."
      brew install blackhole-2ch
    fi
    if ! system_profiler SPAudioDataType 2>/dev/null | grep -qi "BlackHole"; then
      echo "Reloading macOS CoreAudio so BlackHole 2ch appears immediately..."
      sudo killall -9 coreaudiod || true
    else
      echo "OK: BlackHole 2ch active in CoreAudio."
    fi
    if ! command -v ffmpeg >/dev/null 2>&1; then
      echo "Installing ffmpeg (for .mp3/.m4a custom voice clip import)..."
      brew install ffmpeg
    fi
  else
    echo "WARN: Homebrew not found. Install BlackHole 2ch manually from https://existential.audio/blackhole/" >&2
  fi
fi

echo "==> 1/4 Installing Python environment (uv sync)..."
uv sync

if [[ "$WITH_VOICE_AI" -eq 1 ]]; then
  echo "==> 2/4 Downloading & SHA-256 verifying vision + streaming AI voice models..."
  uv run vanish-cam-setup --voice-models --speaker-encoder
else
  echo "==> 2/4 Downloading & SHA-256 verifying MediaPipe models..."
  uv run vanish-cam-setup
fi

echo "==> 3/4 Building native macOS menu bar app..."
./scripts/build_app.sh

echo "==> 4/4 Installing VanishCam.app..."
if [[ -w /Applications ]]; then
  TARGET="/Applications/VanishCam.app"
else
  mkdir -p "$HOME/Applications"
  TARGET="$HOME/Applications/VanishCam.app"
fi

pkill -x VanishCam >/dev/null 2>&1 || true
for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
  if ! pgrep -x VanishCam >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done
pkill -9 -x VanishCam >/dev/null 2>&1 || true
rm -rf "$TARGET"
ditto "$ROOT_DIR/dist/VanishCam.app" "$TARGET"

echo ""
echo "Installed: $TARGET"
uv run vanish-cam-setup --check || true
echo ""
echo "In Teams / Zoom / Meet:"
echo "  - Camera:     OBS Virtual Camera"
echo "  - Microphone: BlackHole 2ch (optional, for Voice Studio)"
if [[ "$NO_LAUNCH" -eq 0 ]]; then
  echo "Launching VanishCam (look for the wind icon in your menu bar, or press Control+Option+V)..."
  open -a "$TARGET"
fi
