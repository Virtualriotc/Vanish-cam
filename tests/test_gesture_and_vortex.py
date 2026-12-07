"""Unit tests and frame-budget benchmarks for dual-engine Namaste detection & 3D dust-devil VFX."""

from __future__ import annotations

import math
import time
import numpy as np

from vanish_cam.background import BackgroundCompositor
from vanish_cam.gesture import (
    NamasteTrigger,
    Point2D,
    is_namaste_from_body_pose,
    is_namaste_pose,
)
from vanish_cam.vortex import (
    VALID_EFFECT_STYLES,
    DustDevilEffect,
    SubjectBounds,
    bounds_from_mask,
    sanitize_bounds,
)


def _make_upright_hand(
    cx: float,
    cy: float,
    scale: float = 0.24,
    angle_rad: float = 0.0,
    curl: float = 1.0,
    aspect_ratio: float = 16.0 / 9.0,
) -> list[Point2D]:
    """Build synthetic 21 MediaPipe hand landmarks in normalized 16:9 coords."""
    base = {
        0: (0.0, 0.0),
        4: (-0.12, -0.55),
        5: (-0.07, -0.48),
        8: (-0.05, -0.48 - 0.46 * curl),
        9: (0.0, -0.50),
        12: (0.0, -0.50 - 0.50 * curl),
        13: (0.05, -0.48),
        16: (0.04, -0.48 - 0.44 * curl),
        17: (0.09, -0.44),
        20: (0.08, -0.44 - 0.36 * curl),
    }
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    pts = [Point2D(cx, cy)] * 21
    for idx, (lx, ly) in base.items():
        rx = (lx * c - ly * s) * scale / aspect_ratio
        ry = (lx * s + ly * c) * scale
        pts[idx] = Point2D(cx + rx, cy + ry)
    return pts


def _make_pose_namaste(hands_apart: bool = False, hands_low: bool = False) -> list[Point2D]:
    """Build synthetic 33-point MediaPipe Pose landmarks for upper-body webcam framing."""
    pts = [Point2D(0.5, 0.5, 0.0)] * 33
    pts[0] = Point2D(0.50, 0.42, 0.99)   # nose
    pts[11] = Point2D(0.62, 0.68, 0.99)  # left shoulder
    pts[12] = Point2D(0.38, 0.68, 0.99)  # right shoulder
    pts[13] = Point2D(0.66, 0.96, 0.85)  # left elbow
    pts[14] = Point2D(0.34, 0.96, 0.85)  # right elbow

    dx = 0.16 if hands_apart else 0.018
    hy = 0.99 if hands_low else 0.72
    pts[15] = Point2D(0.50 + dx, hy + 0.06, 0.90)  # left wrist
    pts[16] = Point2D(0.50 - dx, hy + 0.06, 0.90)  # right wrist
    pts[19] = Point2D(0.50 + dx * 0.6, hy - 0.03, 0.90)  # left index
    pts[20] = Point2D(0.50 - dx * 0.6, hy - 0.03, 0.90)  # right index
    pts[21] = Point2D(0.50 + dx * 0.7, hy, 0.90)   # left thumb
    pts[22] = Point2D(0.50 - dx * 0.7, hy, 0.90)   # right thumb
    return pts


def test_namaste_hands_full_and_half_clipped():
    # Standard full hands with opposite handedness
    left = _make_upright_hand(0.48, 0.76, scale=0.25)
    right = _make_upright_hand(0.52, 0.76, scale=0.25)
    assert is_namaste_pose([left, right], handedness=["Left", "Right"]) is True

    # Bottom-clipped half-hands (wrists near bottom edge of laptop webcam)
    half_l = _make_upright_hand(0.485, 0.94, scale=0.24)
    half_r = _make_upright_hand(0.515, 0.94, scale=0.24)
    assert is_namaste_pose([half_l, half_r], handedness=["Left", "Right"]) is True

    # 3-hand frame with bystander -> still finds user's matching pair
    bystander = _make_upright_hand(0.12, 0.60, scale=0.14)
    assert is_namaste_pose([bystander, left, right], handedness=["Right", "Left", "Right"]) is True


def test_namaste_rejects_false_positives_and_adversarial_inputs():
    left = _make_upright_hand(0.48, 0.76, scale=0.25)
    right = _make_upright_hand(0.52, 0.76, scale=0.25)

    # Single hand / identical double-detection / same handedness
    assert is_namaste_pose([left]) is False
    assert is_namaste_pose([left, left]) is False
    assert is_namaste_pose([left, right], handedness=["Left", "Left"]) is False

    # Wide-apart hands in 16:9 aspect-corrected space (casual talking)
    talk_l = _make_upright_hand(0.32, 0.74, scale=0.24)
    talk_r = _make_upright_hand(0.68, 0.74, scale=0.24)
    assert is_namaste_pose([talk_l, talk_r], handedness=["Left", "Right"]) is False

    # Closed fists, horizontal hands, upside down
    assert is_namaste_pose([_make_upright_hand(0.48, 0.76, curl=0.1), _make_upright_hand(0.52, 0.76, curl=0.1)]) is False
    assert is_namaste_pose([_make_upright_hand(0.48, 0.70, angle_rad=1.5), _make_upright_hand(0.52, 0.70, angle_rad=-1.5)]) is False
    assert is_namaste_pose([_make_upright_hand(0.48, 0.40, angle_rad=math.pi), _make_upright_hand(0.52, 0.40, angle_rad=math.pi)]) is False

    # NaN / Inf landmarks must NEVER pass (P0-6 regression)
    nan_hand = [Point2D(float("nan"), float("nan"))] * 21
    inf_hand = [Point2D(float("inf"), 0.5)] * 21
    assert is_namaste_pose([nan_hand, nan_hand]) is False
    assert is_namaste_pose([inf_hand, inf_hand]) is False

    # Degenerate zero-length MCP segment must be rejected (P2-2 regression)
    degen_l = list(left)
    degen_l[9] = degen_l[0]  # middle_mcp == wrist
    assert is_namaste_pose([degen_l, right]) is False


def test_namaste_pose_fallback_catches_flat_edge_on_palms():
    assert is_namaste_from_body_pose(_make_pose_namaste()) is True
    assert is_namaste_from_body_pose(_make_pose_namaste(hands_apart=True)) is False
    assert is_namaste_from_body_pose(_make_pose_namaste(hands_low=True)) is False
    assert is_namaste_from_body_pose(None) is False

    # Hands pressed on cheeks/mouth/face MUST be rejected!
    face_pose = _make_pose_namaste()
    face_pose[9] = Point2D(0.48, 0.48, 0.99)   # mouth left
    face_pose[10] = Point2D(0.52, 0.48, 0.99)  # mouth right
    face_pose[15] = Point2D(0.53, 0.56, 0.90)  # wrists near jaw
    face_pose[16] = Point2D(0.47, 0.56, 0.90)
    face_pose[19] = Point2D(0.52, 0.46, 0.90)  # fingers up at mouth/cheeks
    face_pose[20] = Point2D(0.48, 0.46, 0.90)
    assert is_namaste_from_body_pose(face_pose) is False

    # 2-Hand Veto: when HandLandmarker resolves both Left & Right hands apart on cheeks,
    # even a close Pose estimate must NOT override HandLandmarker!
    trig = NamasteTrigger(hold_seconds=0.42)
    cheek_l = _make_upright_hand(0.38, 0.62, scale=0.24)
    cheek_r = _make_upright_hand(0.62, 0.62, scale=0.24)
    upd = trig.update(
        [cheek_l, cheek_r],
        now=1.0,
        handedness=["Left", "Right"],
        pose_landmarks=_make_pose_namaste(),
    )
    assert upd.detected is False and upd.source == "none"

    # Occluded back-hand wrist (visibility=0.0 from Apple Vision on angled Namaste) still detects!
    ang_l = list(_make_upright_hand(0.49, 0.76, scale=0.24))
    ang_r = list(_make_upright_hand(0.51, 0.76, scale=0.24))
    ang_l[0] = Point2D(0.0, 0.0, visibility=0.0)  # wrist occluded behind front hand
    ang_l[5] = Point2D(0.0, 0.0, visibility=0.0)  # index_mcp occluded
    assert is_namaste_pose([ang_l, ang_r], handedness=["Left", "Right"]) is True

    # Flat wide palm pressed over mouth MUST be rejected (even with close pose)!
    flat_l = list(_make_upright_hand(0.49, 0.72, scale=0.24))
    flat_l[5] = Point2D(0.45, 0.60)   # wide palm index_mcp
    flat_l[17] = Point2D(0.54, 0.60)  # wide palm pinky_mcp -> pw > 0.30
    flat_l[12] = Point2D(0.49, 0.44)  # fingertips at mouth height
    flat_pose = _make_pose_namaste()
    flat_pose[9] = Point2D(0.48, 0.48, 0.99)
    flat_pose[10] = Point2D(0.52, 0.48, 0.99)
    trig2 = NamasteTrigger(hold_seconds=0.32)
    upd_flat = trig2.update([flat_l], now=1.0, handedness=["Left"], pose_landmarks=flat_pose)
    assert upd_flat.detected is False

    # Close-up laptop webcam framing (wide shoulders sw ~ 0.90) with chest-level Namaste still passes!
    closeup_pose = _make_pose_namaste()
    closeup_pose[0] = Point2D(0.50, 0.38, 0.99)   # nose
    closeup_pose[9] = Point2D(0.47, 0.47, 0.99)   # mouth
    closeup_pose[10] = Point2D(0.53, 0.47, 0.99)
    closeup_pose[11] = Point2D(0.76, 0.72, 0.99)  # wide close-up shoulders (sw ~ 0.92)
    closeup_pose[12] = Point2D(0.24, 0.72, 0.99)
    closeup_pose[15] = Point2D(0.52, 0.76, 0.90)  # wrists at chest height (wy-my = 0.29)
    closeup_pose[16] = Point2D(0.48, 0.76, 0.90)
    closeup_pose[19] = Point2D(0.51, 0.60, 0.90)
    closeup_pose[20] = Point2D(0.49, 0.60, 0.90)
    assert is_namaste_from_body_pose(closeup_pose) is True


def test_background_compositor_strips_detached_leaks_and_motion_trails():
    comp = BackgroundCompositor(width=640, height=360)
    bg = np.full((360, 640, 3), (220, 180, 90), dtype=np.uint8)  # bright sky/lake
    live = np.full((360, 640, 3), (20, 25, 30), dtype=np.uint8)  # dark room + speaker

    # Main speaker centered + detached doorframe leak in bottom-left corner
    mask = np.zeros((144, 256), dtype=np.float32)
    mask[35:144, 96:160] = 0.95  # main person
    mask[105:140, 8:28] = 0.90   # detached doorframe artifact!

    out = comp.apply_virtual_bg(live, bg, mask)
    # Bottom-left corner where doorframe leaked must be 100% virtual background!
    corner_patch = out[275:330, 25:60]
    assert np.mean(np.abs(corner_patch.astype(np.float32) - bg[275:330, 25:60].astype(np.float32))) < 2.0

    # Shift person right -> old left shoulder region snaps immediately to virtual BG (no trailing leak!)
    mask_shifted = np.zeros((144, 256), dtype=np.float32)
    mask_shifted[35:144, 128:192] = 0.95
    out_shifted = comp.apply_virtual_bg(live, bg, mask_shifted)
    vacated = out_shifted[180:300, 250:290]
    assert np.mean(np.abs(vacated.astype(np.float32) - bg[180:300, 250:290].astype(np.float32))) < 8.0

    # Studio Bokeh Blur returns valid 3-channel uint8 frame without crashing
    blurred = comp.apply_blur(live, mask_shifted)
    assert blurred.shape == (360, 640, 3) and blurred.dtype == np.uint8


def test_all_three_vfx_styles_poof_mist_vortex():
    bg = np.full((720, 1280, 3), 128, dtype=np.uint8)
    live = bg.copy()
    live[200:720, 420:860] = (50, 130, 210)
    mask = np.zeros((144, 256), dtype=np.float32)
    mask[40:144, 84:172] = 1.0
    bounds = bounds_from_mask(mask)

    for style in VALID_EFFECT_STYLES:
        fx = DustDevilEffect(width=1280, height=720, style=style)
        fx.start(bounds, clean_bg=bg)
        f0 = fx.render_transition(live, bg, mask, 0.0, appearing=False)
        f_end = fx.render_transition(live, bg, mask, 1.0, appearing=False)
        assert np.mean(np.abs(f0.astype(np.float32) - live.astype(np.float32))) < 2.5
        assert np.mean(np.abs(f_end.astype(np.float32) - bg.astype(np.float32))) < 3.0
        re_end = fx.render_transition(live, bg, mask, 1.0, appearing=True)
        assert np.mean(np.abs(re_end.astype(np.float32) - bg.astype(np.float32))) > 10.0


def test_namaste_dwell_grace_pause_and_cooldown():
    left = _make_upright_hand(0.48, 0.76)
    right = _make_upright_hand(0.52, 0.76)
    trig = NamasteTrigger(hold_seconds=0.50, grace_seconds=0.30, cooldown_seconds=2.0)

    # First detection starts active dwell at 0
    u0 = trig.update([left, right], now=1.00, handedness=["Left", "Right"])
    assert u0.detected and not u0.triggered and u0.progress == 0.0

    # Active dwell accumulates across normal 10Hz ticks
    u1 = trig.update([left, right], now=1.12, handedness=["Left", "Right"])
    u2 = trig.update([left, right], now=1.24, handedness=["Left", "Right"])
    assert u2.progress > 0.40 and not u2.triggered

    # Brief 1-tick dropout inside grace window preserves progress without advancing it
    u_drop = trig.update([], now=1.36)
    assert not u_drop.triggered and u_drop.progress == u2.progress

    # Resume -> reaches hold_seconds and triggers
    trig.update([left, right], now=1.48, handedness=["Left", "Right"])
    trig.update([left, right], now=1.60, handedness=["Left", "Right"])
    u_trig = trig.update([left, right], now=1.72, handedness=["Left", "Right"])
    assert u_trig.triggered and u_trig.progress == 1.0

    # Suppressed during cooldown
    assert not trig.update([left, right], now=2.50, handedness=["Left", "Right"]).triggered

    # P0-7 regression: long pause between detections must NOT instant-trigger in 1 frame
    trig.update([left, right], now=5.00, handedness=["Left", "Right"])
    trig.update([left, right], now=5.12, handedness=["Left", "Right"])
    u_after_pause = trig.update([left, right], now=10.00, handedness=["Left", "Right"])
    assert not u_after_pause.triggered and u_after_pause.progress == 0.0

    # Post-reappear suppress() blocks immediate bounce-vanish even if hands stay up
    trig.suppress(now=12.0, seconds=2.5)
    for t in (12.2, 12.5, 13.0, 14.0):
        u_sup = trig.update([left, right], now=t, handedness=["Left", "Right"])
        assert not u_sup.triggered and u_sup.progress == 0.0


def test_3d_dust_devil_quality_no_dimming_and_adversarial_inputs():
    rng = np.random.default_rng(1)
    bg = np.full((720, 1280, 3), 128, dtype=np.uint8)
    live = bg.copy()
    live[240:720, 440:840] = (40, 120, 210)
    mask_3d = np.zeros((144, 256, 1), dtype=np.float32)  # 3D MediaPipe raw shape!
    mask_3d[48:144, 88:168, 0] = 1.0

    bounds = bounds_from_mask(mask_3d)
    assert 0.4 <= bounds.cx <= 0.6

    fx = DustDevilEffect(width=1280, height=720)
    fx.start(bounds, clean_bg=bg)

    # Frame 0 must NOT have an opacity pop or full-frame dimming (P1-5 & P1-6 regressions)
    f0 = fx.render_transition(live, bg, mask_3d, 0.0, appearing=False)
    assert np.mean(np.abs(f0.astype(np.float32) - live.astype(np.float32))) < 2.0
    # Corner pixel untouched by dust devil stays exact 128 (no double >> 8 darkening!)
    f_mid = fx.render_transition(live, bg, mask_3d, 0.45, appearing=False)
    assert abs(int(f_mid[10, 10, 0]) - 128) <= 2

    # Render full sequence & check speed
    t0 = time.perf_counter()
    frames = [fx.render_transition(live, bg, mask_3d, float(p), appearing=False) for p in np.linspace(0.0, 1.0, 12)]
    avg_ms = ((time.perf_counter() - t0) / len(frames)) * 1000.0
    assert avg_ms < 25.0, f"3D dust devil too slow: {avg_ms:.1f} ms/frame"

    # End of vanish matches clean empty room (only tiny sensor grain)
    diff_end = np.mean(np.abs(frames[-1].astype(np.float32) - bg.astype(np.float32)))
    assert diff_end < 3.0

    # Reverse reappear brings subject back cleanly
    re_start = fx.render_transition(live, bg, mask_3d, 0.0, appearing=True)
    re_end = fx.render_transition(live, bg, mask_3d, 1.0, appearing=True)
    assert np.mean(np.abs(re_start.astype(np.float32) - bg.astype(np.float32))) < 3.5
    assert np.mean(np.abs(re_end.astype(np.float32) - bg.astype(np.float32))) > 10.0

    # Adversarial inputs: NaN progress, huge/NaN SubjectBounds, odd dims, mask=None (P0-8)
    fx_odd = DustDevilEffect(width=641, height=361)
    fx_odd.start(sanitize_bounds(SubjectBounds(float("nan"), -5.0, 1e9, 1e4)))
    odd_bg = rng.integers(50, 150, size=(361, 641, 3), dtype=np.uint8)
    out_nan = fx_odd.render_transition(odd_bg, odd_bg, None, float("nan"), appearing=False)
    assert out_nan.shape == (361, 641, 3) and out_nan.dtype == np.uint8
