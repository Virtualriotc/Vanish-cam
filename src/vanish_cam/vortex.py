"""Cinema-grade selectable vanish VFX compositor (0% GPU, pure CPU).

Supports 3 selectable animation styles:
- "poof"   (default): Lush 3D volumetric pop-up Smoke Poof (54 frames @ 512x512).
  Snappy radial cumulus burst over head & shoulders, invisible peak-cloud swap,
  and airy floating mist dissipation.
- "mist":  Ultra-clean minimal Soft Mist dissolve — subtle luminous vapor bloom +
  silky focus dissolve for understated corporate calls (~4ms/frame).
- "vortex": Classic 3D volumetric Dust Devil funnel (48 frames @ 512x512).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

VALID_EFFECT_STYLES: tuple[str, ...] = ("poof", "mist", "vortex")


@dataclass
class SubjectBounds:
    cx: float  # center x in normalized [0, 1]
    top_y: float  # top of silhouette [0, 1]
    bottom_y: float  # bottom of silhouette [0, 1]
    width: float  # width of silhouette [0, 1]


def sanitize_bounds(bounds: SubjectBounds | None) -> SubjectBounds:
    if bounds is None:
        return SubjectBounds(cx=0.5, top_y=0.12, bottom_y=1.0, width=0.56)
    cx = bounds.cx if math.isfinite(bounds.cx) else 0.5
    top_y = bounds.top_y if math.isfinite(bounds.top_y) else 0.12
    bottom_y = bounds.bottom_y if math.isfinite(bounds.bottom_y) else 1.0
    width = bounds.width if math.isfinite(bounds.width) else 0.56

    cx = max(0.10, min(0.90, float(cx)))
    top_y = max(0.02, min(0.80, float(top_y)))
    bottom_y = max(top_y + 0.16, min(1.0, float(bottom_y)))
    width = max(0.24, min(0.92, float(width)))
    return SubjectBounds(cx=cx, top_y=top_y, bottom_y=bottom_y, width=width)


def bounds_from_mask(mask: np.ndarray | None) -> SubjectBounds:
    """Compute sanitized subject bounding box from a 2D or (H,W,1) segmentation mask."""
    if mask is None or not isinstance(mask, np.ndarray) or mask.size == 0:
        return sanitize_bounds(None)

    if mask.ndim == 3 and mask.shape[2] == 1:
        mask = mask[:, :, 0]
    if mask.ndim != 2:
        return sanitize_bounds(None)

    h, w = mask.shape
    ys, xs = np.where(mask > 0.45)
    if xs.size < max(40, int(0.004 * h * w)):
        return sanitize_bounds(None)

    x_min = float(np.percentile(xs, 2)) / w
    x_max = float(np.percentile(xs, 98)) / w
    y_min = float(np.percentile(ys, 2)) / h
    y_max = float(np.percentile(ys, 99)) / h
    return sanitize_bounds(
        SubjectBounds(
            cx=0.5 * (x_min + x_max),
            top_y=y_min,
            bottom_y=max(y_max, 0.92),
            width=x_max - x_min,
        )
    )


def _div255_u16(x: np.ndarray) -> np.ndarray:
    """Exact rounded divide-by-255 for uint16 arrays in [0, 65025] -> uint8 without dimming."""
    return ((x + (x >> 8) + 128) >> 8).astype(np.uint8)


def _assets_dir() -> Path:
    pkg_assets = Path(__file__).resolve().parent / "assets"
    if pkg_assets.exists():
        return pkg_assets
    repo_assets = Path(__file__).resolve().parents[2] / "assets"
    if repo_assets.exists():
        return repo_assets
    return Path.cwd() / "assets"


def effect_durations(style: str) -> tuple[float, float]:
    """Return (vanish_seconds, reappear_seconds) tuned for smooth 30fps feel per style."""
    if style == "mist":
        return 0.80, 0.68
    if style == "vortex":
        return 1.25, 0.85
    return 0.95, 0.78  # "poof"


class DustDevilEffect:
    """Selectable cinema vanish compositor ('poof' | 'mist' | 'vortex', 0% GPU)."""

    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        seed: int = 42,
        asset_path: Path | None = None,
        style: str = "poof",
    ) -> None:
        if width < 160 or height < 90:
            raise ValueError(f"Invalid render dimensions: {width}x{height}")
        self.width = int(width)
        self.height = int(height)
        self.fx_w = max(160, self.width // 4)
        self.fx_h = max(90, self.height // 4)
        self._rng = np.random.default_rng(seed)

        self.style = style if style in VALID_EFFECT_STYLES else "poof"
        self._custom_asset_path = asset_path
        self._vfx_cache: dict[str, np.ndarray | None] = {}

        # Smooth radial/organic dissolve fields at 1/4 resolution
        yy, xx = np.mgrid[0 : self.fx_h, 0 : self.fx_w].astype(np.float32)
        self._fx_nx = xx / float(self.fx_w)
        self._fx_ny = yy / float(self.fx_h)
        coarse_noise = self._rng.uniform(0.0, 1.0, size=(20, 36)).astype(np.float32)
        fine_noise = self._rng.uniform(0.0, 1.0, size=(45, 80)).astype(np.float32)
        self._soft_noise = cv2.resize(coarse_noise, (self.fx_w, self.fx_h), interpolation=cv2.INTER_CUBIC)
        self._mist_noise = (
            0.62 * self._soft_noise
            + 0.38 * cv2.resize(fine_noise, (self.fx_w, self.fx_h), interpolation=cv2.INTER_CUBIC)
        )

        # Precompute subtle live-sensor grain masks (zero heap churn)
        grain_raw = self._rng.integers(-2, 3, size=(self.height + 32, self.width + 32, 3), dtype=np.int8)
        self._grain_pos = np.maximum(grain_raw, 0).astype(np.uint8)
        self._grain_neg = np.maximum(-grain_raw, 0).astype(np.uint8)
        self._frame_counter = 0

        self._bounds = sanitize_bounds(None)
        self._room_tint = np.array([1.0, 1.0, 1.0], dtype=np.float32)

    def set_style(self, style: str) -> str:
        if style in VALID_EFFECT_STYLES:
            self.style = style
        return self.style

    def _asset_path_for(self, style: str) -> Path | None:
        if style == "mist":
            return None
        if self._custom_asset_path is not None and style == "vortex":
            return self._custom_asset_path
        name = "smoke_poof_3d.npz" if style == "poof" else "dust_devil_3d.npz"
        return _assets_dir() / name

    def _ensure_vfx_loaded(self, style: str | None = None) -> np.ndarray | None:
        key = style or self.style
        if key == "mist":
            return None
        if key in self._vfx_cache:
            return self._vfx_cache[key]
        path = self._asset_path_for(key)
        loaded: np.ndarray | None = None
        if path is not None and path.exists():
            try:
                with np.load(str(path)) as data:
                    arr = data["frames"]
                    if arr.ndim == 4 and arr.shape[3] == 4 and arr.dtype == np.uint8 and arr.shape[0] >= 2:
                        loaded = np.ascontiguousarray(arr)
            except Exception:
                loaded = None
        self._vfx_cache[key] = loaded
        return loaded

    def _estimate_room_tint(self, clean_bg: np.ndarray | None) -> None:
        """Subtly match smoke white balance & exposure to the background without muddying."""
        if clean_bg is None or clean_bg.ndim != 3 or clean_bg.shape[2] != 3:
            self._room_tint = np.array([1.0, 1.0, 1.0], dtype=np.float32)
            return
        mean_bgr = clean_bg[::16, ::16].mean(axis=(0, 1)).astype(np.float32)
        mean_luma = float(np.mean(mean_bgr))
        if mean_luma < 12.0:
            self._room_tint = np.array([0.85, 0.85, 0.85], dtype=np.float32)
            return
        chroma = np.clip(mean_bgr / max(mean_luma, 1.0), 0.90, 1.12)
        bright = float(np.clip(0.84 + 0.22 * (mean_luma / 165.0), 0.82, 1.08))
        # Blend 28% scene chroma so smoke stays clean & luminous while sitting naturally in scene
        self._room_tint = (0.72 + 0.28 * chroma) * bright

    def start(self, bounds: SubjectBounds | None = None, clean_bg: np.ndarray | None = None) -> None:
        self._bounds = sanitize_bounds(bounds)
        self._estimate_room_tint(clean_bg)
        self._ensure_vfx_loaded(self.style)

    def _ensure_bgr_frame(self, frame: np.ndarray) -> np.ndarray:
        if frame.ndim == 2:
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        elif frame.ndim == 3 and frame.shape[2] == 4:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
        if frame.shape[0] != self.height or frame.shape[1] != self.width:
            frame = cv2.resize(frame, (self.width, self.height), interpolation=cv2.INTER_LINEAR)
        if frame.dtype != np.uint8:
            frame = np.clip(frame, 0, 255).astype(np.uint8)
        return np.ascontiguousarray(frame)

    def apply_live_grain(self, clean_bg: np.ndarray) -> np.ndarray:
        """Add subtle camera sensor grain using SIMD-accelerated cv2.add/subtract (<0.3ms)."""
        bg = self._ensure_bgr_frame(clean_bg)
        self._frame_counter += 1
        ox = (self._frame_counter * 7) % 32
        oy = (self._frame_counter * 11) % 32
        pos = self._grain_pos[oy : oy + self.height, ox : ox + self.width]
        neg = self._grain_neg[oy : oy + self.height, ox : ox + self.width]
        out = cv2.add(bg, pos)
        cv2.subtract(out, neg, dst=out)
        return out

    def _sample_vfx_frame(self, t: float) -> np.ndarray | None:
        frames = self._ensure_vfx_loaded(self.style)
        if frames is None:
            return None
        n = frames.shape[0]
        idx_f = float(np.clip(t, 0.0, 1.0)) * (n - 1)
        i0 = int(math.floor(idx_f))
        i1 = min(n - 1, i0 + 1)
        frac = idx_f - i0
        if frac < 0.02 or i0 == i1:
            return frames[i0]
        return cv2.addWeighted(frames[i0], 1.0 - frac, frames[i1], frac, 0.0)

    def _vfx_box(self) -> tuple[int, int, int, int]:
        """Compute generous full-coverage bounding box engulfing head + full shoulders."""
        span_h = max(self.height * 0.64, (self._bounds.bottom_y - self._bounds.top_y) * self.height)
        cx = int(self._bounds.cx * self.width)

        if self.style == "poof":
            # Center directly over head + upper chest so the cloud fully covers crown to bottom!
            box_h = int(np.clip(span_h * 1.82, self.height * 1.18, self.height * 1.62))
            box_w = int(
                np.clip(
                    max(box_h * 1.24, self._bounds.width * self.width * 2.15),
                    self.width * 0.88,
                    self.width * 1.38,
                )
            )
            cy = int((0.48 * self._bounds.top_y + 0.52 * self._bounds.bottom_y) * self.height)
            y0 = cy - box_h // 2
            y1 = y0 + box_h
            x0 = cx - box_w // 2
            x1 = x0 + box_w
            return x0, y0, x1, y1

        # Classic Dust Devil vertical column anchored at torso bottom
        box_h = int(np.clip(span_h * 1.56, self.height * 0.90, self.height * 1.38))
        box_w = int(
            np.clip(
                max(box_h * 1.18, self._bounds.width * self.width * 1.85),
                self.width * 0.68,
                self.width * 1.18,
            )
        )
        y1 = int(min(self.height + int(box_h * 0.16), self._bounds.bottom_y * self.height + int(box_h * 0.20)))
        y0 = y1 - box_h
        x0 = cx - box_w // 2
        x1 = x0 + box_w
        return x0, y0, x1, y1

    def _composite_volumetric_overlay(self, dst_bgr: np.ndarray, t: float) -> np.ndarray:
        vfx = self._sample_vfx_frame(t)
        if vfx is None:
            return dst_bgr

        x0, y0, x1, y1 = self._vfx_box()
        box_w = x1 - x0
        box_h = y1 - y0

        dx0 = max(0, x0)
        dy0 = max(0, y0)
        dx1 = min(self.width, x1)
        dy1 = min(self.height, y1)
        if dx1 <= dx0 or dy1 <= dy0:
            return dst_bgr

        resized = cv2.resize(vfx, (box_w, box_h), interpolation=cv2.INTER_LINEAR)
        sx0 = dx0 - x0
        sy0 = dy0 - y0
        sx1 = sx0 + (dx1 - dx0)
        sy1 = sy0 + (dy1 - dy0)

        patch = resized[sy0:sy1, sx0:sx1]
        alpha_u8 = patch[:, :, 3]
        if int(alpha_u8.max()) < 2:
            return dst_bgr

        tint = self._room_tint
        rgb_f = patch[:, :, :3].astype(np.float32) * tint[None, None, :]
        a_f = alpha_u8.astype(np.float32)[..., None]
        ov_rgb_u8 = np.minimum(np.clip(rgb_f, 0.0, 255.0), a_f).astype(np.uint8)

        inv_a = (255 - alpha_u8).astype(np.uint16)[..., None]
        roi = dst_bgr[dy0:dy1, dx0:dx1]
        blended = _div255_u16(roi.astype(np.uint16) * inv_a)
        cv2.add(blended, ov_rgb_u8, dst=blended)
        dst_bgr[dy0:dy1, dx0:dx1] = blended
        return dst_bgr

    def _render_soft_mist(
        self,
        live: np.ndarray,
        bg_live: np.ndarray,
        t: float,
        appearing: bool,
    ) -> np.ndarray:
        """Sleek executive Soft Mist dissolve: subtle airy upward mist + smooth cross-dissolve."""
        if t <= 0.002:
            return bg_live.copy() if appearing else live.copy()
        if t >= 0.998:
            return live.copy() if appearing else bg_live.copy()

        # Silky quintic smootherstep for buttery motion
        s = t * t * t * (t * (6.0 * t - 15.0) + 10.0)
        swap_s = (1.0 - s) if appearing else s

        # Even, velvety radial-mist dissolve centered on face/upper torso (no detached crown artifact)
        cy = 0.38 * self._bounds.top_y + 0.62 * self._bounds.bottom_y
        rx = max(0.26, self._bounds.width * 0.72)
        ry = max(0.34, (self._bounds.bottom_y - self._bounds.top_y) * 0.74)
        dx = (self._fx_nx - self._bounds.cx) / rx
        dy = (self._fx_ny - cy) / ry
        radial = np.clip(np.sqrt(dx * dx + dy * dy), 0.0, 1.3) / 1.3

        # Scroll mist noise gently upward
        shift_px = int(round(t * self.fx_h * 0.24))
        drifted_noise = np.roll(self._mist_noise, -shift_px, axis=0)
        field = np.clip(0.32 * radial + 0.68 * drifted_noise, 0.0, 1.0)

        k = 1.65
        pad = 0.55 / k
        thresh = swap_s * (1.0 + 2.0 * pad) - pad
        live_w = np.clip((field - thresh) * k + 0.5, 0.0, 1.0)
        live_w = cv2.GaussianBlur(live_w.astype(np.float32), (17, 17), 0)

        # Luminous soft vapor veil peaking along the dissolve frontier (t ~ 0.35..0.55)
        veil_env = math.sin(math.pi * t) ** 1.35
        veil_shape = np.exp(-((dx * dx + dy * dy) * 0.58)) * (0.45 + 0.55 * drifted_noise)
        veil_alpha = np.clip(veil_shape * veil_env * 0.62, 0.0, 0.68)
        veil_alpha = cv2.GaussianBlur(veil_alpha.astype(np.float32), (17, 17), 0)

        fg_u8 = cv2.resize(
            np.clip(live_w * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8),
            (self.width, self.height),
            interpolation=cv2.INTER_LINEAR,
        )
        inv_u8 = 255 - fg_u8
        comp = _div255_u16(
            live.astype(np.uint16) * fg_u8[..., None].astype(np.uint16)
            + bg_live.astype(np.uint16) * inv_u8[..., None].astype(np.uint16)
        )

        # Blend luminous pearl-white mist softly over the dissolving region
        va_u8 = cv2.resize(
            np.clip(veil_alpha * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8),
            (self.width, self.height),
            interpolation=cv2.INTER_LINEAR,
        )
        mist_bgr = np.clip(np.array([244.0, 246.0, 250.0], dtype=np.float32) * self._room_tint, 180.0, 255.0)
        inv_v = (255 - va_u8).astype(np.uint16)[..., None]
        mist_term = (va_u8.astype(np.float32)[..., None] * mist_bgr[None, None, :] / 255.0).astype(np.uint8)
        out = _div255_u16(comp.astype(np.uint16) * inv_v)
        cv2.add(out, mist_term, dst=out)
        return out

    def render_transition(
        self,
        live_frame: np.ndarray,
        clean_bg: np.ndarray,
        person_mask: np.ndarray | None,
        progress: float,
        appearing: bool = False,
    ) -> np.ndarray:
        """Composite selected vanish/reappear VFX cleanly onto BGR frame."""
        live = self._ensure_bgr_frame(live_frame)
        bg = self._ensure_bgr_frame(clean_bg)

        if not math.isfinite(progress):
            t = 0.0 if not appearing else 1.0
        else:
            t = float(max(0.0, min(1.0, progress)))

        bg_live = self.apply_live_grain(bg)

        if self.style == "mist":
            return self._render_soft_mist(live, bg_live, t, appearing=appearing)

        # Hidden swap timing tuned tightly inside peak cloud engulfment:
        if self.style == "poof":
            if not appearing:
                swap = float(np.clip((t - 0.13) / 0.13, 0.0, 1.0))
            else:
                swap = 1.0 - float(np.clip((t - 0.14) / 0.16, 0.0, 1.0))
        else:  # "vortex"
            if not appearing:
                swap = float(np.clip((t - 0.17) / 0.19, 0.0, 1.0))
            else:
                swap = 1.0 - float(np.clip((t - 0.18) / 0.24, 0.0, 1.0))

        swap_s = swap * swap * (3.0 - 2.0 * swap)

        if swap_s <= 0.002:
            comp = live.copy()
        elif swap_s >= 0.998:
            comp = bg_live.copy()
        else:
            cy = 0.45 * self._bounds.top_y + 0.55 * self._bounds.bottom_y
            rx = max(0.20, self._bounds.width * 0.65)
            ry = max(0.28, (self._bounds.bottom_y - self._bounds.top_y) * 0.65)
            dx = (self._fx_nx - self._bounds.cx) / rx
            dy = (self._fx_ny - cy) / ry
            radial = np.clip(np.sqrt(dx * dx + dy * dy), 0.0, 1.4) / 1.4
            field = np.clip(0.72 * radial + 0.28 * self._soft_noise, 0.0, 1.0)
            k = 3.2
            pad = 0.55 / k
            thresh = swap_s * (1.0 + 2.0 * pad) - pad
            live_weight = np.clip((field - thresh) * k + 0.5, 0.0, 1.0)
            live_weight = cv2.GaussianBlur(live_weight.astype(np.float32), (11, 11), 0)

            fg_u8 = cv2.resize(
                np.clip(live_weight * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8),
                (self.width, self.height),
                interpolation=cv2.INTER_LINEAR,
            )
            inv_u8 = 255 - fg_u8
            comp = _div255_u16(
                live.astype(np.uint16) * fg_u8[..., None].astype(np.uint16)
                + bg_live.astype(np.uint16) * inv_u8[..., None].astype(np.uint16)
            )

        return self._composite_volumetric_overlay(comp, t)
