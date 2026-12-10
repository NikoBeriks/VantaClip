"""OpenCV face & facecam detection with smoothed tracking for smart reframing."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any

import cv2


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


def detect_face_track(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    sample_fps: float = 2.0,
) -> dict[str, Any]:
    """Sample frames in [start_sec, end_sec] and compute smoothed face center and facecam region."""
    cascade_path = _ascii_safe_path(str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"))
    detector = cv2.CascadeClassifier(cascade_path)
    if detector.empty():
        return {"found": False, "cx_norm": 0.5, "cy_norm": 0.5, "corner": None, "points": []}

    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    if not cap.isOpened():
        return {"found": False, "cx_norm": 0.5, "cy_norm": 0.5, "corner": None, "points": []}

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    step_sec = 1.0 / max(sample_fps, 0.5)

    points: list[dict[str, float]] = []
    t = start_sec
    ema_x, ema_y = 0.5, 0.5
    alpha = 0.35

    try:
        while t <= end_sec:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            # Downscale for fast detection
            scale = 0.5
            small = cv2.resize(gray, (0, 0), fx=scale, fy=scale)
            faces = detector.detectMultiScale(small, scaleFactor=1.15, minNeighbors=5, minSize=(24, 24))
            if len(faces) > 0:
                # Pick largest face
                fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                cx = ((fx + fw / 2.0) / scale) / max(width, 1)
                cy = ((fy + fh / 2.0) / scale) / max(height, 1)
                if not points:
                    ema_x, ema_y = cx, cy
                else:
                    ema_x = alpha * cx + (1.0 - alpha) * ema_x
                    ema_y = alpha * cy + (1.0 - alpha) * ema_y
                points.append({"t": round(t - start_sec, 2), "cx": round(ema_x, 4), "cy": round(ema_y, 4)})
            t += step_sec
    finally:
        cap.release()

    if not points:
        return {"found": False, "cx_norm": 0.5, "cy_norm": 0.5, "corner": None, "points": []}

    avg_cx = sum(p["cx"] for p in points) / len(points)
    avg_cy = sum(p["cy"] for p in points) / len(points)

    # Detect if face is consistently in a webcam corner (left/right, top/bottom)
    corner = None
    if avg_cx < 0.32 and avg_cy < 0.42:
        corner = "top_left"
    elif avg_cx > 0.68 and avg_cy < 0.42:
        corner = "top_right"
    elif avg_cx < 0.32 and avg_cy > 0.58:
        corner = "bottom_left"
    elif avg_cx > 0.68 and avg_cy > 0.58:
        corner = "bottom_right"

    return {
        "found": True,
        "cx_norm": round(avg_cx, 4),
        "cy_norm": round(avg_cy, 4),
        "corner": corner,
        "points": points,
    }
