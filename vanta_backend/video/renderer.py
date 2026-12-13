"""VANTA Unified Video Renderer 1.1 — NVENC / CPU bt709 Pipeline.

Single composition pipeline combining:
  - VANTA Layout Studio (9 exact aspect-preserving layouts x 4 export formats: 9:16, 16:9, 1:1, 4:5)
  - VANTA Smart Captions (12 Cyrillic styles, pixel-measured wrapping, max 2 lines, zero clipping)
  - VANTA Social Banners (24+ platform presets with 4x supersampled vector icons)
  - VANTA Motion Studio (11 categories, 12 built-in motion effects, PNG/GIF/APNG/WebP/WebM-alpha)
  - VANTA Branding Studio custom text/image overlays
  - Non-destructive pause trimming (never shreds 37s stories into 15s!)
  - VANTA Visual QC 2.0 with automatic defect remediation (up to 2 retries)
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..ai.director import normalize_layout_id
from ..core.branding import SAFE_ZONES, load_profile, resolve_overlay_placeholders
from ..core.hardware import get_system_status
from ..core.jobs import check_cancelled, run_cancellable_subprocess
from ..ingest.downloader import probe_media
from .banners import (
    build_rotating_profile_banners,
    compute_adaptive_banner_scale,
    render_banner_png,
)
from .face_tracker import _ascii_safe_path, detect_face_track
from .framing import analyze_intra_clip_segments, analyze_scene_framing
from .layouts import (
    EXPORT_FORMATS,
    build_dynamic_composition_filtergraph,
    build_layout_filtergraph,
    compute_layout_geometry,
    get_canvas_dimensions,
)
from .motion_studio import build_stickers_ffmpeg_plan
from .overlays import build_overlay_ffmpeg_plan
from .sfx import ensure_sfx_pack
from .subtitles import SUBTITLE_PRESETS, generate_word_highlight_ass, measure_subtitle_bounds
from .visual_qc import run_visual_qc_v2

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    k: (int(v["width"]), int(v["height"])) for k, v in EXPORT_FORMATS.items()
}

STYLE_TEMPLATES: dict[str, dict[str, Any]] = {
    "vanta_obsidian": {
        "label": "VANTA Obsidian (Премиум)",
        "layout": "blur_backdrop",
        "subtitle_preset": "viral_white_yellow",
        "transition": "none",
        "sfx_style": "none",
        "add_zoom": False,
    },
    "gaming_split": {
        "label": "Gaming Split (Вебка + Игра)",
        "layout": "top_cam",
        "subtitle_preset": "obsidian_gold",
        "transition": "none",
        "sfx_style": "pop",
        "add_zoom": False,
    },
    "hype_shorts": {
        "label": "Hype Shorts (Динамика)",
        "layout": "blur_backdrop",
        "subtitle_preset": "fire_punch",
        "transition": "none",
        "sfx_style": "impact",
        "add_zoom": False,
    },
    "podcast_clean": {
        "label": "Podcast Clean (Диалог)",
        "layout": "fit_16_9",
        "subtitle_preset": "competitor_clean_bold",
        "transition": "fade",
        "sfx_style": "none",
        "add_zoom": False,
    },
    "cinema_wide": {
        "label": "Cinema Blur-Fill",
        "layout": "blur_backdrop",
        "subtitle_preset": "cyber_ice",
        "transition": "fade",
        "sfx_style": "none",
        "add_zoom": False,
    },
}


def detect_keep_ranges(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    noise_db: float = -48.0,
    min_silence_dur: float = 2.2,
    max_cut_fraction: float = 0.25,
) -> list[tuple[float, float]]:
    """Detect only genuinely long dead-air pauses inside [start_sec, end_sec].

    Protected by `max_cut_fraction` so comedic pauses and story pacing are NEVER destroyed.
    """
    dur = max(0.5, end_sec - start_sec)
    cmd = [
        "ffmpeg",
        "-ss",
        f"{start_sec:.3f}",
        "-t",
        f"{dur:.3f}",
        "-i",
        str(video_path),
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_silence_dur}",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=NO_WINDOW)
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in proc.stdout.splitlines():
        m_s = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_s:
            cur_start = float(m_s.group(1))
        m_e = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_e and cur_start is not None:
            silences.append((cur_start, float(m_e.group(1))))
            cur_start = None
    if cur_start is not None:
        silences.append((cur_start, dur))

    if not silences:
        return [(0.0, dur)]

    keeps: list[tuple[float, float]] = []
    cursor = 0.0
    pad = 0.25
    for s0, s1 in silences:
        k0 = cursor
        k1 = min(dur, s0 + pad)
        if k1 - k0 > 0.35:
            keeps.append((round(k0, 3), round(k1, 3)))
        cursor = max(cursor, s1 - pad)
    if dur - cursor > 0.35:
        keeps.append((round(cursor, 3), round(dur, 3)))

    kept_total = sum(b - a for a, b in keeps)
    # Safeguard: never strip more than max_cut_fraction of the story!
    if kept_total < dur * (1.0 - max_cut_fraction):
        return [(0.0, dur)]
    return keeps or [(0.0, dur)]


def analyze_clip_frames(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    num_frames: int = 4,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Sample frames from a clip for AI visual inspection (brightness, motion, face presence)."""
    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    if not cap.isOpened():
        return {"ok": False, "error": "Cannot open video", "frames": []}
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    dur = max(0.5, end_sec - start_sec)
    timestamps = [start_sec + dur * ((i + 0.5) / max(num_frames, 1)) for i in range(num_frames)]

    frames_info: list[dict[str, Any]] = []
    prev_gray: np.ndarray | None = None
    try:
        for idx, ts in enumerate(timestamps):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(ts * fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            brightness = float(np.mean(gray))
            contrast = float(np.std(gray))
            motion = 0.0
            if prev_gray is not None and prev_gray.shape == gray.shape:
                motion = float(np.mean(cv2.absdiff(gray, prev_gray)))
            prev_gray = gray
            saved_path = None
            if out_dir is not None:
                out_dir.mkdir(parents=True, exist_ok=True)
                fp = out_dir / f"frame_{idx:02d}.jpg"
                cv2.imwrite(_ascii_safe_path(str(fp)), frame)
                saved_path = str(fp)
            frames_info.append(
                {
                    "timestamp": round(ts, 2),
                    "brightness": round(brightness, 1),
                    "contrast": round(contrast, 1),
                    "motion_score": round(motion, 1),
                    "is_dark": brightness < 18.0,
                    "path": saved_path,
                }
            )
    finally:
        cap.release()

    avg_b = round(sum(f["brightness"] for f in frames_info) / max(len(frames_info), 1), 1)
    avg_m = round(sum(f["motion_score"] for f in frames_info) / max(len(frames_info), 1), 1)
    face_info = detect_face_track(video_path, start_sec, end_sec, sample_fps=1.0)
    return {
        "ok": len(frames_info) > 0,
        "avg_brightness": avg_b,
        "avg_motion": avg_m,
        "face_detected": face_info["found"],
        "face_corner": face_info["corner"],
        "frames": frames_info,
    }


def verify_clip_quality(mp4_path: Path, **kwargs: Any) -> dict[str, Any]:
    """Run VANTA Visual QC 2.0 on an exported MP4 (backward-compatible wrapper)."""
    info = probe_media(mp4_path) if mp4_path.exists() else {}
    ew = kwargs.pop("expected_w", int(info.get("width") or 1080))
    eh = kwargs.pop("expected_h", int(info.get("height") or 1920))
    return run_visual_qc_v2(mp4_path, expected_w=ew, expected_h=eh, **kwargs)


def _subtract_cuts(
    keep_ranges: list[tuple[float, float]],
    cut_ranges: list[list[float]] | None,
) -> list[tuple[float, float]]:
    if not cut_ranges:
        return keep_ranges
    result = list(keep_ranges)
    for cut in cut_ranges:
        if len(cut) < 2:
            continue
        c0, c1 = float(cut[0]), float(cut[1])
        if c1 <= c0:
            continue
        nxt: list[tuple[float, float]] = []
        for k0, k1 in result:
            if c1 <= k0 or c0 >= k1:
                nxt.append((k0, k1))
            else:
                if c0 - k0 > 0.2:
                    nxt.append((round(k0, 3), round(c0, 3)))
                if k1 - c1 > 0.2:
                    nxt.append((round(c1, 3), round(k1, 3)))
        result = nxt
    return result or keep_ranges


def _build_banners_ffmpeg_plan(
    banners: list[dict[str, Any]],
    canvas_w: int,
    canvas_h: int,
    clip_dur: float,
    work_dir: Path,
    first_input_idx: int,
    in_video_label: str,
    layout_id: str = "blur_backdrop",
    geometry: dict[str, Any] | None = None,
) -> tuple[list[str], list[str], str, int, list[dict[str, Any]]]:
    """Render Social Banners to high-DPI PNGs with adaptive enlargement (+20-26% when safe)
    and smooth broadcast ease-out entrance / ease-in exit transitions."""
    if not banners:
        return [], [], in_video_label, first_input_idx, []

    ordered = sorted([b for b in banners if b.get("visible", True)], key=lambda b: int(b.get("z_index", 20)))
    input_args: list[str] = []
    chains: list[str] = []
    boxes_out: list[dict[str, Any]] = []
    cur = in_video_label
    inp_idx = first_input_idx

    for i, b in enumerate(ordered, first_input_idx):
        if b.get("studio"):
            eff_scale, eff_y = b["scale"], b["y"]
        else:
            eff_scale, eff_y = compute_adaptive_banner_scale(b, layout_id, geometry, canvas_w=canvas_w, canvas_h=canvas_h)
        b_eff = {**b, "scale": eff_scale, "y": eff_y}
        png_p = work_dir / f"banner_{i}.png"
        _, pw, ph = render_banner_png(b_eff, canvas_w=canvas_w, canvas_h=canvas_h, out_png=png_p)

        # Center banner around normalized (x, y), clamped strictly inside frame
        raw_x = int(round(float(b_eff.get("x", 0.5)) * canvas_w - pw / 2))
        raw_y = int(round(float(b_eff.get("y", 0.22)) * canvas_h - ph / 2))
        cx = max(12, min(canvas_w - pw - 12, raw_x))
        cy = max(12, min(canvas_h - ph - 12, raw_y))

        mode = str(b_eff.get("timing_mode", "full"))
        t0 = max(0.0, float(b_eff.get("start_sec", 0.0)))
        dur = max(0.01 if b_eff.get("exact_interval") else 0.5, float(b_eff.get("duration_sec", clip_dur)))
        if mode == "start_only":
            t1 = min(clip_dur, t0 + dur)
        elif mode == "end_only":
            t0 = max(0.0, clip_dur - dur)
            t1 = clip_dur
        elif mode == "custom":
            t1 = min(clip_dur, t0 + dur)
        else:
            t0, t1 = 0.0, clip_dur

        input_args.extend(["-loop", "1", "-t", f"{clip_dur:.2f}", "-i", str(png_p)])
        prep = f"bnrp{i}"
        anim = str(b_eff.get("animation", "ease_out_slide"))
        enter_d = 0.42
        exit_d = 0.28
        has_exit = t1 < clip_dur - 0.10
        exit_st = max(t0 + enter_d, t1 - exit_d)
        p_filters = ["format=rgba"]
        if anim in ("fade_in", "ease_out_slide", "spring_pop"):
            p_filters.append(f"fade=t=in:st={t0:.2f}:d={enter_d:.2f}:alpha=1")
            if has_exit:
                p_filters.append(f"fade=t=out:st={exit_st:.2f}:d={exit_d:.2f}:alpha=1")
        chains.append(f"[{inp_idx}:v]{','.join(p_filters)}[{prep}]")

        dt = f"max(0,t-{t0:.2f})"
        p_in = f"min(1,{dt}/{enter_d:.2f})"
        ease_out = f"(1-pow(1-{p_in},3))"
        exit_offset = ""
        if has_exit:
            p_out = f"min(1,max(0,t-{exit_st:.2f})/{exit_d:.2f})"
            exit_offset = f"-18*pow({p_out},2)"
        x_expr, y_expr = str(cx), str(cy)
        if anim == "ease_out_slide":
            y_expr = f"{cy}-28*(1-{ease_out}){exit_offset}"
        elif anim == "spring_pop":
            y_expr = f"{cy}-20*exp(-{dt}*6.0)*cos({dt}*11.0){exit_offset}"

        nxt = f"vbnr{i}"
        chains.append(
            f"[{cur}][{prep}]overlay=x='{x_expr}':y='{y_expr}':enable='between(t,{t0:.2f},{t1:.2f})':shortest=1[{nxt}]"
        )
        boxes_out.append({
            "id": str(b_eff.get("id") or f"banner_{i}"),
            "kind": "banner",
            "platform": str(b_eff.get("platform") or ""),
            "x": cx,
            "y": cy,
            "w": pw,
            "h": ph,
            "t0": round(t0, 2),
            "t1": round(t1, 2),
            "effective_scale": eff_scale,
        })
        cur = nxt
        inp_idx += 1

    return input_args, chains, cur, inp_idx, boxes_out


def _assemble_segments(source: Path, segments: list[dict], dest: Path, cancel_event: threading.Event | None = None) -> None:
    """Seek each range independently. Never decode the gaps in a long VOD."""
    inputs, filters, labels = [], [], []
    for i, span in enumerate(segments):
        length = span["end"] - span["start"]
        inputs.extend(["-threads", "1", "-ss", f"{span['start']:.6f}", "-t", f"{length:.6f}", "-i", str(source)])
        filters.extend([f"[{i}:v]setpts=PTS-STARTPTS[v{i}]", f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]"])
        labels.append(f"[v{i}][a{i}]")
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=1[v][a]")
    res = run_cancellable_subprocess(
        ["ffmpeg", "-nostdin", "-y", *inputs, "-filter_complex", ";".join(filters),
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(dest)],
        cancel_event=cancel_event,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg segment assembly failed ({res.returncode}): {str(res.stderr)[-500:]}")


def render_clip(
    video_path: Path,
    transcript: dict[str, Any],
    start_sec: float,
    end_sec: float,
    out_mp4: Path,
    aspect: str = "9:16",
    layout: str = "blur_backdrop",
    remove_silence: bool = False,
    add_subtitles: bool = True,
    add_zoom: bool = False,
    add_sfx: bool = False,
    use_nvenc: bool = True,
    subtitle_preset: str = "viral_white_yellow",
    subtitle_scale: float = 1.0,
    transition: str = "none",  # none | fade (white flash permanently removed!)
    sfx_style: str = "none",
    censor_profanity: bool = False,
    custom_subtitles: list[dict[str, Any]] | None = None,
    template: str | None = None,
    overlays: list[dict[str, Any]] | None = None,
    banners: list[dict[str, Any]] | None = None,
    stickers: list[dict[str, Any]] | None = None,
    safe_zone_platform: str = "tiktok",
    normalize_audio: bool = True,
    denoise_audio: bool = False,
    volume_gain: float = 1.0,
    cut_ranges: list[list[float]] | None = None,
    game_hint: str = "auto",
    clip_title: str = "",
    music_path: str | None = None,
    music_volume: float = 0.12,
    music_rights_confirmed: bool = False,
    split_ratio: float | None = None,
    cam1_crop: dict[str, float] | None = None,
    cam2_crop: dict[str, float] | None = None,
    custom_regions: list[dict[str, Any]] | None = None,
    force_layout: bool = False,
    auto_qc_fix: bool = True,
    game_zoom: float | None = None,
    trim_stream_borders: bool = True,
    enable_dynamic_pan: bool = False,
    enable_dynamic_composition: bool = False,
    composition_segments: list[dict[str, Any]] | None = None,
    rotate_banners: bool = False,
    source_segments: list[dict] | None = None,
    game_crop: dict | None = None,
    caption_bottom: float | None = None,
    caption_highlight: str | None = None,
    cues: list[dict] | None = None,
    studio: bool = False,
    caption_style: dict | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Render a clip to MP4 using NVENC (GTX 1660 SUPER) or CPU with bt709 color & Visual QC 2.0."""
    if template and template in STYLE_TEMPLATES:
        tpl = STYLE_TEMPLATES[template]
        if subtitle_preset == "obsidian_minimal":
            subtitle_preset = tpl["subtitle_preset"]
        if transition == "fade" and tpl["transition"] == "none":
            transition = "none"

    # Permanently eliminate jarring white flash transition
    if str(transition).lower() == "flash":
        transition = "none"

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = get_canvas_dimensions(aspect)
    dur = max(1.0, end_sec - start_sec)
    src_info = probe_media(video_path)
    src_w = int(src_info.get("width") or 1920)
    src_h = int(src_info.get("height") or 1080)

    work_dir = out_mp4.parent / f".work_{out_mp4.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    check_cancelled(cancel_event)
    # For one contiguous range keep captions on the output clock, and seek the
    # original directly for visual analysis and final encoding. This avoids an
    # intermediate H.264 + AAC generation and a second decode.
    from ..core.resources import guard
    try:
        guard(cancel_event, min_ram_gb=0.75)
    except TypeError:
        guard(cancel_event)
    direct = bool(source_segments and len(source_segments)==1 and not remove_silence and not cut_ranges)
    offset = source_segments[0]["start"] if direct else 0.
    # A contiguous original range uses absolute transcript times. Only the
    # input seek changes, not the clock used by analysis or captions.
    direct_range = not source_segments and not remove_silence and not cut_ranges
    seek_start = start_sec if direct_range else offset
    if source_segments and not direct:
        assembled = work_dir / "trimmed.mp4"
        _assemble_segments(video_path, source_segments, assembled, cancel_event=cancel_event)
        video_path = assembled

    # Real webcam detection (MediaPipe BlazeFace + liveness check) + Adaptive Smart Framing
    check_cancelled(cancel_event)
    face_info = detect_face_track(video_path, start_sec+offset, end_sec+offset, sample_fps=1.2)
    check_cancelled(cancel_event)
    framing_plan = analyze_scene_framing(video_path, start_sec+offset, end_sec+offset, game_hint=game_hint, face_info=face_info)
    has_real_cam = bool(face_info.get("is_real_webcam")) or (cam1_crop is not None)
    if source_segments:
        if layout in ("circle_cam", "top_cam", "bottom_cam", "fixed_split", "dual_cam") and not has_real_cam:
            raise ValueError("Camera crop required for this layout")
        if layout == "dual_cam" and not (cam2_crop or face_info.get("cam2_crop")):
            raise ValueError("Second camera crop required")
        for region in custom_regions or []:
            if region["id"] == "cam1" and not has_real_cam:
                raise ValueError("Camera crop required")
            if region["id"] == "cam2" and not (cam2_crop or face_info.get("cam2_crop")):
                raise ValueError("Second camera crop required")
    resolved_layout = (
        layout
        if force_layout
        else normalize_layout_id(layout, has_webcam=has_real_cam, game_hint=game_hint, framing_plan=framing_plan)
    )
    eff_game_zoom = (
        float(game_zoom)
        if game_zoom is not None
        else (float(framing_plan.get("recommended_zoom", 1.0)) if resolved_layout in ("blur_backdrop", "fit_16_9") else 1.0)
    )
    clean_roi = game_crop or (framing_plan.get("clean_game_roi") if trim_stream_borders else None)

    # VANTA 1.1.2 Intelligent Intra-Clip Composition Switching (dialogue wide <-> combat fullscreen/zoom)
    dyn_comp_info: dict[str, Any] = {"enabled": False, "segments": []}
    if composition_segments and len(composition_segments) == 1 and source_segments:
        resolved_layout = composition_segments[0]["layout"]
        eff_game_zoom = composition_segments[0]["game_zoom"]
        framing_plan["focus_cx_norm"] = composition_segments[0]["focus_cx_norm"]
    elif composition_segments and len(composition_segments) >= 2:
        dyn_comp_info = {"enabled": True, "segments": composition_segments, "reason": "explicit_segments"}
    elif enable_dynamic_composition and not has_real_cam and aspect == "9:16":
        visual_transcript = transcript
        if direct:
            from copy import deepcopy
            from ..ingest.stream import shift
            visual_transcript = deepcopy(transcript)
            for segment in visual_transcript.get("segments",[]):
                shift(segment,offset)
        dyn_comp_info = analyze_intra_clip_segments(
            video_path,
            start_sec+offset,
            end_sec+offset,
            transcript=visual_transcript,
            game_hint=game_hint,
            face_info=face_info,
        )

    # Bounded Visual QC 2.2 auto-remediation loop (max 2 attempts)
    cur_remove_silence = bool(remove_silence)
    cur_sub_scale = float(subtitle_scale)
    cur_transition = str(transition)
    if rotate_banners and not banners:
        cur_banners = build_rotating_profile_banners(
            load_profile(), layout_id=resolved_layout, aspect=aspect, clip_dur=dur
        )
    else:
        cur_banners = list(banners or [])
    cur_layout = resolved_layout
    last_qc: dict[str, Any] = {}
    last_meta: dict[str, Any] = {}

    for attempt in range(2 if auto_qc_fix else 1):
        keep_ranges = detect_keep_ranges(video_path, start_sec, end_sec) if cur_remove_silence else [(0.0, dur)]
        keep_ranges = _subtract_cuts(keep_ranges, cut_ranges)

        trimmed_src = work_dir / "trimmed.mp4"
        if source_segments or direct_range:
            trimmed_src = video_path
        elif len(keep_ranges) <= 1:
            r0, r1 = keep_ranges[0]
            res_trim = run_cancellable_subprocess(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-y",
                    "-ss",
                    f"{start_sec + r0:.3f}",
                    "-t",
                    f"{max(0.5, r1 - r0):.3f}",
                    "-i",
                    str(video_path),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "18",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-pix_fmt",
                    "yuv420p",
                    str(trimmed_src),
                ],
                cancel_event=cancel_event,
            )
            if res_trim.returncode != 0:
                raise RuntimeError(f"FFmpeg trim failed ({res_trim.returncode}): {str(res_trim.stderr)[-500:]}")
        else:
            v_parts, a_parts = [], []
            for idx, (r0, r1) in enumerate(keep_ranges):
                d_seg = max(0.25, r1 - r0)
                v_parts.append(f"[0:v]trim=start={r0:.3f}:duration={d_seg:.3f},setpts=PTS-STARTPTS[v{idx}]")
                a_parts.append(f"[0:a]atrim=start={r0:.3f}:duration={d_seg:.3f},asetpts=PTS-STARTPTS[a{idx}]")
            concat_in = "".join(f"[v{i}][a{i}]" for i in range(len(keep_ranges)))
            fc = ";".join(v_parts + a_parts) + f";{concat_in}concat=n={len(keep_ranges)}:v=1:a=1[outv][outa]"
            res_trim = run_cancellable_subprocess(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-y",
                    "-ss",
                    f"{start_sec:.3f}",
                    "-t",
                    f"{dur + 0.5:.3f}",
                    "-i",
                    str(video_path),
                    "-filter_complex",
                    fc,
                    "-map",
                    "[outv]",
                    "-map",
                    "[outa]",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "18",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-pix_fmt",
                    "yuv420p",
                    str(trimmed_src),
                ],
                cancel_event=cancel_event,
            )
            if res_trim.returncode != 0:
                raise RuntimeError(f"FFmpeg concat trim failed ({res_trim.returncode}): {str(res_trim.stderr)[-500:]}")

        trimmed_info = {"duration":dur} if direct or direct_range else probe_media(trimmed_src)
        trimmed_dur = max(1.0, float(trimmed_info.get("duration") or dur))

        # Step 2: Compute exact Layout Studio geometry with Adaptive Smart Framing
        geometry = compute_layout_geometry(
            cur_layout,
            aspect=aspect,
            src_w=src_w,
            src_h=src_h,
            split_ratio=split_ratio,
            cam1_crop=cam1_crop,
            cam2_crop=cam2_crop,
            custom_regions=custom_regions,
            face_info=face_info,
            game_crop=clean_roi,
            game_zoom=eff_game_zoom,
        )

        # Step 3: Smart Captions (pixel-measured, max 2 lines, zero-jump, layout-aware safe zone)
        ass_path = work_dir / "captions.ass"
        sz_cfg = SAFE_ZONES.get(safe_zone_platform, SAFE_ZONES["tiktok"])
        sub_metrics: dict[str, Any] | None = None
        if add_subtitles and ((transcript.get("segments") or []) or custom_subtitles):
            sub_metrics = measure_subtitle_bounds(
                transcript,
                start_sec,
                end_sec,
                width=target_w,
                height=target_h,
                preset=subtitle_preset,
                font_scale=cur_sub_scale,
                safe_bottom_ratio=float(sz_cfg["bottom"]),
                position_bottom=caption_bottom,
                layout_id=cur_layout,
                custom_segments=custom_subtitles,
                game_zoom=eff_game_zoom,
            )
            style = caption_style or {}
            rgb = style.get("color")
            generate_word_highlight_ass(
                transcript,
                start_sec,
                end_sec,
                ass_path,
                width=target_w,
                height=target_h,
                keep_ranges=keep_ranges if (cur_remove_silence or cut_ranges) else None,
                highlight_color=caption_highlight,
                studio_style=style, font_name=style.get("font"),
                base_color="&H00"+rgb[5:7]+rgb[3:5]+rgb[1:3] if rgb else None,
                preset=subtitle_preset,
                censor_profanity=censor_profanity,
                custom_segments=custom_subtitles,
                font_scale=cur_sub_scale,
                safe_bottom_ratio=float(sz_cfg["bottom"]),
                position_bottom=caption_bottom,
                layout_id=cur_layout,
                game_zoom=eff_game_zoom,
            )

        if studio and add_subtitles and (not ass_path.is_file() or
                "Dialogue:" not in ass_path.read_text(encoding="utf-8-sig")):
            raise ValueError("Нет реплик в выбранном интервале")
        # Step 4: Assemble FFmpeg inputs & unified filtergraph
        seek = ["-ss",f"{seek_start:.6f}","-t",f"{dur:.6f}"] if direct or direct_range else []
        cmd = ["ffmpeg","-nostdin","-y",*seek,"-i",str(trimmed_src)]
        next_input_idx = 1

        use_pan = bool(enable_dynamic_pan and framing_plan.get("dynamic_pan"))
        use_dyn_comp = bool(dyn_comp_info.get("enabled") and len(dyn_comp_info.get("segments") or []) >= 2 and not cur_remove_silence and not cut_ranges)
        if use_dyn_comp:
            segs = dyn_comp_info["segments"]
            # Clamp final segment end to exact trimmed_dur
            segs_adj = [dict(s) for s in segs]
            segs_adj[-1]["end"] = round(trimmed_dur, 3)
            layout_in_args, layout_fg, next_input_idx = build_dynamic_composition_filtergraph(
                segs_adj,
                aspect=aspect,
                src_w=src_w,
                src_h=src_h,
                work_dir=work_dir,
                clean_roi=clean_roi,
                in_label="0:v",
                out_label="vlayout",
                extra_input_start_idx=next_input_idx,
            )
        else:
            layout_in_args, layout_fg, next_input_idx = build_layout_filtergraph(
                geometry,
                work_dir=work_dir,
                in_label="0:v",
                out_label="vlayout",
                extra_input_start_idx=next_input_idx,
                focus_cx_norm=.5 if studio and not use_pan else float(framing_plan.get("focus_cx_norm", 0.5)),
                pan_start_cx=float(framing_plan["pan_start_cx"]) if use_pan else None,
                pan_end_cx=float(framing_plan["pan_end_cx"]) if use_pan else None,
                clip_dur=trimmed_dur,
            )
        cmd.extend(layout_in_args)

        use_sfx = add_sfx and sfx_style != "none"
        sfx_input_idx = None
        if use_sfx:
            sfx_pack = ensure_sfx_pack()
            sfx_key = sfx_style if sfx_style in sfx_pack else "whoosh"
            cmd.extend(["-i", str(sfx_pack[sfx_key])])
            sfx_input_idx = next_input_idx
            next_input_idx += 1

        cue_inputs = []
        if cues:
            pack = ensure_sfx_pack()
            for cue in cues:
                cmd.extend(["-i", str(pack[cue["style"]])])
                cue_inputs.append((next_input_idx, int(round(1000 * cue["at"]))))
                next_input_idx += 1
        use_music = bool(music_rights_confirmed and music_path and Path(music_path).exists())
        music_input_idx = None
        if use_music and music_path:
            cmd.extend(["-stream_loop", "-1", "-i", str(music_path)])
            music_input_idx = next_input_idx
            next_input_idx += 1

        post_filters: list[str] = []
        # Subtle punch zoom ONLY on fullscreen if requested (never distorts fit_16_9 / blur_backdrop HUD)
        if add_zoom and resolved_layout == "fullscreen":
            up_w = int(target_w * 1.05) // 2 * 2
            up_h = int(target_h * 1.05) // 2 * 2
            post_filters.append(
                f"scale={up_w}:{up_h},crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
            )
        fade_out_t = max(0.2, trimmed_dur - 0.30)
        if cur_transition == "fade":
            post_filters.append(f"fade=t=in:st=0:d=0.25,fade=t=out:st={fade_out_t:.2f}:d=0.30")
        if add_subtitles and ass_path.exists():
            post_filters.append(f"ass={ass_path.name}")

        fc_parts: list[str] = [layout_fg]
        if post_filters:
            fc_parts.append(f"[vlayout]{','.join(post_filters)}[vbase]")
        else:
            fc_parts.append("[vlayout]null[vbase]")

        cur_v_label = "vbase"
        layer_boxes: list[dict[str, Any]] = []

        # Step 4b: Social Banners (with adaptive +20-26% enlargement & smooth rotating transitions)
        # When dynamic composition switches between blur_backdrop and fullscreen, place banner safely
        # in the top band (never overlapping gameplay in either segment)
        bnr_geom_for_scale = geometry
        if use_dyn_comp:
            max_z = max(float(s.get("game_zoom", 1.0)) for s in dyn_comp_info["segments"] if s.get("layout") == "blur_backdrop") if any(s.get("layout") == "blur_backdrop" for s in dyn_comp_info["segments"]) else 1.0
            bnr_geom_for_scale = compute_layout_geometry(
                "blur_backdrop", aspect=aspect, src_w=src_w, src_h=src_h, game_crop=clean_roi, game_zoom=max_z
            )
        if studio:
            # One stable z-order across every visual track. Label indices are input IDs.
            # Studio freezes template substitutions when adding a layer.
            resolved_overlays = list(overlays or [])
            bnr_boxes = []
            surfaces = [(kind,l) for kind,items in (("banner",cur_banners),("sticker",stickers),("overlay",resolved_overlays))
                        for l in items or []]
            for kind, layer in sorted(surfaces,key=lambda pair:pair[1]["z_index"]):
                common = (target_w,target_h,trimmed_dur,work_dir,next_input_idx,cur_v_label)
                if kind == "banner":
                    args, chains, label, nxt, boxes = _build_banners_ffmpeg_plan([dict(layer,studio=True)], *common)
                    bnr_boxes.extend(boxes)
                elif kind == "sticker":
                    args, chains, label, nxt = build_stickers_ffmpeg_plan([layer], *common)
                else:
                    args, chains, label = build_overlay_ffmpeg_plan([layer], *common)
                    nxt = next_input_idx + args.count("-i")
                if not chains or not args or label == cur_v_label:
                    raise ValueError("Не удалось добавить обязательный слой " + layer["id"])
                cmd.extend(args)
                fc_parts.extend(chains)
                next_input_idx, cur_v_label = nxt, label
            layer_boxes.extend(bnr_boxes)
        else:
            bnr_in, bnr_chains, cur_v_label, next_input_idx, bnr_boxes = _build_banners_ffmpeg_plan(
                cur_banners,
                target_w,
                target_h,
                trimmed_dur,
                work_dir,
                next_input_idx,
                cur_v_label,
                layout_id="blur_backdrop" if use_dyn_comp else cur_layout,
                geometry=bnr_geom_for_scale,
            )
            cmd.extend(bnr_in)
            fc_parts.extend(bnr_chains)
            layer_boxes.extend(bnr_boxes)

            # Step 4c: Motion Studio Animated Stickers
            stk_in, stk_chains, cur_v_label, next_input_idx = build_stickers_ffmpeg_plan(
                stickers or [], target_w, target_h, trimmed_dur, work_dir, next_input_idx, cur_v_label
            )
            cmd.extend(stk_in)
            fc_parts.extend(stk_chains)

            # Step 4d: Custom Branding Overlays
            resolved_overlays = resolve_overlay_placeholders(overlays or [], load_profile(), clip_title=clip_title)
            ov_in, ov_chains, cur_v_label = build_overlay_ffmpeg_plan(
                resolved_overlays, target_w, target_h, trimmed_dur, work_dir, next_input_idx, cur_v_label
            )
            cmd.extend(ov_in)
            fc_parts.extend(ov_chains)

        fc_parts.append(
            f"[{cur_v_label}]format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709[vout]"
        )

        # Audio chain
        a_chain: list[str] = []
        if denoise_audio:
            a_chain.append("afftdn=nf=-25")
        if normalize_audio:
            a_chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
        if abs(float(volume_gain) - 1.0) > 0.02:
            a_chain.append(f"volume={max(0.1, min(3.0, float(volume_gain))):.2f}")
        a_prep = ",".join(a_chain) if a_chain else "anull"

        audio_mix_labels: list[str] = ["[aprep]"]
        fc_parts.append(f"[0:a]{a_prep}[aprep]")
        for idx, delay in cue_inputs:
            fc_parts.append(f"[{idx}:a]volume=0.18,adelay={delay}:all=1[cue{idx}]")
            audio_mix_labels.append(f"[cue{idx}]")
        if use_sfx and sfx_input_idx is not None:
            fc_parts.append(f"[{sfx_input_idx}:a]volume=0.18,adelay=120|120[sfx]")
            audio_mix_labels.append("[sfx]")
        if use_music and music_input_idx is not None:
            mv = max(0.02, min(0.5, float(music_volume)))
            fc_parts.append(f"[{music_input_idx}:a]atrim=0:{trimmed_dur:.3f},volume={mv:.2f}[bgm]")
            audio_mix_labels.append("[bgm]")
        if len(audio_mix_labels) > 1:
            fc_parts.append(f"{''.join(audio_mix_labels)}amix=inputs={len(audio_mix_labels)}:duration=first:dropout_transition=2[aout]")
        else:
            fc_parts[-1] = f"[0:a]{a_prep}[aout]"

        hw = get_system_status()
        encoder = "h264_nvenc" if (use_nvenc and hw.gpu.nvenc_h264 and hw.gpu.vram_free_mb>=512) else "libx264"
        enc_args = (
            ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21", "-b:v", "8M", "-maxrate", "12M"]
            if encoder == "h264_nvenc"
            else ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]
        )

        cmd.extend(
            [
                "-filter_complex",
                ";".join(fc_parts),
                "-map",
                "[vout]",
                "-map",
                "[aout]",
            ]
            + enc_args
            + [
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-pix_fmt",
                "yuv420p",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-movflags",
                "+faststart",
                str(out_mp4.with_suffix(".tmp.mp4")),
            ]
        )

        tmp_mp4 = out_mp4.with_suffix(".tmp.mp4")
        tmp_mp4.unlink(missing_ok=True)
        try:
            proc = run_cancellable_subprocess(cmd, cancel_event=cancel_event, cwd=str(work_dir))
            if proc.returncode and encoder == "h264_nvenc":
                check_cancelled(cancel_event)
                tmp_mp4.unlink(missing_ok=True)
                pos = cmd.index("-c:v")
                encoder = "libx264"
                cmd[pos:pos+len(enc_args)] = ["-c:v","libx264","-preset","fast","-crf","20"]
                proc = run_cancellable_subprocess(cmd,cancel_event=cancel_event,cwd=str(work_dir))
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg render failed ({proc.returncode}): {str(proc.stderr)[-700:]}")
            os.replace(tmp_mp4, out_mp4)
        except BaseException:
            tmp_mp4.unlink(missing_ok=True)
            raise

        last_qc = run_visual_qc_v2(
            out_mp4,
            expected_w=target_w,
            expected_h=target_h,
            planned_dur=dur if not cut_ranges else None,
            subtitle_metrics=sub_metrics,
            layer_boxes=layer_boxes,
            geometry=geometry,
            ass_path=ass_path if (add_subtitles and ass_path.exists()) else None,
        )
        last_meta = {
            "export_path": str(out_mp4),
            "encoder": encoder,
            "direct_seek": direct or direct_range,
            "ass_path": str(ass_path) if add_subtitles and sub_metrics and ass_path.is_file() else None,
            "aspect": aspect,
            "layout": cur_layout,
            "geometry": geometry,
            "framing_plan": framing_plan,
            "game_zoom": round(eff_game_zoom, 2),
            "subtitle_preset": subtitle_preset,
            "subtitle_scale": cur_sub_scale,
            "subtitle_metrics": sub_metrics,
            "transition": cur_transition,
            "sfx_style": sfx_style if use_sfx else "none",
            "add_zoom": add_zoom,
            "normalize_audio": normalize_audio,
            "denoise_audio": denoise_audio,
            "banners_rendered": len(cur_banners),
            "banner_boxes": bnr_boxes,
            "layer_boxes": layer_boxes,
            "stickers_rendered": len(stickers or []),
            "overlays_rendered": len(resolved_overlays),
            "face_found": bool(face_info.get("is_real_webcam")),
            "webcam_count": int(face_info.get("webcam_count") or 0),
            "cam_deduplicated": bool(geometry.get("cam_deduplicated")),
            "dynamic_composition": dyn_comp_info if use_dyn_comp else {"enabled": False, "segments": []},
            "keep_ranges": keep_ranges,
            "qc": last_qc,
            "qc_attempts": attempt + 1,
        }

        if last_qc.get("ok") or not auto_qc_fix or attempt >= 1:
            break

        # Auto-remediate critical QC issues before retry
        hints = set(last_qc.get("auto_fix_hints") or [])
        if "fallback_non_camera_layout" in hints and not force_layout:
            cur_layout = "blur_backdrop"
        if "disable_silence_removal" in hints:
            cur_remove_silence = False
        if "shrink_subtitles" in hints:
            cur_sub_scale = max(0.72, cur_sub_scale * 0.85)
        if "disable_transition_flash" in hints:
            cur_transition = "none"
        if "separate_overlapping_layers" in hints and len(cur_banners) > 1:
            for bi in range(1, len(cur_banners)):
                cur_banners[bi] = {**cur_banners[bi], "y": min(0.85, float(cur_banners[bi].get("y", 0.22)) + 0.08)}

    return last_meta
