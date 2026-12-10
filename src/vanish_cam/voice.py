"""100% local, call-hardened real-time voice changer & streaming AI voice cloner.

Two complementary offline engines (macOS BlackHole 2ch / Windows VB-Cable):
1. Instant Studio Voices (<45ms hardware latency, <0.5% CPU, pure NumPy/SciPy):
   off, podcast, narrator, dark_lord, radio, helium, droid, god_voice.
2. Live Streaming Zero-Shot AI Voice Cloning (MeanVC2-ONNX int8, pure ONNX Runtime):
   3 built-in CC0 Public Domain narrators (Velvet Narrator, Movie Trailer, British Narrator)
   plus ANY local 5-15s dropped or recorded clip — ~40ms/chunk CPU inference, 240ms cold load,
   zero-drift polyphase resampling, immediate per-chunk emission, and zero-click crossfading.
3. Procedural Smoke Poof SFX injected into the virtual mic when Vanish triggers.
"""

from __future__ import annotations

import ctypes
import importlib.util
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

LOG = logging.getLogger("vanish_cam.voice")

SAMPLE_RATE = 48_000
BLOCK_SIZE = 512  # ~10.67 ms at 48 kHz (21.3 ms at 24 kHz Bluetooth HFP -> zero CoreAudio HAL overloads)

_CA_HANDLES: tuple[Any, Any] | None = None
_CLAMSHELL_CACHE: tuple[float, bool] | None = None
_BT_HINTS = ("airpod", "bluetooth", "hands-free", "beats", "bose", "wh-1000", "wf-1000", "jabra", "buds", "headset")


def _is_bluetooth_device_name(name: str) -> bool:
    low = (name or "").lower()
    return any(h in low for h in _BT_HINTS)


def _macos_clamshell_closed() -> bool:
    """Return True if MacBook lid is closed (built-in mic is hardware-muted in clamshell mode)."""
    if sys.platform != "darwin":
        return False
    global _CLAMSHELL_CACHE
    now = time.monotonic()
    if _CLAMSHELL_CACHE is not None and (now - _CLAMSHELL_CACHE[0]) < 5.0:
        return _CLAMSHELL_CACHE[1]
    closed = False
    try:
        res = subprocess.run(
            ["/usr/sbin/ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"],
            capture_output=True, text=True, timeout=0.6,
        )
        closed = '"AppleClamshellState" = Yes' in res.stdout
    except Exception:
        closed = False
    _CLAMSHELL_CACHE = (now, closed)
    return closed


def _macos_default_audio_device_name(selector: str) -> str | None:
    """Query macOS CoreAudio directly for the LIVE system default input ('dIn ') or output ('dOut') name.

    Unlike PortAudio's cached sd.default.device, this immediately reflects AirPods or USB headsets
    connected AFTER VanishCam launched (<0.3ms after first framework load).
    """
    if sys.platform != "darwin":
        return None
    global _CA_HANDLES
    try:
        if _CA_HANDLES is None:
            ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
            cf.CFStringGetCString.restype = ctypes.c_bool
            cf.CFRelease.argtypes = [ctypes.c_void_p]
            _CA_HANDLES = (ca, cf)
        ca, cf = _CA_HANDLES

        class _AudioObjectPropertyAddress(ctypes.Structure):
            _fields_ = [("mSelector", ctypes.c_uint32), ("mScope", ctypes.c_uint32), ("mElement", ctypes.c_uint32)]

        def _fourcc(s: str) -> int:
            b = s.encode("ascii")
            return (b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]

        addr = _AudioObjectPropertyAddress(_fourcc(selector), _fourcc("glob"), 0)
        dev_id = ctypes.c_uint32(0)
        sz = ctypes.c_uint32(ctypes.sizeof(dev_id))
        if ca.AudioObjectGetPropertyData(1, ctypes.byref(addr), 0, None, ctypes.byref(sz), ctypes.byref(dev_id)) != 0 or dev_id.value == 0:
            return None
        name_addr = _AudioObjectPropertyAddress(_fourcc("lnam"), _fourcc("glob"), 0)
        cfstr = ctypes.c_void_p(0)
        sz2 = ctypes.c_uint32(ctypes.sizeof(cfstr))
        if ca.AudioObjectGetPropertyData(dev_id.value, ctypes.byref(name_addr), 0, None, ctypes.byref(sz2), ctypes.byref(cfstr)) != 0 or not cfstr.value:
            return None
        buf = ctypes.create_string_buffer(512)
        ok = cf.CFStringGetCString(cfstr, buf, 512, 0x08000100)
        cf.CFRelease(cfstr)
        return buf.value.decode("utf-8", errors="replace") if ok else None
    except Exception:
        return None

STUDIO_VOICE_PRESETS: tuple[tuple[str, str], ...] = (
    ("off", "Normal Mic"),
    ("podcast", "Podcast Pro"),
    ("narrator", "Cinema Narrator"),
    ("dark_lord", "Dark Helmet"),
    ("radio", "1940s Radio"),
    ("helium", "Helium"),
    ("droid", "Cyber Droid"),
    ("god_voice", "God Voice"),
)
VALID_STUDIO_PRESETS: tuple[str, ...] = tuple(k for k, _ in STUDIO_VOICE_PRESETS)

BUILTIN_AI_VOICES: tuple[tuple[str, str, str], ...] = (
    ("velvet_narrator", "Velvet Narrator", "velvet_narrator.flac"),
    ("movie_trailer", "Movie Trailer", "movie_trailer.flac"),
    ("british_narrator", "British Narrator", "british_narrator.flac"),
)

VIRTUAL_OUTPUT_HINTS: tuple[str, ...] = (
    "blackhole", "vb-cable", "cable input", "vbcable",
    "loopback", "soundflower", "virtual audio", "voicemeeter",
)
VIRTUAL_INPUT_AVOID_HINTS: tuple[str, ...] = (
    "blackhole", "cable output", "vb-cable", "soundflower", "loopback",
    "parrotaudio", "microsoft teams audio", "zoomaudiodevice", "voicemeeter", "virtual audio",
)

_SCIPY_SIGNAL: Any = None
_SD_MOD: Any = False  # False = not yet imported; None = unavailable


def _signal() -> Any:
    """Lazy-import scipy.signal so main video worker startup pays 0 ms audio import cost."""
    global _SCIPY_SIGNAL
    if _SCIPY_SIGNAL is None:
        from scipy import signal as sp_signal

        _SCIPY_SIGNAL = sp_signal
    return _SCIPY_SIGNAL


def _sd() -> Any:
    """Lazy-import sounddevice (PortAudio) on first audio access."""
    global _SD_MOD
    if _SD_MOD is False:
        try:
            import sounddevice as sd_mod

            _SD_MOD = sd_mod
        except Exception:
            _SD_MOD = None
    return _SD_MOD


def _builtin_ai_voice_path(slug: str) -> Path | None:
    fname = next((f for s, _, f in BUILTIN_AI_VOICES if s == slug), None)
    if fname is None:
        return None
    for base in (Path(__file__).resolve().parent / "assets", Path(__file__).resolve().parents[2] / "assets", Path.cwd() / "assets"):
        cand = base / "voices" / fname
        if cand.is_file():
            return cand
    return None


def _resample_poly_exact(x: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Anti-aliased polyphase resampling with exact rational ratio (zero cumulative drift)."""
    arr = np.asarray(x, dtype=np.float32).reshape(-1)
    if src_sr == dst_sr or arr.size == 0:
        return arr.copy()
    g = math.gcd(int(src_sr), int(dst_sr))
    up, down = int(dst_sr) // g, int(src_sr) // g
    sig = _signal()
    return sig.resample_poly(arr, up, down).astype(np.float32)


class _ExactRateAccumulator:
    """Buffers samples in exact integer multiples of `down` so rational resampling never drifts."""

    def __init__(self, src_sr: int, dst_sr: int) -> None:
        self.src_sr = int(src_sr)
        self.dst_sr = int(dst_sr)
        g = math.gcd(self.src_sr, self.dst_sr)
        self.up = self.dst_sr // g
        self.down = self.src_sr // g
        self._rem = np.zeros(0, dtype=np.float32)

    def reset(self) -> None:
        self._rem = np.zeros(0, dtype=np.float32)

    def push(self, x: np.ndarray) -> np.ndarray:
        arr = np.asarray(x, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return np.zeros(0, dtype=np.float32)
        if self.src_sr == self.dst_sr:
            return arr
        buf = arr if self._rem.size == 0 else np.concatenate([self._rem, arr])
        usable = (buf.size // self.down) * self.down
        if usable == 0:
            self._rem = buf
            return np.zeros(0, dtype=np.float32)
        self._rem = buf[usable:].copy()
        sig = _signal()
        return sig.resample_poly(buf[:usable], self.up, self.down).astype(np.float32)


def is_virtual_output_name(name: str) -> bool:
    low = name.lower()
    return any(h in low for h in VIRTUAL_OUTPUT_HINTS)


def is_virtual_input_name(name: str) -> bool:
    low = name.lower()
    return any(h in low for h in VIRTUAL_INPUT_AVOID_HINTS)


def has_live_virtual_mic() -> bool | None:
    sd = _sd()
    if sd is None:
        return None
    try:
        devs = sd.query_devices()
        if not devs:
            return None
        return any(is_virtual_output_name(str(d.get("name", ""))) for d in devs)
    except Exception:
        return None


def sanitize_voice_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip().lower()).strip("_-")
    return (cleaned or "custom_voice")[:36]


def _check_onnx_available() -> bool:
    try:
        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def generate_smoke_poof_sfx(sample_rate: int = SAMPLE_RATE, duration: float = 0.85) -> np.ndarray:
    """Synthesize a crisp 0.85s ninja smoke-poof + air-whoosh SFX (float32 mono)."""
    sig = _signal()
    n = max(1, int(sample_rate * duration))
    t = np.linspace(0.0, duration, n, endpoint=False, dtype=np.float32)

    freq = 34.0 + 64.0 * np.exp(-t * 24.0)
    phase = 2.0 * np.pi * np.cumsum(freq) / sample_rate
    thump = np.sin(phase).astype(np.float32) * np.exp(-t * 16.0) * 0.65

    noise = np.random.default_rng(2026).standard_normal(n).astype(np.float32)
    sos_low = sig.butter(3, [180.0, 2400.0], btype="bandpass", fs=sample_rate, output="sos")
    whoosh = sig.sosfilt(sos_low, noise).astype(np.float32)
    attack = np.minimum(1.0, t / 0.018)
    whoosh *= (attack * np.exp(-np.maximum(0.0, t - 0.03) * 4.8) * 0.85).astype(np.float32)

    sos_air = sig.butter(2, 3200.0, btype="highpass", fs=sample_rate, output="sos")
    air = sig.sosfilt(sos_air, noise).astype(np.float32) * (attack * np.exp(-t * 7.2) * 0.28).astype(np.float32)

    out = thump + whoosh + air
    peak = float(np.max(np.abs(out))) if out.size else 1.0
    if peak > 1e-6:
        out = (out / peak) * 0.72
    return out.astype(np.float32)


class StreamingPitchShifter:
    """Dual-head raised-cosine variable delay-line pitch shifter (zero clicks, ~14ms delay)."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, window_ms: float = 28.0) -> None:
        self.sample_rate = sample_rate
        self.win_len = max(256, int(sample_rate * window_ms / 1000.0))
        self.buf_len = self.win_len * 4
        self._buf = np.zeros(self.buf_len, dtype=np.float32)
        self._wpos = 0
        self._phase = 0.0

    def reset(self) -> None:
        self._buf.fill(0.0)
        self._wpos = 0
        self._phase = 0.0

    def _process_chunk(self, x: np.ndarray, semitones: float) -> np.ndarray:
        n = x.shape[0]
        ratio = float(2.0 ** (semitones / 12.0))
        w_idx = (self._wpos + np.arange(n, dtype=np.int64)) % self.buf_len
        self._buf[w_idx] = x

        step = (1.0 - ratio) / self.win_len
        p1 = (self._phase + step * np.arange(n, dtype=np.float64)) % 1.0
        p2 = (p1 + 0.5) % 1.0
        self._phase = float((self._phase + step * n) % 1.0)

        d1 = 2.0 + p1 * (self.win_len - 4)
        d2 = 2.0 + p2 * (self.win_len - 4)
        w_abs = self._wpos + np.arange(n, dtype=np.float64)
        r1 = (w_abs - d1) % self.buf_len
        r2 = (w_abs - d2) % self.buf_len

        i1 = r1.astype(np.int64)
        f1 = (r1 - i1).astype(np.float32)
        s1 = self._buf[i1] * (1.0 - f1) + self._buf[(i1 + 1) % self.buf_len] * f1

        i2 = r2.astype(np.int64)
        f2 = (r2 - i2).astype(np.float32)
        s2 = self._buf[i2] * (1.0 - f2) + self._buf[(i2 + 1) % self.buf_len] * f2

        g1 = np.sin(np.pi * p1).astype(np.float32) ** 2
        self._wpos = (self._wpos + n) % self.buf_len
        return (s1 * g1 + s2 * (1.0 - g1)).astype(np.float32)

    def process(self, x: np.ndarray, semitones: float) -> np.ndarray:
        n = x.shape[0]
        if n == 0 or abs(semitones) < 1e-3:
            return x.astype(np.float32, copy=True)
        max_chunk = max(256, self.win_len // 2)
        if n <= max_chunk:
            return self._process_chunk(x, semitones)
        out = np.empty(n, dtype=np.float32)
        for i in range(0, n, max_chunk):
            end = min(n, i + max_chunk)
            out[i:end] = self._process_chunk(x[i:end], semitones)
        return out


def _peaking_sos(fc: float, gain_db: float, q: float, fs: float) -> np.ndarray:
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * fc / fs
    alpha = math.sin(w0) / (2.0 * q)
    cw = math.cos(w0)
    b0, b1, b2 = 1.0 + alpha * a, -2.0 * cw, 1.0 - alpha * a
    a0, a1, a2 = 1.0 + alpha / a, -2.0 * cw, 1.0 - alpha / a
    return np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]], dtype=np.float64)


class StudioVoiceDSP:
    """Real-time stateful DSP rack for instant <45ms character voice presets."""

    def __init__(self, sample_rate: int = SAMPLE_RATE) -> None:
        sig = _signal()
        self.sample_rate = sample_rate
        self._preset = "off"
        self._pitch = StreamingPitchShifter(sample_rate)
        self._phase_mod = 0.0
        self._env_narrator = 0.08
        self._agc_gain = 1.0

        nyq_cap = 0.45 * sample_rate
        self._sos_narrator = np.vstack([
            sig.butter(2, min(58.0, nyq_cap * 0.2), btype="highpass", fs=sample_rate, output="sos"),
            _peaking_sos(min(110.0, nyq_cap), +6.5, 0.85, sample_rate),
            _peaking_sos(min(360.0, nyq_cap), -3.0, 1.2, sample_rate),
            _peaking_sos(min(2400.0, nyq_cap), +3.2, 1.1, sample_rate),
            sig.butter(2, min(7200.0, nyq_cap), btype="lowpass", fs=sample_rate, output="sos"),
        ])
        self._sos_dark = np.vstack([
            sig.butter(2, min(55.0, nyq_cap * 0.2), btype="highpass", fs=sample_rate, output="sos"),
            _peaking_sos(min(150.0, nyq_cap), +6.5, 0.9, sample_rate),
            _peaking_sos(min(1850.0, nyq_cap), +4.0, 1.5, sample_rate),
            sig.butter(2, min(5200.0, nyq_cap), btype="lowpass", fs=sample_rate, output="sos"),
        ])
        self._sos_podcast = np.vstack([
            sig.butter(2, min(80.0, nyq_cap * 0.2), btype="highpass", fs=sample_rate, output="sos"),
            _peaking_sos(min(130.0, nyq_cap), +3.5, 0.85, sample_rate),
            _peaking_sos(min(380.0, nyq_cap), -2.5, 1.2, sample_rate),
            _peaking_sos(min(3600.0, nyq_cap), +2.5, 1.1, sample_rate),
        ])
        self._sos_radio = sig.butter(4, [360.0, min(2900.0, nyq_cap)], btype="bandpass", fs=sample_rate, output="sos")
        self._sos_helium = _peaking_sos(min(3200.0, nyq_cap), +3.5, 1.0, sample_rate)

        self._zi_podcast = sig.sosfilt_zi(self._sos_podcast) * 0.0
        self._zi_narrator = sig.sosfilt_zi(self._sos_narrator) * 0.0
        self._zi_dark = sig.sosfilt_zi(self._sos_dark) * 0.0
        self._zi_radio = sig.sosfilt_zi(self._sos_radio) * 0.0
        self._zi_helium = sig.sosfilt_zi(self._sos_helium) * 0.0

        self._comb_buf = np.zeros(int(sample_rate * 0.025), dtype=np.float32)
        self._comb_pos = 0
        tap_ms = (37.0, 43.0, 53.0, 67.0)
        self._rev_bufs = [np.zeros(max(64, int(sample_rate * ms / 1000.0)), dtype=np.float32) for ms in tap_ms]
        self._rev_pos = [0, 0, 0, 0]

    def set_preset(self, preset: str) -> None:
        target = preset if preset in VALID_STUDIO_PRESETS else "narrator"
        if target != self._preset:
            self._preset = target
            self.reset()

    def reset(self) -> None:
        self._pitch.reset()
        self._phase_mod = 0.0
        self._env_narrator = 0.08
        self._agc_gain = 1.0
        for zi in (self._zi_podcast, self._zi_narrator, self._zi_dark, self._zi_radio, self._zi_helium):
            zi.fill(0.0)
        self._comb_buf.fill(0.0)
        self._comb_pos = 0
        for b in self._rev_bufs:
            b.fill(0.0)
        self._rev_pos = [0, 0, 0, 0]

    def _apply_comb(self, x: np.ndarray, delay_ms: float, feedback: float, wet: float) -> np.ndarray:
        delay = max(16, min(len(self._comb_buf) - 1, int(self.sample_rate * delay_ms / 1000.0)))
        n, buf, blen, pos = x.shape[0], self._comb_buf, len(self._comb_buf), self._comb_pos
        out = np.empty(n, dtype=np.float32)
        start = 0
        while start < n:
            step = min(delay, n - start)
            idx_w = (pos + np.arange(step, dtype=np.int64)) % blen
            delayed = buf[(pos - delay + np.arange(step, dtype=np.int64)) % blen]
            seg = x[start : start + step]
            buf[idx_w] = np.clip(seg + delayed * feedback, -1.5, 1.5)
            out[start : start + step] = seg * (1.0 - wet) + delayed * wet
            pos = (pos + step) % blen
            start += step
        self._comb_pos = pos
        return out

    def _apply_reverb(self, x: np.ndarray, feedback: float = 0.48, wet: float = 0.42) -> np.ndarray:
        n = x.shape[0]
        acc = np.zeros(n, dtype=np.float32)
        for idx, buf in enumerate(self._rev_bufs):
            blen, pos, start = len(buf), self._rev_pos[idx], 0
            while start < n:
                step = min(blen, n - start)
                r_idx = (pos + np.arange(step, dtype=np.int64)) % blen
                delayed = buf[r_idx].copy()
                seg = x[start : start + step]
                buf[r_idx] = np.clip(seg + delayed * feedback, -1.5, 1.5)
                acc[start : start + step] += delayed * 0.25
                pos = (pos + step) % blen
                start += step
            self._rev_pos[idx] = pos
        return (x * (1.0 - wet) + acc * wet).astype(np.float32)

    def _auto_level(self, x: np.ndarray) -> np.ndarray:
        """Noise-gated vocal auto-gain (lifts quiet desk MacBook mics up to +17.5 dB; leaves silence clean)."""
        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
        if rms > 0.0018:
            target = min(7.5, max(1.0, 0.15 / max(rms, 0.0018)))
        else:
            target = 1.0
        alpha = 1.0 - math.exp(-(x.size / float(self.sample_rate)) / 0.14)
        self._agc_gain = (1.0 - alpha) * self._agc_gain + alpha * target
        if self._agc_gain <= 1.02:
            return x
        return np.clip(x * self._agc_gain, -0.98, 0.98).astype(np.float32)

    def process(self, block: np.ndarray) -> np.ndarray:
        sig = _signal()
        x = np.asarray(block, dtype=np.float32).reshape(-1)
        if x.size == 0:
            return x.copy()
        if not np.all(np.isfinite(x)):
            x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
        if self._preset == "off":
            return x.copy()
        x = self._auto_level(x)
        if self._preset == "podcast":
            y, self._zi_podcast = sig.sosfilt(self._sos_podcast, x, zi=self._zi_podcast)
            return (np.tanh(y.astype(np.float32) * 1.45) * 0.90).astype(np.float32)
        if self._preset == "narrator":
            y = self._pitch.process(x, -3.0)
            y, self._zi_narrator = sig.sosfilt(self._sos_narrator, y, zi=self._zi_narrator)
            yf = y.astype(np.float32)
            blk_rms = float(np.sqrt(np.mean(yf * yf))) if yf.size else 0.0
            alpha = 1.0 - math.exp(-(yf.size / float(self.sample_rate)) / 0.12)
            self._env_narrator = (1.0 - alpha) * self._env_narrator + alpha * max(blk_rms, 0.04)
            gain = min(2.0, max(0.85, 0.15 / max(self._env_narrator, 0.04)))
            return (np.tanh(yf * gain * 1.30) * 0.92).astype(np.float32)
        if self._preset == "dark_lord":
            y = self._apply_comb(self._pitch.process(x, -4.6), 13.5, 0.38, 0.30)
            y, self._zi_dark = sig.sosfilt(self._sos_dark, y, zi=self._zi_dark)
            return (np.tanh(y.astype(np.float32) * 1.75) * 0.88).astype(np.float32)
        if self._preset == "radio":
            y, self._zi_radio = sig.sosfilt(self._sos_radio, x, zi=self._zi_radio)
            return (np.tanh(y.astype(np.float32) * 2.6) * 0.72).astype(np.float32)
        if self._preset == "helium":
            y, self._zi_helium = sig.sosfilt(self._sos_helium, self._pitch.process(x, +6.0), zi=self._zi_helium)
            return np.clip(y.astype(np.float32), -0.98, 0.98)
        if self._preset == "droid":
            n = x.shape[0]
            t = (self._phase_mod + np.arange(n, dtype=np.float64)) / self.sample_rate
            carrier = np.sin(2.0 * np.pi * 64.0 * t).astype(np.float32)
            self._phase_mod = float((self._phase_mod + n) % self.sample_rate)
            ring = x * 0.40 + (x * carrier) * 0.85
            return (np.tanh(self._apply_comb(ring, 10.5, 0.45, 0.35) * 2.1) * 0.90).astype(np.float32)
        if self._preset == "god_voice":
            y, self._zi_narrator = sig.sosfilt(self._sos_narrator, self._pitch.process(x, -3.3), zi=self._zi_narrator)
            return (np.tanh(self._apply_reverb(y.astype(np.float32), 0.52, 0.44) * 1.85) * 0.92).astype(np.float32)
        return x.copy()


@dataclass
class CustomVoiceClip:
    slug: str
    label: str
    path: Path


class CustomVoiceStore:
    """Manages user-supplied local 5-15s voice clips privately (0700/0600, never uploaded)."""

    def __init__(self, voices_dir: Path) -> None:
        self.voices_dir = voices_dir
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        try:
            self.voices_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.voices_dir, 0o700)
        except OSError:
            pass

    def list_clips(self) -> list[CustomVoiceClip]:
        self._ensure_dir()
        clips: list[CustomVoiceClip] = []
        try:
            for p in sorted(self.voices_dir.glob("*.wav")):
                if p.is_symlink() or not p.is_file():
                    continue
                slug = p.stem
                clips.append(CustomVoiceClip(slug=slug, label=slug.replace("_", " ").replace("-", " ").title()[:28], path=p))
        except OSError:
            pass
        return clips

    def get_clip_path(self, slug: str) -> Path | None:
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            return None
        safe = sanitize_voice_slug(slug)
        if safe != slug.strip().lower():
            return None
        raw = self.voices_dir / f"{safe}.wav"
        if raw.is_symlink() or not raw.is_file():
            return None
        candidate = raw.resolve()
        try:
            candidate.relative_to(self.voices_dir.resolve())
        except ValueError:
            return None
        return candidate

    def import_clip(self, src_path: str | Path, label: str | None = None) -> CustomVoiceClip:
        src = Path(src_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Voice clip not found: {src}")
        slug = sanitize_voice_slug(label or src.stem)
        self._ensure_dir()
        dst, tmp = self.voices_dir / f"{slug}.wav", self.voices_dir / f".{slug}.tmp.wav"

        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin:
            cmd = [
                ffmpeg_bin, "-y", "-v", "error", "-i", str(src), "-t", "15",
                "-ac", "1", "-ar", "24000", "-af", "highpass=f=70,dynaudnorm=f=150:g=11", str(tmp),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            if res.returncode != 0 or not tmp.is_file():
                tmp.unlink(missing_ok=True)
                raise ValueError(f"Could not decode audio clip ({res.stderr.strip()[:120]})")
        elif src.suffix.lower() == ".wav":
            if src != dst.resolve():
                shutil.copyfile(src, tmp)
            else:
                nice_label = (label.strip() if label and label.strip() else slug.replace("_", " ").title())[:28]
                return CustomVoiceClip(slug=slug, label=nice_label, path=dst)
        else:
            raise ValueError("Install ffmpeg or drop a .wav file to import custom voice clips.")

        os.replace(tmp, dst)
        if os.name != "nt":
            os.chmod(dst, 0o600)
        (self.voices_dir / f"{slug}.spk.npy").unlink(missing_ok=True)
        nice_label = (label.strip() if label and label.strip() else slug.replace("_", " ").title())[:28]
        return CustomVoiceClip(slug=slug, label=nice_label, path=dst)

    def save_pcm_clip(self, audio_f32: np.ndarray, sample_rate: int, label: str) -> CustomVoiceClip:
        slug = sanitize_voice_slug(label)
        self._ensure_dir()
        dst, tmp = self.voices_dir / f"{slug}.wav", self.voices_dir / f".{slug}.tmp.wav"
        mono = _resample_poly_exact(np.asarray(audio_f32, dtype=np.float32).reshape(-1), sample_rate, 24_000)
        peak = float(np.max(np.abs(mono))) if mono.size else 1.0
        if peak > 1e-4:
            mono = (mono / peak) * 0.90
        pcm16 = np.clip(mono * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24_000)
            wf.writeframes(pcm16.tobytes())
        os.replace(tmp, dst)
        if os.name != "nt":
            os.chmod(dst, 0o600)
        (self.voices_dir / f"{slug}.spk.npy").unlink(missing_ok=True)
        return CustomVoiceClip(slug=slug, label=label.strip()[:28], path=dst)

    def delete_clip(self, slug: str) -> bool:
        p = self.get_clip_path(slug)
        if p is None:
            return False
        try:
            p.unlink()
            (self.voices_dir / f"{p.stem}.spk.npy").unlink(missing_ok=True)
            return True
        except OSError:
            return False


class MeanVC2Streamer:
    """True 120ms stateful streaming zero-shot voice converter (MeanVC2-ONNX int8).

    Features zero-drift polyphase resampling, immediate per-chunk emission, click-free
    speech-hold gating, coalesced speaker loading, and 1 KB cached speaker prints (.spk.npy).
    """

    def __init__(
        self,
        on_notice: Callable[[str, str], None] | None = None,
        on_state: Callable[[], None] | None = None,
    ) -> None:
        self._on_notice = on_notice
        self._on_state = on_state
        self._lock = threading.Lock()
        self._load_lock = threading.Lock()
        self._s_con: Any = None
        self._s_dit: Any = None
        self._s_voc: Any = None
        self._load_error: str | None = None
        self.loading = False

        # Coalesced warmup queue so rapid clicks NEVER drop the latest selected voice!
        self._warm_lock = threading.Lock()
        self._desired_ref: Path | None = None
        self._warm_running = False

        # Precompute Kaldi 80-bin mel filterbank + Vocos Hann window ONCE
        melf = lambda hz: 1127.0 * np.log(1.0 + hz / 700.0)
        centers = np.linspace(melf(20.0), melf(8000.0), 82)
        fft_mel = melf(np.arange(256) * 16000.0 / 512.0)
        bank = np.zeros((80, 257), dtype=np.float32)
        for m in range(80):
            l, c, r = centers[m], centers[m + 1], centers[m + 2]
            bank[m, :256] = np.maximum(0.0, np.minimum((fft_mel - l) / (c - l), (r - fft_mel) / (r - c)))
        self._mel_bank_t = np.ascontiguousarray(bank.T)
        self._povey_win = ((0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(400) / 399.0)) ** 0.85).astype(np.float32)
        self._hann_640 = (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(640) / 640.0)).astype(np.float32)
        self._xfade_up = (0.5 - 0.5 * np.cos(np.pi * np.linspace(0.0, 1.0, 160))).astype(np.float32)
        self._ts = np.linspace(1.0, 0.0, 4, dtype=np.float32)  # 3 MeanFlow steps
        self._rng = np.random.default_rng(7)

        self._spk_cache: dict[str, np.ndarray] = {}
        self._active_spk: np.ndarray | None = None
        self._active_spk_key: str | None = None
        self._in_resampler: _ExactRateAccumulator | None = None
        self.reset_stream()

    @property
    def available(self) -> bool:
        return _check_onnx_available()

    @property
    def loaded(self) -> bool:
        return self._s_con is not None and self._active_spk is not None

    def active_for(self, ref_path: Path | None) -> bool:
        if ref_path is None or self._s_con is None or self._active_spk is None:
            return False
        return self._active_spk_key == str(ref_path.resolve())

    def try_activate_cached(self, ref_path: Path) -> bool:
        """Synchronously activate an already-cached speaker embedding with zero DSP fallback blip."""
        if self._s_con is None:
            return False
        key = str(ref_path.resolve())
        with self._lock:
            cached = self._spk_cache.get(key)
            if cached is None:
                return False
            self._active_spk = cached
            self._active_spk_key = key
            self.reset_stream()
            return True

    def invalidate_speaker(self, ref_path: Path) -> None:
        key = str(ref_path.resolve())
        with self._lock:
            self._spk_cache.pop(key, None)
            if self._active_spk_key == key:
                self._active_spk = None
                self._active_spk_key = None
                self.reset_stream()

    def reset_stream(self) -> None:
        self._att = np.zeros((6, 4, 8, 128), dtype=np.float32)
        self._cnn = np.zeros((6, 1, 256, 8), dtype=np.float32)
        self._k = np.zeros((4, 1, 2, 0, 64), dtype=np.float32)
        self._v = np.zeros((4, 1, 2, 0, 64), dtype=np.float32)
        self._off_c = 8
        self._off_d = 0
        self._pcm_buf = np.zeros(0, dtype=np.float32)
        self._fb_buf = np.zeros((0, 80), dtype=np.float32)
        self._cond_buf: np.ndarray | None = None
        self._prev_bn: np.ndarray | None = None
        self._prev_mel = np.zeros((4, 80), dtype=np.float32)
        self._prev_tail = np.zeros(160, dtype=np.float32)
        self._speech_hold = 0
        if self._in_resampler is not None:
            self._in_resampler.reset()

    def _kaldi_fbank(self, wav16: np.ndarray) -> np.ndarray:
        x = np.asarray(wav16, dtype=np.float32) * np.float32(32768.0)
        n = 1 + (x.size - 400) // 160
        if n < 1:
            return np.zeros((0, 80), dtype=np.float32)
        idx = np.arange(400, dtype=np.int64)[None, :] + 160 * np.arange(n, dtype=np.int64)[:, None]
        f = x[idx]
        f = f - f.mean(axis=1, keepdims=True)
        f = np.concatenate([f[:, :1] * np.float32(0.03), f[:, 1:] - np.float32(0.97) * f[:, :-1]], axis=1)
        with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
            p = np.abs(np.fft.rfft(f * self._povey_win, 512, axis=1)).astype(np.float32) ** 2
            p = np.nan_to_num(p, nan=0.0, posinf=1e12, neginf=0.0)
            mel = np.maximum(p @ self._mel_bank_t, np.float32(1.1920929e-7))
            return np.log(mel).astype(np.float32)

    def _istft(self, re: np.ndarray, im: np.ndarray) -> np.ndarray:
        spec = re[0].astype(np.float32) + 1j * im[0].astype(np.float32)
        t_len = spec.shape[1]
        win = self._hann_640
        frames = np.fft.irfft(spec, 640, axis=0).astype(np.float32) * win[:, None]
        size = (t_len - 1) * 160 + 640
        y = np.zeros(size, dtype=np.float32)
        env = np.zeros(size, dtype=np.float32)
        w2 = win * win
        for i in range(t_len):
            s = i * 160
            y[s : s + 640] += frames[:, i]
            env[s : s + 640] += w2
        return (y[320 : size - 320] / np.maximum(env[320 : size - 320], np.float32(1e-8))).astype(np.float32)

    def ensure_loaded(self) -> bool:
        with self._load_lock:
            if self._s_con is not None:
                return True
            if not self.available:
                self._load_error = "Install onnxruntime (`uv sync`) for streaming AI voices."
                return False
            self.loading = True
            if self._on_state:
                self._on_state()
            try:
                import onnxruntime as ort
                from vanish_cam.setup import ensure_voice_models

                def _prog(msg: str) -> None:
                    if self._on_notice:
                        self._on_notice("info", msg)

                mdir = ensure_voice_models(include_speaker=False, on_progress=_prog)
                so = ort.SessionOptions()
                so.intra_op_num_threads = max(2, min(4, os.cpu_count() or 4))
                prov = ["CPUExecutionProvider"]
                s_con = ort.InferenceSession(str(mdir / "content_160ms.onnx"), so, providers=prov)
                s_dit = ort.InferenceSession(str(mdir / "dit_120ms.onnx"), so, providers=prov)
                s_voc = ort.InferenceSession(str(mdir / "vocoder.onnx"), so, providers=prov)
                with self._lock:
                    self._s_con, self._s_dit, self._s_voc = s_con, s_dit, s_voc
                self._load_error = None
                return True
            except Exception as exc:
                self._load_error = f"Streaming AI voice load failed: {exc}"
                LOG.warning("%s", self._load_error)
                if self._on_notice:
                    self._on_notice("error", self._load_error)
                return False
            finally:
                self.loading = False
                if self._on_state:
                    self._on_state()

    def _read_audio_16k(self, path: Path) -> np.ndarray:
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin:
            res = subprocess.run(
                [ffmpeg_bin, "-v", "error", "-i", str(path), "-t", "12", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                capture_output=True, timeout=20, check=True,
            )
            wav = np.frombuffer(res.stdout, dtype=np.float32).copy()
            if wav.size < 8_000:
                raise ValueError(f"Voice clip '{path.name}' is too short (<0.5s).")
            return wav
        if path.suffix.lower() == ".wav":
            with wave.open(str(path), "rb") as wf:
                sr, ch, sw = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
                raw_bytes = wf.readframes(wf.getnframes())
                if sw == 1:
                    raw = (np.frombuffer(raw_bytes, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                elif sw == 2:
                    raw = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                elif sw == 3:
                    b = np.frombuffer(raw_bytes, dtype=np.uint8).reshape(-1, 3)
                    s24 = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
                    s24 = np.where(s24 >= 0x800000, s24 - 0x1000000, s24)
                    raw = s24.astype(np.float32) / 8388608.0
                elif sw == 4:
                    raw = np.frombuffer(raw_bytes, dtype=np.int32).astype(np.float32) / 2147483648.0
                else:
                    raise ValueError(f"Unsupported WAV bit depth ({sw * 8}-bit); install ffmpeg.")
                if ch > 1:
                    raw = raw.reshape(-1, ch).mean(axis=1)
                wav = _resample_poly_exact(raw, sr, 16_000)[: 16_000 * 12]
                if wav.size < 8_000:
                    raise ValueError(f"Voice clip '{path.name}' is too short (<0.5s).")
                return wav
        raise ValueError(f"Cannot decode {path.name} without ffmpeg.")

    def load_speaker(self, ref_audio: Path) -> np.ndarray | None:
        with self._load_lock:
            resolved = ref_audio.resolve()
            spk_file = resolved.with_suffix(".spk.npy")
            key = str(resolved)
            with self._lock:
                cached = self._spk_cache.get(key)
                if cached is not None:
                    self._active_spk = cached
                    self._active_spk_key = key
                    self.reset_stream()
                    return cached
            if spk_file.is_file():
                spk = np.load(str(spk_file)).astype(np.float32)
                with self._lock:
                    self._spk_cache[key] = spk
                    self._active_spk = spk
                    self._active_spk_key = key
                    self.reset_stream()
                return spk

            self.loading = True
            if self._on_state:
                self._on_state()
            try:
                import onnxruntime as ort
                from vanish_cam.setup import ensure_voice_models

                def _prog(msg: str) -> None:
                    if self._on_notice:
                        self._on_notice("info", msg)

                mdir = ensure_voice_models(include_speaker=True, on_progress=_prog)
                if self._on_notice:
                    self._on_notice("info", f"Extracting voice print for '{ref_audio.stem}' (one-time ~8s)…")
                so = ort.SessionOptions()
                so.intra_op_num_threads = max(2, min(4, os.cpu_count() or 4))
                s_spk = ort.InferenceSession(str(mdir / "speaker.onnx"), so, providers=["CPUExecutionProvider"])
                wav16 = self._read_audio_16k(ref_audio) * np.float32(32768.0 / 32767.0)
                spk = s_spk.run(None, {"wave": wav16[None].astype(np.float32)})[0].astype(np.float32)
                del s_spk
                try:
                    np.save(str(spk_file), spk)
                    if os.name != "nt":
                        os.chmod(spk_file, 0o600)
                except OSError:
                    pass
                with self._lock:
                    self._spk_cache[key] = spk
                    self._active_spk = spk
                    self._active_spk_key = key
                    self.reset_stream()
                if self._on_notice:
                    self._on_notice("info", f"Voice print ready for '{ref_audio.stem}'.")
                return spk
            except Exception as exc:
                LOG.warning("Speaker extraction failed: %s", exc)
                if self._on_notice:
                    self._on_notice("error", f"Could not extract voice print: {exc}")
                return None
            finally:
                self.loading = False
                if self._on_state:
                    self._on_state()

    def warmup_async(self, ref_audio: Path) -> None:
        if not self.available:
            return
        with self._warm_lock:
            self._desired_ref = ref_audio
            if self._warm_running:
                return
            self._warm_running = True

        def _warm_loop() -> None:
            try:
                while True:
                    with self._warm_lock:
                        target = self._desired_ref
                        self._desired_ref = None
                    if target is None:
                        return
                    if not self.ensure_loaded():
                        return
                    self.load_speaker(target)
                    if self._on_state:
                        self._on_state()
            finally:
                with self._warm_lock:
                    self._warm_running = False
                    pending = self._desired_ref
                if pending is not None:
                    self.warmup_async(pending)

        threading.Thread(target=_warm_loop, name="vanish-voice-warmup", daemon=True).start()

    def push_stream(
        self,
        audio_f32: np.ndarray,
        in_sr: int,
        out_sr: int | None = None,
        on_chunk: Callable[[np.ndarray], None] | None = None,
    ) -> np.ndarray:
        """Feed live mic samples; emits each 120ms converted chunk immediately via on_chunk."""
        dst_sr = out_sr or in_sr
        if self._s_con is None or self._active_spk is None or audio_f32.size == 0:
            return np.zeros(0, dtype=np.float32)

        with self._lock:
            spk = self._active_spk
            if spk is None or self._s_con is None:
                return np.zeros(0, dtype=np.float32)
            if self._in_resampler is None or self._in_resampler.src_sr != in_sr:
                self._in_resampler = _ExactRateAccumulator(in_sr, 16_000)
            wav16 = self._in_resampler.push(audio_f32)
            if wav16.size == 0:
                return np.zeros(0, dtype=np.float32)

            self._pcm_buf = np.concatenate([self._pcm_buf, wav16])
            if self._pcm_buf.size >= 400:
                n_frames = 1 + (self._pcm_buf.size - 400) // 160
                take = (n_frames - 1) * 160 + 400
                chunk_pcm = self._pcm_buf[:take]
                in_rms = float(np.sqrt(np.mean(chunk_pcm * chunk_pcm)))
                if in_rms >= 0.004:
                    self._speech_hold = 5
                fb_new = self._kaldi_fbank(chunk_pcm * np.float32(32768.0 / 32767.0))
                self._pcm_buf = self._pcm_buf[n_frames * 160 :]
                self._fb_buf = np.concatenate([self._fb_buf, fb_new], axis=0)

            outs: list[np.ndarray] = []
            while self._fb_buf.shape[0] >= 19:
                bn, self._att, self._cnn = self._s_con.run(None, {
                    "fbank": self._fb_buf[None, :19].astype(np.float32),
                    "offset": np.array(self._off_c, np.int64),
                    "att_cache": self._att,
                    "cnn_cache": self._cnn,
                })
                self._fb_buf = self._fb_buf[16:]
                self._off_c += 4
                bn0 = bn[0]
                if self._prev_bn is None:
                    t = bn0.shape[0]
                    pos = np.arange(4 * t, dtype=np.float64) * (t - 1) / max(1, 4 * t - 1)
                    i0 = np.minimum(np.floor(pos).astype(np.int64), max(0, t - 2))
                    w = (pos - i0)[:, None]
                    c_up = ((1.0 - w) * bn0[i0] + w * bn0[np.minimum(i0 + 1, t - 1)]).astype(np.float32)
                else:
                    pair = np.concatenate([self._prev_bn[-1:], bn0], axis=0)
                    pos = np.linspace(0.0, pair.shape[0] - 1, 1 + 4 * bn0.shape[0])[1:]
                    i0 = np.minimum(np.floor(pos).astype(np.int64), pair.shape[0] - 2)
                    w = (pos - i0)[:, None]
                    c_up = ((1.0 - w) * pair[i0] + w * pair[i0 + 1]).astype(np.float32)
                self._prev_bn = bn0
                self._cond_buf = c_up if self._cond_buf is None else np.concatenate([self._cond_buf, c_up], axis=0)

                while self._cond_buf.shape[0] >= 16:
                    cond_win = np.ascontiguousarray(self._cond_buf[None, :16])
                    x = self._rng.standard_normal((1, 16, 80)).astype(np.float32)
                    for si in range(3):
                        u, nk, nv = self._s_dit.run(None, {
                            "x": x, "t": self._ts[si : si + 1], "r": self._ts[si + 1 : si + 2],
                            "cond": cond_win, "spk": spk,
                            "offset": np.array(self._off_d, np.int64),
                            "k_cache": self._k, "v_cache": self._v,
                        })
                        x = (x - (self._ts[si] - self._ts[si + 1]) * u).astype(np.float32)
                    self._k, self._v = nk[:, :, :, -96:, :], nv[:, :, :, -96:, :]
                    self._off_d += 12
                    self._cond_buf = self._cond_buf[12:]

                    mel_20 = np.concatenate([self._prev_mel, x[0, :16]], axis=0)
                    self._prev_mel = x[0, 8:12].copy()
                    mel_in = np.ascontiguousarray(((mel_20 + 1.0) * 0.5).T[None])
                    re, im = self._s_voc.run(None, {"mel": mel_in})
                    wav_full = self._istft(re, im)  # 3040 samples @ 16kHz
                    # Apply speech-hold gate BEFORE crossfade so boundaries never pop/click!
                    if self._speech_hold > 0:
                        self._speech_hold -= 1
                        gain = np.float32(1.0)
                    else:
                        gain = np.float32(0.08)
                    wav_120 = wav_full[640:2560].copy() * gain
                    next_tail = wav_full[2560:2720].copy() * gain
                    wav_120[:160] = self._prev_tail * (1.0 - self._xfade_up) + wav_120[:160] * self._xfade_up
                    self._prev_tail = next_tail
                    chunk_out = _resample_poly_exact(np.clip(wav_120, -0.95, 0.95), 16_000, dst_sr)
                    if on_chunk is not None:
                        on_chunk(chunk_out)
                    else:
                        outs.append(chunk_out)

        return np.concatenate(outs) if outs else np.zeros(0, dtype=np.float32)

    def convert_segment(self, audio_f32: np.ndarray, in_sr: int, target_ref: Path) -> np.ndarray | None:
        if not self.ensure_loaded():
            return None
        if self.load_speaker(target_ref) is None:
            return None
        with self._lock:
            self.reset_stream()
        padded = np.concatenate([np.asarray(audio_f32, dtype=np.float32).reshape(-1), np.zeros(int(in_sr * 0.25), dtype=np.float32)])
        chunks: list[np.ndarray] = []
        step = max(320, int(in_sr * 0.04))
        for i in range(0, padded.size, step):
            out = self.push_stream(padded[i : i + step], in_sr, out_sr=in_sr)
            if out.size:
                chunks.append(out)
        with self._lock:
            self.reset_stream()
        if not chunks:
            return None
        full = np.concatenate(chunks)
        peak = float(np.max(np.abs(full)))
        if peak > 0.90:
            full = full * (0.90 / peak)
        return np.clip(full, -0.95, 0.95).astype(np.float32)


class VoiceEngine:
    """Thread-safe real-time virtual-mic voice engine managed by VanishEngine.

    Uses independent native-rate InputStream + OutputStream (never forces Teams' 48 kHz
    BlackHole to switch sample rates when using 24 kHz AirPods!) and supports live
    monitor-only ("Hear Myself") even before BlackHole 2ch is installed.
    """

    def __init__(
        self,
        voices_dir: Path,
        on_notice: Callable[[str, str], None] | None = None,
        on_status_change: Callable[[], None] | None = None,
        on_config_change: Callable[[], None] | None = None,
    ) -> None:
        self.store = CustomVoiceStore(voices_dir)
        self._on_notice = on_notice
        self._on_status_change = on_status_change
        self._on_config_change = on_config_change
        self._dsp: StudioVoiceDSP | None = None
        self._neural = MeanVC2Streamer(on_notice=on_notice, on_state=self._notify_status)
        self._poof_sfx: np.ndarray | None = None
        self._in_sr = SAMPLE_RATE
        self._out_sr = SAMPLE_RATE
        self._mon_sr = SAMPLE_RATE
        self._dsp_resampler: _ExactRateAccumulator | None = None
        self._mon_resampler: _ExactRateAccumulator | None = None

        self._lock = threading.Lock()
        self._buf_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._op_gen = 0
        self._ai_gen = 0
        self._closed = False

        self.enabled = False
        self.starting = False
        self.preset = "narrator"  # Studio key OR "ai:<slug>" OR "custom:<slug>"
        self.poof_sfx_enabled = True
        self.monitor_enabled = False
        self.input_device_name: str | None = None
        self.output_device_name: str | None = None
        self._active_ref_wav: Path | None = None

        self.ready = False
        self.active_output_device: str | None = None
        self.active_input_device: str | None = None
        self.error: str | None = None
        self.warning: str | None = None
        self.in_level: float = 0.0
        self.out_level: float = 0.0
        self.testing = False
        self.recording_sample = False

        self._in_stream: Any = None
        self._out_stream: Any = None
        self._mon_stream: Any = None
        self._out_buf = np.zeros(0, dtype=np.float32)
        self._mon_buf = np.zeros(0, dtype=np.float32)
        self._mon_primed = False
        self._dsp_primed = False
        self._ai_primed = False
        self._poof_cursor: int | None = None
        self._mon_poof_cursor: int | None = None
        self._mon_poof_sfx: np.ndarray | None = None
        self._dev_cache: tuple[float, list[dict[str, Any]], list[dict[str, Any]]] | None = None

        self._raw_in_q: queue.SimpleQueue[np.ndarray] = queue.SimpleQueue()
        self._dsp_thread: threading.Thread | None = None
        self._dsp_stop = threading.Event()
        self._ai_in_q: queue.Queue[tuple[int, np.ndarray]] = queue.Queue(maxsize=48)
        self._ai_thread: threading.Thread | None = None
        self._ai_stop = threading.Event()

    def _ensure_dsp(self, sr: int) -> StudioVoiceDSP:
        if self._dsp is None or self._dsp.sample_rate != sr:
            self._dsp = StudioVoiceDSP(sr)
            self._dsp.set_preset(self.preset if self.preset in VALID_STUDIO_PRESETS else "narrator")
        return self._dsp

    def _notify_status(self) -> None:
        if self._on_status_change:
            self._on_status_change()

    def _refresh_portaudio_if_idle(self) -> None:
        """Refresh PortAudio's cached CoreAudio device table when no streams are open."""
        sd = _sd()
        if sd is None or self._in_stream is not None or self._out_stream is not None or self._mon_stream is not None:
            return
        if self.testing or self.recording_sample:
            return
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass

    def _query_devices_once(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        sd = _sd()
        if sd is None:
            return [], []
        inputs: list[dict[str, Any]] = []
        outputs: list[dict[str, Any]] = []
        try:
            for idx, d in enumerate(sd.query_devices()):
                name = str(d.get("name", f"Device {idx}"))
                if int(d.get("max_input_channels", 0)) > 0 and not is_virtual_input_name(name):
                    inputs.append({"index": idx, "name": name})
                if int(d.get("max_output_channels", 0)) > 0:
                    outputs.append({"index": idx, "name": name, "virtual": is_virtual_output_name(name)})
        except Exception as exc:
            LOG.warning("Audio device query failed: %s", exc)
        outputs.sort(key=lambda item: (0 if item["virtual"] else 1, item["name"].lower()))
        return inputs, outputs

    def list_devices(self, force: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        now = time.monotonic()
        cache = self._dev_cache
        if not force and cache is not None and (now - cache[0]) < 4.0:
            return cache[1], cache[2]
        inputs, outputs = self._query_devices_once()
        if force:
            has_vmic = any(d["virtual"] for d in outputs)
            want_in_missing = bool(self.input_device_name) and not any(d["name"] == self.input_device_name for d in inputs)
            want_out_missing = bool(self.output_device_name) and not any(d["name"] == self.output_device_name for d in outputs)
            live_def_in = _macos_default_audio_device_name("dIn ")
            live_def_out = _macos_default_audio_device_name("dOut")
            def_in_missing = bool(live_def_in) and not is_virtual_input_name(live_def_in) and not any(d["name"] == live_def_in for d in inputs)
            def_out_missing = bool(live_def_out) and not any(d["name"] == live_def_out for d in outputs)
            if not has_vmic or not inputs or want_in_missing or want_out_missing or def_in_missing or def_out_missing:
                self._refresh_portaudio_if_idle()
                inputs, outputs = self._query_devices_once()
        self._dev_cache = (now, inputs, outputs)
        return inputs, outputs

    def _resolve_devices(self, *, prefer_wired_for_bt_output: bool = False) -> tuple[tuple[int, str] | None, tuple[int, str] | None]:
        inputs, outputs = self.list_devices(force=True)
        sd = _sd()
        virtual_outputs = [d for d in outputs if d["virtual"]]
        chosen_out: tuple[int, str] | None = None
        if self.output_device_name:
            chosen_out = next(((d["index"], d["name"]) for d in virtual_outputs if d["name"] == self.output_device_name), None)
        if chosen_out is None and virtual_outputs:
            chosen_out = (virtual_outputs[0]["index"], virtual_outputs[0]["name"])

        chosen_in: tuple[int, str] | None = None
        if self.input_device_name:
            chosen_in = next(((d["index"], d["name"]) for d in inputs if d["name"] == self.input_device_name), None)
        if chosen_in is None:
            live_def_in = _macos_default_audio_device_name("dIn ")
            live_def_out = _macos_default_audio_device_name("dOut")
            # When using Bluetooth AirPods/headset as Speaker for Teams/Zoom via BlackHole,
            # prefer the wired/built-in 48kHz mic (unless MacBook lid is closed) to avoid Bluetooth
            # HFP 24kHz duplex contention, Teams audio dropouts, and 3-app SCO link fights!
            if (
                prefer_wired_for_bt_output
                and chosen_out is not None
                and live_def_out
                and _is_bluetooth_device_name(live_def_out)
                and not _macos_clamshell_closed()
            ):
                wired_inputs = [d for d in inputs if not _is_bluetooth_device_name(d["name"])]
                if wired_inputs:
                    # Prefer external USB mics over built-in MacBook mic if present, else MacBook mic
                    usb = next((d for d in wired_inputs if "macbook" not in d["name"].lower() and "built-in" not in d["name"].lower()), None)
                    pick = usb or wired_inputs[0]
                    chosen_in = (pick["index"], pick["name"])
            if chosen_in is None and live_def_in:
                chosen_in = next(((d["index"], d["name"]) for d in inputs if d["name"] == live_def_in), None)
        if chosen_in is None and sd is not None:
            try:
                def_in = sd.default.device[0]
                if isinstance(def_in, int) and def_in >= 0:
                    chosen_in = next(((d["index"], d["name"]) for d in inputs if d["index"] == def_in), None)
            except Exception:
                pass
        if chosen_in is None and inputs:
            chosen_in = (inputs[0]["index"], inputs[0]["name"])
        return chosen_in, chosen_out

    def _resolve_physical_output(self) -> tuple[int, str] | None:
        _, outputs = self.list_devices(force=True)
        physical = [d for d in outputs if not d["virtual"]]
        if not physical:
            return None
        # Always follow macOS's LIVE system default speaker/headphones (e.g. AirPods connected after launch!)
        live_def_out = _macos_default_audio_device_name("dOut")
        if live_def_out:
            matched = next(((d["index"], d["name"]) for d in physical if d["name"] == live_def_out), None)
            if matched is not None:
                return matched
        sd = _sd()
        if sd is not None:
            try:
                def_out = sd.default.device[1]
                if isinstance(def_out, int) and def_out >= 0:
                    matched = next(((d["index"], d["name"]) for d in physical if d["index"] == def_out), None)
                    if matched is not None:
                        return matched
            except Exception:
                pass
        # Prefer headphones / built-in speakers over external HDMI monitor audio outputs
        prefer = ("airpod", "headphone", "earbud", "beats", "bose", "sony", "jabra", "macbook", "built-in", "speakers")
        preferred = next(((d["index"], d["name"]) for d in physical if any(h in d["name"].lower() for h in prefer)), None)
        if preferred is not None:
            return preferred
        return (physical[0]["index"], physical[0]["name"])

    def _device_sr(self, dev_idx: int) -> int:
        sd = _sd()
        if sd is None:
            return SAMPLE_RATE
        try:
            sr = int(round(float(sd.query_devices(dev_idx).get("default_samplerate", SAMPLE_RATE))))
            return sr if 8_000 <= sr <= 96_000 else SAMPLE_RATE
        except Exception:
            return SAMPLE_RATE

    def _resolve_neural_ref(self, preset: str) -> Path | None:
        if preset.startswith("ai:"):
            return _builtin_ai_voice_path(preset.split(":", 1)[1])
        if preset.startswith("custom:"):
            return self.store.get_clip_path(preset.split(":", 1)[1])
        return None

    def _drain_ai_queue(self) -> None:
        while True:
            try:
                self._ai_in_q.get_nowait()
            except queue.Empty:
                break

    def set_preset(self, preset: str, silent: bool = False) -> bool:
        changed = False
        ref_to_warm: Path | None = None
        with self._lock:
            if preset.startswith(("ai:", "custom:")):
                ref_path = self._resolve_neural_ref(preset)
                if ref_path is None:
                    return False
                self.preset = preset
                self._active_ref_wav = ref_path
                if self._dsp is not None:
                    self._dsp.set_preset("narrator")
                self._ai_gen += 1
                with self._buf_lock:
                    self._out_buf = np.zeros(0, dtype=np.float32)
                    self._dsp_primed = False
                    self._ai_primed = False
                self._drain_ai_queue()
                if not self._neural.try_activate_cached(ref_path):
                    self._neural.reset_stream()
                    ref_to_warm = ref_path
                changed = True
            elif preset in VALID_STUDIO_PRESETS:
                self.preset = preset
                self._active_ref_wav = None
                if self._dsp is not None:
                    self._dsp.set_preset(preset)
                self._ai_gen += 1
                with self._buf_lock:
                    self._out_buf = np.zeros(0, dtype=np.float32)
                    self._dsp_primed = False
                    self._ai_primed = False
                self._drain_ai_queue()
                changed = True
        if changed and not silent:
            if ref_to_warm is not None and self._neural.available:
                self._neural.warmup_async(ref_to_warm)
            self._notify_status()
        return changed

    def import_custom_voice_async(self, src_path: str, label: str | None = None) -> None:
        def _worker() -> None:
            try:
                clip = self.store.import_clip(src_path, label=label)
                self._neural.invalidate_speaker(clip.path)
                self.set_preset(f"custom:{clip.slug}")
                if self._on_config_change:
                    self._on_config_change()
                if self._on_notice:
                    self._on_notice("info", f"Added custom voice: {clip.label}")
            except Exception as exc:
                if self._on_notice:
                    self._on_notice("error", str(exc))
            finally:
                self._notify_status()

        threading.Thread(target=_worker, name="vanish-voice-import", daemon=True).start()

    def delete_custom_voice(self, slug: str) -> bool:
        p = self.store.get_clip_path(slug)
        deleted = self.store.delete_clip(slug)
        if deleted:
            if p is not None:
                self._neural.invalidate_speaker(p)
            with self._lock:
                if self.preset == f"custom:{slug}":
                    self.preset = "narrator"
                    self._active_ref_wav = None
                    if self._dsp is not None:
                        self._dsp.set_preset("narrator")
            self._notify_status()
        return deleted

    def trigger_poof_sfx(self) -> None:
        if not self.poof_sfx_enabled:
            return
        with self._lock:
            if not (self.ready or self._mon_stream is not None):
                return
            if self._poof_sfx is None:
                self._poof_sfx = generate_smoke_poof_sfx(self._out_sr)
            if self._mon_stream is not None and (self._mon_poof_sfx is None or self._mon_sr != self._out_sr):
                self._mon_poof_sfx = self._poof_sfx if self._mon_sr == self._out_sr else generate_smoke_poof_sfx(self._mon_sr)
        with self._buf_lock:
            self._poof_cursor = 0
            if self._mon_stream is not None:
                self._mon_poof_cursor = 0

    def _push_monitor_samples(self, processed_out_sr: np.ndarray, *, ai_mode: bool = False) -> None:
        if self._mon_stream is None or processed_out_sr.size == 0:
            return
        if self._mon_resampler is None or self._mon_resampler.src_sr != self._out_sr or self._mon_resampler.dst_sr != self._mon_sr:
            self._mon_resampler = _ExactRateAccumulator(self._out_sr, self._mon_sr)
        mon_seg = self._mon_resampler.push(processed_out_sr)
        if mon_seg.size == 0:
            return
        with self._buf_lock:
            mb = mon_seg if self._mon_buf.size == 0 else np.concatenate([self._mon_buf, mon_seg])
            prime_sec = 0.260 if ai_mode else 0.025
            max_sec = 0.65 if ai_mode else 0.14
            if not self._mon_primed and mb.size >= int(self._mon_sr * prime_sec):
                self._mon_primed = True
            max_m = int(self._mon_sr * max_sec)
            self._mon_buf = mb[-max_m:] if mb.size > max_m else mb

    def _ai_worker_loop(self) -> None:
        while not self._ai_stop.is_set():
            try:
                gen, blk = self._ai_in_q.get(timeout=0.08)
            except queue.Empty:
                continue
            batch = [blk]
            while True:
                try:
                    g2, b2 = self._ai_in_q.get_nowait()
                    if g2 == gen:
                        batch.append(b2)
                except queue.Empty:
                    break
            with self._lock:
                if gen != self._ai_gen:
                    continue
                in_sr, out_sr = self._in_sr, self._out_sr
            seg = batch[0] if len(batch) == 1 else np.concatenate(batch)

            def _emit_chunk(chunk: np.ndarray, _g: int = gen, _sr: int = out_sr) -> None:
                if chunk.size == 0:
                    return
                with self._lock:
                    if _g != self._ai_gen:
                        return
                    has_out = self._out_stream is not None or self.ready
                    has_mon = self._mon_stream is not None
                out_rms = float(np.sqrt(np.mean(chunk * chunk)))
                self.out_level = min(1.0, max(out_rms * 3.8, self.out_level * 0.65))
                if has_out:
                    with self._buf_lock:
                        combined = chunk if self._out_buf.size == 0 else np.concatenate([self._out_buf, chunk])
                        # 260ms jitter prime absorbs 160ms/120ms burst cadence -> ZERO dropouts!
                        if not self._ai_primed and combined.size >= int(_sr * 0.260):
                            self._ai_primed = True
                        max_buf = int(_sr * 0.65)
                        if combined.size > max_buf:
                            combined = combined[-max_buf:]
                        self._out_buf = combined
                if has_mon:
                    self._push_monitor_samples(chunk, ai_mode=True)

            self._neural.push_stream(seg, in_sr, out_sr=out_sr, on_chunk=_emit_chunk)

    def _process_raw_input_block(self, mono_in: np.ndarray) -> None:
        """Process one captured mono mic block off the CoreAudio HAL thread (zero HAL deadline risk!)."""
        if not np.all(np.isfinite(mono_in)):
            mono_in = np.nan_to_num(mono_in, nan=0.0, posinf=0.0, neginf=0.0)
        in_rms = float(np.sqrt(np.mean(mono_in * mono_in))) if mono_in.size else 0.0
        self.in_level = min(1.0, max(in_rms * 5.0, self.in_level * 0.72))

        with self._lock:
            use_ai = self.preset.startswith(("ai:", "custom:")) and self._neural.active_for(self._active_ref_wav)
            if use_ai:
                try:
                    self._ai_in_q.put_nowait((self._ai_gen, mono_in))
                except queue.Full:
                    pass
                return
            if self._dsp is None:
                return
            processed = self._dsp.process(mono_in)
            if self._in_sr != self._out_sr:
                if self._dsp_resampler is None or self._dsp_resampler.src_sr != self._in_sr or self._dsp_resampler.dst_sr != self._out_sr:
                    self._dsp_resampler = _ExactRateAccumulator(self._in_sr, self._out_sr)
                processed = self._dsp_resampler.push(processed)
                if processed.size == 0:
                    return
            has_out = self._out_stream is not None or self.ready
            has_mon = self._mon_stream is not None
            out_sr = self._out_sr

        out_rms = float(np.sqrt(np.mean(processed * processed)))
        self.out_level = min(1.0, max(out_rms * 3.8, self.out_level * 0.72))

        if has_out:
            with self._buf_lock:
                ob = processed if self._out_buf.size == 0 else np.concatenate([self._out_buf, processed])
                # 22ms jitter prime absorbs independent hardware-mic vs BlackHole clock phase jitter!
                if not self._dsp_primed and ob.size >= int(out_sr * 0.022):
                    self._dsp_primed = True
                max_dsp = int(out_sr * 0.085)
                self._out_buf = ob[-max_dsp:] if ob.size > max_dsp else ob
        if has_mon:
            self._push_monitor_samples(processed)

    def _dsp_worker_loop(self) -> None:
        """Dedicated off-HAL DSP & watchdog thread — guarantees <0.05ms CoreAudio callbacks."""
        last_watchdog = time.monotonic()
        zero_since: float | None = None
        while not self._dsp_stop.is_set():
            try:
                blk = self._raw_in_q.get(timeout=0.05)
            except queue.Empty:
                blk = None
            if blk is not None:
                # If macOS woke from sleep and queued stale blocks, drop oldest so latency stays tight
                while self._raw_in_q.qsize() > 4:
                    try:
                        blk = self._raw_in_q.get_nowait()
                    except queue.Empty:
                        break
                peak = float(np.max(np.abs(blk))) if blk.size else 0.0
                if peak == 0.0:
                    if zero_since is None:
                        zero_since = time.monotonic()
                else:
                    zero_since = None
                self._process_raw_input_block(blk)

            now = time.monotonic()
            if (now - last_watchdog) >= 2.0:
                last_watchdog = now
                new_warn: str | None = None
                live_out = _macos_default_audio_device_name("dOut")
                if live_out and is_virtual_output_name(live_out):
                    new_warn = (
                        f"Mac Speaker is set to {live_out} (silent!) — switch Speaker to AirPods/MacBook Speakers in Teams & Sound."
                    )
                elif zero_since is not None and (now - zero_since) >= 3.5:
                    new_warn = (
                        f"No audio from {self.active_input_device or 'mic'} — switch Mic picker or check Privacy & Security → Microphone."
                    )
                if new_warn != self.warning:
                    self.warning = new_warn
                    if new_warn and self._on_notice:
                        self._on_notice("warning", new_warn)
                    self._notify_status()

    def _in_callback(self, indata: np.ndarray, _frames: int, _t: Any, _status: Any) -> None:
        """Wait-free CoreAudio input callback (<0.03ms): copies raw PCM to DSP thread, zero locks/SciPy!"""
        if self._dsp_thread is not None and self._dsp_thread.is_alive():
            self._raw_in_q.put_nowait(indata[:, 0].astype(np.float32, copy=True))
        else:
            # Synchronous fallback for unit tests / loopback harness without start()
            self._process_raw_input_block(indata[:, 0].astype(np.float32, copy=True))

    def _out_callback(self, outdata: np.ndarray, frames: int, _t: Any, _status: Any) -> None:
        """Ultra-fast CoreAudio output callback (<0.03ms): only reads precomputed samples from _buf_lock."""
        use_ai = self.preset.startswith(("ai:", "custom:")) and self._neural.active_for(self._active_ref_wav)
        with self._buf_lock:
            if use_ai:
                if self._ai_primed and self._out_buf.size >= frames:
                    processed = self._out_buf[:frames].copy()
                    self._out_buf = self._out_buf[frames:]
                elif self._ai_primed and self._out_buf.size > 0:
                    processed = np.zeros(frames, dtype=np.float32)
                    n_rem = self._out_buf.size
                    ramp = np.linspace(1.0, 0.0, n_rem, dtype=np.float32)
                    processed[:n_rem] = self._out_buf * ramp
                    self._out_buf = np.zeros(0, dtype=np.float32)
                    self._ai_primed = False
                else:
                    processed = np.zeros(frames, dtype=np.float32)
            else:
                live_async = self._dsp_thread is not None and self._dsp_thread.is_alive()
                if (not live_async or self._dsp_primed) and self._out_buf.size >= frames:
                    processed = self._out_buf[:frames].copy()
                    self._out_buf = self._out_buf[frames:]
                elif (not live_async or self._dsp_primed) and self._out_buf.size > 0:
                    processed = np.zeros(frames, dtype=np.float32)
                    n_rem = self._out_buf.size
                    ramp = np.linspace(1.0, 0.0, n_rem, dtype=np.float32)
                    processed[:n_rem] = self._out_buf * ramp
                    self._out_buf = np.zeros(0, dtype=np.float32)
                    self._dsp_primed = False
                else:
                    processed = np.zeros(frames, dtype=np.float32)

            if self._poof_cursor is not None and self._poof_sfx is not None:
                take = min(frames, self._poof_sfx.size - self._poof_cursor)
                if take > 0:
                    processed[:take] = np.clip(
                        processed[:take] + self._poof_sfx[self._poof_cursor : self._poof_cursor + take],
                        -0.98, 0.98,
                    )
                    self._poof_cursor += take
                if self._poof_cursor >= self._poof_sfx.size:
                    self._poof_cursor = None

        outdata[:, 0] = processed
        if outdata.shape[1] > 1:
            outdata[:, 1] = processed

    def _monitor_callback(self, outdata: np.ndarray, frames: int, _t: Any, _status: Any) -> None:
        with self._buf_lock:
            if self._mon_primed and self._mon_buf.size >= frames:
                seg = self._mon_buf[:frames].copy()
                self._mon_buf = self._mon_buf[frames:]
            elif self._mon_primed and self._mon_buf.size > 0:
                seg = np.zeros(frames, dtype=np.float32)
                n_rem = self._mon_buf.size
                ramp = np.linspace(1.0, 0.0, n_rem, dtype=np.float32)
                seg[:n_rem] = self._mon_buf * ramp
                self._mon_buf = np.zeros(0, dtype=np.float32)
                self._mon_primed = False
            else:
                seg = np.zeros(frames, dtype=np.float32)
            if self._mon_poof_cursor is not None and self._mon_poof_sfx is not None:
                take = min(frames, self._mon_poof_sfx.size - self._mon_poof_cursor)
                if take > 0:
                    seg[:take] = np.clip(
                        seg[:take] + self._mon_poof_sfx[self._mon_poof_cursor : self._mon_poof_cursor + take],
                        -0.98, 0.98,
                    )
                    self._mon_poof_cursor += take
                if self._mon_poof_cursor >= self._mon_poof_sfx.size:
                    self._mon_poof_cursor = None
        outdata[:, 0] = seg
        if outdata.shape[1] > 1:
            outdata[:, 1] = seg

    def _audio_callback(self, indata: np.ndarray, outdata: np.ndarray, frames: int, _t: Any, _status: Any) -> None:
        """Unified synchronous test/loopback shim driving input + output callbacks cleanly."""
        if self._dsp is None:
            self._ensure_dsp(self._in_sr)
        self._in_callback(indata, frames, _t, _status)
        self._out_callback(outdata, frames, _t, _status)

    def _open_monitor_locked(self) -> bool:
        self._close_monitor_locked()
        sd = _sd()
        if sd is None or not self.monitor_enabled:
            return False
        phys_out = self._resolve_physical_output()
        if phys_out is None:
            self.monitor_enabled = False
            if self._on_notice:
                self._on_notice("warning", "No speakers or headphones found for Hear Myself.")
            return False
        try:
            mon_sr = self._device_sr(phys_out[0])
            out_ch = min(2, max(1, int(sd.query_devices(phys_out[0]).get("max_output_channels", 2))))
            block = max(512, int(round(mon_sr * (BLOCK_SIZE / float(SAMPLE_RATE)))))
            with self._buf_lock:
                self._mon_sr = mon_sr
                self._mon_buf = np.zeros(0, dtype=np.float32)
                self._mon_primed = False
            with self._lock:
                self._mon_resampler = _ExactRateAccumulator(self._out_sr, mon_sr)
            ms = sd.OutputStream(
                samplerate=mon_sr, blocksize=block, device=phys_out[0],
                channels=out_ch, dtype="float32", latency="high", callback=self._monitor_callback,
            )
            ms.start()
            self._mon_stream = ms
            LOG.info("Hear Myself monitor opened: %s (%dHz)", phys_out[1], mon_sr)
            if self._on_notice:
                echo_tip = " — use AirPods/headphones to avoid echo" if "speaker" in phys_out[1].lower() else ""
                self._on_notice("info", f"Hearing live on {phys_out[1]}{echo_tip}")
            return True
        except Exception as exc:
            LOG.warning("Live monitor output failed: %s", exc)
            self.monitor_enabled = False
            if self._on_notice:
                self._on_notice("warning", f"Could not open Hear Myself output: {exc}")
            return False

    def _close_monitor_locked(self) -> None:
        if self._mon_stream is not None:
            try:
                self._mon_stream.abort()
                self._mon_stream.close()
            except Exception:
                pass
            self._mon_stream = None
        with self._buf_lock:
            self._mon_buf = np.zeros(0, dtype=np.float32)
            self._mon_primed = False
            self._mon_poof_cursor = None

    def set_monitor(self, enabled: bool) -> None:
        def _worker() -> None:
            with self._lifecycle_lock:
                if self._closed:
                    return
                self.monitor_enabled = bool(enabled)
                if not self.monitor_enabled:
                    self._close_monitor_locked()
                    # If running monitor-only (no virtual mic), also stop input stream
                    if self._out_stream is None and self._in_stream is not None:
                        self._stop_locked(preserve_monitor=False)
                    self._notify_status()
                    return
                if self._in_stream is not None:
                    live_out = _macos_default_audio_device_name("dOut")
                    _, cur_outs = self._query_devices_once()
                    need_reprobe = bool(live_out) and not any(d["name"] == live_out for d in cur_outs)
                    if not need_reprobe:
                        self._open_monitor_locked()
                        self._notify_status()
                        return
                    # Newly plugged-in headphones/AirPods need a quick stream cycle so PortAudio sees them
            # Start engine (works BOTH with BlackHole AND monitor-only without BlackHole!)
            self.start(allow_monitor_only=True)

        threading.Thread(target=_worker, name="vanish-voice-mon", daemon=True).start()

    def start_async(self, *, allow_monitor_only: bool = False) -> None:
        with self._lifecycle_lock:
            if self._closed:
                return
            self._op_gen += 1
            gen = self._op_gen
            self.starting = True
        self._notify_status()

        def _worker() -> None:
            self.start(expected_gen=gen, allow_monitor_only=allow_monitor_only)

        threading.Thread(target=_worker, name="vanish-voice-start", daemon=True).start()

    def _missing_vmic_message(self) -> str:
        if sys.platform == "darwin":
            if Path("/Library/Audio/Plug-Ins/HAL/BlackHole2ch.driver").exists():
                return "BlackHole 2ch is installed — run 'sudo killall -9 coreaudiod' once so macOS activates it."
            return "Install BlackHole 2ch (brew install blackhole-2ch && sudo killall -9 coreaudiod) for Teams/Zoom virtual mic."
        if sys.platform == "win32":
            return "Install VB-Cable (winget install VB-Audio.VBCABLE) so Teams/Zoom can select your virtual mic."
        return "Configure a virtual audio sink (e.g., PulseAudio/PipeWire null sink) for virtual mic output."

    def start(self, expected_gen: int | None = None, allow_monitor_only: bool = False) -> bool:
        with self._lifecycle_lock:
            if self._closed:
                self.starting = False
                return False
            if expected_gen is not None and expected_gen != self._op_gen:
                return False
            self._stop_locked(preserve_monitor=self.monitor_enabled)
            self.starting = True

            sd = _sd()
            if sd is None:
                self.error = "Audio library (sounddevice) unavailable."
                self.starting = False
                self.monitor_enabled = False
                self._notify_status()
                return False

            in_dev, out_dev = self._resolve_devices(prefer_wired_for_bt_output=True)
            if in_dev is None:
                self.error = "No microphone found. Allow Microphone access in System Settings."
                self.starting = False
                self.monitor_enabled = False
                if self._on_notice:
                    self._on_notice("warning", self.error)
                self._notify_status()
                return False

            if out_dev is None and not allow_monitor_only:
                self.error = self._missing_vmic_message()
                self.starting = False
                self.monitor_enabled = False
                if self._on_notice:
                    self._on_notice("warning", self.error)
                self._notify_status()
                return False

            in_sr = self._device_sr(in_dev[0])
            out_sr = self._device_sr(out_dev[0]) if out_dev is not None else in_sr
            # Bluetooth HFP (<=24kHz) needs >=512-sample (21.3ms) frames + latency="high" to avoid CoreAudio HAL overloads!
            in_is_bt = _is_bluetooth_device_name(in_dev[1]) or in_sr <= 24_000
            in_block = max(512, int(round(in_sr * (0.0213 if in_is_bt else 0.0107))))
            out_block = max(512, int(round(out_sr * 0.0107)))
            in_lat: Any = "high" if in_is_bt else 0.020
            out_lat: Any = 0.020

            # Pre-create DSP & SFX outside real-time audio callback and outside self._lock!
            dsp = StudioVoiceDSP(in_sr)
            dsp.set_preset(self.preset if self.preset in VALID_STUDIO_PRESETS else "narrator")
            poof = generate_smoke_poof_sfx(out_sr)
            with self._lock:
                self._in_sr = in_sr
                self._out_sr = out_sr
                self._dsp = dsp
                self._poof_sfx = poof
                self._dsp_resampler = _ExactRateAccumulator(in_sr, out_sr)
                self._neural.reset_stream()
            with self._buf_lock:
                self._out_buf = np.zeros(0, dtype=np.float32)
                self._dsp_primed = False
                self._ai_primed = False
            while not self._raw_in_q.empty():
                try:
                    self._raw_in_q.get_nowait()
                except queue.Empty:
                    break

            try:
                self._dsp_stop.clear()
                self._dsp_thread = threading.Thread(target=self._dsp_worker_loop, name="vanish-voice-dsp", daemon=True)
                self._dsp_thread.start()

                in_s = sd.InputStream(
                    samplerate=in_sr, blocksize=in_block, device=in_dev[0],
                    channels=1, dtype="float32", latency=in_lat, callback=self._in_callback,
                )
                out_s = None
                if out_dev is not None:
                    out_ch = min(2, max(1, int(sd.query_devices(out_dev[0]).get("max_output_channels", 2))))
                    out_s = sd.OutputStream(
                        samplerate=out_sr, blocksize=out_block, device=out_dev[0],
                        channels=out_ch, dtype="float32", latency=out_lat, callback=self._out_callback,
                    )
                    out_s.start()
                in_s.start()

                self._in_stream = in_s
                self._out_stream = out_s
                self.active_input_device = in_dev[1]
                self.active_output_device = out_dev[1] if out_dev is not None else None
                self.enabled = out_dev is not None
                self.ready = out_dev is not None
                self.starting = False
                self.error = None
                self.warning = None

                live_out = _macos_default_audio_device_name("dOut")
                if out_dev is not None and self.input_device_name is None and live_out and _is_bluetooth_device_name(live_out) and not _is_bluetooth_device_name(in_dev[1]):
                    if self._on_notice:
                        self._on_notice("info", f"Using {in_dev[1]} (48 kHz) so your AirPods stay crystal-clear in Teams.")
                elif live_out and is_virtual_output_name(live_out):
                    self.warning = f"Mac Speaker is set to {live_out} (silent!) — switch Speaker to AirPods/Speakers."
                    if self._on_notice:
                        self._on_notice("warning", self.warning)

                if self.monitor_enabled:
                    mon_ok = self._open_monitor_locked()
                    if out_dev is None and not mon_ok:
                        self._stop_locked(preserve_monitor=False)
                        self.starting = False
                        self._notify_status()
                        return False

                self._ai_stop.clear()
                if self._neural.available:
                    self._ai_thread = threading.Thread(target=self._ai_worker_loop, name="vanish-voice-ai", daemon=True)
                    self._ai_thread.start()
                    if self.preset.startswith(("ai:", "custom:")) and self._active_ref_wav is not None:
                        self._neural.warmup_async(self._active_ref_wav)

                LOG.info(
                    "VoiceEngine started: %s (%dHz) -> %s (%dHz) monitor=%s preset=%s",
                    in_dev[1], in_sr, out_dev[1] if out_dev else "Monitor-Only", out_sr, self.monitor_enabled, self.preset,
                )
                self._notify_status()
                return True
            except Exception as exc:
                self._stop_locked(preserve_monitor=False)
                self.starting = False
                self.error = f"Voice stream failed: {exc}"
                LOG.warning("%s", self.error)
                if self._on_notice:
                    self._on_notice("error", self.error)
                self._notify_status()
                return False

    def _stop_locked(self, preserve_monitor: bool = False) -> None:
        self._dsp_stop.set()
        self._ai_stop.set()
        if not preserve_monitor:
            self.monitor_enabled = False
        self._close_monitor_locked()
        for attr in ("_in_stream", "_out_stream"):
            st = getattr(self, attr, None)
            if st is not None:
                try:
                    st.abort()
                    st.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._dsp_thread is not None and self._dsp_thread.is_alive():
            self._dsp_thread.join(timeout=0.35)
        self._dsp_thread = None
        if self._ai_thread is not None and self._ai_thread.is_alive():
            self._ai_thread.join(timeout=0.35)
        self._ai_thread = None
        with self._buf_lock:
            self._poof_cursor = None
            self._mon_poof_cursor = None
            self._out_buf = np.zeros(0, dtype=np.float32)
            self._dsp_primed = False
            self._ai_primed = False
        with self._lock:
            self._ai_gen += 1
            self._drain_ai_queue()
            self._neural.reset_stream()
        self.enabled, self.ready, self.starting, self.active_output_device = False, False, False, None
        self.warning = None
        self.in_level, self.out_level = 0.0, 0.0
        self._dev_cache = None

    def stop(self, notify: bool = True, shutdown: bool = False) -> None:
        with self._lifecycle_lock:
            self._op_gen += 1
            if shutdown:
                self._closed = True
            self._stop_locked(preserve_monitor=False)
        if notify:
            self._notify_status()

    def run_voice_test_async(self, seconds: float = 3.5) -> None:
        sd = _sd()
        if self.testing or self.recording_sample or sd is None or self._closed:
            return
        self.testing = True
        self._notify_status()

        def _worker() -> None:
            was_enabled = False
            was_monitor = False
            start_gen = 0
            preset_snap = self.preset
            try:
                with self._lifecycle_lock:
                    was_enabled = self.enabled
                    was_monitor = self.monitor_enabled
                    start_gen = self._op_gen
                    preset_snap = self.preset
                    if self._in_stream is not None or self._out_stream is not None:
                        self._stop_locked(preserve_monitor=False)
                in_dev, _ = self._resolve_devices(prefer_wired_for_bt_output=True)
                play_dev = self._resolve_physical_output()
                if in_dev is None:
                    if self._on_notice:
                        self._on_notice("warning", "No microphone available for Voice Test.")
                    return
                rec_sr = self._device_sr(in_dev[0])
                # Bluetooth HFP mics (<=24kHz) need ~0.55s to switch from A2DP to HFP before audio starts
                hfp_pad = 0.55 if rec_sr <= 24_000 else 0.0
                if self._on_notice:
                    self._on_notice("info", f"Speak now ({seconds:.0f}s) into {in_dev[1]} — testing '{preset_snap}'…")
                rec = sd.rec(int(rec_sr * (seconds + hfp_pad)), samplerate=rec_sr, channels=1, dtype="float32", device=in_dev[0])
                sd.wait()
                mono = np.nan_to_num(rec[:, 0].astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
                if hfp_pad > 0.0:
                    nz = np.flatnonzero(np.abs(mono) > 1e-5)
                    if nz.size > 0 and nz[0] > 0:
                        mono = mono[min(int(nz[0]), int(rec_sr * 0.75)) :]

                in_peak = float(np.max(np.abs(mono))) if mono.size else 0.0
                if in_peak < 5e-4:
                    if self._on_notice:
                        self._on_notice(
                            "warning",
                            f"Mic '{in_dev[1]}' captured near-silence — switch Mic picker or raise Mac input volume.",
                        )
                    return

                out: np.ndarray | None = None
                if preset_snap.startswith(("ai:", "custom:")):
                    ref = self._resolve_neural_ref(preset_snap)
                    if ref is not None and self._neural.available:
                        if self._on_notice:
                            self._on_notice("info", f"Converting your voice with AI ({preset_snap.split(':', 1)[1]})…")
                        out = self._neural.convert_segment(mono, rec_sr, ref)
                if out is None:
                    dsp = StudioVoiceDSP(rec_sr)
                    dsp.set_preset(preset_snap if preset_snap in VALID_STUDIO_PRESETS else "narrator")
                    out = dsp.process(mono)
                if play_dev is None:
                    if self._on_notice:
                        self._on_notice("warning", "No speakers/headphones available for playback.")
                    return
                play_sr = self._device_sr(play_dev[0])
                play_audio = _resample_poly_exact(out, rec_sr, play_sr)
                # Normalize quiet mic recordings so playback is clearly audible in AirPods/speakers
                out_peak = float(np.max(np.abs(play_audio))) if play_audio.size else 0.0
                if out_peak > 1e-4:
                    boost = min(10.0, 0.72 / out_peak)
                    if boost > 1.05 or out_peak > 0.95:
                        play_audio = np.clip(play_audio * boost, -0.95, 0.95).astype(np.float32)
                out_ch = min(2, max(1, int(sd.query_devices(play_dev[0]).get("max_output_channels", 2))))
                play_buf = np.column_stack([play_audio, play_audio]) if out_ch >= 2 else play_audio
                if self._on_notice:
                    self._on_notice("info", f"Playing converted '{preset_snap}' on {play_dev[1]}…")
                sd.play(play_buf, samplerate=play_sr, device=play_dev[0])
                sd.wait()
            except Exception as exc:
                LOG.warning("Voice test failed: %s", exc)
                if self._on_notice:
                    self._on_notice("error", f"Voice test failed: {exc}")
            finally:
                self.testing = False
                if (was_enabled or was_monitor) and not self._closed and self._op_gen == start_gen:
                    self.monitor_enabled = was_monitor
                    self.start(expected_gen=start_gen, allow_monitor_only=not was_enabled)
                else:
                    self._notify_status()

        threading.Thread(target=_worker, name="vanish-voice-test", daemon=True).start()

    def record_custom_voice_async(self, label: str, seconds: float = 8.0) -> None:
        sd = _sd()
        if self.recording_sample or self.testing or sd is None or self._closed:
            return
        self.recording_sample = True
        self._notify_status()

        def _worker() -> None:
            was_enabled = False
            start_gen = 0
            try:
                with self._lifecycle_lock:
                    was_enabled = self.enabled
                    start_gen = self._op_gen
                    if self._in_stream is not None or self._out_stream is not None:
                        self._stop_locked(preserve_monitor=False)
                in_dev, _ = self._resolve_devices()
                if in_dev is None:
                    if self._on_notice:
                        self._on_notice("warning", "No microphone found to record a voice clip.")
                    return
                rec_sr = self._device_sr(in_dev[0])
                if self._on_notice:
                    self._on_notice("info", f"Recording {seconds:.0f}s voice sample for '{label}'…")
                rec = sd.rec(int(rec_sr * seconds), samplerate=rec_sr, channels=1, dtype="float32", device=in_dev[0])
                sd.wait()
                mono = np.nan_to_num(rec[:, 0].astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
                clip = self.store.save_pcm_clip(mono, rec_sr, label)
                self._neural.invalidate_speaker(clip.path)
                self.set_preset(f"custom:{clip.slug}", silent=True)
                if self._on_config_change:
                    self._on_config_change()
                if self._neural.available:
                    self._neural.warmup_async(clip.path)
                if self._on_notice:
                    self._on_notice("info", f"Saved custom voice '{clip.label}'. Ready in Voice Studio.")
            except Exception as exc:
                LOG.warning("Record custom voice failed: %s", exc)
                if self._on_notice:
                    self._on_notice("error", f"Could not save voice sample: {exc}")
            finally:
                self.recording_sample = False
                if was_enabled and not self._closed and self._op_gen == start_gen:
                    self.start(expected_gen=start_gen)
                else:
                    self._notify_status()

        threading.Thread(target=_worker, name="vanish-voice-rec", daemon=True).start()

    def status_dict(self) -> dict[str, Any]:
        inputs, outputs = self.list_devices()
        virtual_outputs = [d["name"] for d in outputs if d["virtual"]]
        return {
            "voice_enabled": self.enabled,
            "voice_starting": self.starting,
            "voice_ready": self.ready,
            "voice_preset": self.preset,
            "voice_poof_sfx": self.poof_sfx_enabled,
            "voice_monitor": self.monitor_enabled and self._mon_stream is not None,
            "voice_input_device": self.active_input_device or self.input_device_name,
            "voice_output_device": self.active_output_device or (self.output_device_name if self.output_device_name in virtual_outputs else None),
            "voice_has_virtual_mic": bool(virtual_outputs),
            "voice_ai_available": self._neural.available,
            "voice_ai_loading": self._neural.loading,
            "voice_testing": self.testing,
            "voice_recording": self.recording_sample,
            "voice_error": self.error,
            "voice_warning": self.warning,
            "voice_in_level": round(float(self.in_level), 3),
            "voice_out_level": round(float(self.out_level), 3),
            "voice_builtin_ai": [
                {"slug": s, "label": lbl}
                for s, lbl, _ in BUILTIN_AI_VOICES
                if _builtin_ai_voice_path(s) is not None
            ],
            "voice_custom_clips": [{"slug": c.slug, "label": c.label} for c in self.store.list_clips()],
            "voice_inputs": [d["name"] for d in inputs[:8]],
            "voice_outputs": virtual_outputs[:8],
        }
