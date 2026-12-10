"""Black-box integration, Swift<->Python contract, and real-speech audio tests.

Designed specifically to catch cross-layer seams that isolated unit tests miss:
- Swift <-> Python IPC command / EngineStatus / config.json parity
- Real worker subprocess boot, restart config persistence, and clean stderr/exit
- Real human speech DSP quality, AGC quiet-mic lift, and zero clipping
- Test 4s Bluetooth HFP warmup trim, silence warning, loudness normalization, stereo output, and Hear Myself resume
- Live macOS CoreAudio physical output routing (AirPods over MacBook Speakers over HDMI over BlackHole)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from vanish_cam import voice as voice_mod
from vanish_cam.voice import (
    BLOCK_SIZE,
    VALID_STUDIO_PRESETS,
    StudioVoiceDSP,
    VoiceEngine,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_short_video(path: Path, frames: int = 120) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 30.0, (640, 360))
    assert writer.isOpened()
    frame = np.full((360, 640, 3), (85, 95, 110), dtype=np.uint8)
    for _ in range(frames):
        writer.write(frame)
    writer.release()


def _write_wav(path: Path, sr: int = 24_000, seconds: float = 0.5) -> None:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    sig = (0.35 * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _wait_event(proc: subprocess.Popen[str], pred: Any, timeout: float = 10.0) -> dict[str, Any]:
    assert proc.stdout is not None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            time.sleep(0.02)
            continue
        if not line.startswith("@@VANISH@@ "):
            continue
        ev = json.loads(line[len("@@VANISH@@ ") :])
        if pred(ev):
            return ev
    raise TimeoutError("Timed out waiting for worker event")


def test_swift_python_protocol_and_config_contract() -> None:
    """Every IPC command, status field, and config key must stay 100% aligned between Swift and Python."""
    swift = (REPO_ROOT / "macos/VanishCamMenuBar.swift").read_text(encoding="utf-8")
    py_eng = (REPO_ROOT / "src/vanish_cam/engine.py").read_text(encoding="utf-8")
    py_voice = (REPO_ROOT / "src/vanish_cam/voice.py").read_text(encoding="utf-8")
    install_sh = (REPO_ROOT / "scripts/install_mac.sh").read_text(encoding="utf-8")

    # 1. Every command Swift sends must be handled by engine.py
    swift_cmds = set(re.findall(r'"cmd":\s*"([^"]+)"', swift))
    py_cmds = set(re.findall(r'cmd\s*==\s*"([^"]+)"', py_eng))
    assert swift_cmds - py_cmds == set(), f"Swift sends unhandled commands: {sorted(swift_cmds - py_cmds)}"

    # 2. Every EngineStatus field in Swift must exist in Python status payloads (and voice_worker idle dict!)
    es_block = swift.split("struct EngineStatus: Decodable {")[1].split("}")[0]
    swift_fields = set(re.findall(r"let\s+(\w+):", es_block)) - {"type", "message", "level"}
    py_worker = (REPO_ROOT / "src/vanish_cam/voice_worker.py").read_text(encoding="utf-8")
    py_keys = set(re.findall(r'"([a-z][a-z0-9_]+)":', py_eng + "\n" + py_voice + "\n" + py_worker))
    assert swift_fields - py_keys == set(), f"Swift EngineStatus expects missing keys: {sorted(swift_fields - py_keys)}"

    # Verify VoiceWorkerClient idle status keys match VoiceEngine.status_dict() keys 1:1
    from vanish_cam.voice_worker import VoiceWorkerClient
    ve_keys = set(VoiceEngine(voices_dir=REPO_ROOT / "assets/voices").status_dict().keys())
    vc_keys = set(VoiceWorkerClient(voices_dir=REPO_ROOT / "assets/voices").status_dict().keys())
    assert ve_keys == vc_keys, f"VoiceEngine vs VoiceWorkerClient status key drift: {ve_keys ^ vc_keys}"

    # 3. config.json schema parity across Swift load/save and Python load/save
    sw_load = swift.split("private func loadPersistedSettingsForIdleUI()")[1].split("private func reloadTargetThumbnail")[0]
    sw_save = swift.split("private func persistIdleConfig()")[1].split("private func detectIdleVoiceCapabilities")[0]
    py_load = py_eng.split("def _load_saved_config")[1].split("def _save_config")[0]
    py_save = py_eng.split("def _save_config")[1].split("def _load_ephemeral")[0]

    sw_load_k = set(re.findall(r'obj\["([^"]+)"\]', sw_load))
    sw_save_k = {a or b for a, b in re.findall(r'merged\["([^"]+)"\]|forKey:\s*"([^"]+)"', sw_save)}
    py_load_k = {a or b for a, b in re.findall(r'cfg\.get\("([^"]+)"\)|"(voice_(?:input|output)_device)"', py_load)}
    py_save_k = set(re.findall(r'"([a-z_]+)":', py_save))

    assert py_load_k == py_save_k, f"Python config load/save mismatch: {py_load_k ^ py_save_k}"
    assert sw_load_k == py_save_k, f"Swift load vs Python config mismatch: {sw_load_k ^ py_save_k}"
    assert sw_save_k == py_save_k, f"Swift save vs Python config mismatch: {sw_save_k ^ py_save_k}"

    # 4. Prevent regression of sticky MacBook Mic pinning bug in Swift persistIdleConfig()
    assert "voiceInputOverride" in sw_save, "persistIdleConfig() must persist voiceInputOverride, never transient voiceInputDevice"

    # 5. Zero stale Chatterbox / PyTorch marketing or CLI drift
    assert "Chatterbox" not in install_sh and "Chatterbox" not in swift
    assert "PyTorch" not in swift


def test_blackbox_worker_ipc_restart_and_clean_exit(tmp_path: Path) -> None:
    """Spawn the exact VanishCam.app Python worker, drive all IPC commands, restart, and verify persistence."""
    video = tmp_path / "loop.mp4"
    _write_short_video(video)
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    env = os.environ.copy()
    env.update({
        "HOME": str(fake_home),
        "PYTHONPATH": str(REPO_ROOT / "src"),
        "VANISHCAM_MODELS_DIR": str(REPO_ROOT / "models"),
        "PYTHONUNBUFFERED": "1",
    })
    cmd = [sys.executable, "-s", "-u", "-m", "vanish_cam", "--video", str(video), "--no-vcam"]

    def _spawn() -> subprocess.Popen[str]:
        return subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=env,
        )

    # Session 1: boot, configure every subsystem, vanish/reappear, import+delete custom clip, clean quit
    t0 = time.perf_counter()
    p1 = _spawn()
    try:
        ev0 = _wait_event(p1, lambda e: e.get("type") == "status" and e.get("state") == "LIVE", timeout=8.0)
        boot_s = time.perf_counter() - t0
        assert boot_s < 5.0, f"Worker took too long to reach LIVE: {boot_s:.2f}s"
        assert ev0["bg_mode"] == "virtual"

        assert p1.stdin is not None
        def send(d: dict[str, Any]) -> None:
            p1.stdin.write(json.dumps(d) + "\n")
            p1.stdin.flush()

        send({"cmd": "set_effect_style", "style": "mist"})
        send({"cmd": "set_gesture_mode", "mode": "peace"})
        send({"cmd": "set_gesture", "enabled": False})
        send({"cmd": "set_reappear_gesture", "enabled": False})
        send({"cmd": "set_voice_preset", "preset": "dark_lord"})
        send({"cmd": "set_voice_poof_sfx", "enabled": False})
        send({"cmd": "set_voice_input", "name": ""})  # Auto (System Default)
        ev1 = _wait_event(
            p1,
            lambda e: e.get("type") == "status"
            and e.get("effect_style") == "mist"
            and e.get("gesture_mode") == "peace"
            and e.get("gesture_enabled") is False
            and e.get("reappear_gesture") is False
            and e.get("voice_preset") == "dark_lord"
            and e.get("voice_poof_sfx") is False,
        )
        assert ev1["voice_input_device"] is None

        # Import & delete custom voice via real async IPC
        wav = tmp_path / "friend.wav"
        _write_wav(wav)
        send({"cmd": "add_custom_voice", "path": str(wav), "label": "Friend"})
        _wait_event(p1, lambda e: e.get("type") == "status" and e.get("voice_preset") == "custom:friend", timeout=6.0)
        send({"cmd": "delete_custom_voice", "slug": "friend"})
        _wait_event(p1, lambda e: e.get("type") == "status" and e.get("voice_preset") == "narrator", timeout=5.0)
        send({"cmd": "set_voice_preset", "preset": "dark_lord"})
        _wait_event(p1, lambda e: e.get("type") == "status" and e.get("voice_preset") == "dark_lord", timeout=5.0)

        t_quit = time.perf_counter()
        send({"cmd": "quit"})
        p1.wait(timeout=3.0)
        assert (time.perf_counter() - t_quit) < 2.0
        assert p1.returncode == 0
        err1 = p1.stderr.read() if p1.stderr else ""
        assert "Traceback" not in err1
        assert "RuntimeWarning" not in err1
    finally:
        if p1.poll() is None:
            p1.kill()

    # Session 2: restart on same fake_home -> EVERY setting persisted & no sticky mic!
    p2 = _spawn()
    try:
        ev2 = _wait_event(p2, lambda e: e.get("type") == "status" and e.get("state") == "LIVE", timeout=8.0)
        assert ev2["effect_style"] == "mist"
        assert ev2["gesture_mode"] == "peace"
        assert ev2["gesture_enabled"] is False
        assert ev2["reappear_gesture"] is False
        assert ev2["voice_preset"] == "dark_lord"
        assert ev2["voice_poof_sfx"] is False
        assert ev2["voice_input_device"] is None
        assert p2.stdin is not None
        p2.stdin.write('{"cmd":"quit"}\n')
        p2.stdin.flush()
        p2.wait(timeout=3.0)
        assert p2.returncode == 0
    finally:
        if p2.poll() is None:
            p2.kill()


def test_studio_dsp_real_human_speech_quality_and_agc() -> None:
    """All 8 Studio DSP presets must transform real human speech cleanly, fast, and lift quiet mics."""
    flac = REPO_ROOT / "assets/voices/british_narrator.flac"
    ffmpeg = shutil.which("ffmpeg")
    if not flac.is_file() or not ffmpeg:
        pytest.skip("Requires bundled CC0 voice asset and ffmpeg")

    raw = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(flac), "-t", "2.0", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
        capture_output=True, check=True,
    ).stdout
    speech = np.frombuffer(raw, dtype=np.float32).copy()
    quiet = speech * np.float32(0.08)  # simulates quiet MacBook mic at 27% input volume
    silence = np.zeros(48_000, dtype=np.float32)

    for preset in VALID_STUDIO_PRESETS:
        dsp = StudioVoiceDSP(48_000)
        dsp.set_preset(preset)
        t0 = time.perf_counter()
        y = np.concatenate([dsp.process(speech[i : i + BLOCK_SIZE]) for i in range(0, len(speech), BLOCK_SIZE)])
        cpu_ms = (time.perf_counter() - t0) * 1000.0
        assert cpu_ms < 120.0, f"{preset} too slow ({cpu_ms:.1f}ms for 2s audio)"
        assert np.all(np.isfinite(y))
        assert float(np.mean(np.abs(y) >= 0.98)) < 0.01, f"{preset} clipped >1%"

        # Quiet speech AGC check (every active preset lifts quiet speech clearly)
        dsp_q = StudioVoiceDSP(48_000)
        dsp_q.set_preset(preset)
        yq = np.concatenate([dsp_q.process(quiet[i : i + BLOCK_SIZE]) for i in range(0, len(quiet), BLOCK_SIZE)])
        q_in_rms = float(np.sqrt(np.mean(quiet * quiet)))
        q_out_rms = float(np.sqrt(np.mean(yq * yq)))
        if preset != "off":
            assert q_out_rms > q_in_rms * 2.2, f"{preset} failed to lift quiet mic ({q_in_rms:.4f}->{q_out_rms:.4f})"

        # Silence stays quiet (AGC must never amplify noise floor)
        dsp_s = StudioVoiceDSP(48_000)
        dsp_s.set_preset(preset)
        ys = np.concatenate([dsp_s.process(silence[i : i + BLOCK_SIZE]) for i in range(0, len(silence), BLOCK_SIZE)])
        assert float(np.max(np.abs(ys))) < 1e-5


def test_voice_test_4s_airpods_hfp_normalization_stereo_and_monitor_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test 4s must trim AirPods HFP zero-warmup, normalize quiet speech, play stereo on AirPods, and resume Hear Myself."""
    devices = [
        {"name": "ZEB-SA127", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "Vatsal Airpods Pro 3", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 24000.0},
        {"name": "Vatsal Airpods Pro 3", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "BlackHole 2ch", "max_input_channels": 2, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "MacBook Pro Speakers", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
    ]
    played: list[dict[str, Any]] = []
    rec_mode = {"silent": False}

    class _FakeSD:
        class default:
            device = [1, 4]  # deliberately stale MacBook Speakers default in PortAudio!

        @staticmethod
        def query_devices(idx: int | None = None) -> Any:
            return devices if idx is None else devices[idx]

        @staticmethod
        def rec(frames: int, samplerate: int, channels: int, dtype: str, device: int) -> np.ndarray:
            arr = np.zeros((frames, channels), dtype=np.float32)
            if not rec_mode["silent"]:
                # First 0.4s all zeros (AirPods Bluetooth HFP wakeup), followed by quiet -32 dBFS voice
                pad = int(samplerate * 0.40)
                t = np.linspace(0.0, (frames - pad) / samplerate, frames - pad, endpoint=False, dtype=np.float32)
                arr[pad:, 0] = 0.025 * np.sin(2.0 * np.pi * 195.0 * t)
            return arr

        @staticmethod
        def play(data: np.ndarray, samplerate: int, device: int) -> None:
            played.append({"data": np.array(data, copy=True), "sr": samplerate, "device": device})

        @staticmethod
        def wait() -> None:
            return None

    monkeypatch.setattr(voice_mod, "_sd", lambda: _FakeSD)
    monkeypatch.setattr(voice_mod, "_macos_default_audio_device_name", lambda sel: "Vatsal Airpods Pro 3")

    notices: list[tuple[str, str]] = []
    restarted: list[tuple[bool, bool]] = []
    eng = VoiceEngine(voices_dir=tmp_path / "voices", on_notice=lambda lvl, msg: notices.append((lvl, msg)))
    eng.set_preset("narrator", silent=True)
    eng.enabled = True
    eng.monitor_enabled = True

    def _fake_start(expected_gen: int | None = None, allow_monitor_only: bool = False) -> bool:
        restarted.append((eng.monitor_enabled, allow_monitor_only))
        return True

    monkeypatch.setattr(eng, "start", _fake_start)

    # Case 1: AirPods HFP quiet recording -> normalized stereo 48kHz playback on AirPods + Hear Myself resumed!
    eng.run_voice_test_async(seconds=1.0)
    deadline = time.monotonic() + 5.0
    while eng.testing and time.monotonic() < deadline:
        time.sleep(0.02)
    assert eng.testing is False
    assert len(played) == 1
    assert played[0]["device"] == 2  # Vatsal Airpods Pro 3 output (NOT stale MacBook Speakers 4!)
    assert played[0]["sr"] == 48_000
    buf = played[0]["data"]
    assert buf.ndim == 2 and buf.shape[1] == 2, "Must expand mono playback to stereo for AirPods!"
    assert float(np.max(np.abs(buf))) >= 0.65, "Quiet mic recording must be normalized to audible peak!"
    assert any("Vatsal Airpods Pro 3" in msg for _, msg in notices)
    assert restarted == [(True, False)], "Hear Myself (monitor_enabled=True) must resume after Test 4s!"

    # Case 2: Near-silent mic -> explicit warning notice, zero dead-air playback!
    played.clear()
    notices.clear()
    rec_mode["silent"] = True
    eng.run_voice_test_async(seconds=0.5)
    deadline = time.monotonic() + 5.0
    while eng.testing and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(played) == 0, "Silent mic must NOT silently play dead air"
    assert any(lvl == "warning" and "near-silence" in msg for lvl, msg in notices)


def test_physical_output_routing_prefers_live_macos_default_and_skips_hdmi_and_blackhole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_resolve_physical_output must follow live AirPods and skip HDMI monitors & virtual sinks."""
    devices = [
        {"name": "ZEB-SA127", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "BlackHole 2ch", "max_input_channels": 2, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "MacBook Pro Speakers", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "Vatsal Airpods Pro 3", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
    ]

    class _FakeSD:
        class default:
            device = [-1, 1]  # BlackHole set as PortAudio default

        @staticmethod
        def query_devices(idx: int | None = None) -> Any:
            return devices if idx is None else devices[idx]

    monkeypatch.setattr(voice_mod, "_sd", lambda: _FakeSD)
    eng = VoiceEngine(voices_dir=tmp_path / "voices")

    # When macOS live default is AirPods -> picks AirPods (idx 3)
    monkeypatch.setattr(voice_mod, "_macos_default_audio_device_name", lambda sel: "Vatsal Airpods Pro 3")
    assert eng._resolve_physical_output() == (3, "Vatsal Airpods Pro 3")

    # When macOS live default is BlackHole (virtual) -> skips ZEB-SA127 HDMI monitor & BlackHole, picks AirPods/Speakers
    monkeypatch.setattr(voice_mod, "_macos_default_audio_device_name", lambda sel: "BlackHole 2ch")
    chosen = eng._resolve_physical_output()
    assert chosen is not None and chosen[1] in ("MacBook Pro Speakers", "Vatsal Airpods Pro 3")


def test_smart_auto_mic_avoids_airpods_hfp_when_lid_open_and_respects_clamshell_and_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Smart Auto must choose 48kHz wired/MacBook mic when AirPods is live speaker (lid open), avoiding BT HFP."""
    devices = [
        {"name": "Vatsal Airpods Pro 3", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 24000.0},
        {"name": "Vatsal Airpods Pro 3", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "BlackHole 2ch", "max_input_channels": 2, "max_output_channels": 2, "default_samplerate": 48000.0},
        {"name": "MacBook Pro Microphone", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 48000.0},
    ]

    class _FakeSD:
        class default:
            device = [0, 1]

        @staticmethod
        def query_devices(idx: int | None = None) -> Any:
            return devices if idx is None else devices[idx]

    monkeypatch.setattr(voice_mod, "_sd", lambda: _FakeSD)
    monkeypatch.setattr(voice_mod, "_macos_default_audio_device_name", lambda sel: "Vatsal Airpods Pro 3")

    eng = VoiceEngine(voices_dir=tmp_path / "voices")
    # 1. Lid OPEN + AirPods speaker -> Smart Auto picks MacBook Pro Microphone (48kHz), keeping AirPods in A2DP!
    monkeypatch.setattr(voice_mod, "_macos_clamshell_closed", lambda: False)
    in_dev, out_dev = eng._resolve_devices(prefer_wired_for_bt_output=True)
    assert in_dev == (3, "MacBook Pro Microphone")
    assert out_dev == (2, "BlackHole 2ch")

    # 2. Lid CLOSED (clamshell mode) -> falls back to AirPods mic since MacBook mic is muffled/muted
    monkeypatch.setattr(voice_mod, "_macos_clamshell_closed", lambda: True)
    in_dev_closed, _ = eng._resolve_devices(prefer_wired_for_bt_output=True)
    assert in_dev_closed == (0, "Vatsal Airpods Pro 3")

    # 3. Explicit user override -> ALWAYS respected even with lid open
    monkeypatch.setattr(voice_mod, "_macos_clamshell_closed", lambda: False)
    eng.input_device_name = "Vatsal Airpods Pro 3"
    in_dev_override, _ = eng._resolve_devices(prefer_wired_for_bt_output=True)
    assert in_dev_override == (0, "Vatsal Airpods Pro 3")


def test_voice_worker_client_isolated_subprocess_lifecycle(tmp_path: Path) -> None:
    """VoiceWorkerClient spawns an isolated audio subprocess on demand, syncs preset/status, and shuts down with 0 orphans."""
    from vanish_cam.voice_worker import VoiceWorkerClient

    statuses: list[dict[str, Any]] = []
    client = VoiceWorkerClient(
        voices_dir=tmp_path / "voices",
        on_status_change=lambda: statuses.append(client.status_dict()),
    )
    assert client._proc is None  # lazy: zero child process while idle!
    assert client.set_preset("dark_lord") is True
    assert client._ensure_worker() is True
    proc = client._proc
    assert proc is not None and proc.poll() is None

    # Wait for initial status JSON from isolated subprocess
    client._send({"cmd": "ping"}, spawn=False)
    deadline = time.monotonic() + 5.0
    while not client._remote_status and time.monotonic() < deadline:
        time.sleep(0.03)
    st = client.status_dict()
    assert st["voice_preset"] == "dark_lord"
    assert "voice_warning" in st and "voice_in_level" in st and "voice_out_level" in st

    # Clean shutdown must terminate child cleanly with exit code 0
    client.stop(notify=False, shutdown=True)
    assert proc.poll() == 0
    assert client._proc is None
