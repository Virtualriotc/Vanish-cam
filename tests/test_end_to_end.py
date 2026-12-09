"""Adversarial E2E subprocess IPC, security, resilience, and memory-leak tests."""

from __future__ import annotations

import gc
import json
import os
import stat
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest

from vanish_cam.engine import EVENT_PREFIX, EngineState, VanishEngine, fit_bgr_frame
from vanish_cam.vortex import DustDevilEffect, bounds_from_mask

ROOT = Path(__file__).resolve().parents[1]


def _fake_dirs(fake_home: Path) -> tuple[Path, Path]:
    if sys.platform == "darwin":
        return (
            fake_home / "Library" / "Application Support" / "VanishCam",
            fake_home / "Library" / "Caches" / "VanishCam",
        )
    if sys.platform == "win32":
        return (
            fake_home / "AppData" / "Roaming" / "VanishCam",
            fake_home / "AppData" / "Local" / "VanishCam" / "Cache",
        )
    return (
        fake_home / ".config" / "vanish-cam",
        fake_home / ".cache" / "vanish-cam",
    )


def _assert_private_mode(path: Path, expected_mode: int) -> None:
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == expected_mode


def test_opt_in_local_voice_privacy_boundary(tmp_path):
    # Only voice.py may touch local PortAudio (sounddevice); never pyaudio or cloud HTTP clients.
    for py_file in (ROOT / "src" / "vanish_cam").glob("*.py"):
        text = py_file.read_text()
        assert "pyaudio" not in text
        if py_file.name != "voice.py":
            assert "sounddevice" not in text
    voice_src = (ROOT / "src" / "vanish_cam" / "voice.py").read_text()
    for net_mod in ("requests", "httpx", "urllib", "websocket"):
        assert f"import {net_mod}" not in voice_src
    assert "NSMicrophoneUsageDescription" in (ROOT / "scripts" / "build_app.sh").read_text()

    from vanish_cam.voice import VoiceEngine

    ve = VoiceEngine(voices_dir=tmp_path / "voices")
    assert ve.enabled is False and ve.ready is False


def test_fit_bgr_frame_aspect_and_channels():
    # 4:3 grayscale -> 16:9 BGR center-cropped (not stretched)
    gray = np.full((480, 640), 100, dtype=np.uint8)
    out = fit_bgr_frame(gray, 1280, 720)
    assert out.shape == (720, 1280, 3) and out.dtype == np.uint8

    # Portrait BGRA -> 16:9 BGR
    bgra = np.full((1280, 720, 4), 150, dtype=np.uint8)
    out2 = fit_bgr_frame(bgra, 1280, 720)
    assert out2.shape == (720, 1280, 3) and out2.dtype == np.uint8


def test_long_call_memory_and_frame_budget():
    rng = np.random.default_rng(9)
    bg = rng.integers(60, 160, size=(720, 1280, 3), dtype=np.uint8)
    live = bg.copy()
    live[220:720, 420:860] = (70, 130, 195)
    mask = np.zeros((144, 256), dtype=np.float32)
    mask[44:144, 84:172] = 1.0

    fx = DustDevilEffect(1280, 720)
    fx.start(bounds_from_mask(mask), clean_bg=bg)

    # Warm up asset load & buffers before measuring heap delta
    _ = fx.render_transition(live, bg, mask, 0.5, appearing=False)
    _ = fx.apply_live_grain(bg)

    tracemalloc.start()
    gc.collect()
    snap_before = tracemalloc.take_snapshot()

    t0 = time.perf_counter()
    total_frames = 0
    out = None
    for _cycle in range(4):
        for p in np.linspace(0.0, 1.0, 20):
            out = fx.render_transition(live, bg, mask, float(p), appearing=False)
            total_frames += 1
        for _ in range(80):
            out = fx.apply_live_grain(bg)
            total_frames += 1
        for p in np.linspace(0.0, 1.0, 15):
            out = fx.render_transition(live, bg, mask, float(p), appearing=True)
            total_frames += 1

    del out
    gc.collect()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    snap_after = tracemalloc.take_snapshot()
    tracemalloc.stop()

    avg_ms = elapsed_ms / total_frames
    diff_bytes = sum(stat.size_diff for stat in snap_after.compare_to(snap_before, "filename"))
    assert avg_ms < 8.0, f"Amortized frame cost too high: {avg_ms:.2f} ms"
    assert diff_bytes < 256 * 1024, f"Potential memory leak: {diff_bytes / 1024:.1f} KB growth"


def test_constructor_validation_and_corrupt_background(tmp_path: Path):
    with pytest.raises(ValueError):
        VanishEngine(width=0, height=720)
    with pytest.raises(ValueError):
        VanishEngine(width=1280, height=720, fps=0)
    with pytest.raises(ValueError):
        VanishEngine(width=1279, height=720, no_vcam=False)
    with pytest.raises(ValueError):
        VanishEngine(hold_seconds=float("nan"))

    # Corrupt background.jpg must NOT crash startup
    corrupt_bg = tmp_path / "background.jpg"
    corrupt_bg.write_bytes(b"not-a-valid-jpeg")
    eng = VanishEngine(bg_path=corrupt_bg, no_vcam=True)
    assert eng._clean_bg is None


def test_vcam_failure_recovery_and_stalled_command_draining(tmp_path: Path):
    eng = VanishEngine(bg_path=tmp_path / "bg.jpg", preview_path=tmp_path / "prev.jpg", no_vcam=False)
    mock_vcam = MagicMock()
    mock_vcam.send.side_effect = RuntimeError("CMIO stream reset")
    eng._vcam = mock_vcam
    eng.vcam_ready = True

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    eng._send_vcam_safe(frame, now=10.0)
    assert eng._vcam is None
    assert eng.vcam_ready is False
    assert eng._next_vcam_reconnect_at > 10.0

    # Malformed commands must NEVER raise inside _handle_command
    for bad in (
        {"cmd": "capture_bg", "delay": "abc"},
        {"cmd": "capture_bg", "delay": float("inf")},
        {"cmd": "capture_bg", "delay": float("nan")},
        {"cmd": "set_camera", "index": -5},
        {"cmd": "set_camera", "index": "bad"},
        {"cmd": "set_gesture", "enabled": "false"},
        {"cmd": 123},
    ):
        eng._handle_command(bad, None, now=12.0)
    # Quit command works even with live_frame=None (stalled webcam!)
    eng._handle_command({"cmd": "quit"}, None, now=12.1)
    assert eng._stop_requested is True


def _write_test_video(path: Path) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 30.0, (1280, 720))
    assert writer.isOpened()
    base = np.full((720, 1280, 3), (150, 160, 168), dtype=np.uint8)
    cv2.rectangle(base, (90, 120), (350, 420), (110, 120, 130), -1)
    for i in range(45):
        frame = base.copy()
        cv2.ellipse(frame, (640 + (i % 4), 380), (72, 92), 0, 0, 360, (110, 145, 195), -1)
        cv2.ellipse(frame, (640, 620), (185, 160), 0, 0, 360, (55, 62, 70), -1)
        writer.write(frame)
    writer.release()


def _wait_event(proc: subprocess.Popen[str], predicate, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    assert proc.stdout is not None
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        if not line.startswith(EVENT_PREFIX):
            continue
        evt = json.loads(line[len(EVENT_PREFIX) :])
        if predicate(evt):
            return evt
    raise AssertionError("Timed out waiting for engine event")


def _spawn_engine(video_path: Path, fake_home: Path, extra_args: list[str] | None = None, models_dir: Path | None = None) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["VANISHCAM_MODELS_DIR"] = str(models_dir or (ROOT / "models"))
    env["HOME"] = str(fake_home)
    env["XDG_CONFIG_HOME"] = str(fake_home / ".config")
    env["XDG_CACHE_HOME"] = str(fake_home / ".cache")
    env["APPDATA"] = str(fake_home / "AppData" / "Roaming")
    env["LOCALAPPDATA"] = str(fake_home / "AppData" / "Local")
    env["PYTHONUNBUFFERED"] = "1"
    args = [sys.executable, "-s", "-u", "-m", "vanish_cam", "--video", str(video_path), "--no-vcam"]
    if extra_args:
        args.extend(extra_args)
    return subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def test_full_engine_ipc_adversarial_and_privacy_lifecycle(tmp_path: Path):
    video_path = tmp_path / "synthetic_room.mp4"
    _write_test_video(video_path)

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    support_dir, cache_dir = _fake_dirs(fake_home)
    # Plant a corrupt background.jpg before startup to verify resilient boot
    bg_file = support_dir / "background.jpg"
    bg_file.parent.mkdir(parents=True)
    bg_file.write_bytes(b"corrupt-data")

    proc = _spawn_engine(video_path, fake_home, ["--preview"])
    assert proc.stdin is not None

    def send_raw(line: str) -> None:
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    def send(cmd: dict) -> None:
        send_raw(json.dumps(cmd))

    try:
        # 1. Resilient startup despite corrupt background.jpg (boots in default Virtual BG mode; room bg rejected)
        ev0 = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE")
        assert ev0["bg_mode"] == "virtual"
        assert ev0["has_bg"] is True
        assert ev0["has_room_bg"] is False
        send({"cmd": "set_bg_mode", "mode": "real"})
        ev_real = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("bg_mode") == "real")
        assert ev_real["has_bg"] is False

        # 2. Adversarial malformed JSON & non-dict payloads must NOT crash worker
        send_raw("{broken json")
        send_raw("null")
        send_raw("123")
        send_raw('["vanish"]')
        send({"cmd": "capture_bg", "delay": "not-a-float"})
        send({"cmd": "set_camera", "index": -1})
        send({"cmd": "ping"})
        _wait_event(proc, lambda e: e.get("type") == "status")

        # 3. Capture empty room -> saves 0600 file in 0700 dir
        send({"cmd": "capture_bg", "delay": 0.15})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "CAPTURING")
        _wait_event(
            proc,
            lambda e: e.get("type") == "status" and e.get("state") == "LIVE" and e.get("has_bg") is True,
            timeout=8.0,
        )
        assert bg_file.exists() and bg_file.stat().st_size > 1000
        _assert_private_mode(bg_file, 0o600)
        _assert_private_mode(bg_file.parent, 0o700)

        # 4. Preview JPEG strictly inside isolated fake_home with 0600 permissions
        preview_file = cache_dir / "preview.jpg"
        deadline = time.monotonic() + 3.0
        while not preview_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert preview_file.exists()
        _assert_private_mode(preview_file, 0o600)
        prev_img = cv2.imread(str(preview_file))
        assert prev_img is not None and prev_img.shape == (360, 640, 3)

        # Disabling preview immediately deletes residual preview.jpg from disk!
        send({"cmd": "set_preview", "enabled": False})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("preview_enabled") is False)
        assert not preview_file.exists()

        # 5. Full 3D volumetric vanish -> VANISHED -> reappear -> LIVE
        send({"cmd": "vanish"})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "VANISHING")
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "VANISHED", timeout=8.0)

        send({"cmd": "reappear"})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "REAPPEARING")
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE", timeout=8.0)

        # 6. Capture-and-quit exits cleanly with rc=0
        send({"cmd": "capture_and_quit", "delay": 0.1})
        _wait_event(proc, lambda e: e.get("type") == "notice" and "turning off" in e.get("message", "").lower())
        assert proc.wait(timeout=6.0) == 0
        assert not preview_file.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=3.0)


def test_stdin_eof_clean_shutdown_and_model_integrity(tmp_path: Path):
    video_path = tmp_path / "eof_room.mp4"
    _write_test_video(video_path)

    # 1. Closing stdin without quit exits cleanly (zero orphan workers) and removes preview.jpg
    fake_home = tmp_path / "home_eof"
    fake_home.mkdir()
    proc = _spawn_engine(video_path, fake_home, ["--preview"])
    assert proc.stdin is not None
    try:
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE")
        proc.stdin.close()
        assert proc.wait(timeout=5.0) == 0
        _, eof_cache = _fake_dirs(fake_home)
        preview_file = eof_cache / "preview.jpg"
        assert not preview_file.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=3.0)

    # 2. Tampered hand model fails SHA-256 verification cleanly with fatal event
    bad_models = tmp_path / "bad_models"
    bad_models.mkdir()
    (bad_models / "hand_landmarker.task").write_bytes(b"tampered-bytes")
    proc2 = _spawn_engine(video_path, fake_home, models_dir=bad_models)
    try:
        ev = _wait_event(proc2, lambda e: e.get("type") == "fatal", timeout=6.0)
        assert "SHA-256" in ev["message"]
        assert proc2.wait(timeout=4.0) == 1
    finally:
        if proc2.poll() is None:
            proc2.terminate()
            proc2.wait(timeout=3.0)


def test_virtual_bg_blur_and_target_thumbnail_ipc(tmp_path: Path):
    video_path = tmp_path / "vbg_room.mp4"
    _write_test_video(video_path)

    custom_bg = tmp_path / "teams_office.png"
    custom_img = np.full((600, 800, 3), (85, 115, 145), dtype=np.uint8)
    cv2.imwrite(str(custom_bg), custom_img)

    fake_home = tmp_path / "home_vbg"
    fake_home.mkdir()
    proc = _spawn_engine(video_path, fake_home, ["--preview"])
    assert proc.stdin is not None

    def send(cmd: dict) -> None:
        proc.stdin.write(json.dumps(cmd) + "\n")
        proc.stdin.flush()

    try:
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE")

        # Switch to virtual BG mode -> vanishes cleanly with ZERO room capture needed!
        send({"cmd": "set_bg_mode", "mode": "virtual"})
        ev_v = _wait_event(
            proc,
            lambda e: e.get("type") == "status" and e.get("bg_mode") == "virtual" and e.get("has_bg") is True,
        )
        assert ev_v["has_bg"] is True
        vbg_support, vbg_cache = _fake_dirs(fake_home)
        thumb = vbg_cache / "target_thumb.jpg"
        assert thumb.exists()
        _assert_private_mode(thumb, 0o600)

        # Load custom Teams image -> updates virtual_bg.jpg (0600) + bumps bg_revision
        prev_rev = ev_v["bg_revision"]
        send({"cmd": "set_virtual_bg", "path": str(custom_bg), "label": "My Teams BG"})
        ev_custom = _wait_event(
            proc,
            lambda e: e.get("type") == "status" and e.get("virtual_bg_label") == "My Teams BG",
        )
        assert ev_custom["bg_revision"] > prev_rev
        saved_vbg = vbg_support / "virtual_bg.jpg"
        assert saved_vbg.exists()
        _assert_private_mode(saved_vbg, 0o600)

        # Switch effect styles via IPC and verify default + persistence
        assert ev_v["effect_style"] == "poof"
        send({"cmd": "set_effect_style", "style": "mist"})
        ev_fx = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("effect_style") == "mist")
        assert ev_fx["effect_style"] == "mist"

        # Vanish straight into the custom Teams virtual background!
        send({"cmd": "vanish"})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "VANISHED", timeout=8.0)

        # P0-5 regression: switching to uncaptured real-room mode while VANISHED must be REFUSED
        # (never silently broadcast raw webcam to Teams!)
        send({"cmd": "set_bg_mode", "mode": "real"})
        ev_warn = _wait_event(proc, lambda e: e.get("type") == "notice" and "before switching" in e.get("message", "").lower())
        assert ev_warn["level"] == "warning"
        ev_still_vanished = _wait_event(proc, lambda e: e.get("type") == "status")
        assert ev_still_vanished["state"] == "VANISHED" and ev_still_vanished["bg_mode"] == "virtual"

        # Re-appear & test Blur mode switch
        send({"cmd": "reappear"})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE", timeout=8.0)

        send({"cmd": "set_bg_mode", "mode": "blur"})
        _wait_event(proc, lambda e: e.get("type") == "status" and e.get("bg_mode") == "blur")

        send({"cmd": "quit"})
        assert proc.wait(timeout=5.0) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=3.0)


def test_landscape_segmenter_fallback_owns_memory_no_uaf(tmp_path: Path):
    """P0-3 regression: landscape fallback mask must own its buffer after MediaPipe Image GC."""
    land_only = tmp_path / "models_land_only"
    land_only.mkdir()
    src_land = ROOT / "models" / "selfie_segmenter_landscape.tflite"
    if not src_land.exists():
        pytest.skip("Landscape segmenter model not downloaded")
    (land_only / src_land.name).write_bytes(src_land.read_bytes())

    eng = VanishEngine(models_dir=land_only, bg_path=tmp_path / "bg.jpg", no_vcam=True)
    frame = np.full((720, 1280, 3), 120, dtype=np.uint8)
    mask = eng._segment_person(frame)
    gc.collect()
    assert mask is not None
    assert mask.flags["OWNDATA"] is True
    assert mask.dtype == np.float32
    assert np.all(np.isfinite(mask))
    eng._cleanup()


def test_gesture_mode_leave_call_onboarding_ipc_and_config_merge(tmp_path: Path):
    video_path = tmp_path / "ipc_v04.mp4"
    _write_test_video(video_path)

    fake_home = tmp_path / "home_v04"
    fake_home.mkdir()
    support_dir, _ = _fake_dirs(fake_home)

    proc = _spawn_engine(video_path, fake_home)
    assert proc.stdin is not None

    def send(cmd: dict) -> None:
        proc.stdin.write(json.dumps(cmd) + "\n")
        proc.stdin.flush()

    try:
        ev0 = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("state") == "LIVE")
        assert ev0["gesture_mode"] == "namaste"
        assert ev0["leave_call_after_vanish"] is False
        assert ev0["onboarding_done"] is False

        # Live hot-swap gesture modes & invalid value safety
        send({"cmd": "set_gesture_mode", "mode": "peace"})
        ev_p = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("gesture_mode") == "peace")
        assert ev_p["gesture_mode"] == "peace"

        send({"cmd": "set_gesture_mode", "mode": "wave"})
        ev_w = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("gesture_mode") == "wave")
        assert ev_w["gesture_mode"] == "wave"

        send({"cmd": "set_gesture_mode", "mode": "invalid_gesture"})
        send({"cmd": "set_leave_call", "enabled": True})
        ev_lc = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("leave_call_after_vanish") is True)
        assert ev_lc["gesture_mode"] == "wave"

        send({"cmd": "set_onboarding_done", "done": True})
        ev_ob = _wait_event(proc, lambda e: e.get("type") == "status" and e.get("onboarding_done") is True)
        assert ev_ob["leave_call_after_vanish"] is True

        # Verify unified 6-key config.json persisted cleanly without clobbering any key
        cfg_file = support_dir / "config.json"
        assert cfg_file.exists()
        _assert_private_mode(cfg_file, 0o600)
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert cfg["gesture_mode"] == "wave"
        assert cfg["leave_call_after_vanish"] is True
        assert cfg["onboarding_done"] is True
        assert "bg_mode" in cfg and "effect_style" in cfg and "virtual_bg_label" in cfg

        send({"cmd": "quit"})
        assert proc.wait(timeout=5.0) == 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=3.0)


def test_offline_portrait_record_out_render(tmp_path: Path):
    # Create a 9:16 portrait synthetic video (360x640 @ 24fps, 48 frames = 2.0s)
    src_video = tmp_path / "portrait_clip.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(src_video), fourcc, 24.0, (360, 640))
    assert writer.isOpened()
    base = np.full((640, 360, 3), (45, 55, 65), dtype=np.uint8)
    for i in range(48):
        frame = base.copy()
        cv2.ellipse(frame, (180, 260), (54, 72), 0, 0, 360, (130, 165, 210), -1)
        cv2.ellipse(frame, (180, 480), (115, 145), 0, 0, 360, (40, 90, 175), -1)
        writer.write(frame)
    writer.release()

    # Custom bright green-sky room background so vanish target is visually distinct
    bg_img = tmp_path / "custom_room.jpg"
    cv2.imwrite(str(bg_img), np.full((640, 360, 3), (210, 185, 120), dtype=np.uint8))

    # Plant pre-existing config.json to prove --record-out never mutates user config
    fake_home = tmp_path / "home_record"
    fake_home.mkdir()
    support_dir, _ = _fake_dirs(fake_home)
    support_dir.mkdir(parents=True)
    cfg_file = support_dir / "config.json"
    orig_cfg = '{"gesture_mode":"namaste","onboarding_done":true}'
    cfg_file.write_text(orig_cfg, encoding="utf-8")

    out_video = tmp_path / "rendered_portrait.mp4"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["VANISHCAM_MODELS_DIR"] = str(ROOT / "models")
    env["HOME"] = str(fake_home)
    env["XDG_CONFIG_HOME"] = str(fake_home / ".config")
    env["XDG_CACHE_HOME"] = str(fake_home / ".cache")
    env["APPDATA"] = str(fake_home / "AppData" / "Roaming")
    env["LOCALAPPDATA"] = str(fake_home / "AppData" / "Local")

    res = subprocess.run(
        [
            sys.executable,
            "-s",
            "-u",
            "-m",
            "vanish_cam",
            "--video",
            str(src_video),
            "--record-out",
            str(out_video),
            "--no-vcam",
            "--gesture",
            "peace",
            "--effect",
            "poof",
            "--bg-mode",
            "real",
            "--bg-image",
            str(bg_img),
            "--vanish-at",
            "0.25",
            "--no-reappear",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        timeout=30.0,
    )
    assert res.returncode == 0, f"Offline render failed: {res.stderr}"
    assert out_video.exists() and out_video.stat().st_size > 1000

    # Verify rendered MP4 preserves exact 9:16 portrait dimensions and vanishes cleanly
    cap = cv2.VideoCapture(str(out_video))
    assert cap.isOpened()
    frames = []
    while True:
        ok, f = cap.read()
        if not ok or f is None:
            break
        frames.append(f)
    cap.release()
    assert len(frames) == 48
    assert frames[0].shape == (640, 360, 3)
    # Frame 0 (live dark room) vs last frame (bright vanished room) must differ strongly!
    assert float(np.mean(np.abs(frames[-1].astype(np.float32) - frames[0].astype(np.float32)))) > 40.0
    # Offline render must NEVER overwrite user's config.json!
    assert cfg_file.read_text(encoding="utf-8") == orig_cfg
