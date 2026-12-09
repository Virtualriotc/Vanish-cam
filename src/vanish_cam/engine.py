"""Lightweight, call-hardened headless CV worker for VanishCam.

Supports three background modes (all 100% local, 0% GPU):
- "virtual": Real-time virtual background (custom Teams/Zoom image or built-in studio
  preset) — vanishes straight into your virtual background with zero room capture needed!
- "blur": Real-time studio bokeh blur — vanishes into your blurred empty room.
- "real": Zero-segmentation pass-through — vanishes into your captured real empty room.

Also writes a private (0600) thumbnail of the active vanish target so the UI always
shows the exact background you will disappear into.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import queue
import select
import shutil
import signal
import sys
import tempfile
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Any

os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

_TEMP_CACHE_CREATED: Path | None = None


def _resolve_private_dir(preferred: Path, prefix: str) -> tuple[Path, bool]:
    try:
        if preferred.is_symlink():
            raise OSError(f"Refusing symlink directory: {preferred}")
        preferred.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(preferred, 0o700)
        return preferred, False
    except OSError:
        tmp = Path(tempfile.mkdtemp(prefix=prefix))
        if os.name != "nt":
            os.chmod(tmp, 0o700)
        return tmp, True


def _platform_dirs() -> tuple[Path, Path]:
    """Return (app_support_dir, cache_dir) across macOS, Windows, and Linux."""
    if sys.platform == "darwin":
        return (
            Path.home() / "Library" / "Application Support" / "VanishCam",
            Path.home() / "Library" / "Caches" / "VanishCam",
        )
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return appdata / "VanishCam", local / "VanishCam" / "Cache"
    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    xdg_cache = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return xdg_cfg / "vanish-cam", xdg_cache / "vanish-cam"


_APP_SUPPORT_PREFERRED, _CACHE_PREFERRED = _platform_dirs()
_CACHE_DIR, _CACHE_IS_TEMP = _resolve_private_dir(_CACHE_PREFERRED, prefix="vanishcam-cache-")
if _CACHE_IS_TEMP:
    _TEMP_CACHE_CREATED = _CACHE_DIR
os.environ.setdefault("MPLCONFIGDIR", str(_CACHE_DIR / "mpl"))

import cv2
import numpy as np
import pyvirtualcam

_MP_MODS: tuple[Any, Any, Any] | None = None


def _load_mediapipe() -> tuple[Any, Any, Any]:
    """Lazy-load MediaPipe off the startup critical path (saves 2-5s on Turn On!)."""
    global _MP_MODS
    if _MP_MODS is None:
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        _MP_MODS = (mp, mp_python, vision)
    return _MP_MODS

from vanish_cam.apple_seg import AppleVisionHandDetector, AppleVisionSegmenter
from vanish_cam.background import BackgroundCompositor
from vanish_cam.call_leave import leave_active_call_windows
from vanish_cam.gesture import VALID_GESTURE_MODES, NamasteTrigger, Point2D
from vanish_cam.models_manifest import EXPECTED_MODEL_SHA256, default_models_dir
from vanish_cam.voice import VoiceEngine
from vanish_cam.vortex import (
    VALID_EFFECT_STYLES,
    DustDevilEffect,
    bounds_from_mask,
    effect_durations,
)

if sys.stderr is not None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(levelname)s [engine] %(message)s",
    )
else:
    logging.basicConfig(handlers=[logging.NullHandler()], level=logging.INFO)
LOG = logging.getLogger("vanish_cam")

EVENT_PREFIX = "@@VANISH@@ "
APP_SUPPORT_DIR = _APP_SUPPORT_PREFERRED
DEFAULT_BG_PATH = APP_SUPPORT_DIR / "background.jpg"
DEFAULT_VIRTUAL_BG_PATH = APP_SUPPORT_DIR / "virtual_bg.jpg"
DEFAULT_CONFIG_PATH = APP_SUPPORT_DIR / "config.json"
PREVIEW_PATH = _CACHE_DIR / "preview.jpg"
TARGET_THUMB_PATH = _CACHE_DIR / "target_thumb.jpg"

PRESET_FILES: dict[str, str] = {
    "mountains": "bg_mountains.jpg",
    "office": "bg_modern_office.jpg",
    "studio": "bg_minimal_studio.jpg",
}


class EngineState(str, Enum):
    LIVE = "LIVE"
    CAPTURING = "CAPTURING"
    VANISHING = "VANISHING"
    VANISHED = "VANISHED"
    REAPPEARING = "REAPPEARING"


class BgMode(str, Enum):
    VIRTUAL = "virtual"
    BLUR = "blur"
    REAL = "real"


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


_EMIT_LOCK = threading.Lock()


def emit_event(payload: dict[str, Any]) -> None:
    if sys.stdout is None:
        return
    try:
        line = EVENT_PREFIX + json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n"
        with _EMIT_LOCK:
            sys.stdout.write(line)
            sys.stdout.flush()
    except (AttributeError, BrokenPipeError, OSError, ValueError):
        pass


def _downscale_max_edge(frame: np.ndarray, max_edge: int) -> np.ndarray:
    h, w = frame.shape[:2]
    longest = max(h, w)
    if longest <= max_edge:
        return frame
    scale = max_edge / float(longest)
    nw = max(2, int(round(w * scale)) & ~1)
    nh = max(2, int(round(h * scale)) & ~1)
    return cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_models_dir() -> Path:
    return default_models_dir()


def _assets_dir() -> Path:
    pkg_assets = Path(__file__).resolve().parent / "assets"
    if pkg_assets.exists():
        return pkg_assets
    repo_assets = Path(__file__).resolve().parents[2] / "assets"
    if repo_assets.exists():
        return repo_assets
    return Path.cwd() / "assets"


def _verify_model_sha256(path: Path) -> bool:
    expected = EXPECTED_MODEL_SHA256.get(path.name)
    if expected is None:
        return True
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 16), b""):
                h.update(chunk)
        actual = h.hexdigest()
        if actual != expected:
            LOG.error("Model integrity mismatch for %s", path.name)
            return False
        return True
    except OSError as exc:
        LOG.error("Could not read model %s: %s", path.name, exc)
        return False


def _atomic_write_private(target: Path, data: bytes) -> bool:
    try:
        parent = target.parent
        if parent.is_symlink():
            raise OSError(f"Refusing symlink directory: {parent}")
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(parent, 0o700)
        if target.is_symlink():
            target.unlink()
        fd, tmp_name = tempfile.mkstemp(dir=str(parent), prefix=f".{target.name}.", suffix=".tmp")
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            for attempt in range(3):
                try:
                    os.replace(tmp_name, target)
                    return True
                except PermissionError:
                    if os.name == "nt" and attempt < 2:
                        time.sleep(0.005)
                        continue
                    raise
            return False
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        LOG.warning("Atomic write failed for %s: %s", target.name, exc)
        return False


def _unlink_quiet(path: Path) -> None:
    try:
        if path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        pass


def fit_bgr_frame(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    """Normalize channels to 3-channel uint8 BGR and aspect-preserving center-crop + resize."""
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    elif frame.ndim == 3 and frame.shape[2] == 4:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    elif frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError(f"Unsupported frame shape: {frame.shape}")

    fh, fw = frame.shape[:2]
    if fw != width or fh != height:
        target_ar = width / float(height)
        src_ar = fw / float(fh)
        if abs(src_ar - target_ar) > 0.02:
            if src_ar > target_ar:
                crop_w = max(1, int(round(fh * target_ar)))
                x0 = max(0, (fw - crop_w) // 2)
                frame = frame[:, x0 : x0 + crop_w]
            else:
                crop_h = max(1, int(round(fw / target_ar)))
                y0 = max(0, (fh - crop_h) // 2)
                frame = frame[y0 : y0 + crop_h, :]
        interp = cv2.INTER_AREA if (frame.shape[1] > width or frame.shape[0] > height) else cv2.INTER_LINEAR
        frame = cv2.resize(frame, (width, height), interpolation=interp)

    if frame.dtype != np.uint8:
        frame = np.clip(frame, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(frame)


def _make_default_gradient_bg(width: int, height: int) -> np.ndarray:
    """Clean neutral architectural gradient fallback if preset files are absent."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    ny = yy / float(height)
    nx = (xx / float(width)) - 0.5
    rad = np.sqrt(nx * nx * 0.9 + (ny - 0.35) ** 2)
    # Soft warm studio light gradient in BGR
    b = np.clip(58.0 + 44.0 * (1.0 - rad), 34, 115)
    g = np.clip(62.0 + 48.0 * (1.0 - rad), 38, 122)
    r = np.clip(68.0 + 52.0 * (1.0 - rad), 42, 130)
    return np.stack([b, g, r], axis=-1).astype(np.uint8)


class VanishEngine:
    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        camera_index: int = 0,
        video_path: str | None = None,
        models_dir: Path | None = None,
        bg_path: Path = DEFAULT_BG_PATH,
        virtual_bg_path: Path | None = None,
        config_path: Path | None = None,
        preview_path: Path | None = None,
        target_thumb_path: Path | None = None,
        no_vcam: bool = False,
        initial_preview: bool = False,
        hold_seconds: float = 0.32,
        effect_style: str | None = None,
        gesture_mode: str | None = None,
        bg_mode: str | None = None,
        bg_image: str | None = None,
        record_out: str | None = None,
        vanish_at: float | None = None,
        no_reappear: bool = False,
        leave_call_after_vanish: bool | None = None,
        auto_match_video_dims: bool = False,
        gui_mode: bool = False,
    ) -> None:
        if width < 160 or height < 90:
            raise ValueError(f"Invalid dimensions: {width}x{height} (minimum 160x90)")
        if not no_vcam and (width % 2 != 0 or height % 2 != 0):
            raise ValueError(f"Virtual camera requires even dimensions, got {width}x{height}")
        if not (1 <= fps <= 120):
            raise ValueError(f"Invalid fps: {fps} (expected 1..120)")
        if not math.isfinite(hold_seconds) or not (0.05 <= hold_seconds <= 5.0):
            raise ValueError(f"Invalid hold_seconds: {hold_seconds} (expected 0.05..5.0)")
        if camera_index < 0:
            raise ValueError(f"Invalid camera_index: {camera_index}")

        # For offline video rendering (--video + --record-out), preserve source aspect ratio
        # (including 9:16 portrait Veo/Kling/Reels clips!) and native FPS when caller didn't override.
        if video_path and record_out and auto_match_video_dims:
            probe = cv2.VideoCapture(video_path)
            if probe.isOpened():
                pw = int(round(probe.get(cv2.CAP_PROP_FRAME_WIDTH) or 0))
                ph = int(round(probe.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0))
                pfps = float(probe.get(cv2.CAP_PROP_FPS) or 0.0)
                probe.release()
                if pw >= 160 and ph >= 90:
                    width = max(160, pw & ~1)
                    height = max(90, ph & ~1)
                if math.isfinite(pfps) and 10.0 <= pfps <= 120.0:
                    fps = int(round(pfps))

        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.camera_index = int(camera_index)
        self.video_path = video_path
        self.record_out = record_out
        self._offline_render = bool(video_path and record_out)
        self._vanish_at: float | None = (
            float(vanish_at) if (vanish_at is not None and math.isfinite(vanish_at) and vanish_at >= 0.0) else None
        )
        self._vanish_at_fired = False
        self._no_reappear = bool(no_reappear)
        self.models_dir = models_dir or _default_models_dir()
        self.bg_path = bg_path
        self.virtual_bg_path = virtual_bg_path or (bg_path.parent / "virtual_bg.jpg")
        self.config_path = config_path or (bg_path.parent / "config.json")
        self.preview_path = preview_path or PREVIEW_PATH
        self.target_thumb_path = target_thumb_path or TARGET_THUMB_PATH
        self.no_vcam = bool(no_vcam)
        self.preview_enabled = bool(initial_preview)
        self.gui_mode = bool(gui_mode)

        self.state = EngineState.LIVE
        self.bg_mode = BgMode.VIRTUAL
        self.effect_style: str = "poof"
        self.gesture_mode: str = "namaste"
        self.onboarding_done: bool = False
        self.leave_call_after_vanish: bool = False
        self.virtual_bg_label = "Mountains"
        self.bg_revision: int = 0
        self.gesture_enabled = True
        self.reappear_gesture = not self._no_reappear
        self._gui_notice: str = ""
        self._gui_notice_until: float = 0.0

        self.vcam_ready = False
        self.vcam_device: str | None = None
        self.vcam_error: str | None = None
        self._vcam_last_logged_err: str | None = None
        self._vcam_backoff: float = 3.0
        self._next_vcam_reconnect_at: float = 0.0

        self._stop_requested = False
        self._cmd_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)

        self._clean_bg: np.ndarray | None = None
        self._blurred_clean_bg: np.ndarray | None = None
        self._virtual_bg: np.ndarray | None = None

        self._last_live_frame: np.ndarray | None = None
        self._last_output_frame: np.ndarray | None = None
        self._capture_deadline: float = 0.0
        self._capture_sum: np.ndarray | None = None
        self._capture_count: int = 0
        self._quit_after_capture: bool = False

        self._anim_start: float = 0.0
        self._vanish_duration, self._reappear_duration = effect_durations(self.effect_style)

        self._namaste = NamasteTrigger(
            hold_seconds=hold_seconds,
            grace_seconds=0.38,
            cooldown_seconds=1.2,
            aspect_ratio=self.width / float(self.height),
        )
        self._namaste_progress: float = 0.0
        self._namaste_source: str = "none"
        self._last_hands_count: int = 0

        self._bg_comp = BackgroundCompositor(width=self.width, height=self.height)
        self._vortex = DustDevilEffect(width=self.width, height=self.height, style=self.effect_style)

        self._apple_hand: AppleVisionHandDetector | None = None
        self._hand_landmarker: Any = None
        self._pose_landmarker: Any = None
        self._apple_seg: AppleVisionSegmenter | None = None
        self._apple_seg_checked: bool = False
        self._segmenter: Any = None
        self._segmenter_is_multiclass: bool = False
        self._segmenter_failed: bool = False
        self._last_mask: np.ndarray | None = None
        self._last_hand_ts_ms: int = 0
        self._last_pose_ts_ms: int = 0
        self._last_detect_at: float = 0.0

        # Dedicated background gesture worker (keeps video loop at full camera FPS!)
        self._gesture_lock = threading.Lock()
        self._gesture_event = threading.Event()
        self._gesture_frame_slot: tuple[np.ndarray, float] | None = None
        self._gesture_pending_trigger: bool = False
        self._gesture_reset_requested: bool = False
        self._gesture_reinit_requested: bool = False
        self._gesture_mode_pending: str | None = None
        self._gesture_suppress_until: float = -1e9
        self._gesture_thread: threading.Thread | None = None

        self._cap: cv2.VideoCapture | None = None
        self._vcam: pyvirtualcam.Camera | None = None
        self._writer: cv2.VideoWriter | None = None
        self._voice: VoiceEngine | None = (
            None
            if self._offline_render
            else VoiceEngine(
                voices_dir=APP_SUPPORT_DIR / "voices",
                on_notice=self._emit_voice_notice,
                on_status_change=self._request_voice_status,
                on_config_change=self._request_config_save,
            )
        )

        self._load_saved_config()
        if effect_style in VALID_EFFECT_STYLES:
            self.effect_style = effect_style
        if gesture_mode in VALID_GESTURE_MODES:
            self.gesture_mode = gesture_mode
        if bg_mode in (BgMode.VIRTUAL.value, BgMode.BLUR.value, BgMode.REAL.value):
            self.bg_mode = BgMode(bg_mode)
        if leave_call_after_vanish is not None:
            self.leave_call_after_vanish = bool(leave_call_after_vanish)
        self._namaste.set_mode(self.gesture_mode)
        self._vortex.set_style(self.effect_style)
        self._vanish_duration, self._reappear_duration = effect_durations(self.effect_style)
        self._load_saved_background()
        self._load_saved_virtual_bg()
        if bg_image:
            self._load_ephemeral_bg_image(bg_image)
        if not self._offline_render:
            self._publish_target_thumbnail()

    # MARK: - Background Persistence & Target Selection

    def _load_saved_config(self) -> None:
        try:
            if not self.config_path.exists():
                return
            cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(cfg, dict):
                raw_mode = cfg.get("bg_mode")
                if raw_mode in (BgMode.VIRTUAL.value, BgMode.BLUR.value, BgMode.REAL.value):
                    self.bg_mode = BgMode(raw_mode)
                raw_effect = cfg.get("effect_style")
                if raw_effect in VALID_EFFECT_STYLES:
                    self.effect_style = raw_effect
                raw_gest = cfg.get("gesture_mode")
                if raw_gest in VALID_GESTURE_MODES:
                    self.gesture_mode = raw_gest
                if isinstance(cfg.get("onboarding_done"), bool):
                    self.onboarding_done = cfg["onboarding_done"]
                if isinstance(cfg.get("leave_call_after_vanish"), bool):
                    self.leave_call_after_vanish = cfg["leave_call_after_vanish"]
                if isinstance(cfg.get("gesture_enabled"), bool):
                    self.gesture_enabled = cfg["gesture_enabled"]
                if not self._no_reappear and isinstance(cfg.get("reappear_gesture"), bool):
                    self.reappear_gesture = cfg["reappear_gesture"]
                label = cfg.get("virtual_bg_label")
                if isinstance(label, str) and label.strip():
                    self.virtual_bg_label = label[:48]
                if self._voice is not None:
                    raw_vp = cfg.get("voice_preset")
                    if isinstance(raw_vp, str) and raw_vp.strip():
                        self._voice.set_preset(raw_vp.strip(), silent=True)
                    if isinstance(cfg.get("voice_poof_sfx"), bool):
                        self._voice.poof_sfx_enabled = cfg["voice_poof_sfx"]
                    for attr, key in (("input_device_name", "voice_input_device"), ("output_device_name", "voice_output_device")):
                        v = cfg.get(key)
                        if isinstance(v, str) and v.strip():
                            setattr(self._voice, attr, v.strip()[:96])
        except Exception as exc:
            LOG.warning("Could not load config.json: %s", exc)

    def _save_config(self) -> None:
        if self._offline_render:
            return
        try:
            existing: dict[str, Any] = {}
            if self.config_path.exists():
                try:
                    loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing = loaded
                except Exception:
                    pass
            existing.update(
                {
                    "bg_mode": self.bg_mode.value,
                    "effect_style": self.effect_style,
                    "virtual_bg_label": self.virtual_bg_label,
                    "gesture_mode": self.gesture_mode,
                    "gesture_enabled": self.gesture_enabled,
                    "reappear_gesture": self.reappear_gesture,
                    "onboarding_done": self.onboarding_done,
                    "leave_call_after_vanish": self.leave_call_after_vanish,
                }
            )
            if self._voice is not None:
                existing.update(
                    {
                        "voice_preset": self._voice.preset,
                        "voice_poof_sfx": self._voice.poof_sfx_enabled,
                        "voice_input_device": self._voice.input_device_name,
                        "voice_output_device": self._voice.output_device_name,
                    }
                )
            payload = json.dumps(existing, separators=(",", ":")).encode("utf-8")
            _atomic_write_private(self.config_path, payload)
        except Exception as exc:
            LOG.warning("Could not save config.json: %s", exc)

    def _load_ephemeral_bg_image(self, path_str: str) -> None:
        """Load an in-memory background override for --record-out without mutating user config."""
        try:
            p = Path(path_str).expanduser().resolve()
            img = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if img is None or img.size == 0:
                LOG.warning("Could not read --bg-image %s", path_str)
                return
            fitted = fit_bgr_frame(img, self.width, self.height)
            if self.bg_mode == BgMode.VIRTUAL:
                self._virtual_bg = fitted
                self.virtual_bg_label = p.stem[:42]
            else:
                self._clean_bg = fitted
                self._blurred_clean_bg = self._bg_comp.make_blurred_bg(fitted)
        except Exception as exc:
            LOG.warning("Failed to load --bg-image: %s", exc)

    def _load_saved_background(self) -> None:
        try:
            if not self.bg_path.exists() or self.bg_path.is_dir():
                return
            img = cv2.imread(str(self.bg_path), cv2.IMREAD_COLOR)
            if img is None or img.size == 0:
                LOG.warning("Saved background %s is unreadable/corrupt; ignoring.", self.bg_path)
                return
            self._clean_bg = fit_bgr_frame(img, self.width, self.height)
            self._blurred_clean_bg = self._bg_comp.make_blurred_bg(self._clean_bg)
        except (OSError, cv2.error, ValueError) as exc:
            LOG.warning("Failed to load saved background: %s", exc)
            self._clean_bg = None
            self._blurred_clean_bg = None

    def _load_saved_virtual_bg(self) -> None:
        # 1. Try user's previously chosen custom virtual background
        try:
            if self.virtual_bg_path.exists() and not self.virtual_bg_path.is_dir():
                img = cv2.imread(str(self.virtual_bg_path), cv2.IMREAD_COLOR)
                if img is not None and img.size > 0:
                    self._virtual_bg = fit_bgr_frame(img, self.width, self.height)
                    return
        except (OSError, cv2.error, ValueError) as exc:
            LOG.warning("Failed to load saved virtual_bg.jpg: %s", exc)

        # 2. Fall back to built-in Mountains preset if available, else Office / gradient
        for key, pretty in (("mountains", "Mountains"), ("office", "Modern Office")):
            preset = _assets_dir() / PRESET_FILES[key]
            if preset.exists():
                img = cv2.imread(str(preset), cv2.IMREAD_COLOR)
                if img is not None and img.size > 0:
                    self._virtual_bg = fit_bgr_frame(img, self.width, self.height)
                    self.virtual_bg_label = pretty
                    return
        self._virtual_bg = _make_default_gradient_bg(self.width, self.height)
        self.virtual_bg_label = "Studio Gradient"

    def _active_vanish_target(self) -> np.ndarray | None:
        if self.bg_mode == BgMode.VIRTUAL:
            return self._virtual_bg
        if self.bg_mode == BgMode.BLUR:
            return self._blurred_clean_bg
        return self._clean_bg

    def _publish_target_thumbnail(self) -> None:
        target = self._active_vanish_target()
        self.bg_revision += 1
        if target is None:
            _unlink_quiet(self.target_thumb_path)
            return
        thumb = cv2.resize(target, (480, 270), interpolation=cv2.INTER_AREA)
        ok, enc = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if ok and enc.size > 0:
            _atomic_write_private(self.target_thumb_path, enc.tobytes())

    def _save_background(self, frame: np.ndarray) -> bool:
        try:
            ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
            if not ok or enc.size == 0:
                raise RuntimeError("JPEG encode failed")
            if not _atomic_write_private(self.bg_path, enc.tobytes()):
                raise OSError("Atomic write failed")
            return True
        except Exception as exc:
            LOG.warning("Could not save background: %s", exc)
            emit_event({"type": "notice", "level": "warning", "message": f"Could not save room snapshot: {exc}"})
            return False

    def _set_custom_virtual_bg(self, path_str: str, label: str | None = None) -> bool:
        try:
            p = Path(path_str).expanduser().resolve()
            if not p.exists() or not p.is_file():
                emit_event({"type": "notice", "level": "warning", "message": "Selected image file was not found."})
                return False
            img = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if img is None or img.size == 0:
                emit_event({"type": "notice", "level": "warning", "message": "Could not decode image — choose a PNG or JPG."})
                return False
            fitted = fit_bgr_frame(img, self.width, self.height)
            ok, enc = cv2.imencode(".jpg", fitted, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
            if ok and enc.size > 0:
                _atomic_write_private(self.virtual_bg_path, enc.tobytes())
            self._virtual_bg = fitted
            self.virtual_bg_label = (label or p.stem)[:42]
            self.bg_mode = BgMode.VIRTUAL
            self._bg_comp.reset()
            self._save_config()
            self._publish_target_thumbnail()
            LOG.info("Loaded virtual background: %s", self.virtual_bg_label)
            return True
        except Exception as exc:
            LOG.warning("Failed to set virtual background: %s", exc)
            emit_event({"type": "notice", "level": "warning", "message": f"Could not load background: {exc}"})
            return False

    # MARK: - MediaPipe Detectors & Devices

    def _verify_required_models(self) -> Path:
        hand_path = self.models_dir / "hand_landmarker.task"
        if not hand_path.exists():
            raise FileNotFoundError(f"Missing hand model: {hand_path}")
        if not _verify_model_sha256(hand_path):
            raise RuntimeError(f"Hand model failed SHA-256 verification: {hand_path.name}")
        return hand_path

    def _ensure_pose_landmarker(self) -> None:
        if self._pose_landmarker is not None:
            return
        pose_path = self.models_dir / "pose_landmarker_lite.task"
        if pose_path.exists() and _verify_model_sha256(pose_path):
            try:
                _, mp_python, vision = _load_mediapipe()
                p_opts = vision.PoseLandmarkerOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=str(pose_path)),
                    running_mode=vision.RunningMode.VIDEO,
                    num_poses=1,
                    min_pose_detection_confidence=0.38,
                    min_pose_presence_confidence=0.38,
                    min_tracking_confidence=0.50,
                )
                self._pose_landmarker = vision.PoseLandmarker.create_from_options(p_opts)
                self._last_pose_ts_ms = 0
                hand_backend = "Apple Vision ANE" if self._apple_hand is not None else "MediaPipe"
                LOG.info("Dual-engine Namaste active (%s Hands + PoseLandmarker).", hand_backend)
            except Exception as exc:
                LOG.warning("PoseLandmarker unavailable (%s); continuing with Hand detector.", exc)
                self._pose_landmarker = None

    def _init_detectors(self) -> None:
        hand_path = self._verify_required_models()

        # Prefer native Apple Vision ANE hand detector on macOS (resolves both pressed
        # Namaste palms separately at ~6ms/frame without MediaPipe's NMS palm-merge bug).
        apple_hand = AppleVisionHandDetector(max_hands=4)
        if apple_hand.available:
            self._apple_hand = apple_hand
        else:
            self._apple_hand = None

        # Only load MediaPipe HandLandmarker when Apple Vision ANE isn't available
        if self._apple_hand is None:
            _, mp_python, vision = _load_mediapipe()
            h_opts = vision.HandLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(hand_path)),
                running_mode=vision.RunningMode.VIDEO,
                num_hands=4,
                min_hand_detection_confidence=0.30,
                min_hand_presence_confidence=0.30,
                min_tracking_confidence=0.50,
            )
            self._hand_landmarker = vision.HandLandmarker.create_from_options(h_opts)
            self._last_hand_ts_ms = 0

        # PoseLandmarker is only used for Namaste chest-proximity fallback; lazy-load on demand!
        if self._namaste.gesture_mode == "namaste":
            self._ensure_pose_landmarker()

    def _reset_detectors(self) -> None:
        self._bg_comp.reset()
        with self._gesture_lock:
            self._gesture_reinit_requested = True
            self._gesture_reset_requested = True
            self._gesture_pending_trigger = False
            self._gesture_frame_slot = None
        self._gesture_event.set()

    def _reset_namaste_async(self, suppress_seconds: float | None = None, now: float = 0.0) -> None:
        self._namaste_progress = 0.0
        if self._offline_render:
            self._namaste.reset()
            if suppress_seconds is not None and math.isfinite(now):
                self._namaste.suppress(now, seconds=suppress_seconds)
            return
        with self._gesture_lock:
            self._gesture_pending_trigger = False
            self._gesture_reset_requested = True
            self._gesture_frame_slot = None
            if suppress_seconds is not None and math.isfinite(now):
                self._gesture_suppress_until = max(self._gesture_suppress_until, now + suppress_seconds)
        self._gesture_event.set()

    def _gesture_worker_loop(self) -> None:
        """Runs HandLandmarker + PoseLandmarker off the main video thread so FPS stays high."""
        try:
            if not self._stop_requested:
                try:
                    self._init_detectors()
                except Exception as exc:
                    LOG.warning("Async gesture detector init failed: %s", exc)
            while not self._stop_requested:
                self._gesture_event.wait(timeout=0.25)
                self._gesture_event.clear()
                if self._stop_requested:
                    break

                with self._gesture_lock:
                    reinit = self._gesture_reinit_requested
                    reset = self._gesture_reset_requested
                    pending_mode = self._gesture_mode_pending
                    suppress_until = self._gesture_suppress_until
                    slot = self._gesture_frame_slot
                    self._gesture_reinit_requested = False
                    self._gesture_reset_requested = False
                    self._gesture_mode_pending = None
                    self._gesture_frame_slot = None

                if reinit:
                    for attr in ("_apple_hand", "_hand_landmarker", "_pose_landmarker"):
                        obj = getattr(self, attr, None)
                        if obj is not None:
                            try:
                                obj.close()
                            except Exception:
                                pass
                            setattr(self, attr, None)
                    try:
                        self._init_detectors()
                    except Exception as exc:
                        LOG.warning("Detector reinit failed: %s", exc)

                if pending_mode is not None:
                    self._namaste.set_mode(pending_mode)
                    self._namaste_progress = 0.0
                    if pending_mode == "namaste":
                        self._ensure_pose_landmarker()

                if reset:
                    self._namaste.reset()
                    if suppress_until > -1e8:
                        self._namaste.suppress(suppress_until, seconds=0.0)
                    self._namaste_progress = 0.0

                if slot is None:
                    continue

                frame_copy, ts = slot
                triggered, _ = self._detect_namaste(frame_copy, ts)
                if triggered:
                    with self._gesture_lock:
                        if not self._gesture_reset_requested:
                            self._gesture_pending_trigger = True
        finally:
            # Exclusively own detector teardown so _cleanup() never races on native C++/Swift handles
            for attr in ("_apple_hand", "_hand_landmarker", "_pose_landmarker"):
                obj = getattr(self, attr, None)
                if obj is not None:
                    try:
                        obj.close()
                    except Exception:
                        pass
                    setattr(self, attr, None)

    def _pop_gesture_trigger(self) -> bool:
        """Non-blocking immediate check for pending background trigger (0ms video-loop lag)."""
        with self._gesture_lock:
            if self._gesture_pending_trigger:
                self._gesture_pending_trigger = False
                return True
        return False

    def _submit_gesture_frame(self, frame: np.ndarray, now: float) -> bool:
        """Non-blocking gesture submission; returns True if background detector triggered."""
        with self._gesture_lock:
            if self._gesture_pending_trigger:
                self._gesture_pending_trigger = False
                return True
            self._gesture_frame_slot = (frame.copy(), now)
        self._gesture_event.set()
        return False

    def _ensure_segmenter(self) -> Any:
        if self._segmenter is not None:
            return self._segmenter
        if self._segmenter_failed:
            return None
        _, mp_python, vision = _load_mediapipe()

        # Prefer high-precision 6-class selfie segmenter (zero room/chair/doorframe leaks);
        # cleanly fall back to lightweight landscape segmenter if multiclass is absent.
        multi_path = self.models_dir / "selfie_multiclass_256x256.tflite"
        land_path = self.models_dir / "selfie_segmenter_landscape.tflite"

        if multi_path.exists() and _verify_model_sha256(multi_path):
            model_path = multi_path
            is_multi = True
        elif land_path.exists() and _verify_model_sha256(land_path):
            model_path = land_path
            is_multi = False
        else:
            self._segmenter_failed = True
            LOG.warning("Segmenter model missing or invalid.")
            emit_event(
                {
                    "type": "notice",
                    "level": "warning",
                    "message": "Segmentation model missing — run 'uv run vanish-cam-setup'.",
                }
            )
            return None

        try:
            options = vision.ImageSegmenterOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
                running_mode=vision.RunningMode.IMAGE,
                output_confidence_masks=True,
                output_category_mask=False,
            )
            self._segmenter = vision.ImageSegmenter.create_from_options(options)
            self._segmenter_is_multiclass = is_multi
            LOG.info("Loaded segmenter: %s", model_path.name)
            return self._segmenter
        except Exception as exc:
            self._segmenter_failed = True
            LOG.warning("Segmenter init failed (%s).", exc)
            return None

    def _open_camera(self, index: int) -> cv2.VideoCapture:
        if self.video_path:
            cap = cv2.VideoCapture(self.video_path)
            if not cap.isOpened():
                raise RuntimeError(f"Could not open video source: {self.video_path}")
            return cap

        if sys.platform == "darwin":
            cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION)
            hint = "Check macOS Camera permission in System Settings → Privacy & Security → Camera."
        elif sys.platform == "win32":
            cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap = cv2.VideoCapture(index, cv2.CAP_ANY)
            hint = "Check Windows Camera privacy settings and ensure no other app exclusively holds the webcam."
        else:
            cap = cv2.VideoCapture(index, cv2.CAP_ANY)
            hint = "Check /dev/video* permissions (add user to the 'video' group)."

        if not cap.isOpened():
            raise RuntimeError(f"Could not open webcam index {index}. {hint}")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        cap.read()
        LOG.info("Opened webcam index=%d", index)
        return cap

    def _open_vcam(self) -> bool:
        if self.no_vcam:
            self.vcam_ready = False
            self.vcam_device = None
            self.vcam_error = "Virtual camera disabled (--no-vcam)"
            return False
        try:
            vcam_kwargs: dict[str, Any] = {
                "width": self.width,
                "height": self.height,
                "fps": self.fps,
                "fmt": pyvirtualcam.PixelFormat.BGR,
            }
            if sys.platform in ("darwin", "win32"):
                vcam_kwargs["backend"] = "obs"
            self._vcam = pyvirtualcam.Camera(**vcam_kwargs)
            self.vcam_ready = True
            self.vcam_device = self._vcam.device
            self.vcam_error = None
            self._vcam_last_logged_err = None
            self._vcam_backoff = 3.0
            LOG.info("Connected virtual camera: %s", self.vcam_device)
            return True
        except Exception as exc:
            self._vcam = None
            self.vcam_ready = False
            self.vcam_device = None
            err_msg = str(exc)
            self.vcam_error = err_msg
            if err_msg != self._vcam_last_logged_err:
                self._vcam_last_logged_err = err_msg
                LOG.warning("Virtual camera unavailable: %s", err_msg)
            return False

    def _ensure_apple_seg(self) -> AppleVisionSegmenter | None:
        if self._apple_seg_checked:
            return self._apple_seg
        self._apple_seg_checked = True
        seg = AppleVisionSegmenter(width=self.width, height=self.height)
        if seg.available:
            self._apple_seg = seg
        return self._apple_seg

    def _segment_person_u8_or_float(self, bgr_frame: np.ndarray) -> tuple[np.ndarray | None, bool]:
        """Return (mask, is_pre_refined_u8). Prefers native macOS Apple Vision ANE."""
        apple = self._ensure_apple_seg()
        if apple is not None:
            u8 = apple.segment_u8(bgr_frame)
            if u8 is not None:
                return u8, True
        return self._segment_person(bgr_frame), False

    def _segment_person(self, bgr_frame: np.ndarray) -> np.ndarray | None:
        apple = self._ensure_apple_seg()
        if apple is not None:
            u8 = apple.segment_u8(bgr_frame)
            if u8 is not None:
                return (u8.astype(np.float32) * (1.0 / 255.0))
        seg = self._ensure_segmenter()
        if seg is None:
            return None
        try:
            mp, _, _ = _load_mediapipe()
            if self._segmenter_is_multiclass:
                small_rgb = cv2.cvtColor(
                    cv2.resize(bgr_frame, (256, 256), interpolation=cv2.INTER_AREA),
                    cv2.COLOR_BGR2RGB,
                )
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=small_rgb)
                res = seg.segment(mp_img)
                if not res.confidence_masks:
                    return None
                # 1 - class0 (background) preserves 100% of ears, hair, skin, clothes & earbuds
                # while cleanly rejecting room walls, ceiling fans, chairs, and doorframes!
                bg_prob = res.confidence_masks[0].numpy_view().squeeze()
                fg = np.clip(1.0 - bg_prob, 0.0, 1.0)
                return np.array(fg, dtype=np.float32, copy=True)

            small_rgb = cv2.cvtColor(
                cv2.resize(bgr_frame, (256, 144), interpolation=cv2.INTER_LINEAR),
                cv2.COLOR_BGR2RGB,
            )
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=small_rgb)
            res = seg.segment(mp_img)
            if not res.confidence_masks:
                return None
            raw = res.confidence_masks[0].numpy_view()
            mask = raw[:, :, 0] if (raw.ndim == 3 and raw.shape[2] == 1) else raw.squeeze()
            # Must copy=True so numpy array does NOT point into freed C MpImage memory!
            return np.array(mask, dtype=np.float32, copy=True)
        except Exception as exc:
            LOG.warning("Segmentation frame failed: %s", exc)
            return None

    def _compose_live_view(self, raw_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
        """Render the LIVE video feed according to the selected background mode."""
        if self.bg_mode == BgMode.VIRTUAL and self._virtual_bg is not None:
            mask, is_u8 = self._segment_person_u8_or_float(raw_bgr)
            out = self._bg_comp.apply_virtual_bg(
                raw_bgr, self._virtual_bg, mask, pre_refined_u8=is_u8
            )
            f32 = (mask.astype(np.float32) * (1.0 / 255.0)) if (is_u8 and mask is not None) else mask
            return out, f32
        if self.bg_mode == BgMode.BLUR:
            mask, is_u8 = self._segment_person_u8_or_float(raw_bgr)
            out = self._bg_comp.apply_blur(raw_bgr, mask, pre_refined_u8=is_u8)
            f32 = (mask.astype(np.float32) * (1.0 / 255.0)) if (is_u8 and mask is not None) else mask
            return out, f32
        return raw_bgr, None

    def _detect_namaste(self, bgr_frame: np.ndarray, now: float) -> tuple[bool, float]:
        hands: list[list[Point2D]] = []
        handedness: list[str] = []
        pose_pts: list[Point2D] | None = None

        used_apple_hands = False
        if self._apple_hand is not None and self._apple_hand.available:
            av_res = self._apple_hand.detect(bgr_frame)
            if av_res is not None:
                raw_hands, raw_labels = av_res
                hands = [[Point2D(x, y, conf) for (x, y, conf) in h] for h in raw_hands]
                handedness = raw_labels
                used_apple_hands = True

        if not used_apple_hands and self._hand_landmarker is not None:
            try:
                mp, _, _ = _load_mediapipe()
                hand_rgb = cv2.cvtColor(_downscale_max_edge(bgr_frame, 640), cv2.COLOR_BGR2RGB)
                mp_hand_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=hand_rgb)
                ts_ms = max(self._last_hand_ts_ms + 1, int(now * 1000))
                self._last_hand_ts_ms = ts_ms
                h_res = self._hand_landmarker.detect_for_video(mp_hand_img, ts_ms)
                for h_idx, hand in enumerate(h_res.hand_landmarks or []):
                    hands.append([Point2D(lm.x, lm.y) for lm in hand])
                    label = ""
                    if h_res.handedness and h_idx < len(h_res.handedness) and h_res.handedness[h_idx]:
                        label = h_res.handedness[h_idx][0].category_name or ""
                    handedness.append(label)
            except Exception as exc:
                LOG.warning("HandLandmarker inference error: %s", exc)

        # Skip PoseLandmarker when in peace/wave mode (saves ~8ms/frame CPU; pose only needed for namaste)
        if self._pose_landmarker is not None and self._namaste.gesture_mode == "namaste":
            try:
                mp, _, _ = _load_mediapipe()
                pose_rgb = cv2.cvtColor(_downscale_max_edge(bgr_frame, 384), cv2.COLOR_BGR2RGB)
                mp_pose_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=pose_rgb)
                ts_ms = max(self._last_pose_ts_ms + 1, int(now * 1000))
                self._last_pose_ts_ms = ts_ms
                p_res = self._pose_landmarker.detect_for_video(mp_pose_img, ts_ms)
                if p_res.pose_landmarks and p_res.pose_landmarks[0]:
                    pose_pts = [
                        Point2D(lm.x, lm.y, getattr(lm, "visibility", 1.0))
                        for lm in p_res.pose_landmarks[0]
                    ]
            except Exception as exc:
                LOG.warning("PoseLandmarker inference error: %s", exc)

        upd = self._namaste.update(
            hands,
            now,
            handedness=handedness if handedness else None,
            pose_landmarks=pose_pts,
        )
        self._namaste_progress = upd.progress
        self._namaste_source = upd.source
        self._last_hands_count = upd.hands_count
        if upd.triggered:
            LOG.info(
                "Gesture triggered (mode=%s, source=%s, nH=%d, backend=%s)",
                self._namaste.gesture_mode,
                upd.source,
                upd.hands_count,
                "apple" if used_apple_hands else "mediapipe",
            )
        return upd.triggered, upd.progress

    # MARK: - State Machine Transitions

    def _emit_voice_notice(self, level: str, message: str) -> None:
        emit_event({"type": "notice", "level": level, "message": message})

    def _request_voice_status(self) -> None:
        try:
            self._cmd_queue.put_nowait({"cmd": "ping"})
        except queue.Full:
            pass

    def _request_config_save(self) -> None:
        try:
            self._cmd_queue.put_nowait({"cmd": "_save_config"})
        except queue.Full:
            pass

    def _start_vanish(self, live_frame: np.ndarray | None, now: float) -> None:
        self._reset_namaste_async()
        target = self._active_vanish_target()
        if target is None:
            msg = "Capture your empty room first (or switch to Virtual BG mode)."
            self._gui_notice = msg
            self._gui_notice_until = now + 4.0
            emit_event({"type": "notice", "level": "warning", "message": msg})
            return
        if live_frame is None:
            return
        self._last_mask = self._segment_person(live_frame)
        self._vortex.start(bounds_from_mask(self._last_mask), clean_bg=target)
        if self._voice is not None:
            self._voice.trigger_poof_sfx()
        self._anim_start = now
        self.state = EngineState.VANISHING
        LOG.info("State -> VANISHING (mode=%s)", self.bg_mode.value)
        self._emit_status(now)

    def _start_reappear(self, live_frame: np.ndarray | None, now: float) -> None:
        prev_state = self.state
        prev_prog = (
            max(0.0, min(1.0, (now - self._anim_start) / max(self._vanish_duration, 1e-3)))
            if prev_state == EngineState.VANISHING
            else 1.0
        )
        self._reset_namaste_async()
        target = self._active_vanish_target()
        if target is None or live_frame is None:
            self.state = EngineState.LIVE
            self._emit_status(now)
            return
        self._last_mask = self._segment_person(live_frame)
        self._vortex.start(bounds_from_mask(self._last_mask), clean_bg=target)
        # If triggered mid-vanish, mirror progress smoothly instead of snapping to t=0
        start_offset = (1.0 - prev_prog) * self._reappear_duration if prev_state == EngineState.VANISHING else 0.0
        self._anim_start = now - start_offset
        self.state = EngineState.REAPPEARING
        LOG.info("State -> REAPPEARING (mode=%s)", self.bg_mode.value)
        self._emit_status(now)

    def _cancel_capture(self, reason: str | None = None) -> None:
        self._capture_sum = None
        self._capture_count = 0
        self._quit_after_capture = False
        if self.state == EngineState.CAPTURING:
            self.state = EngineState.LIVE
            if reason:
                emit_event({"type": "notice", "level": "warning", "message": reason})

    def _start_capture(self, delay: float, now: float, quit_after: bool = False) -> None:
        clamped = max(0.0, min(30.0, _safe_float(delay, 3.0)))
        self._capture_deadline = now + clamped
        self._capture_sum = None
        self._capture_count = 0
        self._quit_after_capture = quit_after
        self.state = EngineState.CAPTURING
        self._reset_namaste_async()
        LOG.info("State -> CAPTURING (delay=%.1fs quit_after=%s)", clamped, quit_after)
        self._emit_status(now)

    def _handle_command(self, cmd_obj: dict[str, Any], live_frame: np.ndarray | None, now: float) -> None:
        cmd = cmd_obj.get("cmd")
        if not isinstance(cmd, str):
            return

        if cmd == "quit":
            self._stop_requested = True
        elif cmd == "capture_bg":
            self._start_capture(_safe_float(cmd_obj.get("delay", 3.0), 3.0), now, quit_after=False)
        elif cmd == "capture_and_quit":
            self._start_capture(_safe_float(cmd_obj.get("delay", 3.0), 3.0), now, quit_after=True)
        elif cmd == "vanish":
            if self.state == EngineState.LIVE:
                self._start_vanish(live_frame, now)
        elif cmd == "reappear":
            if self.state in (EngineState.VANISHED, EngineState.VANISHING):
                self._start_reappear(live_frame, now)
        elif cmd == "toggle_vanish":
            if self.state == EngineState.LIVE:
                self._start_vanish(live_frame, now)
            elif self.state == EngineState.VANISHED:
                self._start_reappear(live_frame, now)
        elif cmd == "set_bg_mode":
            raw_mode = cmd_obj.get("mode")
            if raw_mode in (BgMode.VIRTUAL.value, BgMode.BLUR.value, BgMode.REAL.value):
                desired = BgMode(raw_mode)
                # Prevent silent live-camera leak if user switches to uncaptured room mode while VANISHED!
                if self.state in (EngineState.VANISHED, EngineState.VANISHING):
                    has_target = (
                        self._virtual_bg is not None
                        if desired == BgMode.VIRTUAL
                        else self._clean_bg is not None
                    )
                    if not has_target:
                        msg = "Re-appear or capture your empty room before switching mode while vanished."
                        self._gui_notice = msg
                        self._gui_notice_until = now + 4.0
                        emit_event({"type": "notice", "level": "warning", "message": msg})
                        self._emit_status(now)
                        return
                self.bg_mode = desired
                self._bg_comp.reset()
                self._save_config()
                self._publish_target_thumbnail()
                LOG.info("Background mode -> %s", self.bg_mode.value)
                self._emit_status(now)
        elif cmd == "set_virtual_bg":
            raw_path = cmd_obj.get("path")
            raw_label = cmd_obj.get("label")
            lbl = raw_label.strip()[:42] if isinstance(raw_label, str) and raw_label.strip() else None
            if isinstance(raw_path, str) and raw_path.strip():
                if self._set_custom_virtual_bg(raw_path, label=lbl):
                    emit_event(
                        {
                            "type": "notice",
                            "level": "info",
                            "message": f"Virtual background set: {self.virtual_bg_label}",
                        }
                    )
                    self._emit_status(now)
        elif cmd == "set_virtual_preset":
            preset = cmd_obj.get("preset")
            if isinstance(preset, str) and preset in PRESET_FILES:
                preset_path = _assets_dir() / PRESET_FILES[preset]
                pretty_map = {
                    "mountains": "Mountains",
                    "office": "Modern Office",
                    "studio": "Minimal Studio",
                }
                pretty = pretty_map.get(preset, preset.title())
                if preset_path.exists() and self._set_custom_virtual_bg(str(preset_path), label=pretty):
                    self._emit_status(now)
        elif cmd == "set_effect_style":
            raw_style = cmd_obj.get("style")
            if isinstance(raw_style, str) and raw_style in VALID_EFFECT_STYLES:
                self.effect_style = self._vortex.set_style(raw_style)
                self._vanish_duration, self._reappear_duration = effect_durations(self.effect_style)
                self._save_config()
                LOG.info("Effect style -> %s", self.effect_style)
                self._emit_status(now)
        elif cmd == "set_gesture":
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self.gesture_enabled = val
                self._reset_namaste_async()
                self._save_config()
                self._emit_status(now)
        elif cmd == "set_gesture_mode":
            raw_gm = cmd_obj.get("mode")
            if isinstance(raw_gm, str) and raw_gm in VALID_GESTURE_MODES:
                self.gesture_mode = raw_gm
                with self._gesture_lock:
                    self._gesture_mode_pending = raw_gm
                    self._gesture_pending_trigger = False
                    self._gesture_reset_requested = True
                    self._gesture_frame_slot = None
                self._namaste_progress = 0.0
                self._gesture_event.set()
                self._save_config()
                LOG.info("Gesture mode -> %s", self.gesture_mode)
                self._emit_status(now)
        elif cmd == "set_leave_call":
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self.leave_call_after_vanish = val
                self._save_config()
                self._emit_status(now)
        elif cmd == "set_onboarding_done":
            val = cmd_obj.get("done")
            if isinstance(val, bool):
                self.onboarding_done = val
                self._save_config()
                self._emit_status(now)
        elif cmd == "set_reappear_gesture":
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self.reappear_gesture = val
                self._reset_namaste_async()
                self._save_config()
                self._emit_status(now)
        elif cmd == "set_preview":
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self.preview_enabled = val
                if not val:
                    _unlink_quiet(self.preview_path)
                self._emit_status(now)
        elif cmd == "set_camera":
            raw_idx = cmd_obj.get("index")
            if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 0:
                emit_event({"type": "notice", "level": "warning", "message": "Invalid camera index."})
                return
            if raw_idx != self.camera_index and not self.video_path:
                try:
                    new_cap = self._open_camera(raw_idx)
                    if self._cap is not None:
                        self._cap.release()
                    self._cap = new_cap
                    self.camera_index = raw_idx
                    self._cancel_capture("Camera changed — capture canceled.")
                    self._reset_detectors()
                    self._emit_status(now)
                except Exception as exc:
                    LOG.warning("Camera switch failed (idx=%d): %s", raw_idx, exc)
                    emit_event({"type": "notice", "level": "error", "message": str(exc)})
        elif cmd == "set_voice_enabled" and self._voice is not None:
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                if val:
                    self._voice.start_async()
                else:
                    self._voice.stop()
                self._emit_status(now)
        elif cmd == "set_voice_preset" and self._voice is not None:
            raw_vp = cmd_obj.get("preset")
            if isinstance(raw_vp, str) and raw_vp.strip():
                if self._voice.set_preset(raw_vp.strip()):
                    self._save_config()
                self._emit_status(now)
        elif cmd == "set_voice_poof_sfx" and self._voice is not None:
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self._voice.poof_sfx_enabled = val
                self._save_config()
                self._emit_status(now)
        elif cmd == "set_voice_monitor" and self._voice is not None:
            val = cmd_obj.get("enabled")
            if isinstance(val, bool):
                self._voice.set_monitor(val)
                self._emit_status(now)
        elif cmd == "set_voice_input" and self._voice is not None:
            raw_in = cmd_obj.get("name")
            self._voice.input_device_name = raw_in.strip()[:96] if isinstance(raw_in, str) and raw_in.strip() else None
            if self._voice.enabled or self._voice.monitor_enabled:
                self._voice.start_async()
            self._save_config()
            self._emit_status(now)
        elif cmd == "set_voice_output" and self._voice is not None:
            raw_out = cmd_obj.get("name")
            self._voice.output_device_name = raw_out.strip()[:96] if isinstance(raw_out, str) and raw_out.strip() else None
            if self._voice.enabled:
                self._voice.start_async()
            self._save_config()
            self._emit_status(now)
        elif cmd == "add_custom_voice" and self._voice is not None:
            raw_path = cmd_obj.get("path")
            raw_lbl = cmd_obj.get("label")
            lbl = raw_lbl.strip()[:28] if isinstance(raw_lbl, str) and raw_lbl.strip() else None
            if isinstance(raw_path, str) and raw_path.strip():
                self._voice.import_custom_voice_async(raw_path, label=lbl)
        elif cmd == "_save_config":
            self._save_config()
            self._emit_status(now)
        elif cmd == "record_custom_voice" and self._voice is not None:
            raw_lbl = cmd_obj.get("label")
            lbl = raw_lbl.strip()[:28] if isinstance(raw_lbl, str) and raw_lbl.strip() else "Custom Voice"
            secs = max(3.0, min(15.0, _safe_float(cmd_obj.get("seconds", 8.0), 8.0)))
            self._voice.record_custom_voice_async(lbl, seconds=secs)
        elif cmd == "delete_custom_voice" and self._voice is not None:
            raw_slug = cmd_obj.get("slug")
            if isinstance(raw_slug, str) and raw_slug.strip():
                if self._voice.delete_custom_voice(raw_slug.strip()):
                    self._save_config()
                self._emit_status(now)
        elif cmd == "test_voice" and self._voice is not None:
            self._voice.run_voice_test_async(3.5)
        elif cmd == "ping":
            self._emit_status(now)

    def _write_preview(self, output_bgr: np.ndarray, now: float) -> None:
        prev = cv2.resize(output_bgr, (640, 360), interpolation=cv2.INTER_LINEAR)
        ok, enc = cv2.imencode(".jpg", prev, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if ok and enc.size > 0:
            _atomic_write_private(self.preview_path, enc.tobytes())

    def _emit_status(self, now: float, fps: float = 0.0) -> None:
        countdown = (
            max(0.0, _safe_float(self._capture_deadline - now, 0.0))
            if self.state == EngineState.CAPTURING
            else 0.0
        )
        target_ready = self._active_vanish_target() is not None
        payload: dict[str, Any] = {
            "type": "status",
            "state": self.state.value,
            "bg_mode": self.bg_mode.value,
            "effect_style": self.effect_style,
            "virtual_bg_label": self.virtual_bg_label,
            "bg_revision": self.bg_revision,
            "has_bg": target_ready,
            "has_room_bg": self._clean_bg is not None,
            "vcam_ready": self.vcam_ready,
            "vcam_device": self.vcam_device,
            "vcam_error": self.vcam_error,
            "gesture_enabled": self.gesture_enabled,
            "gesture_mode": self.gesture_mode,
            "onboarding_done": self.onboarding_done,
            "leave_call_after_vanish": self.leave_call_after_vanish,
            "reappear_gesture": self.reappear_gesture,
            "preview_enabled": self.preview_enabled,
            "camera_index": self.camera_index,
            "countdown": round(_safe_float(countdown, 0.0), 2),
            "namaste_progress": round(_safe_float(self._namaste_progress, 0.0), 2),
            "namaste_source": self._namaste_source,
            "hands_count": self._last_hands_count,
            "fps": round(_safe_float(fps, 0.0), 1),
        }
        if self._voice is not None:
            payload.update(self._voice.status_dict())
        emit_event(payload)

    def _stdin_loop(self) -> None:
        if sys.platform == "win32":
            # Windows pipes do not support select(); read lines directly in daemon thread.
            try:
                for raw_str in sys.stdin:
                    if self._stop_requested:
                        break
                    line = raw_str.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        try:
                            self._cmd_queue.put_nowait(parsed)
                        except queue.Full:
                            try:
                                self._cmd_queue.get_nowait()
                                self._cmd_queue.put_nowait(parsed)
                            except queue.Empty:
                                pass
            except OSError:
                pass
            self._stop_requested = True
            return

        try:
            fd = sys.stdin.fileno()
        except (OSError, ValueError):
            self._stop_requested = True
            return

        pending = bytearray()
        max_line = 16384
        try:
            while not self._stop_requested:
                try:
                    readable, _, _ = select.select([fd], [], [], 0.15)
                except (OSError, ValueError):
                    break
                if not readable:
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    self._stop_requested = True
                    break
                pending.extend(chunk)
                while True:
                    nl = pending.find(b"\n")
                    if nl == -1:
                        if len(pending) > max_line:
                            pending.clear()
                        break
                    raw_line = bytes(pending[:nl])
                    del pending[: nl + 1]
                    if len(raw_line) > max_line:
                        continue
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    try:
                        self._cmd_queue.put_nowait(parsed)
                    except queue.Full:
                        try:
                            self._cmd_queue.get_nowait()
                            self._cmd_queue.put_nowait(parsed)
                        except queue.Empty:
                            pass
        except OSError:
            self._stop_requested = True

    def _drain_commands(self, live_frame: np.ndarray | None, now: float) -> None:
        while True:
            try:
                cmd_obj = self._cmd_queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_command(cmd_obj, live_frame, now)
            except Exception as exc:
                LOG.warning("Command handling error: %s", exc)

    def _open_record_writer(self) -> cv2.VideoWriter | None:
        if not self.record_out:
            return None
        out_path = Path(self.record_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        for codec in ("avc1", "mp4v"):
            fourcc = cv2.VideoWriter_fourcc(*codec)
            writer = cv2.VideoWriter(str(out_path), fourcc, float(self.fps), (self.width, self.height))
            if writer.isOpened():
                LOG.info("Recording output video: %s (%dx%d @ %dfps, %s)", out_path, self.width, self.height, self.fps, codec)
                return writer
            writer.release()
        raise RuntimeError(f"Could not open video writer for {out_path}")

    def _read_next_frame(self) -> np.ndarray | None:
        if self._cap is None:
            return None
        ok, frame = self._cap.read()
        if not ok or frame is None:
            if self.video_path and not self._offline_render:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self._cap.read()
                if not ok or frame is None:
                    return None
            else:
                return None
        try:
            return fit_bgr_frame(frame, self.width, self.height)
        except Exception as exc:
            LOG.warning("Frame normalization failed: %s", exc)
            return None

    def _send_vcam_safe(self, frame: np.ndarray, now: float) -> None:
        if self._vcam is None:
            if not self.no_vcam and now >= self._next_vcam_reconnect_at:
                if self._open_vcam():
                    self._emit_status(now)
                else:
                    self._next_vcam_reconnect_at = now + self._vcam_backoff
                    self._vcam_backoff = min(15.0, self._vcam_backoff * 1.8)
            return
        try:
            self._vcam.send(np.ascontiguousarray(frame, dtype=np.uint8))
        except Exception as exc:
            LOG.warning("Virtual camera send failed: %s", exc)
            self.vcam_ready = False
            self.vcam_error = f"Virtual camera write failed: {exc}"
            emit_event({"type": "notice", "level": "warning", "message": "Virtual camera hiccuped — reconnecting..."})
            try:
                self._vcam.close()
            except Exception:
                pass
            self._vcam = None
            self._vcam_backoff = 3.0
            self._next_vcam_reconnect_at = now + 2.0
            self._emit_status(now)

    def run(self) -> int:
        if threading.current_thread() is threading.main_thread():
            def _on_signal(_signum: int, _frame: Any) -> None:
                self._stop_requested = True

            signal.signal(signal.SIGTERM, _on_signal)
            signal.signal(signal.SIGINT, _on_signal)

        try:
            self._verify_required_models()
            self._cap = self._open_camera(self.camera_index)
            if self._offline_render:
                self._init_detectors()
            if self.record_out:
                self._writer = self._open_record_writer()
            self._open_vcam()
            if not self.vcam_ready and not self.no_vcam:
                self._next_vcam_reconnect_at = time.monotonic() + 3.0
        except Exception as exc:
            LOG.exception("Startup failure")
            emit_event({"type": "fatal", "message": str(exc)})
            self._cleanup()
            return 1

        if not self.gui_mode and not self._offline_render and sys.stdin is not None and not sys.stdin.isatty():
            threading.Thread(target=self._stdin_loop, daemon=True).start()

        if not self._offline_render:
            self._gesture_thread = threading.Thread(target=self._gesture_worker_loop, daemon=True)
            self._gesture_thread.start()

        now = 0.0 if self._offline_render else time.monotonic()
        self._emit_status(now)

        fps_frames = 0
        fps_t0 = time.monotonic()
        measured_fps = float(self.fps)
        last_status_emit = now
        last_preview_emit = 0.0
        frame_interval = 1.0 / max(1, self.fps)
        consecutive_read_failures = 0
        stall_notified = False
        next_reconnect_at = 0.0
        offline_frame_idx = 0
        offline_detect_stride = max(1, int(round(self.fps / 20.0)))

        try:
            while not self._stop_requested:
                loop_start = time.monotonic()
                frame = self._read_next_frame()
                if self._offline_render and frame is None:
                    LOG.info("Finished offline render (%d frames -> %s)", offline_frame_idx, self.record_out)
                    break
                now = (offline_frame_idx / float(self.fps)) if self._offline_render else time.monotonic()

                if frame is None:
                    self._drain_commands(None, now)
                    if self._stop_requested:
                        break

                    consecutive_read_failures += 1
                    if self.video_path and consecutive_read_failures >= 3:
                        LOG.error("Test video source became unreadable; exiting.")
                        break

                    target = self._active_vanish_target()
                    if self.state == EngineState.VANISHED and target is not None:
                        fallback = self._vortex.apply_live_grain(target)
                    elif self._last_output_frame is not None:
                        fallback = self._last_output_frame
                    else:
                        fallback = self._last_live_frame

                    if fallback is not None:
                        self._send_vcam_safe(fallback, now)

                    if not self.video_path and consecutive_read_failures >= 15 and now >= next_reconnect_at:
                        self._cancel_capture("Webcam stalled — capture canceled.")
                        if not stall_notified:
                            stall_notified = True
                            emit_event(
                                {
                                    "type": "notice",
                                    "level": "warning",
                                    "message": "Webcam stalled — reconnecting automatically...",
                                }
                            )
                        try:
                            if self._cap is not None:
                                self._cap.release()
                                self._cap = None
                            self._cap = self._open_camera(self.camera_index)
                            consecutive_read_failures = 0
                            stall_notified = False
                            emit_event({"type": "notice", "level": "info", "message": "Webcam reconnected."})
                        except Exception as exc:
                            LOG.warning("Camera reconnect failed: %s", exc)
                            next_reconnect_at = now + 2.0

                    if (now - last_status_emit) >= 1.0:
                        self._emit_status(now, 0.0)
                        last_status_emit = now

                    elapsed = time.monotonic() - loop_start
                    if elapsed < frame_interval:
                        time.sleep(frame_interval - elapsed)
                    continue

                consecutive_read_failures = 0
                stall_notified = False
                self._last_live_frame = frame

                self._drain_commands(frame, now)
                if self._stop_requested:
                    break

                # State processing
                output_frame: np.ndarray
                if self.state == EngineState.CAPTURING:
                    # Show raw room during room capture so user sees exact camera frame being captured
                    output_frame = frame
                    if now >= self._capture_deadline:
                        if float(frame.mean()) > 3.0 or (now - self._capture_deadline) > 1.2:
                            if self._capture_sum is None:
                                self._capture_sum = frame.astype(np.float32)
                            else:
                                self._capture_sum += frame
                            self._capture_count += 1
                        if self._capture_count >= 12 and self._capture_sum is not None:
                            avg = self._capture_sum / float(self._capture_count)
                            self._clean_bg = np.ascontiguousarray(np.clip(avg, 0, 255), dtype=np.uint8)
                            self._blurred_clean_bg = self._bg_comp.make_blurred_bg(self._clean_bg)
                            self._capture_sum = None
                            self._capture_count = 0
                            self._save_background(self._clean_bg)
                            self._publish_target_thumbnail()
                            self.state = EngineState.LIVE
                            if self._quit_after_capture:
                                emit_event(
                                    {
                                        "type": "notice",
                                        "level": "info",
                                        "message": "Empty room saved for next call — turning off.",
                                    }
                                )
                                self._emit_status(now, measured_fps)
                                self._stop_requested = True
                                break
                            emit_event({"type": "notice", "level": "info", "message": "Empty room captured."})
                            self._emit_status(now, measured_fps)

                elif self.state == EngineState.LIVE:
                    output_frame, _ = self._compose_live_view(frame)
                    if self._vanish_at is not None and not self._vanish_at_fired and now >= self._vanish_at:
                        self._vanish_at_fired = True
                        self._start_vanish(frame, now)
                    elif self.gesture_enabled:
                        if self._offline_render:
                            if offline_frame_idx % offline_detect_stride == 0:
                                trig, _ = self._detect_namaste(frame, now)
                                if trig:
                                    self._start_vanish(frame, now)
                        elif self._pop_gesture_trigger():
                            self._start_vanish(frame, now)
                        elif (now - self._last_detect_at) >= 0.05:
                            self._last_detect_at = now
                            if self._submit_gesture_frame(frame, now):
                                self._start_vanish(frame, now)

                elif self.state == EngineState.VANISHING:
                    target = self._active_vanish_target()
                    if target is None:
                        self.state = EngineState.LIVE
                        output_frame = frame
                        self._emit_status(now, measured_fps)
                    else:
                        progress = (now - self._anim_start) / self._vanish_duration
                        live_view, mask = self._compose_live_view(frame)
                        use_mask = mask if mask is not None else self._last_mask
                        output_frame = self._vortex.render_transition(
                            live_view, target, use_mask, progress, appearing=False
                        )
                        if progress >= 1.0:
                            self.state = EngineState.VANISHED
                            self._last_mask = None
                            self._reset_namaste_async(suppress_seconds=1.2, now=now)
                            LOG.info("State -> VANISHED")
                            self._emit_status(now, measured_fps)
                            if (
                                self.leave_call_after_vanish
                                and not self._offline_render
                                and sys.platform == "win32"
                            ):
                                def _win_leave() -> None:
                                    time.sleep(0.35)
                                    if self.state == EngineState.VANISHED:
                                        ok, msg = leave_active_call_windows()
                                        LOG.info("Windows leave-call: ok=%s msg=%s", ok, msg)
                                        self._gui_notice = msg
                                        self._gui_notice_until = time.monotonic() + 3.5

                                threading.Thread(target=_win_leave, daemon=True).start()

                elif self.state == EngineState.VANISHED:
                    target = self._active_vanish_target()
                    if target is None:
                        self.state = EngineState.LIVE
                        output_frame = frame
                        self._emit_status(now, measured_fps)
                    else:
                        output_frame = self._vortex.apply_live_grain(target)
                        if self.gesture_enabled and self.reappear_gesture:
                            if self._offline_render:
                                if offline_frame_idx % offline_detect_stride == 0:
                                    trig, _ = self._detect_namaste(frame, now)
                                    if trig:
                                        self._start_reappear(frame, now)
                            elif self._pop_gesture_trigger():
                                self._start_reappear(frame, now)
                            elif (now - self._last_detect_at) >= 0.05:
                                self._last_detect_at = now
                                if self._submit_gesture_frame(frame, now):
                                    self._start_reappear(frame, now)

                else:  # REAPPEARING
                    target = self._active_vanish_target()
                    if target is None:
                        self.state = EngineState.LIVE
                        output_frame = frame
                        self._emit_status(now, measured_fps)
                    else:
                        progress = (now - self._anim_start) / self._reappear_duration
                        live_view, mask = self._compose_live_view(frame)
                        use_mask = mask if mask is not None else self._last_mask
                        output_frame = self._vortex.render_transition(
                            live_view, target, use_mask, progress, appearing=True
                        )
                        if progress >= 1.0:
                            self.state = EngineState.LIVE
                            self._last_mask = None
                            self._reset_namaste_async(suppress_seconds=1.4, now=now)
                            LOG.info("State -> LIVE")
                            self._emit_status(now, measured_fps)

                self._last_output_frame = output_frame
                if self._writer is not None:
                    self._writer.write(np.ascontiguousarray(output_frame, dtype=np.uint8))
                offline_frame_idx += 1
                self._send_vcam_safe(output_frame, now)

                if self.preview_enabled and not self._offline_render and (now - last_preview_emit) >= 0.033:
                    self._write_preview(output_frame, now)
                    last_preview_emit = now

                if self.gui_mode:
                    self._render_gui_window(output_frame, now)

                if not self._offline_render:
                    status_period = (
                        0.12
                        if (self.state == EngineState.CAPTURING or self._namaste_progress > 0.0)
                        else 0.75
                    )
                    if (now - last_status_emit) >= status_period:
                        self._emit_status(now, measured_fps)
                        last_status_emit = now

                    fps_frames += 1
                    wall_now = time.monotonic()
                    if (wall_now - fps_t0) >= 2.0:
                        measured_fps = fps_frames / (wall_now - fps_t0)
                        fps_frames = 0
                        fps_t0 = wall_now

                    if self._vcam is not None:
                        try:
                            self._vcam.sleep_until_next_frame()
                        except Exception:
                            elapsed = time.monotonic() - loop_start
                            if elapsed < frame_interval:
                                time.sleep(frame_interval - elapsed)
                    else:
                        elapsed = time.monotonic() - loop_start
                        if elapsed < frame_interval:
                            time.sleep(frame_interval - elapsed)
        except Exception as exc:
            LOG.exception("Unhandled runtime exception in engine loop")
            emit_event({"type": "fatal", "message": f"{type(exc).__name__}: {exc}"})
            return 1
        finally:
            self._cleanup()

        return 0

    def _render_gui_window(self, output_bgr: np.ndarray, now: float) -> None:
        """Cross-platform OpenCV control window (--gui) for Windows, Linux, and macOS CLI."""
        disp = cv2.flip(cv2.resize(output_bgr, (960, 540), interpolation=cv2.INTER_LINEAR), 1)
        status = f"{self.state.value} | BG:{self.bg_mode.value} | FX:{self.effect_style} | G:{self.gesture_mode}"
        if self.leave_call_after_vanish:
            status += " | AutoLeave:ON"
        if self.vcam_ready and self.vcam_device:
            status += f" | {self.vcam_device}"
        else:
            status += " | Preview Only"
        hints = "[V] Vanish  [T] Gesture  [M] Mode  [E] Effect  [B] Room  [L] LeaveCall  [Q] Quit"
        cv2.rectangle(disp, (0, 0), (960, 34), (20, 22, 26), -1)
        cv2.putText(disp, status, (12, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.56, (235, 240, 245), 1, cv2.LINE_AA)
        cv2.rectangle(disp, (0, 508), (960, 540), (20, 22, 26), -1)
        cv2.putText(disp, hints, (12, 529), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (185, 195, 205), 1, cv2.LINE_AA)
        if self.state == EngineState.CAPTURING:
            secs = max(0, int(math.ceil(self._capture_deadline - now)))
            txt = f"Step out of frame: {secs}..." if secs > 0 else "Capturing empty room..."
            cv2.rectangle(disp, (310, 230), (650, 290), (20, 22, 26), -1)
            cv2.putText(disp, txt, (335, 268), cv2.FONT_HERSHEY_SIMPLEX, 0.78, (80, 225, 255), 2, cv2.LINE_AA)
        elif self._gui_notice and now < self._gui_notice_until:
            cv2.rectangle(disp, (120, 44), (840, 76), (30, 34, 42), -1)
            cv2.putText(disp, self._gui_notice[:82], (136, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (120, 220, 255), 1, cv2.LINE_AA)
        if self._namaste_progress > 0.05 and self.state in (EngineState.LIVE, EngineState.VANISHED):
            bw = int(260 * min(1.0, self._namaste_progress))
            cv2.rectangle(disp, (350, 470), (610, 488), (30, 30, 36), -1)
            cv2.rectangle(disp, (350, 470), (350 + bw, 488), (60, 210, 255), -1)
        cv2.imshow("VanishCam", disp)
        key = cv2.waitKey(1) & 0xFF
        if cv2.getWindowProperty("VanishCam", cv2.WND_PROP_VISIBLE) < 1:
            self._stop_requested = True
            return
        ch = chr(key).lower() if 32 <= key <= 126 else ""
        if key == 27 or ch == "q":
            self._stop_requested = True
        elif ch == "v":
            self._handle_command({"cmd": "toggle_vanish"}, self._last_live_frame, now)
        elif ch == "m":
            order = (BgMode.VIRTUAL.value, BgMode.BLUR.value, BgMode.REAL.value)
            nxt = order[(order.index(self.bg_mode.value) + 1) % len(order)]
            self._handle_command({"cmd": "set_bg_mode", "mode": nxt}, self._last_live_frame, now)
        elif ch == "e":
            nxt_fx = VALID_EFFECT_STYLES[(VALID_EFFECT_STYLES.index(self.effect_style) + 1) % len(VALID_EFFECT_STYLES)]
            self._handle_command({"cmd": "set_effect_style", "style": nxt_fx}, self._last_live_frame, now)
        elif ch == "b":
            self._handle_command({"cmd": "capture_bg", "delay": 3.0}, self._last_live_frame, now)
        elif ch == "g":
            self._handle_command({"cmd": "set_gesture", "enabled": not self.gesture_enabled}, self._last_live_frame, now)
        elif ch == "t":
            nxt_g = VALID_GESTURE_MODES[(VALID_GESTURE_MODES.index(self.gesture_mode) + 1) % len(VALID_GESTURE_MODES)]
            self._handle_command({"cmd": "set_gesture_mode", "mode": nxt_g}, self._last_live_frame, now)
            self._gui_notice = f"Vanish gesture: {nxt_g}"
            self._gui_notice_until = now + 2.5
        elif ch == "l":
            self._handle_command({"cmd": "set_leave_call", "enabled": not self.leave_call_after_vanish}, self._last_live_frame, now)
            self._gui_notice = f"Leave call after vanish: {'ON' if self.leave_call_after_vanish else 'OFF'}"
            self._gui_notice_until = now + 2.5
        elif ch == "a" and self._voice is not None:
            want_on = not (self._voice.enabled or self._voice.starting)
            self._handle_command({"cmd": "set_voice_enabled", "enabled": want_on}, self._last_live_frame, now)
            self._gui_notice = f"Voice Studio: {'Starting (' + self._voice.preset + ')…' if want_on else 'OFF'}"
            self._gui_notice_until = now + 3.0
        elif ch == "c" and self._voice is not None:
            from vanish_cam.voice import BUILTIN_AI_VOICES, VALID_STUDIO_PRESETS

            cycle = list(VALID_STUDIO_PRESETS) + [f"ai:{s}" for s, _, _ in BUILTIN_AI_VOICES]
            idx = (cycle.index(self._voice.preset) + 1) % len(cycle) if self._voice.preset in cycle else 0
            self._handle_command({"cmd": "set_voice_preset", "preset": cycle[idx]}, self._last_live_frame, now)
            self._gui_notice = f"Voice preset: {self._voice.preset}"
            self._gui_notice_until = now + 2.5

    def _cleanup(self) -> None:
        self._stop_requested = True
        if self._voice is not None:
            try:
                self._voice.stop(notify=False, shutdown=True)
            except Exception:
                pass
        self._gesture_event.set()
        gesture_alive = False
        if self._gesture_thread is not None and self._gesture_thread.is_alive():
            self._gesture_thread.join(timeout=1.5)
            gesture_alive = self._gesture_thread.is_alive()
        self._gesture_thread = None
        if self.gui_mode:
            try:
                cv2.destroyAllWindows()
            except Exception:
                pass
        _unlink_quiet(self.preview_path)
        if self._writer is not None:
            try:
                self._writer.release()
            except Exception:
                pass
            self._writer = None
        if self._vcam is not None:
            try:
                self._vcam.close()
            except Exception:
                pass
            self._vcam = None
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None
        # Only close gesture detectors here when gesture thread is not running (offline render / joined)
        close_attrs = ("_segmenter", "_apple_seg") if gesture_alive else (
            "_apple_hand", "_hand_landmarker", "_pose_landmarker", "_segmenter", "_apple_seg"
        )
        for attr in close_attrs:
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        if _TEMP_CACHE_CREATED is not None:
            shutil.rmtree(_TEMP_CACHE_CREATED, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VanishCam lightweight virtual camera worker")
    parser.add_argument("--camera", type=int, default=0, help="Webcam index (default: 0)")
    parser.add_argument("--video", type=str, default=None, help="Optional video file path for testing")
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    parser.add_argument("--fps", type=int, default=None)
    parser.add_argument("--hold", type=float, default=0.32, help="Gesture hold seconds (default: 0.32)")
    parser.add_argument(
        "--effect",
        choices=VALID_EFFECT_STYLES,
        default=None,
        help="Vanish animation style: poof (Smoke Poof), mist (Soft Mist), vortex (Dust Devil)",
    )
    parser.add_argument(
        "--gesture",
        choices=VALID_GESTURE_MODES,
        default=None,
        help="Vanish gesture trigger: namaste, peace, or wave",
    )
    parser.add_argument("--bg-mode", choices=("virtual", "blur", "real"), default=None)
    parser.add_argument("--bg-image", type=str, default=None, help="Custom background image path (in-memory for --record-out)")
    parser.add_argument(
        "--record-out",
        "--demo-render",
        dest="record_out",
        type=str,
        default=None,
        help="Write rendered output video to MP4 path (deterministic offline render when paired with --video)",
    )
    parser.add_argument("--vanish-at", type=float, default=None, help="Force vanish at video timestamp in seconds")
    parser.add_argument("--no-reappear", action="store_true", help="Disable reappear gesture (ideal for single-vanish clips)")
    parser.add_argument("--leave-call", action="store_true", help="Opt-in: leave active Teams/Zoom/Meet call after vanishing")
    parser.add_argument("--no-vcam", action="store_true", help="Run without virtual camera output")
    parser.add_argument("--preview", action="store_true", help="Write local preview frames")
    parser.add_argument("--gui", action="store_true", help="Open cross-platform interactive preview window")
    args = parser.parse_args(argv)

    auto_match = bool(args.video and args.record_out and args.width is None and args.height is None and args.fps is None)
    try:
        engine = VanishEngine(
            width=1280 if args.width is None else args.width,
            height=720 if args.height is None else args.height,
            fps=30 if args.fps is None else args.fps,
            camera_index=args.camera,
            video_path=args.video,
            no_vcam=args.no_vcam,
            initial_preview=args.preview,
            hold_seconds=args.hold,
            effect_style=args.effect,
            gesture_mode=args.gesture,
            bg_mode=args.bg_mode,
            bg_image=args.bg_image,
            record_out=args.record_out,
            vanish_at=args.vanish_at,
            no_reappear=args.no_reappear,
            leave_call_after_vanish=True if args.leave_call else None,
            auto_match_video_dims=auto_match,
            gui_mode=args.gui,
        )
    except ValueError as exc:
        emit_event({"type": "fatal", "message": str(exc)})
        return 2
    return engine.run()


if __name__ == "__main__":
    raise SystemExit(main())
