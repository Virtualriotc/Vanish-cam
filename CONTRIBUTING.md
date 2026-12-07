# Contributing to VanishCam

Thanks for your interest in contributing to **VanishCam**!

## Development Setup

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
uv sync
uv run vanish-cam-setup
uv run pytest -v
```

### Building the macOS Native App

Requires macOS 14+ (Apple Silicon) and Xcode Command Line Tools:

```bash
./scripts/build_app.sh
codesign --verify --deep --strict dist/VanishCam.app
```

## Guidelines

- **Zero audio / microphone access:** Never introduce microphone permissions, `NSMicrophoneUsageDescription`, or audio capture dependencies (`sounddevice`, `pyaudio`, `AVAudio`).
- **100% offline & local:** Never add telemetry, analytics, or network calls at runtime. Any downloaded vision models must be pinned with SHA-256 checksums in `src/vanish_cam/models_manifest.py`.
- **Keep tests green:** Add unit or E2E coverage in `tests/` for new gestures, render paths, or IPC commands and run `uv run pytest -v` before opening a PR.
- **macOS 26 Tahoe layout safety:** Keep `VanishCamPanelView` fixed-size (`704×556`) with overlays inside the `672×378` video stage (avoid nested SwiftUI `.popover` or dynamic `NSWindow` resizing).

## Good Areas for Contributions

- Additional vanish gestures (with hard-negative false-positive tests)
- Linux Wayland / PipeWire virtual camera auto-detection
- New pure-CPU 3D volumetric vanish shaders in `scripts/bake_vfx.cpp`
- Signed/notarized macOS `.dmg` & Windows `.msi` release packaging
