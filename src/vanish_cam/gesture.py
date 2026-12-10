"""Multi-gesture vanish detector (🙏 Namaste, ✌️ Peace Sign, 👋 Wave Goodbye).

Uses Apple Vision ANE (macOS) or MediaPipe Hands + Pose 21/33-point landmarks.
All geometry is aspect-ratio corrected and guarded against NaN/Inf/degenerate inputs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

VALID_GESTURE_MODES: tuple[str, ...] = ("namaste", "peace", "wave")


@dataclass(frozen=True)
class Point2D:
    x: float
    y: float
    visibility: float = 1.0


@dataclass
class GestureUpdate:
    detected: bool
    triggered: bool
    progress: float  # 0.0 .. 1.0 active hold progress toward trigger
    hands_count: int
    source: str = "none"  # "none" | "hands" | "pose" | "both"


def _is_finite_pt(p: Point2D) -> bool:
    return math.isfinite(p.x) and math.isfinite(p.y) and math.isfinite(p.visibility)


def _dist(a: Point2D, b: Point2D, aspect_ratio: float = 16.0 / 9.0) -> float:
    return math.hypot((a.x - b.x) * aspect_ratio, a.y - b.y)


def _face_reference(
    pose_landmarks: Sequence[Point2D] | None, aspect_ratio: float
) -> tuple[float, float, float, float] | None:
    """Return (nose_y, mouth_y, shoulder_w, sh_center_x) if pose torso+face is valid."""
    if pose_landmarks is None or len(pose_landmarks) < 13:
        return None
    nose, l_sh, r_sh = pose_landmarks[0], pose_landmarks[11], pose_landmarks[12]
    if not (_is_finite_pt(nose) and _is_finite_pt(l_sh) and _is_finite_pt(r_sh)):
        return None
    if l_sh.visibility < 0.40 or r_sh.visibility < 0.40:
        return None
    sh_w = _dist(l_sh, r_sh, aspect_ratio)
    if not math.isfinite(sh_w) or sh_w < 0.12:
        return None

    m_l, m_r = pose_landmarks[9], pose_landmarks[10]
    if (
        _is_finite_pt(m_l)
        and _is_finite_pt(m_r)
        and m_l.visibility >= 0.35
        and m_r.visibility >= 0.35
    ):
        mouth_y = 0.5 * (m_l.y + m_r.y)
    else:
        mouth_y = nose.y + 0.10 * sh_w

    sh_cx = 0.5 * (l_sh.x + r_sh.x)
    return nose.y, mouth_y, sh_w, sh_cx


def _hand_metrics(
    landmarks: Sequence[Point2D], aspect_ratio: float
) -> dict[str, float | Point2D | bool] | None:
    if len(landmarks) < 21:
        return None
    wrist = landmarks[0]
    thumb_tip = landmarks[4]
    index_mcp = landmarks[5]
    index_tip = landmarks[8]
    middle_mcp = landmarks[9]
    middle_tip = landmarks[12]
    ring_tip = landmarks[16]
    pinky_mcp = landmarks[17]
    pinky_tip = landmarks[20]

    key_pts = (
        wrist,
        thumb_tip,
        index_mcp,
        index_tip,
        middle_mcp,
        middle_tip,
        ring_tip,
        pinky_mcp,
        pinky_tip,
    )
    if not all(_is_finite_pt(p) for p in key_pts):
        return None

    # Apple Vision reports visibility=0.0 for occluded/off-frame joints (MediaPipe defaults to 1.0).
    # Require crisp fingertips + middle knuckle so occluded back-hand wrists (angled/half Namaste)
    # still produce clean geometry without letting garbage 0-confidence joints pass!
    if middle_tip.visibility < 0.10 or middle_mcp.visibility < 0.10 or index_tip.visibility < 0.10:
        return None

    wrist_occluded = wrist.visibility < 0.08
    if wrist_occluded:
        # Extrapolate anatomical 1:1 palm vector below middle MCP
        wrist = Point2D(
            middle_mcp.x + (middle_mcp.x - middle_tip.x),
            middle_mcp.y + (middle_mcp.y - middle_tip.y),
            0.15,
        )

    idx_mcp_valid = index_mcp.visibility >= 0.08
    pnk_mcp_valid = pinky_mcp.visibility >= 0.08
    eff_index_mcp = index_mcp if idx_mcp_valid else middle_mcp
    eff_pinky_mcp = pinky_mcp if pnk_mcp_valid else middle_mcp
    has_thumb = thumb_tip.visibility >= 0.08
    thumb_conf = thumb_tip.visibility

    knuckle = Point2D(
        (eff_index_mcp.x + middle_mcp.x + eff_pinky_mcp.x) / 3.0,
        (eff_index_mcp.y + middle_mcp.y + eff_pinky_mcp.y) / 3.0,
    )
    palm = Point2D(
        (wrist.x + eff_index_mcp.x + middle_mcp.x + eff_pinky_mcp.x) * 0.25,
        (wrist.y + eff_index_mcp.y + middle_mcp.y + eff_pinky_mcp.y) * 0.25,
    )

    scale = _dist(wrist, middle_tip, aspect_ratio)
    finger_span = _dist(middle_mcp, middle_tip, aspect_ratio)
    if not math.isfinite(scale) or scale < 0.042 or finger_span < 0.016:
        return None

    # Guard against collapsed/occluded zero-length MCP segments
    mid_mcp_dist = _dist(wrist, middle_mcp, aspect_ratio)
    idx_mcp_dist = _dist(wrist, eff_index_mcp, aspect_ratio)
    if mid_mcp_dist < 0.16 * scale or idx_mcp_dist < 0.16 * scale:
        return None

    bottom_clipped = wrist_occluded or (wrist.y >= 0.85)

    # Upward unit projection in aspect-corrected space (y decreases upward)
    up_ratio = (wrist.y - middle_tip.y) / scale
    finger_up_ratio = (middle_mcp.y - middle_tip.y) / max(finger_span, 1e-5)
    index_dist = _dist(wrist, index_tip, aspect_ratio)
    index_up_ratio = (wrist.y - index_tip.y) / max(index_dist, 1e-5)

    mid_ext = scale / mid_mcp_dist
    idx_ext = index_dist / idx_mcp_dist
    # Projected palm width ratio: edge-on pressed Namaste palms are narrow (~0.03-0.19);
    # flat palms facing camera/face (covering mouth/cheeks) are wide (~0.24-0.48).
    if idx_mcp_valid and pnk_mcp_valid:
        palm_width_ratio = _dist(eff_index_mcp, eff_pinky_mcp, aspect_ratio) / scale
    elif pnk_mcp_valid:
        palm_width_ratio = (_dist(middle_mcp, eff_pinky_mcp, aspect_ratio) * 1.8) / scale
    elif idx_mcp_valid:
        palm_width_ratio = (_dist(eff_index_mcp, middle_mcp, aspect_ratio) * 1.8) / scale
    else:
        palm_width_ratio = 0.12

    return {
        "wrist": wrist,
        "palm": palm,
        "knuckle": knuckle,
        "thumb_tip": thumb_tip,
        "has_thumb": has_thumb,
        "thumb_conf": thumb_conf,
        "index_tip": index_tip,
        "middle_tip": middle_tip,
        "pinky_tip": pinky_tip,
        "scale": scale,
        "up_ratio": up_ratio,
        "finger_up_ratio": finger_up_ratio,
        "index_up_ratio": index_up_ratio,
        "mid_ext": mid_ext,
        "idx_ext": idx_ext,
        "palm_width_ratio": palm_width_ratio,
        "bottom_clipped": bottom_clipped,
    }


def _mean_landmark_distance(
    a: Sequence[Point2D], b: Sequence[Point2D], aspect_ratio: float
) -> float:
    idxs = (0, 5, 8, 9, 12, 17)
    total = sum(_dist(a[i], b[i], aspect_ratio) for i in idxs)
    return total / len(idxs)


def _has_opposite_hand_pair(
    hand_landmarks: Sequence[Sequence[Point2D]],
    handedness: Sequence[str] | None,
    aspect_ratio: float,
) -> bool:
    """Return True when HandLandmarker resolved both Left and Right hands separately."""
    if len(hand_landmarks) < 2:
        return False
    labels: set[str] = set()
    valid_count = 0
    for idx, hand in enumerate(hand_landmarks):
        if _hand_metrics(hand, aspect_ratio) is None:
            continue
        valid_count += 1
        if handedness is not None and idx < len(handedness) and handedness[idx]:
            labels.add(handedness[idx].lower())
    if "left" in labels and "right" in labels:
        return True
    # Even without labels, 2 distinct well-separated valid hands count as a resolved pair
    return valid_count >= 2 and not labels


def _has_edge_on_namaste_hand(
    hand_landmarks: Sequence[Sequence[Point2D]],
    pose_landmarks: Sequence[Point2D] | None,
    aspect_ratio: float,
) -> bool:
    """Detect a single crisp upright edge-on merged palm (classic pressed-palm Namaste)."""
    if len(hand_landmarks) != 1:
        return False
    m = _hand_metrics(hand_landmarks[0], aspect_ratio)
    if m is None:
        return False
    clipped = bool(m["bottom_clipped"])
    up_v = max(float(m["up_ratio"]), float(m["finger_up_ratio"]) if clipped else -1.0)
    if up_v < 0.72:
        return False
    if not (1.30 <= float(m["mid_ext"]) <= 3.6):
        return False
    # Pressed edge-on palms have very narrow projected palm width
    if float(m["palm_width_ratio"]) > 0.21:
        return False

    face = _face_reference(pose_landmarks, aspect_ratio)
    if face is not None:
        nose_y, _mouth_y, sh_w, sh_cx = face
        eff_sw = min(sh_w, 0.58)
        tip: Point2D = m["middle_tip"]  # type: ignore[assignment]
        palm: Point2D = m["palm"]  # type: ignore[assignment]
        # Must sit below upper face (not rubbing forehead/eyes) and centered in front of torso
        if palm.y < nose_y + 0.04 * eff_sw or tip.y < nose_y - 0.06 * eff_sw:
            return False
        if abs(palm.x - sh_cx) * aspect_ratio > 0.58 * sh_w:
            return False
    return True


def _has_flat_palm_near_face(
    hand_landmarks: Sequence[Sequence[Point2D]],
    pose_landmarks: Sequence[Point2D] | None,
    aspect_ratio: float,
) -> bool:
    """Return True when a detected hand shows a wide flat palm pressed against mouth/face."""
    if not hand_landmarks:
        return False
    face = _face_reference(pose_landmarks, aspect_ratio)
    if face is None:
        return False
    _nose_y, mouth_y, sh_w, _sh_cx = face
    eff_sw = min(sh_w, 0.58)
    for hand in hand_landmarks:
        m = _hand_metrics(hand, aspect_ratio)
        if m is None:
            continue
        tip: Point2D = m["middle_tip"]  # type: ignore[assignment]
        if float(m["palm_width_ratio"]) > 0.24 and tip.y < mouth_y + 0.10 * eff_sw:
            return True
    return False


def is_namaste_pose(
    hand_landmarks: Sequence[Sequence[Point2D]],
    handedness: Sequence[str] | None = None,
    aspect_ratio: float = 16.0 / 9.0,
    pose_landmarks: Sequence[Point2D] | None = None,
) -> bool:
    """Return True when any compatible pair of hands forms a Namaste pose.

    Supports both full hands and bottom-clipped half hands, corrects for 16:9 aspect
    anisotropy, checks opposite handedness & thumb alignment, and rejects hands-on-face
    / hands-covering-mouth, duplicate detections, or wide gesturing pairs.
    """
    if len(hand_landmarks) < 2 or not math.isfinite(aspect_ratio) or aspect_ratio <= 0.1:
        return False

    parsed: list[tuple[int, dict[str, float | Point2D | bool], str | None]] = []
    for idx, hand in enumerate(hand_landmarks):
        m = _hand_metrics(hand, aspect_ratio)
        if m is None:
            continue
        label = handedness[idx].lower() if (handedness is not None and idx < len(handedness)) else None
        parsed.append((idx, m, label))

    if not parsed:
        return False

    face = _face_reference(pose_landmarks, aspect_ratio)

    for i in range(len(parsed)):
        idx_a, a, label_a = parsed[i]
        for j in range(i + 1, len(parsed)):
            idx_b, b, label_b = parsed[j]

            # Require opposite handedness when MediaPipe provides both labels
            if label_a and label_b and label_a == label_b:
                continue

            sa = float(a["scale"])
            sb = float(b["scale"])
            if max(sa, sb) / max(min(sa, sb), 1e-5) > 1.75:
                continue
            avg_scale = 0.5 * (sa + sb)

            # Reject near-identical double-detections of the same single hand
            if not (label_a and label_b):
                if _mean_landmark_distance(hand_landmarks[idx_a], hand_landmarks[idx_b], aspect_ratio) < 0.025 * avg_scale:
                    continue

            clipped = bool(a["bottom_clipped"]) or bool(b["bottom_clipped"])

            # 1. Both hands pointing upward (allow natural forward bow & bottom-clipped wrists)
            up_a = max(float(a["up_ratio"]), float(a["finger_up_ratio"]) if clipped else -1.0)
            up_b = max(float(b["up_ratio"]), float(b["finger_up_ratio"]) if clipped else -1.0)
            if up_a < 0.40 or up_b < 0.40:
                continue
            if not clipped and (float(a["index_up_ratio"]) < 0.34 or float(b["index_up_ratio"]) < 0.34):
                continue

            # 2. Fingers extended rather than closed fists or collapsed predictions
            if not (1.18 <= float(a["mid_ext"]) <= 3.8 and 1.18 <= float(b["mid_ext"]) <= 3.8):
                continue
            if not (1.12 <= float(a["idx_ext"]) <= 3.8 and 1.12 <= float(b["idx_ext"]) <= 3.8):
                continue

            # 3. Palms, knuckles, fingertips, AND thumbs pressed together!
            # Checking thumb_tip_dist is crucial: covering mouth/cheeks flat spreads thumbs apart
            # toward opposite cheeks (~0.62-0.80 * scale), whereas Namaste presses thumbs together!
            palm_dist = _dist(a["palm"], b["palm"], aspect_ratio)  # type: ignore[arg-type]
            knuckle_dist = _dist(a["knuckle"], b["knuckle"], aspect_ratio)  # type: ignore[arg-type]
            wrist_dist = _dist(a["wrist"], b["wrist"], aspect_ratio)  # type: ignore[arg-type]
            both_thumbs = bool(a["has_thumb"]) and bool(b["has_thumb"])
            both_thumbs_confident = (
                both_thumbs
                and float(a["thumb_conf"]) >= 0.30
                and float(b["thumb_conf"]) >= 0.30
            )
            thumb_dist = (
                _dist(a["thumb_tip"], b["thumb_tip"], aspect_ratio)  # type: ignore[arg-type]
                if both_thumbs
                else 0.0
            )
            tip_dist = min(
                _dist(a["middle_tip"], b["middle_tip"], aspect_ratio),  # type: ignore[arg-type]
                _dist(a["index_tip"], b["index_tip"], aspect_ratio),  # type: ignore[arg-type]
            )
            max_pw = max(float(a["palm_width_ratio"]), float(b["palm_width_ratio"]))

            if min(palm_dist, knuckle_dist) > 0.84 * avg_scale:
                continue
            if not clipped and wrist_dist > 0.96 * avg_scale:
                continue
            if tip_dist > 0.65 * avg_scale:
                continue
            # Tight thumb check (allow slack ONLY when both palms are unmistakably edge-on
            # with touching fingertips and the rear thumb is low-confidence/occluded behind the front hand)
            edge_on_touching = (max_pw <= 0.16) and (tip_dist <= 0.22 * avg_scale) and (palm_dist <= 0.45 * avg_scale)
            if both_thumbs and (both_thumbs_confident or not edge_on_touching) and thumb_dist > 0.50 * avg_scale:
                continue

            # 4. Vertical prayer symmetry
            tip_dy = abs(a["middle_tip"].y - b["middle_tip"].y)  # type: ignore[union-attr]
            wrist_dy = abs(a["wrist"].y - b["wrist"].y)  # type: ignore[union-attr]
            if tip_dy > 0.46 * avg_scale:
                continue
            if not clipped and wrist_dy > 0.46 * avg_scale:
                continue

            # 5. Edge-on palm check + Face-zone exclusion:
            # Flat palms facing camera (covering mouth/face) have wide projected palm_width_ratio (>0.22)
            # and spread thumbs (>0.34*scale), whereas pressed Namaste palms are edge-on (~0.03-0.18).
            if max_pw > 0.23 and both_thumbs and thumb_dist > 0.34 * avg_scale:
                continue

            if face is not None:
                nose_y, mouth_y, sh_w, _sh_cx = face
                eff_sw = min(sh_w, 0.58)
                avg_tip_y = 0.5 * (a["middle_tip"].y + b["middle_tip"].y)  # type: ignore[union-attr]
                avg_palm_y = 0.5 * (a["palm"].y + b["palm"].y)  # type: ignore[union-attr]
                # Reject hands covering eyes/upper face
                if avg_palm_y < nose_y + 0.04 * eff_sw or avg_tip_y < nose_y - 0.08 * eff_sw:
                    continue
                # Reject flat palms pressed over mouth/nose
                if max_pw > 0.21 and avg_tip_y < mouth_y + 0.08 * eff_sw:
                    continue

            return True

    # 3/4-angled Namaste fallback: ONLY when an opposite-chirality rear hand is genuinely occluded
    # behind a crisp upright edge-on front hand (so _hand_metrics could not parse the rear palm/knuckles,
    # leaving only its fingertips touching the front hand's fingertips). NEVER override a fully parsed
    # pair that was already rejected above (e.g., flat hands covering mouth)!
    parsed_indices = {idx for idx, _, _ in parsed}
    for idx_f, front, label_f in parsed:
        f_scale = float(front["scale"])
        f_up = max(
            float(front["up_ratio"]),
            float(front["finger_up_ratio"]) if bool(front["bottom_clipped"]) else -1.0,
        )
        if f_up < 0.72 or float(front["palm_width_ratio"]) > 0.18 or not (1.30 <= float(front["mid_ext"]) <= 3.6):
            continue
        if face is not None:
            nose_y, _mouth_y, sh_w, _sh_cx = face
            eff_sw = min(sh_w, 0.58)
            f_palm: Point2D = front["palm"]  # type: ignore[assignment]
            f_tip: Point2D = front["middle_tip"]  # type: ignore[assignment]
            if f_palm.y < nose_y + 0.04 * eff_sw or f_tip.y < nose_y - 0.08 * eff_sw:
                continue
        for idx_r, rear in enumerate(hand_landmarks):
            if idx_r == idx_f or idx_r in parsed_indices or len(rear) < 21:
                continue
            label_r = handedness[idx_r].lower() if (handedness is not None and idx_r < len(handedness)) else None
            if not (label_f and label_r and label_f != label_r):
                continue
            r_itip, r_mtip = rear[8], rear[12]
            if not (_is_finite_pt(r_itip) and _is_finite_pt(r_mtip)):
                continue
            if r_itip.visibility < 0.25 or r_mtip.visibility < 0.25:
                continue
            d_tip = min(
                _dist(front["middle_tip"], r_mtip, aspect_ratio),  # type: ignore[arg-type]
                _dist(front["index_tip"], r_itip, aspect_ratio),  # type: ignore[arg-type]
            )
            if d_tip <= 0.22 * f_scale:
                return True

    return False


def is_namaste_from_body_pose(
    pose_landmarks: Sequence[Point2D] | None,
    aspect_ratio: float = 16.0 / 9.0,
    edge_on_hand_hint: bool = False,
) -> bool:
    """Detect Namaste from MediaPipe 33-point PoseLandmarker.

    Catches tightly pressed edge-on palms (where HandLandmarker merges both hands
    into one) and lower-chest half-hands near the bottom of a laptop webcam frame,
    while rejecting hands resting on cheeks, jaw, mouth, or forehead.
    """
    if pose_landmarks is None or len(pose_landmarks) < 23:
        return False
    if not math.isfinite(aspect_ratio) or aspect_ratio <= 0.1:
        return False

    face = _face_reference(pose_landmarks, aspect_ratio)
    if face is None:
        return False
    nose_y, mouth_y, shoulder_w, _sh_cx = face

    l_sh, r_sh = pose_landmarks[11], pose_landmarks[12]
    l_el, r_el = pose_landmarks[13], pose_landmarks[14]
    l_wr, r_wr = pose_landmarks[15], pose_landmarks[16]
    l_idx, r_idx = pose_landmarks[19], pose_landmarks[20]
    l_th, r_th = pose_landmarks[21], pose_landmarks[22]

    required = (l_wr, r_wr, l_idx, r_idx)
    if not all(_is_finite_pt(p) for p in required):
        return False

    if min(l_wr.visibility, r_wr.visibility) < 0.30 and min(l_idx.visibility, r_idx.visibility) < 0.30:
        return False

    # Check both hands came tightly together
    idx_dist = _dist(l_idx, r_idx, aspect_ratio)
    wr_dist = _dist(l_wr, r_wr, aspect_ratio)
    th_dist = _dist(l_th, r_th, aspect_ratio) if (_is_finite_pt(l_th) and _is_finite_pt(r_th)) else idx_dist
    min_hand_dist = min(idx_dist, th_dist)

    avg_wr_y = 0.5 * (l_wr.y + r_wr.y)
    avg_idx_y = 0.5 * (l_idx.y + r_idx.y)
    bottom_clipped = avg_wr_y >= 0.88

    if bottom_clipped:
        # Half-hand Namaste near bottom border: tighter when Pose-only, slight slack when
        # HandLandmarker already verified a crisp upright edge-on merged palm in frame!
        max_finger_d = (0.40 if edge_on_hand_hint else 0.30) * shoulder_w
        if min_hand_dist > max_finger_d:
            return False
        if wr_dist > 0.98 * shoulder_w:
            return False
        if avg_idx_y > 0.99:
            return False
    else:
        max_finger_d = (0.36 if edge_on_hand_hint else 0.30) * shoulder_w
        if min_hand_dist > max_finger_d:
            return False
        if wr_dist > 0.56 * shoulder_w:
            return False

    # Hands centered in front of torso/chest (between shoulders horizontally)
    hands_x = 0.25 * (l_wr.x + r_wr.x + l_idx.x + r_idx.x)
    hands_y = 0.25 * (l_wr.y + r_wr.y + l_idx.y + r_idx.y)
    sh_min_x = min(l_sh.x, r_sh.x)
    sh_max_x = max(l_sh.x, r_sh.x)
    sh_span_x = max(0.08, sh_max_x - sh_min_x)
    if hands_x < sh_min_x - 0.14 * sh_span_x or hands_x > sh_max_x + 0.14 * sh_span_x:
        return False

    # Strict face exclusion (clamped eff_sw so close-up laptop webcams with huge shoulder_w
    # don't push the valid chest/chin Namaste zone below the bottom edge of the frame!)
    eff_sw = min(shoulder_w, 0.58)
    if avg_idx_y < mouth_y + 0.12 * eff_sw:
        return False
    if avg_wr_y < mouth_y + 0.34 * eff_sw:
        return False
    if hands_y < nose_y + 0.18 * eff_sw:
        return False

    # Vertical lower bound: raised above desk/lap
    sh_y = 0.5 * (l_sh.y + r_sh.y)
    max_hands_y = sh_y + (0.72 if bottom_clipped else 0.60) * shoulder_w
    if hands_y > max_hands_y:
        return False

    # Fingers must point upward/forward (index tips at or above wrists, not hanging down)
    if avg_idx_y > avg_wr_y + 0.06 * shoulder_w:
        return False

    # Wrists vertically aligned
    if abs(l_wr.y - r_wr.y) > 0.24 * shoulder_w:
        return False

    # If elbows are clearly visible inside frame, elbows sit at/below wrists (forearms angled up)
    if not bottom_clipped and _is_finite_pt(l_el) and _is_finite_pt(r_el) and min(l_el.visibility, r_el.visibility) >= 0.45:
        avg_el_y = 0.5 * (l_el.y + r_el.y)
        if avg_el_y < avg_wr_y - 0.08 * shoulder_w:
            return False

    return True


def _vec_cos(
    a: Point2D, b: Point2D, c: Point2D, aspect_ratio: float = 16.0 / 9.0
) -> float:
    """Cosine of angle between (a->b) and (b->c) in aspect-corrected 2D space."""
    v1x, v1y = (b.x - a.x) * aspect_ratio, b.y - a.y
    v2x, v2y = (c.x - b.x) * aspect_ratio, c.y - b.y
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-5 or n2 < 1e-5:
        return -1.0
    return (v1x * v2x + v1y * v2y) / (n1 * n2)


def is_peace_pose(
    hand_landmarks: Sequence[Sequence[Point2D]],
    aspect_ratio: float = 16.0 / 9.0,
    pose_landmarks: Sequence[Point2D] | None = None,
) -> bool:
    """Return True when any hand holds a crisp upright ✌️ Peace sign ("peace out").

    Requires index + middle straight, upright, and separated in a V-shape while ring,
    pinky, and thumb stay curled/tucked — rejecting pointing, 3-finger counts, open
    palms, rock-on, closed fists, and tiny distant bystanders.
    """
    if not hand_landmarks or not math.isfinite(aspect_ratio) or aspect_ratio <= 0.1:
        return False

    face = _face_reference(pose_landmarks, aspect_ratio)
    min_scale = 0.065
    if face is not None:
        _ny, _my, sh_w, _scx = face
        min_scale = max(min_scale, 0.16 * min(sh_w, 0.58))

    for hand in hand_landmarks:
        if len(hand) < 21:
            continue
        wrist = hand[0]
        thumb_tip = hand[4]
        idx_mcp, idx_pip, idx_tip = hand[5], hand[6], hand[8]
        mid_mcp, mid_pip, mid_tip = hand[9], hand[10], hand[12]
        rng_mcp, rng_pip, rng_tip = hand[13], hand[14], hand[16]
        pnk_mcp, pnk_pip, pnk_tip = hand[17], hand[18], hand[20]

        core_pts = (wrist, idx_mcp, idx_pip, idx_tip, mid_mcp, mid_pip, mid_tip, rng_mcp, rng_pip, pnk_mcp, pnk_pip)
        if not all(_is_finite_pt(p) for p in core_pts):
            continue
        if any(p.visibility < 0.20 for p in (wrist, idx_mcp, idx_pip, idx_tip, mid_mcp, mid_pip, mid_tip)):
            continue
        if any(p.visibility < 0.12 for p in (rng_mcp, rng_pip, pnk_mcp, pnk_pip)):
            continue

        scale = _dist(wrist, mid_tip, aspect_ratio)
        if not math.isfinite(scale) or scale < min_scale:
            continue

        idx_mcp_d = _dist(wrist, idx_mcp, aspect_ratio)
        mid_mcp_d = _dist(wrist, mid_mcp, aspect_ratio)
        if idx_mcp_d < 0.16 * scale or mid_mcp_d < 0.18 * scale:
            continue
        palm_len = 0.5 * (idx_mcp_d + mid_mcp_d)

        # 1. Upright orientation (allows ~+-45 deg casual tilt)
        idx_len = _dist(idx_mcp, idx_tip, aspect_ratio)
        mid_len = _dist(mid_mcp, mid_tip, aspect_ratio)
        if idx_len < 0.025 or mid_len < 0.025:
            continue
        if (idx_mcp.y - idx_tip.y) / idx_len < 0.60 or (mid_mcp.y - mid_tip.y) / mid_len < 0.60:
            continue
        if (wrist.y - mid_mcp.y) / mid_mcp_d < 0.42:
            continue

        # 2. Index & middle straight, extended, similar length, and forming a clear V
        idx_tip_d = _dist(wrist, idx_tip, aspect_ratio)
        mid_tip_d = _dist(wrist, mid_tip, aspect_ratio)
        idx_pip_d = _dist(wrist, idx_pip, aspect_ratio)
        mid_pip_d = _dist(wrist, mid_pip, aspect_ratio)
        if idx_tip_d / idx_mcp_d < 1.52 or mid_tip_d / mid_mcp_d < 1.55:
            continue
        if idx_tip_d < idx_pip_d * 1.16 or mid_tip_d < mid_pip_d * 1.16:
            continue
        if _vec_cos(idx_mcp, idx_pip, idx_tip, aspect_ratio) < 0.72:
            continue
        if _vec_cos(mid_mcp, mid_pip, mid_tip, aspect_ratio) < 0.72:
            continue
        if not (0.66 <= idx_len / mid_len <= 1.34):
            continue

        v_gap = _dist(idx_tip, mid_tip, aspect_ratio)
        mcp_gap = _dist(idx_mcp, mid_mcp, aspect_ratio)
        if v_gap < max(0.20 * palm_len, 1.12 * mcp_gap) or v_gap > 1.40 * palm_len:
            continue

        # 3. Ring & pinky strictly curled (handles Apple Vision occluded tucked tips safely)
        ref_pip_y = min(idx_pip.y, mid_pip.y)
        curled_ok = True
        max_curled_d = 0.0
        for mcp, pip, tip in ((rng_mcp, rng_pip, rng_tip), (pnk_mcp, pnk_pip, pnk_tip)):
            mcp_d = max(_dist(wrist, mcp, aspect_ratio), 1e-5)
            pip_d = _dist(wrist, pip, aspect_ratio)
            if not _is_finite_pt(tip) or tip.visibility < 0.12:
                # Occluded tucked fingertip behind curled knuckle
                if pip_d > 1.45 * mcp_d or pip.y < ref_pip_y - 0.04 * palm_len:
                    curled_ok = False
                    break
            else:
                tip_d = _dist(wrist, tip, aspect_ratio)
                max_curled_d = max(max_curled_d, tip_d)
                if tip_d / mcp_d > 1.28 or tip_d > pip_d * 1.08 or tip.y < ref_pip_y - 0.05 * palm_len:
                    curled_ok = False
                    break
        if not curled_ok:
            continue
        if max_curled_d > 0.0 and min(idx_tip_d, mid_tip_d) < 1.30 * max_curled_d:
            continue

        # 4. Thumb tucked (kills 3-finger count, L-shape, and open 5-finger palm)
        if _is_finite_pt(thumb_tip) and thumb_tip.visibility >= 0.12:
            palm_c = Point2D(
                (wrist.x + idx_mcp.x + mid_mcp.x + pnk_mcp.x) * 0.25,
                (wrist.y + idx_mcp.y + mid_mcp.y + pnk_mcp.y) * 0.25,
            )
            if thumb_tip.y < ref_pip_y - 0.02 * palm_len or _dist(thumb_tip, palm_c, aspect_ratio) > 0.98 * palm_len:
                continue

        return True

    return False


def _open_palm_candidates(
    hand_landmarks: Sequence[Sequence[Point2D]],
    aspect_ratio: float = 16.0 / 9.0,
) -> list[tuple[float, float, float]]:
    """Return list of (tip_centroid_x_ar, tip_centroid_y, scale) for upright open palms."""
    out: list[tuple[float, float, float]] = []
    if not hand_landmarks or not math.isfinite(aspect_ratio) or aspect_ratio <= 0.1:
        return out

    for hand in hand_landmarks:
        if len(hand) < 21:
            continue
        wrist = hand[0]
        fingers = (
            (hand[5], hand[6], hand[8]),
            (hand[9], hand[10], hand[12]),
            (hand[13], hand[14], hand[16]),
            (hand[17], hand[18], hand[20]),
        )
        if not _is_finite_pt(wrist) or wrist.visibility < 0.12:
            continue
        if any(not _is_finite_pt(p) or p.visibility < 0.12 for f in fingers for p in f):
            continue

        mid_mcp, _mid_pip, mid_tip = fingers[1]
        scale = _dist(wrist, mid_tip, aspect_ratio)
        if not math.isfinite(scale) or scale < 0.095:
            continue
        mid_mcp_d = _dist(wrist, mid_mcp, aspect_ratio)
        if mid_mcp_d < 0.16 * scale:
            continue

        # Upright open hand raised clearly above desk (rejects casual talking gestures)
        if (wrist.y - mid_tip.y) / scale < 0.58:
            continue
        if (wrist.y - mid_mcp.y) / mid_mcp_d < 0.45:
            continue

        # Wide palm facing camera (rejects edge-on karate chop / Namaste)
        palm_w = _dist(hand[5], hand[17], aspect_ratio) / scale
        if palm_w < 0.20:
            continue

        # All 4 fingers clearly extended (rejects closed fist and peace sign)
        all_ext = True
        for mcp, pip, tip in fingers:
            mcp_d = max(_dist(wrist, mcp, aspect_ratio), 1e-5)
            pip_d = _dist(wrist, pip, aspect_ratio)
            tip_d = _dist(wrist, tip, aspect_ratio)
            if tip_d / mcp_d < 1.42 or tip_d < pip_d * 1.12:
                all_ext = False
                break
        if not all_ext:
            continue

        cx = 0.25 * sum(f[2].x for f in fingers) * aspect_ratio
        cy = 0.25 * sum(f[2].y for f in fingers)
        if cy > 0.78:
            continue
        out.append((cx, cy, scale))

    return out


def is_open_palm_hand(
    hand_landmarks: Sequence[Sequence[Point2D]],
    aspect_ratio: float = 16.0 / 9.0,
) -> bool:
    """Return True if any hand is an upright open 4-finger palm facing the camera."""
    return len(_open_palm_candidates(hand_landmarks, aspect_ratio)) > 0


class _WaveTracker:
    """Hysteresis peak/trough horizontal oscillation tracker for 👋 Wave Goodbye."""

    def __init__(self, window_seconds: float = 1.05, grace_seconds: float = 0.28) -> None:
        self.window_seconds = window_seconds
        self.grace_seconds = grace_seconds
        self.reset()

    def reset(self) -> None:
        self._last_x: float | None = None
        self._last_y: float | None = None
        self._last_t: float = -1e9
        self._anchor_x: float | None = None
        self._anchor_y: float | None = None
        self._anchor_t: float = -1e9
        self._extreme_x: float | None = None
        self._extreme_y: float | None = None
        self._extreme_t: float = -1e9
        self._direction: int = 0  # -1 left, +1 right, 0 undecided
        self._reversals: list[float] = []

    def update(
        self,
        candidates: list[tuple[float, float, float]],
        now: float,
        aspect_ratio: float,
    ) -> tuple[bool, bool, float]:
        """Return (palm_visible, triggered, progress 0..1)."""
        if self._last_t > -1e8 and (now < self._last_t or (now - self._last_t) > self.grace_seconds):
            self.reset()

        if not candidates:
            if self._last_t > -1e8 and (now - self._last_t) <= self.grace_seconds:
                self._reversals = [t for t in self._reversals if (now - t) <= self.window_seconds]
                prog = 0.60 if len(self._reversals) >= 1 else (0.25 if self._direction != 0 else 0.0)
                return False, False, prog
            self.reset()
            return False, False, 0.0

        # Pick continuous hand closest to previous tracked position (prevents 2-hand swap fakes)
        chosen: tuple[float, float, float] | None = None
        if self._last_x is not None and self._last_y is not None:
            best_d = 1e9
            for c in candidates:
                d = math.hypot(c[0] - self._last_x, c[1] - self._last_y)
                if d < best_d:
                    best_d = d
                    chosen = c
            if chosen is None or best_d > max(0.65, 2.8 * chosen[2]):
                # Teleported / switched hands -> reset smoothly onto largest palm
                self.reset()
                chosen = max(candidates, key=lambda c: c[2])
        else:
            chosen = max(candidates, key=lambda c: c[2])

        cx, cy, scale = chosen
        min_swing = max(0.11, 0.52 * scale)
        min_speed = 0.42  # aspect-units/sec (rejects slow body lean and casual talking gestures)

        if self._anchor_x is None:
            self._anchor_x = cx
            self._anchor_y = cy
            self._anchor_t = now
            self._extreme_x = cx
            self._extreme_y = cy
            self._extreme_t = now
            self._last_x = cx
            self._last_y = cy
            self._last_t = now
            return True, False, 0.0

        self._reversals = [t for t in self._reversals if (now - t) <= self.window_seconds]

        if self._direction == 0:
            dx = cx - self._anchor_x
            dy = cy - (self._anchor_y if self._anchor_y is not None else cy)
            dt = max(now - self._anchor_t, 1e-3)
            if abs(dx) >= min_swing:
                if abs(dx) / dt >= min_speed and abs(dx) >= 1.35 * abs(dy):
                    self._direction = 1 if dx > 0 else -1
                    self._extreme_x = cx
                    self._extreme_y = cy
                    self._extreme_t = now
                else:
                    # Too slow or predominantly vertical/diagonal talking motion -> re-anchor
                    self._anchor_x = cx
                    self._anchor_y = cy
                    self._anchor_t = now
        else:
            assert self._extreme_x is not None
            if (self._direction > 0 and cx > self._extreme_x) or (self._direction < 0 and cx < self._extreme_x):
                self._extreme_x = cx
                self._extreme_y = cy
                self._extreme_t = now
            else:
                back = (self._extreme_x - cx) if self._direction > 0 else (cx - self._extreme_x)
                dy_rev = abs(cy - (self._extreme_y if self._extreme_y is not None else cy))
                dt_rev = max(now - self._extreme_t, 1e-3)
                if back >= min_swing and (back / dt_rev) >= min_speed and back >= 1.35 * dy_rev:
                    self._direction = -self._direction
                    self._extreme_x = cx
                    self._extreme_y = cy
                    self._extreme_t = now
                    self._reversals.append(now)

        self._last_x = cx
        self._last_y = cy
        self._last_t = now

        if len(self._reversals) >= 2:
            self.reset()
            return True, True, 1.0

        prog = 0.60 if len(self._reversals) >= 1 else (0.25 if self._direction != 0 else 0.08)
        return True, False, prog


class NamasteTrigger:
    """Debounced multi-gesture trigger supporting 🙏 namaste, ✌️ peace, and 👋 wave."""

    def __init__(
        self,
        hold_seconds: float = 0.42,
        grace_seconds: float = 0.34,
        cooldown_seconds: float = 2.0,
        aspect_ratio: float = 16.0 / 9.0,
        gesture_mode: str = "namaste",
    ) -> None:
        self.hold_seconds = hold_seconds
        self.grace_seconds = grace_seconds
        self.cooldown_seconds = cooldown_seconds
        self.aspect_ratio = aspect_ratio
        self.gesture_mode = gesture_mode if gesture_mode in VALID_GESTURE_MODES else "namaste"
        self._active_dwell: float = 0.0
        self._last_update: float = -1e9
        self._last_seen: float = -1e9
        self._cooldown_until: float = -1e9
        self._wave = _WaveTracker(window_seconds=1.05, grace_seconds=min(max(grace_seconds, 0.24), 0.30))

    def set_mode(self, mode: str) -> str:
        if mode in VALID_GESTURE_MODES and mode != self.gesture_mode:
            self.gesture_mode = mode
            self.reset()
        return self.gesture_mode

    def reset(self) -> None:
        self._active_dwell = 0.0
        self._last_update = -1e9
        self._last_seen = -1e9
        self._wave.reset()

    def suppress(self, now: float, seconds: float | None = None) -> None:
        """Reset dwell/wave state and suppress triggers until now + seconds."""
        self.reset()
        if math.isfinite(now):
            dur = self.cooldown_seconds if seconds is None else max(0.0, float(seconds))
            self._cooldown_until = max(self._cooldown_until, now + dur)

    def update(
        self,
        hand_landmarks: Sequence[Sequence[Point2D]],
        now: float,
        *,
        handedness: Sequence[str] | None = None,
        pose_landmarks: Sequence[Point2D] | None = None,
    ) -> GestureUpdate:
        hands_count = len(hand_landmarks)
        if not math.isfinite(now):
            return GestureUpdate(False, False, 0.0, hands_count, "none")

        if self.gesture_mode == "wave":
            if now < self._cooldown_until:
                self._wave.reset()
                return GestureUpdate(False, False, 0.0, hands_count, "none")
            cands = _open_palm_candidates(hand_landmarks, self.aspect_ratio)
            det, trig, prog = self._wave.update(cands, now, self.aspect_ratio)
            if trig:
                self._cooldown_until = now + self.cooldown_seconds
                return GestureUpdate(True, True, 1.0, hands_count, "wave")
            return GestureUpdate(det, False, prog, hands_count, "wave" if det else "none")

        if self.gesture_mode == "peace":
            detected = is_peace_pose(
                hand_landmarks,
                aspect_ratio=self.aspect_ratio,
                pose_landmarks=pose_landmarks,
            )
            source = "peace" if detected else "none"
        else:
            hands_ok = is_namaste_pose(
                hand_landmarks,
                handedness=handedness,
                aspect_ratio=self.aspect_ratio,
                pose_landmarks=pose_landmarks,
            )
            resolved_two_hands = _has_opposite_hand_pair(hand_landmarks, handedness, self.aspect_ratio)
            flat_on_face = _has_flat_palm_near_face(hand_landmarks, pose_landmarks, self.aspect_ratio)
            if (resolved_two_hands and not hands_ok) or (flat_on_face and not hands_ok):
                pose_ok = False
            else:
                edge_hint = _has_edge_on_namaste_hand(hand_landmarks, pose_landmarks, self.aspect_ratio)
                pose_ok = is_namaste_from_body_pose(
                    pose_landmarks,
                    aspect_ratio=self.aspect_ratio,
                    edge_on_hand_hint=edge_hint,
                )
            detected = hands_ok or pose_ok
            source = "both" if (hands_ok and pose_ok) else ("hands" if hands_ok else ("pose" if pose_ok else "none"))

        if now < self._cooldown_until:
            self._active_dwell = 0.0
            self._last_update = now
            return GestureUpdate(detected, False, 0.0, hands_count, source)

        # Reset stale dwell if time jumped backward or exceeded grace window since last detection
        if self._last_seen > -1e8 and (now < self._last_seen or (now - self._last_seen) > self.grace_seconds):
            self._active_dwell = 0.0

        if detected:
            if self._last_seen > -1e8 and (now - self._last_seen) <= self.grace_seconds and now >= self._last_update:
                dt = min(now - self._last_update, 0.18)
                if dt > 0.0:
                    self._active_dwell += dt
            else:
                self._active_dwell = 0.0

            self._last_seen = now
            self._last_update = now
            progress = min(1.0, self._active_dwell / max(self.hold_seconds, 1e-3))
            if self._active_dwell >= self.hold_seconds:
                self._active_dwell = 0.0
                self._last_seen = -1e9
                self._cooldown_until = now + self.cooldown_seconds
                return GestureUpdate(True, True, 1.0, hands_count, source)
            return GestureUpdate(True, False, progress, hands_count, source)

        self._last_update = now
        if self._last_seen > -1e8 and (now - self._last_seen) <= self.grace_seconds:
            progress = min(1.0, self._active_dwell / max(self.hold_seconds, 1e-3))
            return GestureUpdate(False, False, progress, hands_count, "none")

        self._active_dwell = 0.0
        return GestureUpdate(False, False, 0.0, hands_count, "none")


GestureTrigger = NamasteTrigger
