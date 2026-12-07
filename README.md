# VanishCam

**Disappear from any video call with a Namaste (🙏) gesture — in a smooth 3D cloud of smoke, while staying in the call with your mic untouched.**

<p align="center">
  <img src="assets/demo.gif" alt="VanishCam live demo: hold Namaste on a video call and vanish in a 3D cloud of smoke" width="760" />
</p>

Works locally with **Microsoft Teams**, **Zoom**, **Google Meet**, and **Discord** on **macOS (Apple Silicon, macOS 14+)**, **Windows (x64)**, and **Linux (x64 / arm64)** — 100% offline, 0% GPU, zero cloud calls, zero microphone access.

---

## Highlights

- **Native macOS App + Clean Menu Bar Dropdown:**
  - Opens directly into a sleek `704×556` live 16:9 preview & control window (shows in Dock and `Cmd+Tab`), plus a lightweight native macOS menu bar dropdown.
  - Instant **On / Off** toggle (`0.0% CPU` when off — Python CV worker doesn't run until turned on).
  - 1-click built-in backgrounds (**Mountains**, **Office**, **Studio**) or **Choose…** for any custom HEIC/PNG/JPG/WebP image (defaults directly to Teams' Backgrounds folder on macOS).
  - 1-click animation switcher (**Smoke Poof**, **Soft Mist**, **Dust Devil**) and **Namaste Gesture** toggle.
- **3 Selectable Vanish Animations (0% GPU, pure CPU):**
  - **Smoke Poof** *(default)* — Snappy 54-frame 3D volumetric magician smoke cloud that cleanly engulfs your silhouette and drifts away into soft mist.
  - **Soft Mist** — Minimal, understated vapor dissolve for corporate calls.
  - **Dust Devil** — Classic 48-frame 3D volumetric swirling tornado vortex.
- **Studio Virtual Backgrounds & DSLR Bokeh Blur (No Green Screen Needed):**
  - **macOS:** Native **Apple Vision ANE** (`VNGeneratePersonSegmentationRequest`) keeps 100% of hair, ears, and earbuds crisp at ~68 FPS with zero room leak.
  - **Windows / Linux:** MediaPipe 6-class `selfie_multiclass_256x256` segmenter + largest-connected-component isolation + edge-preserving Guided Filter + motion-aware EMA.
  - Dedicated background gesture thread keeps camera FPS smooth.
- **Reliable Dual-Engine Namaste Detection (🙏):**
  - **macOS:** Native **Apple Vision ANE** hand pose (`VNDetectHumanHandPoseRequest`, `~6.8 ms/frame`) resolves both pressed palms separately even edge-on, angled, or half-clipped, paired with `PoseLandmarker` face-zone guards (~0.32s hold).
  - **Windows / Linux:** MediaPipe `HandLandmarker` + `PoseLandmarker` dual fallback.
  - Rejects hands on cheeks, hands covering mouth/nose, chin-rests, and talking gestures. Hold Namaste again to smoothly re-appear.
- **Strict Privacy & Security:**
  - Never accesses or requests your microphone (`NSMicrophoneUsageDescription` absent).
  - All MediaPipe model files are SHA-256 verified on download and load.

---

## Quick Start

### Prerequisites

1. **[uv](https://docs.astral.sh/uv/)** (install: `curl -LsSf https://astral.sh/uv/install.sh | sh`) and Python 3.11 or 3.12 (uv downloads Python automatically if needed).
2. **Virtual Camera Driver:**
   - **macOS / Windows:** Install [OBS Studio](https://obsproject.com/) (only its virtual camera driver is used — OBS does **not** stay open).
     - macOS via Homebrew: `brew install --cask obs`
   - **Linux:** Install and load `v4l2loopback` (`sudo apt install v4l2loopback-dkms && sudo modprobe v4l2loopback exclusive_caps=1`).

---

### macOS (1-Command Install — Native Menu Bar App)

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

### Windows & Linux (Cross-Platform Interactive Window)

```bash
git clone https://github.com/Virtualriotc/Vanish-cam.git
cd Vanish-cam
uv sync
uv run vanish-cam-setup
uv run vanish-cam --gui
```

- **Windows:** Open **OBS Studio** once → click **Start Virtual Camera** → click **Stop Virtual Camera** → close OBS. Select **OBS Virtual Camera** in Teams / Zoom / Meet.
- **Linux:** Ensure `v4l2loopback` is loaded; `pyvirtualcam` connects automatically.

**Keyboard Controls (`--gui` mode):**
- `V` — Manual Vanish / Re-appear
- `M` — Cycle Background Mode (`virtual` → `blur` → `real`)
- `E` — Cycle Effect Style (`poof` → `mist` → `vortex`)
- `B` — Capture Empty Room (3s countdown)
- `G` — Toggle Namaste Gesture Trigger
- `Q` / `Esc` — Quit

---

## Using With Microsoft Teams Virtual Backgrounds

Pick your virtual background **inside VanishCam** (`Virtual BG` → **Choose…** opens directly in Teams' saved backgrounds folder on macOS) and set **Teams → Video effects → None**. That way your vanish smoke renders seamlessly *over* your virtual background without Teams clipping the smoke cloud.

---

## Development & Tests

```bash
# Run full automated test suite (gesture, background leak isolation, VFX, IPC, privacy & memory)
uv run pytest -v

# Re-bake 3D volumetric raymarched VFX assets from C++ source (optional)
clang++ -O3 -std=c++17 -pthread scripts/bake_vfx.cpp -o .build/bake_vfx
.build/bake_vfx .build/smoke_poof_3d.bin poof
uv run python -c 'import struct,numpy as np,pathlib; raw=pathlib.Path(".build/smoke_poof_3d.bin").read_bytes(); n,w,h=struct.unpack("<iii",raw[:12]); np.savez_compressed("assets/smoke_poof_3d.npz", frames=np.frombuffer(raw[12:],np.uint8).reshape(n,h,w,4))'
```

## License

[MIT](LICENSE)
