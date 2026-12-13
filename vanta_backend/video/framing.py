"""VANTA 1.1.1 Adaptive Smart Framing — Scene Attention, Saliency & Border-Aware Composition.

Analyzes actual gameplay motion, static stream borders/widgets, HUD density, and horizontal action
spread so AI Director chooses the best composition for each specific scene:
  - fullscreen     : When action is centered (narrow horizontal spread) -> crisp full-height 9:16
  - adaptive_zoom  : Moderate zoom (1.28x-1.42x) inside vertical frame -> larger gameplay than 16:9
                     while keeping surrounding context and HUD readable
  - blur_backdrop  : Full 16:9 frame over dark blurred backdrop when wide horizontal context matters
  - fit_16_9       : Clean solid dark studio framing for tactical/wide HUD moments
  - top_cam / circle_cam / dual_cam : ONLY when a verified real live webcam is present!
  - dynamic_pan    : Smooth bounded horizontal pan when action shifts cleanly across the screen
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .face_tracker import _ascii_safe_path


def _detect_static_border_roi(frames_bgr: list[np.ndarray]) -> dict[str, Any]:
    """Detect static decorative stream borders, top donation bars, and side widgets without cutting HUD.

    Uses per-row/column static-pixel fraction + mean temporal motion so a donation bar with a small
    ticking counter is cleanly excluded via geometric crop (NEVER painted over with opaque rectangles!).
    Bottom trim remains conservative (<= 3.5%) so game hotbars / health HUD are preserved.
    """
    default_roi = {
        "x": 0.0,
        "y": 0.0,
        "w": 1.0,
        "h": 1.0,
        "trimmed": False,
        "trim_pct": {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0},
    }
    if len(frames_bgr) < 3:
        return default_roi

    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames_bgr]
    stack = np.stack(grays, axis=0)
    t_std = np.std(stack, axis=0)  # (H, W) temporal standard deviation
    diffs = [np.abs(grays[i + 1] - grays[i]) for i in range(len(grays) - 1)]
    t_mot = np.mean(diffs, axis=0)
    h, w = t_std.shape

    max_top = int(h * 0.115)     # Up to 11.5% for top donation/goal bars + decorative stream frame
    max_bot = int(h * 0.035)     # Conservative bottom cap to protect hotbars / ammo / health HUD
    max_side = int(w * 0.090)    # Up to 9% for static side frames / decorative widgets

    # Core gameplay motion reference (center 50% of frame)
    core_motion = float(np.mean(t_mot[int(h * 0.25) : int(h * 0.75), int(w * 0.25) : int(w * 0.75)]))
    if core_motion < 1.5:
        # Nearly static scene overall (pause menu / still image) -> only trim pure solid borders
        static_std_thr = 1.2
        static_frac_req = 0.92
        mot_cap = 1.0
    else:
        static_std_thr = 2.4
        static_frac_req = 0.76
        mot_cap = min(2.4, max(1.4, core_motion * 0.24))

    def _row_is_static(y: int, strict: bool = False) -> bool:
        row_std = t_std[y, :]
        row_mot = float(np.mean(t_mot[y, :]))
        s_frac = float(np.mean(row_std < static_std_thr))
        req = 0.84 if strict else static_frac_req
        return (s_frac >= req and row_mot < mot_cap) or (float(np.mean(row_std)) < 1.8)

    def _col_is_static(x: int) -> bool:
        col_std = t_std[:, x]
        col_mot = float(np.mean(t_mot[:, x]))
        s_frac = float(np.mean(col_std < static_std_thr))
        return (s_frac >= max(0.80, static_frac_req) and col_mot < mot_cap) or (float(np.mean(col_std)) < 1.8)

    # Allow bridging at most 1 thin divider pixel row inside a top donation bar
    top = 0
    gap_budget = 1
    for y in range(max_top):
        if _row_is_static(y, strict=False):
            top = y + 1
            gap_budget = 1
        elif gap_budget > 0 and y + 1 < max_top and _row_is_static(y + 1, strict=False):
            gap_budget -= 1
        else:
            break

    bot = 0
    for y in range(h - 1, h - 1 - max_bot, -1):
        if _row_is_static(y, strict=True):
            bot += 1
        else:
            break

    left = 0
    for x in range(max_side):
        if _col_is_static(x):
            left = x + 1
        else:
            break

    right = 0
    for x in range(w - 1, w - 1 - max_side, -1):
        if _col_is_static(x):
            right += 1
        else:
            break

    # Require at least 1.8% total trim to avoid micro-jitter
    trimmed = (top + bot) >= int(h * 0.018) or (left + right) >= int(w * 0.018)
    if not trimmed:
        return default_roi

    x0 = left / max(w, 1)
    y0 = top / max(h, 1)
    rw = max(0.84, (w - left - right) / max(w, 1))
    rh = max(0.84, (h - top - bot) / max(h, 1))
    # Clamp x0/y0 if rw/rh hit minimum floor
    if x0 + rw > 1.0:
        x0 = max(0.0, 1.0 - rw)
    if y0 + rh > 1.0:
        y0 = max(0.0, 1.0 - rh)

    return {
        "x": round(x0, 4),
        "y": round(y0, 4),
        "w": round(min(1.0 - x0, rw), 4),
        "h": round(min(1.0 - y0, rh), 4),
        "trimmed": True,
        "trim_pct": {
            "top": round(top * 100.0 / max(h, 1), 1),
            "bottom": round(bot * 100.0 / max(h, 1), 1),
            "left": round(left * 100.0 / max(w, 1), 1),
            "right": round(right * 100.0 / max(w, 1), 1),
        },
    }


def analyze_scene_framing(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    game_hint: str = "auto",
    face_info: dict[str, Any] | None = None,
    sample_count: int = 10,
) -> dict[str, Any]:
    """Analyze gameplay motion, saliency, HUD zones, and static borders for Adaptive Smart Framing."""
    default_plan: dict[str, Any] = {
        "focus_cx_norm": 0.50,
        "focus_cy_norm": 0.50,
        "pan_start_cx": 0.50,
        "pan_end_cx": 0.50,
        "dynamic_pan": False,
        "action_spread_x": 0.24,
        "center_action_ratio": 0.55,
        "hud_importance": 0.50,
        "clean_game_roi": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "trimmed": False},
        "recommended_layout": "blur_backdrop",
        "recommended_zoom": 1.0,
        "reason": "default_balanced",
    }
    if not video_path or not Path(video_path).exists():
        return default_plan

    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    if not cap.isOpened():
        return default_plan

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    dur = max(0.5, end_sec - start_sec)
    n_samples = max(6, min(14, int(sample_count)))
    timestamps = [start_sec + dur * (i + 0.5) / n_samples for i in range(n_samples)]

    small_w, small_h = 320, 180
    frames_bgr: list[np.ndarray] = []
    try:
        for ts in timestamps:
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(ts * fps)))
            ok, frm = cap.read()
            if not ok or frm is None:
                continue
            frames_bgr.append(cv2.resize(frm, (small_w, small_h), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()

    if len(frames_bgr) < 3:
        return default_plan

    # 1. Detect thin static outer borders (pink stream frame / letterbox)
    clean_roi = _detect_static_border_roi(frames_bgr)

    # 2. Compute temporal motion map (ignoring static widgets like anime PNG or donation bar!)
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames_bgr]
    diffs = [np.abs(grays[i + 1] - grays[i]) for i in range(len(grays) - 1)]
    motion_map = np.mean(diffs, axis=0)  # (H, W)

    # Mask out static overlays (pixels with very low temporal motion < 2.0) and top 10% donation bar
    active_mask = (motion_map >= 2.5).astype(np.float32)
    motion_clean = motion_map * active_mask
    motion_clean[: int(small_h * 0.10), :] *= 0.25  # downweight top stream donation bar

    # Compute horizontal energy profile
    col_energy = np.sum(motion_clean, axis=0)  # (W,)
    row_energy = np.sum(motion_clean, axis=1)  # (H,)
    total_energy = float(np.sum(col_energy)) + 1e-6

    xs = np.linspace(0.0, 1.0, small_w, dtype=np.float32)
    ys = np.linspace(0.0, 1.0, small_h, dtype=np.float32)

    raw_cx = float(np.sum(xs * col_energy) / total_energy)
    raw_cy = float(np.sum(ys * row_energy) / total_energy)
    spread_x = float(math.sqrt(max(0.0, float(np.sum(((xs - raw_cx) ** 2) * col_energy) / total_energy))))

    # Center-zone action concentration (middle 45% of horizontal frame: 0.275 .. 0.725)
    c0, c1 = int(small_w * 0.275), int(small_w * 0.725)
    center_ratio = float(np.sum(col_energy[c0:c1]) / total_energy)

    # Clamp focus_cx smoothly so we never accidentally hug a noisy corner
    focus_cx = max(0.35, min(0.65, 0.50 * 0.35 + raw_cx * 0.65))
    focus_cy = max(0.35, min(0.65, raw_cy))

    # 3. Check for clean horizontal shift (dynamic pan) between first and second half of clip
    mid = max(1, len(diffs) // 2)
    m_first = np.mean(diffs[:mid], axis=0) * active_mask
    m_second = np.mean(diffs[mid:], axis=0) * active_mask
    e1 = float(np.sum(m_first)) + 1e-6
    e2 = float(np.sum(m_second)) + 1e-6
    cx1 = float(np.sum(xs * np.sum(m_first, axis=0)) / e1)
    cx2 = float(np.sum(xs * np.sum(m_second, axis=0)) / e2)
    cx1_c = max(0.36, min(0.64, cx1))
    cx2_c = max(0.36, min(0.64, cx2))
    dynamic_pan = abs(cx2_c - cx1_c) >= 0.11 and center_ratio >= 0.42

    # 4. Estimate HUD importance (bottom hotbar / health / weapon + top-right minimap / killfeed)
    edges = np.mean([cv2.Canny(f, 80, 160).astype(np.float32) / 255.0 for f in frames_bgr], axis=0)
    bot_hud = float(np.mean(edges[int(small_h * 0.86) :, int(small_w * 0.28) : int(small_w * 0.72)]))
    corner_hud = float(np.mean(edges[: int(small_h * 0.25), int(small_w * 0.75) :]))
    hud_importance = round(min(1.0, (bot_hud * 1.6 + corner_hud * 1.2)), 3)

    # 5. Choose optimal framing strategy for this specific scene
    fi = face_info or {}
    has_real_cam = bool(fi.get("is_real_webcam"))
    cam_count = int(fi.get("webcam_count") or 0)
    game = (game_hint or "auto").lower()

    if has_real_cam and cam_count >= 2:
        rec_layout = "dual_cam"
        rec_zoom = 1.0
        reason = "two_real_webcams_detected"
    elif has_real_cam:
        rec_layout = "top_cam" if center_ratio >= 0.44 else "circle_cam"
        rec_zoom = 1.0
        reason = "real_webcam_detected"
    elif center_ratio >= 0.50 and spread_x <= 0.245:
        # Action is tightly centered (like CS2 duel or Minecraft center combat) -> Fullscreen 9:16!
        rec_layout = "fullscreen"
        rec_zoom = 1.0
        reason = "centered_action_fullscreen"
    elif center_ratio >= 0.42 and spread_x <= 0.295:
        # Moderate action spread -> Adaptive Zoom inside blur backdrop (large readable gameplay + context)
        rec_layout = "blur_backdrop"
        rec_zoom = 1.32
        reason = "moderate_spread_adaptive_zoom"
    else:
        # Wide horizontal context / important side HUD -> Full 16:9 with blurred backdrop or clean fit
        rec_layout = "blur_backdrop" if game in ("minecraft", "cs2", "valorant") else "fit_16_9"
        rec_zoom = 1.0
        reason = "wide_context_full_frame"

    return {
        "focus_cx_norm": round(focus_cx, 4),
        "focus_cy_norm": round(focus_cy, 4),
        "pan_start_cx": round(cx1_c, 4),
        "pan_end_cx": round(cx2_c, 4),
        "dynamic_pan": bool(dynamic_pan),
        "action_spread_x": round(spread_x, 4),
        "center_action_ratio": round(center_ratio, 4),
        "hud_importance": hud_importance,
        "clean_game_roi": clean_roi,
        "recommended_layout": rec_layout,
        "recommended_zoom": round(rec_zoom, 2),
        "reason": reason,
    }


def analyze_intra_clip_segments(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    transcript: dict[str, Any] | None = None,
    game_hint: str = "auto",
    face_info: dict[str, Any] | None = None,
    min_segment_sec: float = 3.2,
) -> dict[str, Any]:
    """VANTA 1.1.2 Intelligent Intra-Clip Composition Switching.

    Divides a clip (>= 10s) into temporal windows and switches composition cleanly:
      - Dialogue / calm context windows -> wide 16:9 gameplay over blur_backdrop (zoom=1.0)
      - Dynamic combat / centered action windows -> fullscreen 9:16 or adaptive zoom (1.36x)
        ONLY when the important action stays visible in the center (verified by center_ratio & spread_x).

    Never flickers: merges adjacent identical modes and enforces >= min_segment_sec per segment.
    """
    dur = max(0.0, end_sec - start_sec)
    fi = face_info or {}
    if dur < 10.0 or fi.get("is_real_webcam") or not video_path or not Path(video_path).exists():
        return {"enabled": False, "segments": [], "reason": "short_or_webcam_clip"}

    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    if not cap.isOpened():
        return {"enabled": False, "segments": [], "reason": "cannot_open_video"}

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    # 3 to 6 windows (~4-6s each)
    n_win = max(3, min(6, int(round(dur / 5.0))))
    win_dur = dur / n_win
    small_w, small_h = 320, 180
    xs = np.linspace(0.0, 1.0, small_w, dtype=np.float32)
    c0, c1 = int(small_w * 0.275), int(small_w * 0.725)

    # Pre-collect transcript words in [start_sec, end_sec] to measure speech density per window
    words_ts: list[float] = []
    for seg in (transcript or {}).get("segments") or []:
        ws = seg.get("words") or []
        if ws:
            for w in ws:
                wt = float(w.get("start", 0.0))
                if start_sec <= wt <= end_sec:
                    words_ts.append(wt - start_sec)
        else:
            st, en = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
            if en >= start_sec and st <= end_sec:
                toks = str(seg.get("text", "")).split()
                if toks:
                    dt = (en - st) / len(toks)
                    for i in range(len(toks)):
                        wt = st + i * dt
                        if start_sec <= wt <= end_sec:
                            words_ts.append(wt - start_sec)

    raw_windows: list[dict[str, Any]] = []
    try:
        for wi in range(n_win):
            w0 = wi * win_dur
            w1 = min(dur, (wi + 1) * win_dur)
            # Sample 4 frames inside each window
            sample_ts = [start_sec + w0 + (w1 - w0) * (k + 0.5) / 4.0 for k in range(4)]
            grays: list[np.ndarray] = []
            for ts in sample_ts:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(ts * fps)))
                ok, frm = cap.read()
                if ok and frm is not None:
                    g = cv2.cvtColor(cv2.resize(frm, (small_w, small_h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
                    grays.append(g.astype(np.float32))
            if len(grays) < 2:
                raw_windows.append({
                    "start": w0, "end": w1, "motion": 0.0, "center_ratio": 0.45,
                    "spread_x": 0.28, "focus_cx": 0.50, "speech_wps": 0.0,
                })
                continue

            diffs = [np.abs(grays[i + 1] - grays[i]) for i in range(len(grays) - 1)]
            mmap = np.mean(diffs, axis=0)
            active = (mmap >= 2.5).astype(np.float32)
            mclean = mmap * active
            mclean[: int(small_h * 0.11), :] *= 0.20

            col_e = np.sum(mclean, axis=0)
            tot_e = float(np.sum(col_e)) + 1e-6
            raw_cx = float(np.sum(xs * col_e) / tot_e)
            spread_x = float(math.sqrt(max(0.0, float(np.sum(((xs - raw_cx) ** 2) * col_e) / tot_e))))
            center_ratio = float(np.sum(col_e[c0:c1]) / tot_e)
            focus_cx = max(0.36, min(0.64, 0.50 * 0.35 + raw_cx * 0.65))
            # Core gameplay motion intensity
            core_mot = float(np.mean(mmap[int(small_h * 0.15) : int(small_h * 0.85), int(small_w * 0.15) : int(small_w * 0.85)]))
            speech_cnt = sum(1 for wt in words_ts if w0 <= wt < w1)
            speech_wps = speech_cnt / max(0.5, w1 - w0)

            raw_windows.append({
                "start": round(w0, 3),
                "end": round(w1, 3),
                "motion": round(core_mot, 2),
                "center_ratio": round(center_ratio, 3),
                "spread_x": round(spread_x, 3),
                "focus_cx": round(focus_cx, 4),
                "speech_wps": round(speech_wps, 2),
            })
    finally:
        cap.release()

    if len(raw_windows) < 2:
        return {"enabled": False, "segments": [], "reason": "insufficient_windows"}

    motions = [w["motion"] for w in raw_windows]
    med_mot = float(np.median(motions))
    hi_mot_thr = max(9.5, med_mot * 1.12)
    game = (game_hint or "auto").lower()

    # Classify each window: dialogue/wide vs dynamic combat (fullscreen or adaptive_zoom)
    classified: list[dict[str, Any]] = []
    for w in raw_windows:
        is_dynamic_action = w["motion"] >= hi_mot_thr
        is_dialogue_heavy = w["speech_wps"] >= 2.1 and w["motion"] < med_mot * 1.05
        action_visible_fullscreen = w["center_ratio"] >= 0.48 and w["spread_x"] <= 0.255
        action_visible_zoom = w["center_ratio"] >= 0.42 and w["spread_x"] <= 0.295

        if is_dynamic_action and action_visible_fullscreen and not is_dialogue_heavy:
            layout, zoom, mode_reason = "fullscreen", 1.0, "dynamic_combat_fullscreen"
        elif (is_dynamic_action or game in ("cs2", "valorant")) and action_visible_zoom and not is_dialogue_heavy:
            layout, zoom, mode_reason = "blur_backdrop", 1.36, "dynamic_action_adaptive_zoom"
        else:
            layout, zoom, mode_reason = "blur_backdrop", 1.0, "dialogue_wide_blur"

        classified.append({
            "start": w["start"],
            "end": w["end"],
            "layout": layout,
            "game_zoom": zoom,
            "focus_cx_norm": w["focus_cx"],
            "motion": w["motion"],
            "center_ratio": w["center_ratio"],
            "speech_wps": w["speech_wps"],
            "reason": mode_reason,
        })

    # Require two consecutive windows. Limit aim drift even on tracker jumps.
    anchor = .5
    for i, shot in enumerate(classified):
        aimed = anchor + max(-.035, min(.035, (shot["focus_cx_norm"] - anchor) * .4))
        shot["focus_cx_norm"] = anchor = round(aimed, 4)
        if not any(0 <= j < len(classified) and classified[j]["reason"] == shot["reason"]
                   for j in (i - 1, i + 1)):
            shot.update(layout="blur_backdrop", game_zoom=1.)
        shot["game_zoom"] = min(1.12, shot["game_zoom"])
    min_segment_sec = max(6., min_segment_sec)

    # Merge adjacent segments with identical (layout, game_zoom)
    merged: list[dict[str, Any]] = []
    for seg in classified:
        if merged and merged[-1]["layout"] == seg["layout"] and abs(merged[-1]["game_zoom"] - seg["game_zoom"]) < 0.05:
            prev = merged[-1]
            d1 = prev["end"] - prev["start"]
            d2 = seg["end"] - seg["start"]
            prev["end"] = seg["end"]
            prev["focus_cx_norm"] = round((prev["focus_cx_norm"] * d1 + seg["focus_cx_norm"] * d2) / max(d1 + d2, 0.1), 4)
            prev["motion"] = round((prev["motion"] * d1 + seg["motion"] * d2) / max(d1 + d2, 0.1), 2)
        else:
            merged.append(dict(seg))

    # Absorb any tiny segment (< min_segment_sec) into its neighbor to prevent rapid flicker
    cleaned: list[dict[str, Any]] = []
    for seg in merged:
        if cleaned and (seg["end"] - seg["start"]) < min_segment_sec:
            cleaned[-1]["end"] = seg["end"]
        else:
            cleaned.append(seg)
    if len(cleaned) >= 2 and (cleaned[0]["end"] - cleaned[0]["start"]) < min_segment_sec:
        cleaned[1]["start"] = cleaned[0]["start"]
        cleaned.pop(0)

    if len(cleaned) > 3:
        return {"enabled": False, "segments": [], "reason": "unstable_scene"}
    if len(cleaned) < 2:
        return {"enabled": False, "segments": cleaned, "reason": "single_uniform_mode"}

    # Ensure exact coverage [0.0 .. dur]
    cleaned[0]["start"] = 0.0
    cleaned[-1]["end"] = round(dur, 3)

    return {
        "enabled": True,
        "segments": cleaned,
        "segment_count": len(cleaned),
        "reason": "intra_clip_dynamic_switching",
    }
