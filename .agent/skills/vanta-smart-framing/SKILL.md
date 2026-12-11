---
name: vanta-smart-framing
description: Adaptive Smart Framing, real MediaPipe webcam liveness detection, stream border trimming, and dynamic panning rules for VANTA Clips (`framing.py`, `face_tracker.py`, `layouts.py`).
---

# VANTA Adaptive Smart Framing

## Real Webcam Verification (`vanta_backend/video/face_tracker.py`)
A webcam is confirmed ONLY when ALL 3 criteria hold:
1. **MediaPipe Tasks `FaceDetector`** (`blaze_face_short_range.tflite`, confidence >= 0.60).
2. **Temporal Persistence & Spatial Stability**: detected in >= 40% of sampled frames (min 3 hits) with `std(cx) < 0.08` and `std(cy) < 0.08`.
3. **Temporal Liveness**: mean frame-diff inside ROI >= 1.0 (rejects static PNGs, anime overlays, and logos).

## Scene-Aware Framing Selection (`vanta_backend/video/framing.py`)
- **Centered Action** (`center_action_ratio >= 0.50`, `spread_x <= 0.245`): `fullscreen` 9:16 vertical crop centered on real motion centroid (never corners).
- **Moderate Spread** (`center_action_ratio >= 0.42`, `spread_x <= 0.295`): `blur_backdrop` with `game_zoom = 1.32` (larger gameplay viewport while keeping surrounding context).
- **Wide Context / Dual-Corner HUD**: `blur_backdrop` or `fit_16_9` at `game_zoom = 1.0` (`1080x608` exact).
- **Real Webcam Present**: `top_cam`, `circle_cam`, `bottom_cam`, `fixed_split`; `dual_cam` ONLY when 2 verified camera sources exist.
- **Decorative Border Trim**: trim static outer stream borders up to 4.5% without harming HUD.
- **Dynamic Pan**: smooth cosine-eased horizontal pan only when action shifts cleanly (`|cx2 - cx1| >= 0.11`).
