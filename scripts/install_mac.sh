#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: 'uv' is required. Install with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
  echo "ERROR: Xcode Command Line Tools required. Install with: xcode-select --install" >&2
  exit 1
fi

echo "==> 1/4 Installing Python environment (uv sync)..."
uv sync

echo "==> 2/4 Downloading & SHA-256 verifying MediaPipe models..."
uv run vanish-cam-setup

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
rm -rf "$TARGET"
ditto "$ROOT_DIR/dist/VanishCam.app" "$TARGET"

echo ""
echo "Installed: $TARGET"
echo "Launching VanishCam (look for the wind icon in your menu bar, or press Control+Option+V)..."
open -a "$TARGET"
