---
name: vanta-render-qa
description: Visual QC 2.1 verification protocol separating technical stream checks from visual quality, camera authenticity, audio-subtitle sync, and motion smoothness (`visual_qc.py`).
---

# VANTA Render QA (Visual QC 2.1)

## Separation of Concerns
Never report `100/100` just because FFmpeg exited with code 0. Always report both:
1. **`technical_checks`**: exact `width x height`, `yuv420p`, `bt709`, `+faststart`, audio loudness (`loudnorm -14 LUFS`), zero white flash at start, zero mid-clip black frames, duration preservation.
2. **`visual_quality`**:
   - **Camera Authenticity**: verify rendered `cam1`/`cam2` regions via `verify_rendered_camera_region` (MediaPipe BlazeFace + temporal motion). Fail critically on fake/grass/wall/static-PNG cameras.
   - **Gameplay Duplication**: reject camera regions whose HSV histogram duplicates gameplay (`corr > 0.85`) without a real human face.
   - **Framing Clarity**: verify game viewport area ratio (`>= 24%` on 9:16) and clear subject focus.
   - **Audio-Subtitle Sync**: run `verify_audio_subtitle_sync(mp4_path, ass_path)` — verify speech energy overlap and zero overlapping cues.
   - **Animation Smoothness**: check consecutive early frame diffs to verify smooth motion without frozen frames.

## Auto-Remediation
Allow bounded auto-retry (max 2 attempts): `fallback_non_camera_layout`, `disable_silence_removal`, `shrink_subtitles`, `disable_transition_flash`, `separate_overlapping_layers`.
