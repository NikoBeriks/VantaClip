"""VANTA 1.1.1 Real Webcam & Multi-Face Detector (MediaPipe Tasks BlazeFace + Liveness Check).

Eliminates false positives on static anime overlays, logos, Minecraft grass/mobs, and CS2 walls.
Verifies 3 strict criteria before declaring a real webcam:
  1. MediaPipe Tasks FaceDetector (blaze_face_short_range.tflite, confidence >= 0.60)
  2. Temporal persistence (>= 40% of sampled frames) & spatial stability (std < 0.08)
  3. Temporal liveness (pixel motion inside ROI > 1.0 so static PNG/anime avatars are rejected)
Also supports detecting 2 independent real camera sources for `dual_cam` and verifying rendered
camera regions for Visual QC 2.1.
"""

from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..config import CACHE_DIR

BLAZEFACE_PATH = CACHE_DIR / "models" / "blaze_face_short_range.tflite"
_MP_DETECTOR: Any = None
_MP_TRIED = False


def _ascii_safe_path(path: str) -> str:
    """Convert Windows paths with non-ASCII chars (e.g. Cyrillic username) to 8.3 short path for OpenCV C++."""
    if os.name != "nt":
        return path
    try:
        buf = ctypes.create_unicode_buffer(1024)
        res = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024)
        if res > 0:
            return buf.value
    except Exception:
        pass
    return path


def _get_mp_detector() -> Any:
    global _MP_DETECTOR, _MP_TRIED
    if _MP_TRIED:
        return _MP_DETECTOR
    _MP_TRIED = True
    if not BLAZEFACE_PATH.exists():
        return None
    try:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        opts = vision.FaceDetectorOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=BLAZEFACE_PATH.read_bytes()),
            min_detection_confidence=0.60,
        )
        _MP_DETECTOR = vision.FaceDetector.create_from_options(opts)
    except Exception:
        _MP_DETECTOR = None
    return _MP_DETECTOR


def _detect_faces_in_frame(frame_bgr: np.ndarray, width: int, height: int) -> list[dict[str, float]]:
    """Detect real human faces in a single BGR frame using MediaPipe BlazeFace.

    Scans both the full frame and the 4 corner webcam quadrants (42% x 46% each) so small
    corner Twitch webcams stay well within BlazeFace short-range's 128x128 resolution window.
    """
    det = _get_mp_detector()
    if det is None:
        return []
    try:
        import mediapipe as mp

        rgb_full = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        fh_px, fw_px = rgb_full.shape[:2]
        # Scan full frame + 4 corner quadrants where Twitch webcams live
        qw, qh = int(fw_px * 0.42), int(fh_px * 0.46)
        tiles: list[tuple[int, int, int, int]] = [(0, 0, fw_px, fh_px)]
        if fw_px >= 640 and fh_px >= 360:
            tiles.extend([
                (0, 0, qw, qh),
                (fw_px - qw, 0, qw, qh),
                (0, fh_px - qh, qw, qh),
                (fw_px - qw, fh_px - qh, qw, qh),
            ])

        out: list[dict[str, float]] = []
        for ox, oy, tw, th in tiles:
            crop = np.ascontiguousarray(rgb_full[oy : oy + th, ox : ox + tw])
            res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
            if not (res and res.detections):
                continue
            for d in res.detections:
                score = float(d.categories[0].score) if d.categories else 0.0
                if score < 0.62:
                    continue
                bb = d.bounding_box
                fx = max(0.0, float(ox + bb.origin_x) / max(width, 1))
                fy = max(0.0, float(oy + bb.origin_y) / max(height, 1))
                fw = max(0.02, float(bb.width) / max(width, 1))
                fh = max(0.02, float(bb.height) / max(height, 1))
                if fw < 0.03 or fh < 0.04 or fw > 0.75 or fh > 0.85:
                    continue
                cx, cy = fx + fw * 0.5, fy + fh * 0.5
                # Deduplicate overlapping full-frame + quadrant detections
                if any(math.hypot(cx - prev["cx"], cy - prev["cy"]) < 0.08 for prev in out):
                    continue
                out.append(
                    {
                        "x": fx,
                        "y": fy,
                        "w": fw,
                        "h": fh,
                        "cx": cx,
                        "cy": cy,
                        "score": score,
                    }
                )
        return out
    except Exception:
        return []


def _expand_face_to_webcam_crop(cx: float, cy: float, fw: float, fh: float) -> dict[str, float]:
    """Expand a detected human face box cleanly to a head-and-shoulders webcam framing ROI."""
    crop_w = max(0.205, min(0.46, fw * 2.6))
    crop_h = max(0.24, min(0.50, fh * 2.5))
    # Slightly favor below the face (shoulders) and a bit of headroom above
    x0 = max(0.0, min(1.0 - crop_w, cx - crop_w * 0.5))
    y0 = max(0.0, min(1.0 - crop_h, cy - crop_h * 0.42))
    return {
        "x": round(x0, 4),
        "y": round(y0, 4),
        "w": round(crop_w, 4),
        "h": round(crop_h, 4),
    }


def _corner_from_center(cx: float, cy: float) -> str | None:
    if cx < 0.35 and cy < 0.45:
        return "top_left"
    if cx > 0.65 and cy < 0.45:
        return "top_right"
    if cx < 0.35 and cy > 0.55:
        return "bottom_left"
    if cx > 0.65 and cy > 0.55:
        return "bottom_right"
    return "center"


def _overlay_boundary(samples, cx, cy, fw, fh):
    """Locate a persistent rectangular edge or circular frame surrounding the face."""
    if len(samples) < 3 or fw > .28 or fh > .39:
        return None
    w, h = 640, round(640 * samples[0][1].shape[0] / samples[0][1].shape[1])
    edges = []
    for _, frame in samples:
        gray = cv2.cvtColor(cv2.resize(frame, (w, h)), cv2.COLOR_BGR2GRAY)
        edges.append(cv2.dilate(cv2.Canny(gray, 55, 135), np.ones((3, 3), np.uint8)) > 0)
    stable = np.mean(edges, axis=0) >= .7
    x, y = round(cx*w), round(cy*h)
    dx, dy = max(6, round(fw*w*.58)), max(6, round(fh*h*.58))
    if not (dx < x < w-dx and dy < y < h-dy):
        return None

    def edge(scores, pos, step, gap, limit):
        indexes = [i for i in range(pos+step*gap, pos+step*limit, step) if 0 <= i < len(scores)]
        best = max(indexes, key=lambda i: scores[i], default=None)
        if best is not None and scores[best] >= .6:
            return best
        return None

    xs = stable[y-dy:y+dy].mean(axis=0)
    ys = stable[:, x-dx:x+dx].mean(axis=1)
    sides = [edge(scores, pos, sign, gap, int(size*.28))
             for scores, pos, gap, size in ((xs,x,dx,w),(ys,y,dy,h)) for sign in (-1,1)]
    if sum(v is not None for v in sides) >= 3:
        left, right, top, bottom = sides
        left, right = left or 0, right or w
        top, bottom = top or 0, bottom or h
        bw, bh = (right-left)/w, (bottom-top)/h
        if fw*1.25 < bw < .47 and fh*1.25 < bh < .53:
            bw, bh = max(.205,bw), max(.205,bh)
            return dict(x=min(left/w,1-bw), y=min(top/h,1-bh), w=bw, h=bh)
    # Ring evidence requires support around the whole circumference, including diagonals.
    angles = np.arange(48)*math.pi/24
    for radius in range(max(dx,dy)+2, min(x,w-x,y,h-y,int(.22*h)), 2):
        rim = stable[y+(radius*np.sin(angles)).astype(int), x+(radius*np.cos(angles)).astype(int)]
        if rim.mean() > .69 and all(q.mean() >= .5 for q in np.split(rim,4)):
            return _expand_face_to_webcam_crop(cx,cy,2*radius/w/2.6,2*radius/h/2.5)
    return None


def detect_face_track(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    sample_fps: float = 1.5,
) -> dict[str, Any]:
    """Detect verified real webcam(s) in [start_sec, end_sec] with anti-static-overlay liveness check.

    NEVER returns a fake webcam ROI when no real live human face is confirmed.
    """
    empty = {
        "found": False,
        "is_real_webcam": False,
        "webcam_count": 0,
        "cx_norm": 0.5,
        "cy_norm": 0.5,
        "corner": None,
        "cam1_crop": None,
        "cam2_crop": None,
        "points": [],
        "rejected_static": 0,
        "detector": "mediapipe_blazeface",
    }
    if not video_path or not Path(video_path).exists():
        return empty

    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    if not cap.isOpened():
        return empty

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    dur = max(0.5, end_sec - start_sec)
    n_samples = max(6, min(14, int(round(dur * max(0.5, sample_fps)))))
    timestamps = [start_sec + dur * (i + 0.5) / n_samples for i in range(n_samples)]

    sampled_frames: list[tuple[float, np.ndarray]] = []
    # Cluster detections by spatial proximity (supports 1 or 2 real webcams)
    clusters: list[list[dict[str, float]]] = []

    try:
        for ts in timestamps:
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(ts * fps)))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            sampled_frames.append((ts, frame))
            faces = _detect_faces_in_frame(frame, width, height)
            for f in faces:
                f["t"] = round(ts - start_sec, 2)
                placed = False
                for cl in clusters:
                    mcx = sum(item["cx"] for item in cl) / len(cl)
                    mcy = sum(item["cy"] for item in cl) / len(cl)
                    if math.hypot(f["cx"] - mcx, f["cy"] - mcy) < 0.09:
                        if cl[-1]["t"] == f["t"]:
                            placed = True
                            break
                        cl.append(f)
                        placed = True
                        break
                if not placed:
                    clusters.append([f])
    finally:
        cap.release()

    if not sampled_frames or not clusters:
        return empty

    total_frames = len(sampled_frames)
    verified_cams: list[dict[str, Any]] = []
    rejected_static = 0

    for cl in sorted(clusters, key=len, reverse=True):
        # Criterion 1: Temporal persistence (>= 40% of frames, at least 3 hits)
        min_hits = max(3, int(math.ceil(total_frames * 0.40)))
        if len(cl) < min_hits or cl[-1]["t"] - cl[0]["t"] < dur * .4:
            continue

        avg_cx = sum(p["cx"] for p in cl) / len(cl)
        avg_cy = sum(p["cy"] for p in cl) / len(cl)
        avg_fw = sum(p["w"] for p in cl) / len(cl)
        avg_fh = sum(p["h"] for p in cl) / len(cl)
        avg_score = sum(p["score"] for p in cl) / len(cl)

        # Criterion 2: Spatial stability (a real webcam stays in a fixed rectangle)
        std_cx = math.sqrt(sum((p["cx"] - avg_cx) ** 2 for p in cl) / len(cl))
        std_cy = math.sqrt(sum((p["cy"] - avg_cy) ** 2 for p in cl) / len(cl))
        if max(std_cx, std_cy) > .04 or np.std([p["w"] for p in cl]) > .26 * avg_fw:
            continue

        crop = _overlay_boundary(sampled_frames, avg_cx, avg_cy, avg_fw, avg_fh)
        if not crop:
            continue

        # Criterion 3: Liveness check (reject static PNGs, anime avatars, logos!)
        rx0 = max(0, int(crop["x"] * width))
        ry0 = max(0, int(crop["y"] * height))
        rx1 = min(width, int((crop["x"] + crop["w"]) * width))
        ry1 = min(height, int((crop["y"] + crop["h"]) * height))
        diffs: list[float] = []
        prev_gray: np.ndarray | None = None
        # Only motion inside the face counts. Moving gameplay around a PNG does not.
        rx0, rx1 = [int(width * (avg_cx + k * avg_fw)) for k in (-.34, .34)]
        ry0, ry1 = [int(height * (avg_cy + k * avg_fh)) for k in (-.34, .34)]
        for _, frm in sampled_frames:
            roi = frm[ry0:ry1, rx0:rx1]
            if roi.size == 0:
                continue
            g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            if prev_gray is not None and prev_gray.shape == g.shape:
                diffs.append(float(np.mean(cv2.absdiff(g, prev_gray))))
            prev_gray = g

        mean_motion = sum(diffs) / max(len(diffs), 1)
        if mean_motion < 2.0 or not diffs or np.median(diffs) < 1.5:
            rejected_static += 1
            continue

        verified_cams.append(
            {
                "cx_norm": round(avg_cx, 4),
                "cy_norm": round(avg_cy, 4),
                "corner": _corner_from_center(avg_cx, avg_cy),
                "crop": crop,
                "confidence": round(avg_score, 3),
                "motion": round(mean_motion, 2),
                "hits": len(cl),
                "points": [{"t": p["t"], "cx": round(p["cx"], 4), "cy": round(p["cy"], 4)} for p in cl],
            }
        )

    if not verified_cams:
        empty["rejected_static"] = rejected_static
        return empty

    primary = verified_cams[0]
    secondary = verified_cams[1] if len(verified_cams) >= 2 else None

    return {
        "found": True,
        "is_real_webcam": True,
        "webcam_count": len(verified_cams),
        "cx_norm": primary["cx_norm"],
        "cy_norm": primary["cy_norm"],
        "corner": primary["corner"],
        "cam1_crop": primary["crop"],
        "cam2_crop": secondary["crop"] if secondary else None,
        "confidence": primary["confidence"],
        "motion": primary["motion"],
        "points": primary["points"],
        "rejected_static": rejected_static,
        "detector": "mediapipe_blazeface",
    }


def verify_rendered_camera_region(
    mp4_path: Path,
    region_box: dict[str, Any],
    sample_count: int = 5,
) -> dict[str, Any]:
    """Visual QC 2.1 helper: verify that a rendered camera region actually contains a live human face."""
    cap = cv2.VideoCapture(_ascii_safe_path(str(mp4_path)))
    if not cap.isOpened():
        return {"has_live_face": False, "face_hits": 0, "samples": 0, "mean_motion": 0.0, "reason": "cannot_open"}

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1080)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1920)
    total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))

    x0 = max(0, int(region_box.get("x", 0)))
    y0 = max(0, int(region_box.get("y", 0)))
    x1 = min(w, x0 + max(16, int(region_box.get("w", 100))))
    y1 = min(h, y0 + max(16, int(region_box.get("h", 100))))

    face_hits = 0
    samples = 0
    diffs: list[float] = []
    prev_gray: np.ndarray | None = None

    try:
        for i in range(sample_count):
            f_idx = max(0, min(total_f - 1, int(total_f * (i + 0.5) / max(sample_count, 1))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
            ok, frm = cap.read()
            if not ok or frm is None:
                continue
            roi = frm[y0:y1, x0:x1]
            if roi.size == 0:
                continue
            samples += 1
            faces = _detect_faces_in_frame(roi, roi.shape[1], roi.shape[0])
            if faces:
                face_hits += 1
            g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            if prev_gray is not None and prev_gray.shape == g.shape:
                diffs.append(float(np.mean(cv2.absdiff(g, prev_gray))))
            prev_gray = g
    finally:
        cap.release()

    mean_motion = sum(diffs) / max(len(diffs), 1)
    has_live_face = samples > 0 and (face_hits / samples) >= 0.40 and mean_motion >= 0.8
    reason = "ok"
    if samples == 0:
        reason = "empty_samples"
    elif face_hits == 0:
        reason = "no_human_face_in_camera"
    elif mean_motion < 0.8:
        reason = "static_image_not_live_webcam"
    elif (face_hits / samples) < 0.40:
        reason = "intermittent_false_face"

    return {
        "has_live_face": has_live_face,
        "face_hits": face_hits,
        "samples": samples,
        "mean_motion": round(mean_motion, 2),
        "reason": reason,
    }
