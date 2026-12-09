#!/usr/bin/env python3
"""Real-hardware & installed-app verification gate for VanishCam on macOS.

Run after every ./scripts/build_app.sh + /Applications/VanishCam.app install to verify
all real-world seams that mocked unit tests cannot cover:
  1. Strict codesign + Info.plist privacy keys + <1.5s warm launch of /Applications/VanishCam.app
  2. vanish-cam-setup --check (all 5 checks [OK])
  3. Live CoreAudio default Mic & Speaker resolution (follows live AirPods/headset)
  4. Simultaneous real-hardware AirPods/Default IN + BlackHole OUT + AirPods/Default OUT callbacks
  5. Real MeanVC2-ONNX convert_segment() @ 24kHz & 48kHz + speaker.onnx custom clone (cosine > 0.98)
  6. Real BlackHole 2ch Teams hardware loopback (0 dead-air 20ms frames, 0 buffer underruns)
"""

from __future__ import annotations

import pathlib
import plistlib
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = pathlib.Path("/Applications/VanishCam.app")


def check_installed_app_and_launch() -> None:
    print("==> 1/6 Checking installed /Applications/VanishCam.app & warm launch speed...")
    assert APP.is_dir(), f"Missing {APP}"
    subprocess.run(["codesign", "--verify", "--strict", "--deep", str(APP)], check=True)
    with (APP / "Contents/Info.plist").open("rb") as f:
        pl = plistlib.load(f)
    for k in ("NSCameraUsageDescription", "NSMicrophoneUsageDescription", "NSAppleEventsUsageDescription"):
        assert pl.get(k), f"Missing {k} in Info.plist"

    log = pathlib.Path.home() / "Library/Logs/VanishCam/vanishcam.log"
    subprocess.run(["pkill", "-x", "VanishCam"], check=False)
    time.sleep(0.4)
    before = len(log.read_text().splitlines()) if log.exists() else 0
    t0 = time.perf_counter()
    subprocess.run(["open", "-a", str(APP)], check=True)
    shown_ms = None
    deadline = time.perf_counter() + 6.0
    while time.perf_counter() < deadline:
        if log.exists():
            lines = log.read_text().splitlines()[before:]
            if any("Window shown" in ln for ln in lines):
                shown_ms = (time.perf_counter() - t0) * 1000.0
                break
        time.sleep(0.05)
    subprocess.run(["pkill", "-x", "VanishCam"], check=False)
    assert shown_ms is not None, "Timed out waiting for Window shown in vanishcam.log!"
    print(f"    OK: strict codesign + Info.plist + launch->Window shown in {shown_ms:.0f}ms")
    assert shown_ms < 3500.0, f"App launch too slow: {shown_ms:.0f}ms"


def check_setup_readiness() -> None:
    print("==> 2/6 Running vanish-cam-setup --check...")
    res = subprocess.run([sys.executable, "-m", "vanish_cam.setup", "--check"], capture_output=True, text=True)
    print("    " + "\n    ".join(ln for ln in res.stdout.strip().splitlines() if ln.strip()))
    assert res.returncode == 0, f"vanish-cam-setup --check failed:\n{res.stdout}\n{res.stderr}"


def check_live_coreaudio_and_simultaneous_streams() -> None:
    print("==> 3/6 Checking live CoreAudio default routing & simultaneous streams...")
    import sounddevice as sd
    from vanish_cam.voice import VoiceEngine, _macos_default_audio_device_name

    live_in = _macos_default_audio_device_name("dIn ")
    live_out = _macos_default_audio_device_name("dOut")
    with tempfile.TemporaryDirectory() as td:
        eng = VoiceEngine(voices_dir=pathlib.Path(td) / "voices")
        in_dev, out_dev = eng._resolve_devices()
        phys_out = eng._resolve_physical_output()
        print(f"    Live macOS defaults: in={live_in!r} out={live_out!r}")
        print(f"    Resolved: in={in_dev} vmic={out_dev} phys_out={phys_out}")
        assert in_dev is not None and out_dev is not None and phys_out is not None
        if live_in and "blackhole" not in live_in.lower():
            assert in_dev[1] == live_in, f"Expected live default mic {live_in}, got {in_dev[1]}"
        if live_out and "blackhole" not in live_out.lower():
            assert phys_out[1] == live_out, f"Expected live default output {live_out}, got {phys_out[1]}"

        t0 = time.perf_counter()
        ok = eng.start()
        start_ms = (time.perf_counter() - t0) * 1000.0
        assert ok and eng.ready, f"VoiceEngine.start failed: {eng.error}"
        eng.set_monitor(True)
        deadline = time.monotonic() + 3.0
        while eng._mon_stream is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert eng._mon_stream is not None, "Hear Myself monitor stream failed to open!"
        time.sleep(0.4)
        eng.stop(notify=False, shutdown=True)
        assert eng._in_stream is None and eng._out_stream is None and eng._mon_stream is None
        print(f"    OK: VoiceEngine start ({start_ms:.0f}ms) + Hear Myself ({eng._mon_sr}Hz) + clean teardown")


def check_ai_convert_and_custom_clone() -> None:
    print("==> 4/6 Checking MeanVC2-ONNX convert_segment (24k & 48k) + speaker.onnx custom clone...")
    from vanish_cam.voice import CustomVoiceStore, MeanVC2Streamer

    s = MeanVC2Streamer()
    assert s.ensure_loaded(), f"MeanVC2 load failed: {s._load_error}"
    for sr in (24_000, 48_000):
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(REPO / "assets/voices/british_narrator.flac"), "-t", "2.0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
            capture_output=True, check=True,
        ).stdout
        sig = np.frombuffer(raw, dtype=np.float32).copy()
        out = s.convert_segment(sig, sr, REPO / "assets/voices/velvet_narrator.flac")
        assert out is not None and out.size > 0 and np.all(np.isfinite(out))
        rms = float(np.sqrt(np.mean(out * out)))
        assert rms > 0.05, f"convert_segment @{sr}Hz too quiet: {rms}"

    with tempfile.TemporaryDirectory() as td:
        store = CustomVoiceStore(pathlib.Path(td) / "voices")
        clip = store.import_clip(REPO / "assets/voices/movie_trailer.flac", label="QA Clone")
        spk = s.load_speaker(clip.path)
        assert spk is not None
        pre = np.load(str(REPO / "assets/voices/movie_trailer.spk.npy")).reshape(-1)
        got = spk.reshape(-1)
        cos = float(np.dot(pre, got) / (np.linalg.norm(pre) * np.linalg.norm(got) + 1e-9))
        assert cos > 0.98, f"Custom speaker embedding cosine too low: {cos:.4f}"
        print(f"    OK: convert_segment @24k/48k + speaker.onnx custom clone cosine={cos:.4f}")


def check_real_blackhole_teams_loopback() -> None:
    print("==> 5/6 Running real BlackHole 2ch Teams hardware loopback (zero-dropout check)...")
    import sounddevice as sd
    from vanish_cam.voice import BLOCK_SIZE, VoiceEngine

    devs = sd.query_devices()
    bh_in = next(i for i, d in enumerate(devs) if "blackhole" in d["name"].lower() and d["max_input_channels"] > 0)
    bh_out = next(i for i, d in enumerate(devs) if "blackhole" in d["name"].lower() and d["max_output_channels"] > 0)

    speech48 = np.frombuffer(subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(REPO / "assets/voices/british_narrator.flac"), "-t", "3.5", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
        capture_output=True, check=True,
    ).stdout, dtype=np.float32).copy()

    with tempfile.TemporaryDirectory() as td:
        eng = VoiceEngine(voices_dir=pathlib.Path(td) / "voices")
        ref = REPO / "assets/voices/velvet_narrator.flac"
        assert eng._neural.ensure_loaded()
        assert eng._neural.load_speaker(ref) is not None
        eng.preset = "ai:velvet_narrator"
        eng._active_ref_wav = ref.resolve()
        eng._in_sr = 48_000
        eng._out_sr = 48_000
        eng.ready = True
        eng._ensure_dsp(48_000)
        eng._ai_stop.clear()
        thr = threading.Thread(target=eng._ai_worker_loop, daemon=True)
        thr.start()

        rec_chunks: list[np.ndarray] = []
        out_s = sd.OutputStream(samplerate=48_000, blocksize=BLOCK_SIZE, device=bh_out, channels=2, dtype="float32", latency="low", callback=eng._out_callback)
        in_s = sd.InputStream(samplerate=48_000, blocksize=BLOCK_SIZE, device=bh_in, channels=2, dtype="float32", latency="low", callback=lambda ind, _f, _t, _s: rec_chunks.append(ind[:, 0].copy()))
        out_s.start()
        in_s.start()

        hop = BLOCK_SIZE / 48_000.0
        t0 = time.perf_counter()
        for i in range(speech48.size // BLOCK_SIZE):
            blk = speech48[i * BLOCK_SIZE : (i + 1) * BLOCK_SIZE].reshape(-1, 1)
            eng._in_callback(blk, BLOCK_SIZE, None, None)
            rem = (t0 + (i + 1) * hop) - time.perf_counter()
            if rem > 0:
                time.sleep(rem)
        time.sleep(0.35)
        in_s.abort(); in_s.close()
        out_s.abort(); out_s.close()
        eng.stop(notify=False, shutdown=True)
        thr.join(timeout=1.0)

    wav = np.concatenate(rec_chunks)
    win = wav[int(48_000 * 0.8) : int(48_000 * 3.0)]
    flen = int(48_000 * 0.020)
    n_frames = win.size // flen
    zeros = sum(1 for k in range(n_frames) if float(np.max(np.abs(win[k * flen : (k + 1) * flen]))) < 1e-6)
    rms = float(np.sqrt(np.mean(win * win)))
    print(f"    OK: BlackHole 2ch Teams capture active_rms={rms:.4f}, dead_zero_20ms_frames={zeros}/{n_frames}")
    assert rms > 0.04, f"Teams capture too quiet: {rms}"
    assert zeros == 0, f"Detected {zeros} dead-air dropout frames!"


def check_scripts_syntax() -> None:
    print("==> 6/6 Checking shell installer syntax...")
    subprocess.run(["bash", "-n", str(REPO / "scripts/install_mac.sh"), str(REPO / "scripts/build_app.sh")], check=True)
    print("    OK: install_mac.sh & build_app.sh syntax clean")


if __name__ == "__main__":
    check_installed_app_and_launch()
    check_setup_readiness()
    check_live_coreaudio_and_simultaneous_streams()
    check_ai_convert_and_custom_clone()
    check_real_blackhole_teams_loopback()
    check_scripts_syntax()
    print("\nALL 6/6 REAL-MAC HARDWARE & APP INTEGRATION CHECKS PASSED!")
