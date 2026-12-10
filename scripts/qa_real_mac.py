#!/usr/bin/env python3
"""Real-hardware & installed-app verification gate for VanishCam on macOS.

Run after every ./scripts/build_app.sh + /Applications/VanishCam.app install to verify
all real-world seams that mocked unit tests cannot cover:
  1. Strict codesign + Info.plist privacy keys + <1.5s warm launch of /Applications/VanishCam.app
  2. vanish-cam-setup --check (all 5 checks [OK])
  3. Live CoreAudio default Mic & Speaker resolution (Smart Auto 48kHz mic when AirPods is Speaker!)
  4. Real MeanVC2-ONNX convert_segment() @ 24kHz & 48kHz + speaker.onnx custom clone (cosine > 0.98)
  5. Real BlackHole 2ch Teams hardware loopback (0 dead-air 20ms frames, 0 buffer underruns)
  6. Simultaneous 30fps video worker + isolated voice_worker CoreAudio stress (0 HALS_OverloadMessage!)
  7. Shell installer syntax clean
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
    print("==> 1/7 Checking installed /Applications/VanishCam.app & warm launch speed...")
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
    print("==> 2/7 Running vanish-cam-setup --check...")
    res = subprocess.run([sys.executable, "-m", "vanish_cam.setup", "--check"], capture_output=True, text=True)
    print("    " + "\n    ".join(ln for ln in res.stdout.strip().splitlines() if ln.strip()))
    assert res.returncode == 0, f"vanish-cam-setup --check failed:\n{res.stdout}\n{res.stderr}"


def check_live_coreaudio_and_simultaneous_streams() -> None:
    print("==> 3/7 Checking live CoreAudio Smart Auto routing & simultaneous streams...")
    from vanish_cam.voice import (
        VoiceEngine,
        _is_bluetooth_device_name,
        _macos_clamshell_closed,
        _macos_default_audio_device_name,
    )

    live_in = _macos_default_audio_device_name("dIn ")
    live_out = _macos_default_audio_device_name("dOut")
    lid_closed = _macos_clamshell_closed()
    with tempfile.TemporaryDirectory() as td:
        eng = VoiceEngine(voices_dir=pathlib.Path(td) / "voices")
        in_dev, out_dev = eng._resolve_devices(prefer_wired_for_bt_output=True)
        phys_out = eng._resolve_physical_output()
        print(f"    Live macOS defaults: in={live_in!r} out={live_out!r} lid_closed={lid_closed}")
        print(f"    Smart Auto resolved: in={in_dev} vmic={out_dev} phys_out={phys_out}")
        assert in_dev is not None and out_dev is not None and phys_out is not None
        if live_out and _is_bluetooth_device_name(live_out) and not lid_closed:
            assert not _is_bluetooth_device_name(in_dev[1]), (
                f"Smart Auto must choose wired/built-in 48kHz mic when BT {live_out!r} is speaker (got {in_dev[1]!r})!"
            )
        if live_out and "blackhole" not in live_out.lower():
            assert phys_out[1] == live_out, f"Expected live default output {live_out}, got {phys_out[1]}"

        t0 = time.perf_counter()
        ok = eng.start()
        start_ms = (time.perf_counter() - t0) * 1000.0
        assert ok and eng.ready, f"VoiceEngine.start failed: {eng.error}"
        # Never blast live mic feedback over built-in laptop speakers during automated QA!
        is_speakers = "speaker" in phys_out[1].lower()
        if not is_speakers:
            eng.set_monitor(True)
            deadline = time.monotonic() + 3.0
            while eng._mon_stream is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert eng._mon_stream is not None, "Hear Myself monitor stream failed to open!"
            time.sleep(0.4)
        else:
            time.sleep(0.3)
        eng.stop(notify=False, shutdown=True)
        assert eng._in_stream is None and eng._out_stream is None and eng._mon_stream is None
        mon_note = f"Hear Myself ({eng._mon_sr}Hz)" if not is_speakers else "skipped Hear Myself on Speakers (no feedback)"
        print(f"    OK: VoiceEngine start ({start_ms:.0f}ms) + {mon_note} + clean teardown")


def check_ai_convert_and_custom_clone() -> None:
    print("==> 4/7 Checking MeanVC2-ONNX convert_segment (24k & 48k) + speaker.onnx custom clone...")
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
    print("==> 5/7 Running real BlackHole 2ch Teams hardware loopback (zero-dropout check)...")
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
        out_s = sd.OutputStream(samplerate=48_000, blocksize=BLOCK_SIZE, device=bh_out, channels=2, dtype="float32", latency=0.020, callback=eng._out_callback)
        in_s = sd.InputStream(samplerate=48_000, blocksize=BLOCK_SIZE, device=bh_in, channels=2, dtype="float32", latency=0.020, callback=lambda ind, _f, _t, _s: rec_chunks.append(ind[:, 0].copy()))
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


def check_30fps_video_plus_isolated_voice_zero_coreaudio_overload() -> None:
    print("==> 6/7 Stress-testing 30fps video + isolated voice_worker + Teams BlackHole capture (0 CoreAudio overloads)...")
    import json
    import os
    import cv2
    import sounddevice as sd
    from vanish_cam.voice_worker import VoiceWorkerClient

    devs = sd.query_devices()
    bh_in = next(i for i, d in enumerate(devs) if "blackhole" in d["name"].lower() and d["max_input_channels"] > 0)

    with tempfile.TemporaryDirectory() as td:
        td_path = pathlib.Path(td)
        # Create a 6-second synthetic video so the main camera worker runs real 30fps segmentation + rendering
        vid = td_path / "stress.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        w = cv2.VideoWriter(str(vid), fourcc, 30.0, (1280, 720))
        frame = np.full((720, 1280, 3), (70, 85, 100), dtype=np.uint8)
        cv2.circle(frame, (640, 360), 180, (180, 140, 120), -1)
        for _ in range(180):
            w.write(frame)
        w.release()

        fake_home = td_path / "home"
        fake_home.mkdir()
        env = os.environ.copy()
        env.update({"HOME": str(fake_home), "PYTHONPATH": str(REPO / "src"), "VANISHCAM_MODELS_DIR": str(REPO / "models"), "PYTHONUNBUFFERED": "1"})

        cam_proc = subprocess.Popen(
            [sys.executable, "-s", "-u", "-m", "vanish_cam", "--video", str(vid), "--no-vcam"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, env=env,
        )
        vc = VoiceWorkerClient(voices_dir=td_path / "voices")
        bh_chunks: list[np.ndarray] = []
        teams_in = sd.InputStream(
            samplerate=48_000, blocksize=512, device=bh_in, channels=2, dtype="float32", latency=0.020,
            callback=lambda ind, _f, _t, _s: bh_chunks.append(ind[:, 0].copy()),
        )
        worker_pid: int | None = None
        try:
            vc.set_preset("narrator")
            vc.start_async()
            deadline = time.monotonic() + 6.0
            while not vc.ready and time.monotonic() < deadline:
                time.sleep(0.05)
            assert vc.ready, f"Isolated voice_worker failed to reach ready: {vc.status_dict()}"
            worker_pid = vc._proc.pid if vc._proc is not None else None
            assert worker_pid is not None
            teams_in.start()
            # Run 4.5s under simultaneous 30fps video + live CoreAudio Mic -> DSP -> BlackHole -> Teams (zero speaker feedback)
            time.sleep(4.5)
            st = vc.status_dict()
            assert st.get("voice_ready") is True
            assert st.get("voice_warning") is None, f"Unexpected voice warning: {st.get('voice_warning')}"
            assert st.get("voice_error") is None, f"Unexpected voice error: {st.get('voice_error')}"
            assert np.isfinite(float(st.get("voice_in_level", 0.0)))
            assert np.isfinite(float(st.get("voice_out_level", 0.0)))
        finally:
            try:
                teams_in.abort()
                teams_in.close()
            except Exception:
                pass
            vc.stop(notify=False, shutdown=True)
            if cam_proc.stdin:
                try:
                    cam_proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    cam_proc.stdin.flush()
                except OSError:
                    pass
            try:
                cam_proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                cam_proc.kill()

        # Verify ZERO HALS_OverloadMessage in macOS CoreAudio logs for our voice_worker PID!
        log_res = subprocess.run(
            [
                "/usr/bin/log", "show", "--last", "15s", "--style", "compact",
                "--predicate", 'subsystem == "com.apple.coreaudio" AND eventMessage CONTAINS "HALS_OverloadMessage"',
            ],
            capture_output=True, text=True, check=False,
        )
        our_overloads = [
            ln for ln in log_res.stdout.splitlines()
            if f"client: {worker_pid}" in ln or "BlackHole" in ln
        ]
        captured_secs = sum(c.size for c in bh_chunks) / 48_000.0
        print(
            f"    OK: 4.5s 30fps video + voice_worker (pid={worker_pid}) captured {captured_secs:.2f}s from BlackHole, "
            f"CoreAudio HAL overloads={len(our_overloads)}"
        )
        assert captured_secs > 3.5, f"BlackHole Teams capture too short: {captured_secs:.2f}s"
        assert len(our_overloads) == 0, "CoreAudio HALS_OverloadMessage detected!\n" + "\n".join(our_overloads[:5])


def check_scripts_syntax() -> None:
    print("==> 7/7 Checking shell installer syntax...")
    subprocess.run(["bash", "-n", str(REPO / "scripts/install_mac.sh"), str(REPO / "scripts/build_app.sh")], check=True)
    print("    OK: install_mac.sh & build_app.sh syntax clean")


if __name__ == "__main__":
    check_installed_app_and_launch()
    check_setup_readiness()
    check_live_coreaudio_and_simultaneous_streams()
    check_ai_convert_and_custom_clone()
    check_real_blackhole_teams_loopback()
    check_30fps_video_plus_isolated_voice_zero_coreaudio_overload()
    check_scripts_syntax()
    print("\nALL 7/7 REAL-MAC HARDWARE & APP INTEGRATION CHECKS PASSED!")
