<div align="center">

# VanishCam

**Disappear from Zoom, Microsoft Teams, or Google Meet in a real 3D cloud of smoke — 100% local, zero GPU, zero cloud.**

English · [简体中文](README_ZH.md)

[![GitHub Stars](https://img.shields.io/github/stars/Virtualriotc/Vanish-cam?style=flat&color=2b7fff)](https://github.com/Virtualriotc/Vanish-cam/stargazers)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platforms](https://img.shields.io/badge/Platform-macOS%2014%2B%20%7C%20Windows%20%7C%20Linux-1f2430)](README.md#quick-start)
[![Privacy](https://img.shields.io/badge/Privacy-100%25%20Offline%20%C2%B7%20Opt--In%20Mic-6e48ff)](README.md#privacy--architecture)

<br />

<img src="assets/demo.gif" alt="VanishCam live demo: flashing a peace sign vanishes you from a team video call in a 3D cloud of smoke" width="780" />

<br />

*Flash a **✌️ Peace Sign**, **🙏 Namaste**, or **👋 Wave** → vanish in real 0% GPU 3D volumetric smoke → optionally leave the call automatically.*

</div>

---

## Why VanishCam?

- **3 Hot-Swappable Vanish Gestures:**
  - **✌️ Peace Sign** — Classic "peace-out disappear" trigger; handles tilted hands and occluded tucked knuckles while rejecting pointing, 3-finger counts, rock-on, and open palms.
  - **🙏 Namaste** — Dual-engine pressed-palm detection (native **Apple Vision ANE** hand pose on macOS + `PoseLandmarker` face-zone guards) that rejects hands on cheeks, mouth covers, chin-rests, and talking.
  - **👋 Wave Goodbye** — Hysteresis oscillation tracker requiring 2 crisp horizontal open-palm swings (ignores static raised hands, talking, slow leans, and fists).
  - Flash the same gesture again to smoothly re-appear.
- **Optional "Leave Call After Vanish" (Opt-In, OFF by Default):**
  - Cleanly leaves your active **Microsoft Teams**, **Zoom**, or **Google Meet** call right after the smoke animation completes.
  - **macOS:** Native Accessibility (`AXUIElement` + `CGEvent`), verifies the target app is frontmost, and clicks Zoom's explicit **Leave Meeting** button (never sends a blind Enter that could end a meeting for everyone).
  - **Windows:** Pure `ctypes` Win32 foreground-verified shortcuts (Teams `Ctrl+Shift+H`, Zoom active-meeting `Alt+Q`, verified Meet tab `Ctrl+W`).
- **3 Pure-CPU 3D Volumetric Animations (`0% GPU`):**
  - **Smoke Poof** *(default)* — 54-frame raymarched 3D volumetric magician smoke cloud that engulfs your silhouette and drifts into mist.
  - **Soft Mist** — Minimal vapor dissolve for corporate calls.
  - **Dust Devil** — 48-frame 3D volumetric swirling tornado vortex.
- **Optional Extra — Built-In Voice Studio (`v0.5.1`, 100% Local & Opt-In):**
  - **Isolated Audio Subprocess + Smart Auto Mic (Teams / AirPods Hardened):** Runs CoreAudio in a dedicated process separate from 30 fps video (zero HAL overloads), auto-selects your `48 kHz` MacBook/USB mic when AirPods are your speaker so AirPods stay in stereo A2DP, shows a live VU meter, and alerts you immediately if Teams hijacks `BlackHole 2ch` as your Speaker. *(In Teams → Settings → Devices → Custom Setup: keep **Speaker** on AirPods/Speakers, **Microphone** on `BlackHole 2ch`, and **Noise suppression** set to `Off` or `Low`.)*
  - **8 Instant `<35ms` Studio Voices (`<0.5%` CPU, zero GPU):** `Normal Mic`, `Podcast Pro` (broadcast mic EQ), `Cinema Narrator` (deep chest-resonance broadcast voice), `Dark Helmet`, `1940s Radio`, `Helium`, `Cyber Droid`, and `God Voice`.
  - **Live Streaming Neural AI Voices (`MeanVC2-ONNX int8`, zero PyTorch):** 3 built-in CC0 Public Domain narrators (**✨ Velvet Narrator**, **✨ Movie Trailer**, **✨ British Narrator**) + **+ Drop 10s Clip…** / **Record 8s** for any local speech clip. Cold-loads in `~290ms`, converts 120ms streaming chunks in `~40ms` on CPU (`~0.5s` end-to-end streaming latency), and caches `1 KB` speaker embeddings locally (`0600`).
  - **Smoke Poof SFX + `Test 4s` Preview** — hear your altered voice on speakers before even installing a virtual mic, and optionally fire a smoke-poof SFX into your call when you vanish.
- **Native macOS App + First-Run Setup Guide:**
  - Fixed `704×556` live 16:9 preview & control window + lightweight menu bar dropdown (`0.0% CPU` when turned off).
  - Built-in **3-step Guided Setup** (camera, OBS virtual camera & optional BlackHole virtual mic 1-click installer → gesture, background & effect picker → live test bar).
  - 1-click built-in backgrounds (**Mountains**, **Office**, **Studio**), DSLR **Blur**, **Real Room**, or **Choose…** for any custom HEIC/PNG/JPG/WebP image (defaults directly to Teams' Backgrounds folder on macOS).

<p align="center">
  <img src="assets/app_preview.jpg" alt="VanishCam native macOS app control panel" width="680" />
</p>

---

## Privacy & Architecture

| Component | macOS (Apple Silicon) | Windows & Linux |
|---|---|---|
| **Person Segmentation** | Native Apple Vision ANE (`VNGeneratePersonSegmentationRequest`, ~68 FPS) | MediaPipe 6-class `selfie_multiclass_256x256` + Guided Filter |
| **Gesture Tracking** | Native Apple Vision ANE Hand Pose (`~6.8 ms`) + `PoseLandmarker` | MediaPipe `HandLandmarker` + `PoseLandmarker` |
| **3D Smoke VFX** | Pre-raymarched C++ volumetric sprite sheets (`0% GPU`) | Pre-raymarched C++ volumetric sprite sheets (`0% GPU`) |
| **Voice Studio** | 8 instant `<35ms` DSP voices + streaming `MeanVC2-ONNX` (zero PyTorch) | 8 instant `<35ms` DSP voices + streaming `MeanVC2-ONNX` (CPU) |
| **Microphone / Cloud** | **Opt-In Local Only** (OFF at launch, zero cloud uploads, `0600` local clips) | **Opt-In Local Only** (OFF at launch, zero cloud uploads) |
| **Model Integrity** | SHA-256 verified vision models on download and startup | SHA-256 verified vision models on download and startup |

---

## Quick Start

### Prerequisites

1. **[uv](https://docs.astral.sh/uv/)** and Python 3.11 or 3.12 (`install_mac.sh` and `install_win.ps1` handle Python setup automatically).
2. **Virtual Camera Driver (for Teams / Zoom / Meet video):**
   - **macOS:** `brew install --cask obs` *(only its virtual camera driver is used — OBS stays closed during calls)*.
   - **Windows:** `winget install OBSProject.OBSStudio`
   - **Linux:** `sudo apt install v4l2loopback-dkms && sudo modprobe v4l2loopback exclusive_caps=1`
3. **Virtual Microphone Driver (optional — only needed to route Voice Studio into calls):**
   - **macOS:** `brew install blackhole-2ch && sudo killall -9 coreaudiod` *(or click **Install** inside VanishCam's setup / Voice Studio; also available as a `.pkg` at [existential.audio/blackhole](https://existential.audio/blackhole/))*.
   - **Windows:** `winget install VB-Audio.VBCABLE`

---

### macOS (1-Command Native App Install — Humans & AI Agents)

> Requires **macOS 14+ (Apple Silicon)** and Xcode Command Line Tools (`xcode-select --install`).

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam

# Standard install (Camera + 3D Smoke + 8 instant Studio Voices):
./scripts/install_mac.sh

# OR Full install (also installs BlackHole 2ch virtual mic + ffmpeg + 10s AI Voice Cloning):
./scripts/install_mac.sh --full
```

> **Tip for AI coding agents / scripts:** Pass `--no-launch` to avoid opening the GUI window automatically, and run `uv run vanish-cam-setup --check` at any time to verify vision models, OBS Virtual Camera, BlackHole 2ch, `ffmpeg`, and `voice-ai` status.

`install_mac.sh` creates the Python environment, downloads & SHA-256 verifies vision models, compiles `VanishCam.app`, installs it into `/Applications` (or `~/Applications`), and opens the 3-step setup guide.

**One-Time Call App Setup (Teams / Zoom / Meet):**
1. **Video:** Open **OBS Studio** once, quit OBS (`Cmd+Q`), and enable **OBS Virtual Camera** in **System Settings → General → Login Items & Extensions → Camera Extensions (`ⓘ`)**.
2. **Voice (optional):** Install & activate `BlackHole 2ch` (via `--full`, `brew install blackhole-2ch && sudo killall -9 coreaudiod`, or the in-app **Install** button).
3. Quit (`Cmd+Q`) and reopen Teams / Zoom / Chrome once, then select:
   - **Camera:** `OBS Virtual Camera`
   - **Microphone:** `BlackHole 2ch` *(when Voice Studio is enabled)*

**Global macOS Hotkeys:**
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
# Optional: add -WithVoiceAI for local 10s AI voice cloning (CUDA / CPU)
```

Creates console-free (`pythonw.exe`) **Desktop** and **Start Menu** shortcuts and launches VanishCam. Open OBS once → **Start Virtual Camera** → **Stop Virtual Camera** → close OBS, then pick **OBS Virtual Camera** in Teams / Zoom / Meet.

---

### Linux (Interactive Window)

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
uv sync
uv run vanish-cam-setup
uv run vanish-cam --gui
```

**Keyboard Controls (`--gui` mode on Windows & Linux):**
`V` Vanish / Re-appear · `T` Cycle Gesture (`namaste` / `peace` / `wave`) · `M` Background Mode · `E` Effect Style · `B` Capture Room · `G` Toggle Gesture · `L` Toggle Leave Call · `Q`/`Esc` Quit

---

## Offline Video Renderer (`--record-out`)

Run any 16:9 or 9:16 portrait MP4 straight through VanishCam's real segmentation + 3D smoke engine (deterministic virtual clock, preserves resolution & FPS, never touches your saved config):

```bash
# Auto-detect gesture and vanish into an empty-room frame
uv run vanish-cam --video clip.mp4 --record-out out.mp4 --no-vcam \
  --gesture peace --effect poof --bg-mode real --bg-image empty_room.jpg --no-reappear

# Or trigger at an exact timestamp (seconds) into a Virtual BG
uv run vanish-cam --video clip.mp4 --record-out out.mp4 --no-vcam \
  --bg-mode virtual --vanish-at 2.5 --no-reappear
```

---

## Using With Microsoft Teams Virtual Backgrounds

Pick your virtual background **inside VanishCam** (`Virtual BG` → **Choose…** opens directly in Teams' saved backgrounds folder on macOS) and set **Teams → Video effects → None** so your 3D smoke cloud renders cleanly over your background without Teams clipping it.

---

## FAQ

- **Does OBS Studio have to stay open during calls?**  
  No. VanishCam only uses the system OBS Virtual Camera driver — open OBS once during setup, enable the macOS Camera Extension, and quit OBS (`Cmd+Q`).
- **Why does 3D smoke use 0% GPU?**  
  All three volumetric animations (`Smoke Poof`, `Soft Mist`, `Dust Devil`) are pre-raymarched offline from `scripts/bake_vfx.cpp` into compact RGBA sprite sheets and composited on CPU, so they never fight Zoom/Teams hardware video encoding.
- **Does VanishCam access my microphone or send data to the cloud?**  
  Nothing is ever sent to the cloud. Microphone access is **strictly opt-in and OFF by default** — VanishCam never opens your mic until you explicitly enable **Voice Studio**, click **Test 4s**, or record a local 8s reference clip (stored privately at `0700`/`0600` on your Mac).
- **How does 10-second AI voice cloning work without shipping celebrity voices?**  
  We never bundle copyrighted audio. Inside **Voice Studio**, pick one of the 3 built-in Public Domain narrators (`✨ Velvet Narrator`, `✨ Movie Trailer`, `✨ British Narrator`) or click **+ Drop 10s Clip…** / **Record 8s** from your mic. Streaming conversion runs 100% locally via `MeanVC2-ONNX` (`onnxruntime`, SHA-256 verified on download, `~0.5s` end-to-end streaming latency, zero PyTorch). For zero-noticeable-lag live back-and-forth calls, use the `<35ms` Instant Studio Voices.
- **Will touching my face or talking with my hands trigger a vanish?**  
  No. Dedicated pose/hand geometry guards reject chin rests, mouth covers, cheek touches, pointing, and normal talking gestures — and when turned off in the menu bar, VanishCam uses `0.0% CPU` and releases your webcam completely.

---

## Development & Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
# Run full automated test suite (34 unit, voice DSP, gesture, IPC, offline render & privacy tests)
uv run pytest -v

# Re-bake 3D volumetric raymarched VFX assets from C++ source (optional)
clang++ -O3 -std=c++17 -pthread scripts/bake_vfx.cpp -o .build/bake_vfx
.build/bake_vfx .build/smoke_poof_3d.bin poof
uv run python -c 'import struct,numpy as np,pathlib; raw=pathlib.Path(".build/smoke_poof_3d.bin").read_bytes(); n,w,h=struct.unpack("<iii",raw[:12]); np.savez_compressed("assets/smoke_poof_3d.npz", frames=np.frombuffer(raw[12:],np.uint8).reshape(n,h,w,4))'
```

## License

[MIT](LICENSE)
