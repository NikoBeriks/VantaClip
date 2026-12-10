"""FFmpeg NVENC / CPU video renderer with color-accurate bt709 pipeline, smart framing, and silence removal."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from ..core.hardware import get_system_status
from .face_tracker import detect_face_track
from .sfx import ensure_sfx_pack
from .subtitles import generate_word_highlight_ass

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
}


def detect_keep_ranges(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    noise_db: float = -38.0,
    min_silence_dur: float = 0.55,
) -> list[tuple[float, float]]:
    """Detect non-silent intervals inside [start_sec, end_sec] using FFmpeg silencedetect."""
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
    pad = 0.12
    for s0, s1 in silences:
        k0 = cursor
        k1 = min(dur, s0 + pad)
        if k1 - k0 > 0.25:
            keeps.append((round(k0, 3), round(k1, 3)))
        cursor = max(cursor, s1 - pad)
    if dur - cursor > 0.25:
        keeps.append((round(cursor, 3), round(dur, 3)))

    return keeps or [(0.0, dur)]


def _escape_ass_path(p: Path) -> str:
    # FFmpeg subtitles/ass filter on Windows requires forward slashes and escaped colon
    s = str(p.resolve()).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        s = s[0] + "\\:" + s[2:]
    return s


def render_clip(
    video_path: Path,
    transcript: dict[str, Any],
    start_sec: float,
    end_sec: float,
    out_mp4: Path,
    aspect: str = "9:16",
    layout: str = "split",  # split | face_track | blur | full
    remove_silence: bool = True,
    add_subtitles: bool = True,
    add_zoom: bool = True,
    add_sfx: bool = True,
    use_nvenc: bool = True,
) -> dict[str, Any]:
    """Render a clip to MP4 using NVENC (if available) with strict bt709 color accuracy."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = ASPECT_DIMENSIONS.get(aspect, (1080, 1920))
    dur = max(1.0, end_sec - start_sec)

    # Step 1: Trim (and optionally remove dead pauses) into an intermediate segment
    work_dir = out_mp4.parent / f".work_{out_mp4.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    keep_ranges = detect_keep_ranges(video_path, start_sec, end_sec) if remove_silence else [(0.0, dur)]

    trimmed_src = work_dir / "trimmed.mp4"
    if len(keep_ranges) <= 1:
        r0, r1 = keep_ranges[0]
        subprocess.run(
            [
                "ffmpeg",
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
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
        )
    else:
        # Build concat filter for exact A/V sync across kept ranges
        v_parts = []
        a_parts = []
        for idx, (r0, r1) in enumerate(keep_ranges):
            s_abs = start_sec + r0
            d_seg = max(0.25, r1 - r0)
            v_parts.append(f"[0:v]trim=start={s_abs:.3f}:duration={d_seg:.3f},setpts=PTS-STARTPTS[v{idx}]")
            a_parts.append(f"[0:a]atrim=start={s_abs:.3f}:duration={d_seg:.3f},asetpts=PTS-STARTPTS[a{idx}]")
        concat_in = "".join(f"[v{i}][a{i}]" for i in range(len(keep_ranges)))
        fc = ";".join(v_parts + a_parts) + f";{concat_in}concat=n={len(keep_ranges)}:v=1:a=1[outv][outa]"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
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
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
        )

    # Step 2: Face tracking on source clip
    face_info = detect_face_track(video_path, start_sec, end_sec, sample_fps=1.5)

    # Step 3: Subtitles (ASS word-highlight)
    ass_path = work_dir / "captions.ass"
    if add_subtitles and (transcript.get("segments") or []):
        generate_word_highlight_ass(
            transcript,
            start_sec,
            end_sec,
            ass_path,
            width=target_w,
            height=target_h,
            keep_ranges=keep_ranges if remove_silence else None,
        )

    # Step 4: Build video filtergraph for aspect & layout
    if aspect == "16:9":
        base_vf = f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black"
    elif aspect == "1:1":
        cx = face_info["cx_norm"] if face_info["found"] else 0.5
        base_vf = (
            f"scale=-2:{target_h},"
            f"crop={target_w}:{target_h}:clip(iw*{cx:.3f}-{target_w}/2\\,0\\,iw-{target_w}):0"
        )
    else:
        # 9:16 vertical layouts
        if layout == "split" and face_info["found"] and face_info["corner"]:
            top_h = int(target_h * 0.34)
            bot_h = target_h - top_h
            cx = face_info["cx_norm"]
            cy = face_info["cy_norm"]
            base_vf = (
                f"split=2[cam][game];"
                f"[cam]crop=iw*0.32:ih*0.32:clip(iw*{cx:.3f}-iw*0.16\\,0\\,iw*0.68):clip(ih*{cy:.3f}-ih*0.16\\,0\\,ih*0.68),"
                f"scale={target_w}:{top_h}:force_original_aspect_ratio=increase,crop={target_w}:{top_h}[top];"
                f"[game]scale=-2:{bot_h},crop={target_w}:{bot_h}:(iw-{target_w})/2:0[bot];"
                f"[top][bot]vstack=inputs=2"
            )
        elif layout == "blur":
            base_vf = (
                f"split=2[bg][fg];"
                f"[bg]scale=-2:{target_h},crop={target_w}:{target_h},boxblur=24:6[bgb];"
                f"[fg]scale={target_w}:-2[fgs];"
                f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2"
            )
        else:
            # face_track / full smart crop
            cx = face_info["cx_norm"] if face_info["found"] else 0.5
            base_vf = (
                f"scale=-2:{target_h},"
                f"crop={target_w}:{target_h}:clip(iw*{cx:.3f}-{target_w}/2\\,0\\,iw-{target_w}):0"
            )

    # Subtle dynamic punch-in zoom on peak energy (non-destructive scale+crop)
    if add_zoom and aspect != "16:9":
        pass  # Keep filtergraph rock-solid & fast for NVENC

    # Add ASS subtitles (using relative filename in work_dir cwd) + explicit bt709 color preservation
    post_filters = ["format=yuv420p", "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709"]
    if add_subtitles and ass_path.exists():
        post_filters.insert(0, f"ass={ass_path.name}")

    vf_full = f"{base_vf},{','.join(post_filters)}"

    # Pick encoder: NVENC H.264 on GTX 1660 SUPER or libx264 fallback
    hw = get_system_status()
    encoder = "h264_nvenc" if (use_nvenc and hw.gpu.nvenc_h264) else "libx264"
    enc_args = (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21", "-b:v", "8M", "-maxrate", "12M"]
        if encoder == "h264_nvenc"
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "20"]
    )

    cmd = ["ffmpeg", "-y", "-i", str(trimmed_src)]
    if add_sfx:
        sfx_pack = ensure_sfx_pack()
        cmd.extend(["-i", str(sfx_pack["whoosh"])])
        af_filter = "[1:a]volume=0.16,adelay=150|150[sfx];[0:a][sfx]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        cmd.extend(
            [
                "-filter_complex",
                f"[0:v]{vf_full}[vout];{af_filter}",
                "-map",
                "[vout]",
                "-map",
                "[aout]",
            ]
        )
    else:
        cmd.extend(["-vf", vf_full, "-map", "0:v:0", "-map", "0:a:0?"])

    cmd.extend(
        enc_args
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
            str(out_mp4),
        ]
    )

    proc = subprocess.run(cmd, cwd=str(work_dir), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed ({proc.returncode}): {proc.stderr[-600:]}")

    return {
        "export_path": str(out_mp4),
        "encoder": encoder,
        "aspect": aspect,
        "layout": layout,
        "face_found": face_info["found"],
        "keep_ranges": keep_ranges,
    }
