"""Unit and integration tests for VanishCam Voice Studio (DSP, custom clips, engine commands)."""

from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np
import pytest

from vanish_cam.voice import (
    BLOCK_SIZE,
    SAMPLE_RATE,
    VALID_STUDIO_PRESETS,
    CustomVoiceStore,
    MeanVC2Streamer,
    StudioVoiceDSP,
    VoiceEngine,
    _ExactRateAccumulator,
    generate_smoke_poof_sfx,
    is_virtual_input_name,
    is_virtual_output_name,
    sanitize_voice_slug,
)


def _sine_signal(freq: float = 220.0, seconds: float = 0.4, sr: int = SAMPLE_RATE) -> np.ndarray:
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False, dtype=np.float32)
    return (0.4 * np.sin(2.0 * np.pi * freq * t) + 0.15 * np.sin(2.0 * np.pi * freq * 2.0 * t)).astype(np.float32)


def _write_test_wav(path: Path, sr: int = 16_000, seconds: float = 0.5) -> None:
    sig = _sine_signal(180.0, seconds=seconds, sr=sr)
    pcm16 = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


@pytest.mark.parametrize("preset", VALID_STUDIO_PRESETS)
def test_studio_dsp_all_presets_streaming_and_large_buffer(preset: str) -> None:
    dsp = StudioVoiceDSP(SAMPLE_RATE)
    dsp.set_preset(preset)
    sig = _sine_signal(210.0, seconds=0.35)

    # Multi-block streaming
    blocks = [dsp.process(sig[i : i + BLOCK_SIZE]) for i in range(0, sig.size, BLOCK_SIZE)]
    streamed = np.concatenate(blocks)
    assert streamed.shape == sig.shape
    assert streamed.dtype == np.float32
    assert np.all(np.isfinite(streamed))
    assert float(np.max(np.abs(streamed))) <= 1.05
    assert float(np.sqrt(np.mean(streamed * streamed))) > 0.02

    # Single large buffer (ensures pitch shifter chunks safely without aliasing)
    dsp.reset()
    one_shot = dsp.process(sig)
    assert one_shot.shape == sig.shape
    assert np.all(np.isfinite(one_shot))

    if preset != "off":
        diff = float(np.mean(np.abs(streamed - sig)))
        assert diff > 0.03, f"Preset {preset} should noticeably alter audio"


def test_smoke_poof_sfx_bounded_and_audible() -> None:
    for sr in (16_000, 24_000, SAMPLE_RATE):
        sfx = generate_smoke_poof_sfx(sr, duration=0.85)
        assert sfx.dtype == np.float32
        assert sfx.size == int(sr * 0.85)
        assert np.all(np.isfinite(sfx))
        assert 0.2 <= float(np.max(np.abs(sfx))) <= 0.98
        assert float(np.sqrt(np.mean(sfx * sfx))) > 0.02

    # Ensure AirPods HFP (24 kHz) & SCO (16 kHz) DSP filter banks initialize cleanly
    for sr in (16_000, 24_000):
        dsp = StudioVoiceDSP(sr)
        sig = _sine_signal(200.0, seconds=0.15, sr=sr)
        for preset in VALID_STUDIO_PRESETS:
            dsp.set_preset(preset)
            out = dsp.process(sig)
            assert out.shape == sig.shape and np.all(np.isfinite(out))


def test_virtual_device_classification() -> None:
    assert is_virtual_output_name("BlackHole 2ch") is True
    assert is_virtual_output_name("CABLE Input (VB-Audio Virtual Cable)") is True
    assert is_virtual_output_name("MacBook Pro Speakers") is False

    assert is_virtual_input_name("BlackHole 2ch") is True
    assert is_virtual_input_name("ParrotAudioPlugin") is True
    assert is_virtual_input_name("Microsoft Teams Audio") is True
    assert is_virtual_input_name("ZoomAudioDevice") is True
    assert is_virtual_input_name("VoiceMeeter Output") is True
    assert is_virtual_input_name("MacBook Pro Microphone") is False


def test_studio_dsp_nan_resilience() -> None:
    """A single NaN/Inf microphone sample must never poison biquad filter state permanently."""
    for preset in VALID_STUDIO_PRESETS:
        dsp = StudioVoiceDSP(SAMPLE_RATE)
        dsp.set_preset(preset)
        bad = _sine_signal(220.0, seconds=0.05)
        bad[10] = float("nan")
        bad[20] = float("inf")
        bad[30] = float("-inf")
        out1 = dsp.process(bad)
        assert np.all(np.isfinite(out1)), f"{preset} produced non-finite output on NaN input"
        clean = _sine_signal(220.0, seconds=0.05)
        out2 = dsp.process(clean)
        assert np.all(np.isfinite(out2)), f"{preset} remained poisoned after NaN input"
        assert float(np.sqrt(np.mean(out2 * out2))) > 0.02


def test_exact_rate_accumulator_zero_drift() -> None:
    """Polyphase rate accumulator must maintain exact sample ratios over 10s with zero cumulative drift."""
    for src_sr, dst_sr, block in (
        (48_000, 16_000, 512),
        (24_000, 16_000, 256),
        (24_000, 48_000, 256),
        (44_100, 16_000, 512),
        (16_000, 48_000, 320),
    ):
        acc = _ExactRateAccumulator(src_sr, dst_sr)
        total_in = src_sr * 10
        sig = np.zeros(total_in, dtype=np.float32)
        out_chunks = [acc.push(sig[i : i + block]) for i in range(0, total_in, block)]
        total_out = sum(c.size for c in out_chunks)
        expected = dst_sr * 10
        # At most one integer down-step left buffered at end of stream (<= ~10ms, zero cumulative drift!)
        assert abs(total_out - expected) <= max(16, dst_sr // 50), (
            f"{src_sr}->{dst_sr} drifted: got {total_out}, expected {expected}"
        )


def test_meanvc2_streamer_cache_invalidation_and_active_for(tmp_path: Path) -> None:
    """Speaker cache invalidation and active_for() must prevent stale speaker identity leaks."""
    s = MeanVC2Streamer()
    wav_a = tmp_path / "voice_a.wav"
    wav_b = tmp_path / "voice_b.wav"
    _write_test_wav(wav_a, sr=24_000, seconds=0.3)
    _write_test_wav(wav_b, sr=24_000, seconds=0.3)
    spk_sidecar = wav_a.with_suffix(".spk.npy")
    np.save(str(spk_sidecar), np.ones((1, 192), dtype=np.float32))

    # Simulate loaded state for voice_a
    s._s_con = object()
    s._active_spk = np.ones((1, 192), dtype=np.float32)
    s._active_spk_key = str(wav_a.resolve())
    s._spk_cache[s._active_spk_key] = s._active_spk

    assert s.active_for(wav_a) is True
    assert s.active_for(wav_b) is False
    assert s.active_for(None) is False

    # Invalidate voice_a -> clears memory cache & active ref
    s.invalidate_speaker(wav_a)
    assert s.active_for(wav_a) is False
    assert s._active_spk_key is None
    assert spk_sidecar.exists()  # sidecar unlink is handled by CustomVoiceStore on overwrite/delete


def test_custom_voice_store_import_save_delete_and_security(tmp_path: Path) -> None:
    voices_dir = tmp_path / "voices"
    store = CustomVoiceStore(voices_dir)

    # Import WAV
    src_wav = tmp_path / "morgan_sample.wav"
    _write_test_wav(src_wav, sr=48_000, seconds=0.5)
    clip = store.import_clip(src_wav, label="Deep Narrator")
    assert clip.slug == "deep_narrator"
    assert clip.path.is_file()
    assert store.get_clip_path("deep_narrator") == clip.path.resolve()

    # Save raw 48kHz PCM clip -> resampled to 24kHz mono WAV (full ChatterboxVC fidelity)
    rec = _sine_signal(150.0, seconds=0.5, sr=48_000)
    saved = store.save_pcm_clip(rec, 48_000, "Colleague Voice")
    assert saved.slug == "colleague_voice"
    with wave.open(str(saved.path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 24_000
        assert wf.getsampwidth() == 2

    slugs = [c.slug for c in store.list_clips()]
    assert slugs == ["colleague_voice", "deep_narrator"]

    # Path traversal & symlink rejection
    assert store.get_clip_path("../deep_narrator") is None
    assert store.get_clip_path("..") is None
    assert store.get_clip_path("a/b") is None
    if os.name != "nt":
        sym = voices_dir / "evil_link.wav"
        sym.symlink_to(clip.path)
        assert store.get_clip_path("evil_link") is None
        assert all(c.slug != "evil_link" for c in store.list_clips())

    # Delete clip
    assert store.delete_clip("deep_narrator") is True
    assert store.get_clip_path("deep_narrator") is None
    assert sanitize_voice_slug("  Morgan Freeman!! ") == "morgan_freeman"


def test_voice_engine_poof_mixing_custom_preset_and_status(tmp_path: Path) -> None:
    eng = VoiceEngine(voices_dir=tmp_path / "voices")
    eng.set_preset("off")
    eng.ready = True  # simulate active virtual mic stream

    # Trigger poof SFX on silent mic -> callback must inject audible smoke poof
    eng.trigger_poof_sfx()
    silent_in = np.zeros((BLOCK_SIZE, 1), dtype=np.float32)
    out = np.zeros((BLOCK_SIZE, 2), dtype=np.float32)
    eng._audio_callback(silent_in, out, BLOCK_SIZE, None, None)
    assert float(np.max(np.abs(out[:, 0]))) > 0.1
    assert np.allclose(out[:, 0], out[:, 1])

    # Built-in CC0 AI voice assets must resolve and select cleanly
    for ai_slug in ("velvet_narrator", "movie_trailer", "british_narrator"):
        assert eng.set_preset(f"ai:{ai_slug}", silent=True) is True
        assert eng.preset == f"ai:{ai_slug}"
        assert eng._active_ref_wav is not None and eng._active_ref_wav.is_file()

    # Custom clip selection caches ref path and resets cleanly upon deletion
    saved = eng.store.save_pcm_clip(_sine_signal(160.0, 0.3), SAMPLE_RATE, "Boss")
    assert eng.set_preset(f"custom:{saved.slug}") is True
    assert eng.preset == f"custom:{saved.slug}"
    assert eng._active_ref_wav == saved.path.resolve()

    st = eng.status_dict()
    for key in (
        "voice_enabled", "voice_starting", "voice_ready", "voice_preset", "voice_poof_sfx",
        "voice_has_virtual_mic", "voice_ai_available", "voice_custom_clips",
        "voice_inputs", "voice_outputs",
    ):
        assert key in st
    assert any(c["slug"] == "boss" for c in st["voice_custom_clips"])

    assert eng.delete_custom_voice("boss") is True
    assert eng.preset == "narrator"
    assert eng._active_ref_wav is None


def test_voice_engine_monitor_only_buffer_for_dsp_and_ai(tmp_path: Path) -> None:
    """Monitor-only mode (no BlackHole installed) must route DSP and AI chunks cleanly without 120ms truncation."""
    eng = VoiceEngine(voices_dir=tmp_path / "voices")
    eng._mon_stream = object()  # simulate active physical headphone output without virtual mic
    eng._in_sr = 24_000
    eng._out_sr = 24_000
    eng._mon_sr = 48_000
    eng._ensure_dsp(24_000)

    # DSP path: 24 kHz mic -> 48 kHz monitor headphones (feed 100ms past 30ms pitch-shifter warmup)
    sig24 = _sine_signal(220.0, seconds=0.10, sr=24_000)
    eng._in_callback(sig24[:, None], sig24.size, None, None)
    assert eng._mon_primed is True
    assert eng._mon_buf.size > 0
    mon_out = np.zeros((2048, 2), dtype=np.float32)
    eng._monitor_callback(mon_out, 2048, None, None)
    assert float(np.sqrt(np.mean(mon_out[:, 0] ** 2))) > 0.03

    # AI monitor-only path: 3x120ms bursts (360ms) must NOT be clipped to 120ms!
    eng._mon_buf = np.zeros(0, dtype=np.float32)
    eng._mon_primed = False
    chunk_120ms = _sine_signal(180.0, seconds=0.12, sr=24_000)
    for _ in range(3):
        eng._push_monitor_samples(chunk_120ms, ai_mode=True)
    assert eng._mon_primed is True
    assert eng._mon_buf.size >= int(48_000 * 0.30)


def test_vanish_engine_voice_commands_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from vanish_cam import engine as engine_mod

    monkeypatch.setattr(engine_mod, "APP_SUPPORT_DIR", tmp_path)
    ve = engine_mod.VanishEngine(
        bg_path=tmp_path / "background.jpg",
        virtual_bg_path=tmp_path / "virtual_bg.jpg",
        config_path=tmp_path / "config.json",
        preview_path=tmp_path / "preview.jpg",
        target_thumb_path=tmp_path / "target_thumb.jpg",
        no_vcam=True,
    )
    assert ve._voice is not None
    ve._handle_command({"cmd": "set_voice_preset", "preset": "dark_lord"}, None, 1.0)
    ve._handle_command({"cmd": "set_voice_poof_sfx", "enabled": False}, None, 1.1)
    assert ve._voice.preset == "dark_lord"
    assert ve._voice.poof_sfx_enabled is False

    import time

    src_wav = tmp_path / "sample.wav"
    _write_test_wav(src_wav, sr=16_000, seconds=0.4)
    ve._handle_command({"cmd": "add_custom_voice", "path": str(src_wav), "label": "Smilen"}, None, 1.2)
    deadline = time.monotonic() + 5.0
    while ve._voice.preset != "custom:smilen" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ve._voice.preset == "custom:smilen"

    ve._handle_command({"cmd": "delete_custom_voice", "slug": "smilen"}, None, 1.3)
    assert ve._voice.preset == "narrator"
    ve._cleanup()
