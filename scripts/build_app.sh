#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR="$ROOT_DIR/dist/VanishCam.app"
MACOS_DIR="$APP_DIR/Contents/MacOS"
RES_DIR="$APP_DIR/Contents/Resources"
PLIST="$APP_DIR/Contents/Info.plist"
ARCH="$(uname -m)"
SIGN_ID="${CODESIGN_IDENTITY:--}"

if ! command -v swiftc >/dev/null 2>&1; then
  echo "ERROR: swiftc not found. Install Xcode Command Line Tools: xcode-select --install" >&2
  exit 1
fi

# User-private Swift module cache (avoid predictable shared /tmp paths)
CACHE_DIR="$ROOT_DIR/.build/swift-module-cache"
mkdir -p -m 700 "$CACHE_DIR"

# Clean previous bundle cleanly so no stale files remain
rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$RES_DIR"

echo "Compiling VanishCam native macOS menu bar app (${ARCH}, macOS 14.0+)..."
SWIFT_FLAGS=(
  -O
  -target "${ARCH}-apple-macosx14.0"
  -module-cache-path "$CACHE_DIR"
  -framework AppKit
  -framework SwiftUI
  -framework AVFoundation
  -framework ApplicationServices
  -framework Carbon
  -o "$MACOS_DIR/VanishCam"
  "$ROOT_DIR/macos/VanishCamMenuBar.swift"
)

if ! swiftc "${SWIFT_FLAGS[@]}"; then
  # Fallback for Macs where default CLT SDK point-version drifted from swiftc
  SDK_FALLBACK=""
  for cand in \
    /Library/Developer/CommandLineTools/SDKs/MacOSX*.sdk \
    /Applications/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX*.sdk; do
    if [[ -d "$cand" ]]; then
      SDK_FALLBACK="$cand"
      break
    fi
  done
  if [[ -n "$SDK_FALLBACK" ]]; then
    echo "Retrying with SDK: $SDK_FALLBACK"
    swiftc -sdk "$SDK_FALLBACK" "${SWIFT_FLAGS[@]}"
  else
    exit 1
  fi
fi

cat > "$PLIST" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleExecutable</key>
    <string>VanishCam</string>
    <key>CFBundleIdentifier</key>
    <string>com.local.vanishcam</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>VanishCam</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>0.5.0</string>
    <key>CFBundleVersion</key>
    <string>4</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>LSMultipleInstancesProhibited</key>
    <true/>
    <key>NSCameraUsageDescription</key>
    <string>VanishCam reads your webcam locally to detect the Namaste gesture and stream your vanish effect to OBS Virtual Camera.</string>
    <key>NSMicrophoneUsageDescription</key>
    <string>VanishCam processes your microphone audio locally to apply studio character voices, custom 10-second AI voice clones, and smoke poof SFX to your virtual mic.</string>
    <key>NSAppleEventsUsageDescription</key>
    <string>VanishCam can open Terminal to run optional one-time driver or AI voice setup commands when you click Install.</string>
    <key>NSCameraUseContinuityCameraDeviceType</key>
    <true/>
</dict>
</plist>
EOF

# Inject ROOT_DIR safely via plutil (handles spaces & special chars safely)
plutil -insert VanishCamProjectRoot -string "$ROOT_DIR" "$PLIST"
plutil -lint "$PLIST"

echo "Compiling Apple Vision native person segmentation library (${ARCH})..."
SEG_DYLIB="$MACOS_DIR/libapple_vision_seg.dylib"
SEG_FLAGS=(
  -O
  -emit-library
  -target "${ARCH}-apple-macosx14.0"
  -module-cache-path "$CACHE_DIR"
  -framework Vision
  -framework CoreVideo
  -framework CoreGraphics
  -framework Accelerate
  -framework Foundation
  -o "$SEG_DYLIB"
  "$ROOT_DIR/macos/AppleVisionSeg.swift"
)
if ! swiftc "${SEG_FLAGS[@]}"; then
  if [[ -n "${SDK_FALLBACK:-}" ]]; then
    swiftc -sdk "$SDK_FALLBACK" "${SEG_FLAGS[@]}"
  else
    SEG_OK=0
    for cand in \
      /Library/Developer/CommandLineTools/SDKs/MacOSX*.sdk \
      /Applications/Xcode.app/Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX*.sdk; do
      if [[ -d "$cand" ]]; then
        swiftc -sdk "$cand" "${SEG_FLAGS[@]}" && SEG_OK=1 && break
      fi
    done
    if [[ "$SEG_OK" -ne 1 ]]; then
      echo "ERROR: Failed to compile libapple_vision_seg.dylib" >&2
      exit 1
    fi
  fi
fi
if [[ -f "$SEG_DYLIB" ]]; then
  codesign --force --sign "$SIGN_ID" "$SEG_DYLIB"
  cp -f "$SEG_DYLIB" "$ROOT_DIR/src/vanish_cam/_apple_vision_seg.dylib"
fi

echo "Signing app bundle (identity: ${SIGN_ID})..."
codesign --force --sign "$SIGN_ID" "$APP_DIR"
codesign --verify --strict "$APP_DIR"
echo "Built: $APP_DIR"
if [[ ! -x "$ROOT_DIR/.venv/bin/python" ]]; then
  echo "Note: Run 'uv sync && uv run vanish-cam-setup' before launching VanishCam.app."
fi
