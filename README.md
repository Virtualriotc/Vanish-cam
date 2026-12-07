# VanishCam

**Disappear from any video call with a Peace Sign (✌️), Namaste (🙏), or Wave Goodbye (👋) — in a smooth 3D cloud of smoke, optionally leaving the call automatically.**

Works locally with **Microsoft Teams**, **Zoom**, **Google Meet**, and **Discord** on **macOS (Apple Silicon, macOS 14+)**, **Windows (x64)**, and **Linux (x64 / arm64)** — 100% offline, 0% GPU, zero cloud calls, zero microphone access.

---

## Highlights

- **3 Selectable Vanish Gestures (Hot-Swappable Live):**
  - **🙏 Namaste** — Dual-engine pressed-palm detection (native **Apple Vision ANE** hand pose on macOS + `PoseLandmarker` face-zone guards) that rejects hands on cheeks, mouth covers, chin-rests, and talking.
  - **✌️ Peace Sign** — Classic "peace-out disappear" meme trigger; handles tilted hands and occluded tucked knuckles while rejecting pointing, 3-finger counts, rock-on, and open palms.
  - **👋 Wave Goodbye** — Hysteresis oscillation tracker requiring 2 crisp horizontal open-palm swings (ignores static raised hands, talking, slow leans, and fist shakes).
  - Do the same gesture again to smoothly re-appear.
- **Native macOS App + First-Run Setup Guide:**
  - Opens directly into a `704×556` live 16:9 preview & control window (shows in Dock and `Cmd+Tab`), plus a clean native macOS menu bar dropdown.
  - Built-in **3-step Guided Setup** on first launch (camera & virtual camera check → pick gesture, background, and smoke effect → live test strip; replay anytime from Settings).
  - Instant **On / Off** toggle (`0.0% CPU` when off — Python CV worker doesn't run until turned on).
  - 1-click built-in backgrounds (**Mountains**, **Office**, **Studio**) or **Choose…** for any custom HEIC/PNG/JPG/WebP image (defaults directly to Teams' Backgrounds folder on macOS).
- **Optional "Leave Call After Vanish" (Opt-In, OFF by Default):**
  - When enabled, cleanly leaves your active **Microsoft Teams**, **Zoom**, or **Google Meet** call right after the smoke animation completes.
  - **macOS:** Uses native Accessibility (`AXUIElement` + `CGEvent`), verifies the target app is frontmost, and clicks Zoom's explicit **Leave Meeting** button (never sends a blind Enter that could end a meeting for everyone).
  - **Windows:** Pure `ctypes` Win32 foreground-verified shortcuts (Teams `Ctrl+Shift+H`, Zoom active-meeting `Alt+Q`, verified Google Meet tab `Ctrl+W`).
- **3 Selectable Vanish Animations (0% GPU, pure CPU):**
  - **Smoke Poof** *(default)* — Snappy 54-frame 3D volumetric magician smoke cloud that cleanly engulfs your silhouette and drifts away into soft mist.
  - **Soft Mist** — Minimal, understated vapor dissolve for corporate calls.
  - **Dust Devil** — Classic 48-frame 3D volumetric swirling tornado vortex.
- **Studio Virtual Backgrounds & DSLR Bokeh Blur (No Green Screen Needed):**
  - **macOS:** Native **Apple Vision ANE** (`VNGeneratePersonSegmentationRequest`) keeps 100% of hair, ears, and earbuds crisp at ~68 FPS with zero room leak.
  - **Windows / Linux:** MediaPipe 6-class `selfie_multiclass_256x256` segmenter + largest-connected-component isolation + edge-preserving Guided Filter + motion-aware EMA.
- **Offline Video Renderer (`--record-out`):**
  - Pipe any 16:9 or 9:16 portrait MP4 straight through VanishCam's real segmentation + smoke engine without touching your live webcam or saved settings.
- **Strict Privacy & Security:**
  - Never accesses or requests your microphone (`NSMicrophoneUsageDescription` absent).
  - All MediaPipe model files are SHA-256 verified on download and load.

---

## Quick Start

### Prerequisites

1. **[uv](https://docs.astral.sh/uv/)** and Python 3.11 or 3.12 (`install_mac.sh` and `install_win.ps1` auto-install Python via `uv`; `install_win.ps1` also auto-installs `uv`).
2. **Virtual Camera Driver:**
   - **macOS / Windows:** Install [OBS Studio](https://obsproject.com/) (only its virtual camera driver is used — OBS does **not** stay open).
     - macOS via Homebrew: `brew install --cask obs`
     - Windows via Winget: `winget install OBSProject.OBSStudio`
   - **Linux:** Install and load `v4l2loopback` (`sudo apt install v4l2loopback-dkms && sudo modprobe v4l2loopback exclusive_caps=1`).

---

### macOS (1-Command Install — Native App)

> Requires **macOS 14+ (Apple Silicon)** and Xcode Command Line Tools (`xcode-select --install`).

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
./scripts/install_mac.sh
```

`install_mac.sh` installs the Python environment, downloads & SHA-256 verifies all models, compiles `VanishCam.app`, installs it into `/Applications` (or `~/Applications` on non-admin Macs), and launches it.

> Note: Keep the cloned `Vanish-cam` folder in place (or re-run `./scripts/install_mac.sh` if you move it), as `VanishCam.app` launches `.venv/bin/python` from the repo path.

**One-Time Virtual Camera Switch on macOS:**
1. Open **OBS Studio** once, then quit OBS (`Cmd+Q`).
2. **macOS 15+ (Sequoia / Tahoe):** Open **System Settings → General → Login Items & Extensions**, scroll to the bottom, click `ⓘ` next to **Camera Extensions**, and toggle **OBS Virtual Camera ON**.
   *(On **macOS 14 Sonoma:** approve OBS Camera Extension in **System Settings → Privacy & Security**.)*
3. Quit (`Cmd+Q`) and reopen Microsoft Teams / Zoom once, then choose **OBS Virtual Camera**.

**Global macOS Hotkeys** (work even behind a full MacBook notch):
| Shortcut | Action |
|---|---|
| `⌃⌥V` | Open / hide live 16:9 Control & Preview window |
| `⌃⌥O` | Turn Camera On / Off |
| `⌃⌥B` | Capture Empty Room (3s countdown) |
| `⌃⌥D` | Manual Vanish / Re-appear |

---

### Windows (1-Command PowerShell Install)

```powershell
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
powershell -ExecutionPolicy Bypass -File .\scripts\install_win.ps1
```

`install_win.ps1` installs `uv` (if missing), syncs the Python runtime, downloads & SHA-256 verifies models, creates **Desktop** and **Start Menu** shortcuts (`pythonw.exe`, no console window), and launches VanishCam.

- Open **OBS Studio** once → click **Start Virtual Camera** → click **Stop Virtual Camera** → close OBS. Then select **OBS Virtual Camera** in Teams / Zoom / Meet.

---

### Linux (Cross-Platform Interactive Window)

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
uv sync
uv run vanish-cam-setup
uv run vanish-cam --gui
```

Ensure `v4l2loopback` is loaded; `pyvirtualcam` connects automatically.

**Keyboard Controls (`--gui` mode on Windows & Linux):**
- `V` — Manual Vanish / Re-appear
- `T` — Cycle Vanish Gesture (`namaste` → `peace` → `wave`)
- `M` — Cycle Background Mode (`virtual` → `blur` → `real`)
- `E` — Cycle Effect Style (`poof` → `mist` → `vortex`)
- `B` — Capture Empty Room (3s countdown)
- `G` — Toggle Gesture Trigger On / Off
- `L` — Toggle Leave Call After Vanish (Windows)
- `Q` / `Esc` — Quit

---

## Rendering Offline Clips (`--record-out`)

Render any 16:9 or 9:16 portrait video through VanishCam's real segmentation + 3D smoke engine (deterministic virtual clock, preserves input dimensions & FPS, never modifies your saved config):

```bash
# Auto-detect gesture in a clip and vanish into an empty-room image
uv run vanish-cam --video clip.mp4 --record-out out.mp4 --no-vcam \
  --gesture peace --effect poof --bg-mode real --bg-image empty_room.jpg --no-reappear

# Or force exact vanish timestamp (seconds) into a Virtual BG
uv run vanish-cam --video clip.mp4 --record-out out.mp4 --no-vcam \
  --bg-mode virtual --vanish-at 2.5 --no-reappear
```

---

## Using With Microsoft Teams Virtual Backgrounds

Pick your virtual background **inside VanishCam** (`Virtual BG` → **Choose…** opens directly in Teams' saved backgrounds folder on macOS) and set **Teams → Video effects → None**. That way your vanish smoke renders seamlessly *over* your virtual background without Teams clipping the smoke cloud.

---

## Development & Tests

```bash
# Run full automated test suite (gestures, call-leave matching, offline render, background leak isolation, VFX, IPC, privacy & memory)
uv run pytest -v

# Re-bake 3D volumetric raymarched VFX assets from C++ source (optional)
clang++ -O3 -std=c++17 -pthread scripts/bake_vfx.cpp -o .build/bake_vfx
.build/bake_vfx .build/smoke_poof_3d.bin poof
uv run python -c 'import struct,numpy as np,pathlib; raw=pathlib.Path(".build/smoke_poof_3d.bin").read_bytes(); n,w,h=struct.unpack("<iii",raw[:12]); np.savez_compressed("assets/smoke_poof_3d.npz", frames=np.frombuffer(raw[12:],np.uint8).reshape(n,h,w,4))'
```

## License

[MIT](LICENSE)
