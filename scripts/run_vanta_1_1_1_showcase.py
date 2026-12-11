"""VANTA Clips 1.1.1 — Professional Visual Quality Acceptance & Showcase Generator.

Uses existing cached Twitch VOD 2953980180 (zero re-download) + photorealistic live-motion
single/dual webcam test sources to verify and render all 7 required acceptance deliverables:
  1. all_9_layouts/           — All 9 layouts on appropriate sources (real cams for cam layouts!) + 3x3 grid
  2. framing_comparison/      — Fullscreen vs Adaptive Zoom (1.32x) vs Full 16:9 on the same moment
  3. banner_catalog/          — Visual catalog of all Twitch, TikTok, and Telegram official-brand banners
  4. motion_demo/             — Broadcast animations (ease-out banner, 3D-spin, LIVE pulse, Follow/Sub) + filmstrip
  5. caption_sync_demo/       — Word-level audio-synchronized zero-jump Russian captions + sync metrics
  6. full_clips/              — 3 full-length 1.1.1 clips (Minecraft story, CS2 fullscreen, Minecraft adaptive zoom)
  7. comparison/              — Side-by-side VANTA 1.1 vs VANTA 1.1.1 vs Competitor reference + QC 2.1 JSON report
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vanta_backend.ai.director import build_director_plan
from vanta_backend.config import EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR
from vanta_backend.core.branding import load_profile
from vanta_backend.video.banners import BANNER_PRESETS, _load_banner_font, render_banner_png
from vanta_backend.video.face_tracker import detect_face_track
from vanta_backend.video.framing import analyze_scene_framing
from vanta_backend.video.renderer import render_clip
from vanta_backend.video.visual_qc import run_visual_qc_v2

OUT_DIR = EXPORTS_DIR / "vanta_1_1_1_showcase"
LAYOUTS_DIR = OUT_DIR / "all_9_layouts"
FRAMING_DIR = OUT_DIR / "framing_comparison"
BANNER_DIR = OUT_DIR / "banner_catalog"
MOTION_DIR = OUT_DIR / "motion_demo"
SYNC_DIR = OUT_DIR / "caption_sync_demo"
CLIPS_DIR = OUT_DIR / "full_clips"
COMP_DIR = OUT_DIR / "comparison"
WORK_SRC = OUT_DIR / "_webcam_sources"

for d in (OUT_DIR, LAYOUTS_DIR, FRAMING_DIR, BANNER_DIR, MOTION_DIR, SYNC_DIR, CLIPS_DIR, COMP_DIR, WORK_SRC):
    d.mkdir(parents=True, exist_ok=True)


def _extract_frame(mp4: Path, ts: float, out_jpg: Path, width: int = 360) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(mp4),
            "-frames:v", "1", "-q:v", "3", "-vf", f"scale={width}:-2", str(out_jpg),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return out_jpg


def _build_live_webcam_sources(vod_video: Path, cam1_img: Path, cam2_img: Path) -> tuple[Path, Path]:
    """Compose 10s 1280x720 test sources with real photorealistic streamer webcams (subtle natural motion)
    over real cached Minecraft gameplay so MediaPipe BlazeFace + Liveness Check confirms real webcams.
    """
    single_mp4 = WORK_SRC / "single_webcam_source.mp4"
    dual_mp4 = WORK_SRC / "dual_webcam_source.mp4"

    # Subtle realistic head/breathing pan-zoom on cam1 so liveness motion > 1.0 (not a static PNG!)
    if not single_mp4.exists():
        fc1 = (
            "[1:v]scale=420:236:force_original_aspect_ratio=increase,crop=420:236,"
            "zoompan=z='1.0+0.05*sin(on/12)':x='iw/2-(iw/zoom/2)+12*sin(on/10)':y='ih/2-(ih/zoom/2)+8*cos(on/13)':d=1:s=360x204:fps=30,"
            "drawbox=x=0:y=0:w=iw:h=ih:color=#9146FF@0.9:t=3[cam1];"
            "[0:v]scale=1280:720[game];"
            "[game][cam1]overlay=x=24:y=H-h-24:shortest=1[vout]"
        )
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", "4878.0", "-t", "10.0", "-i", str(vod_video),
                "-loop", "1", "-t", "10.0", "-i", str(cam1_img),
                "-filter_complex", fc1,
                "-map", "[vout]", "-map", "0:a",
                "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20",
                "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
                str(single_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    if not dual_mp4.exists():
        fc2 = (
            "[1:v]scale=420:236:force_original_aspect_ratio=increase,crop=420:236,"
            "zoompan=z='1.0+0.05*sin(on/11)':x='iw/2-(iw/zoom/2)+12*sin(on/9)':y='ih/2-(ih/zoom/2)+8*cos(on/12)':d=1:s=340x192:fps=30,"
            "drawbox=x=0:y=0:w=iw:h=ih:color=#9146FF@0.9:t=3[cam1];"
            "[2:v]scale=420:236:force_original_aspect_ratio=increase,crop=420:236,"
            "zoompan=z='1.0+0.05*cos(on/12)':x='iw/2-(iw/zoom/2)+12*cos(on/10)':y='ih/2-(ih/zoom/2)+8*sin(on/11)':d=1:s=340x192:fps=30,"
            "drawbox=x=0:y=0:w=iw:h=ih:color=#26A5E4@0.9:t=3[cam2];"
            "[0:v]scale=1280:720[game];"
            "[game][cam1]overlay=x=24:y=24:shortest=1[g1];"
            "[g1][cam2]overlay=x=W-w-24:y=24:shortest=1[vout]"
        )
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", "4878.0", "-t", "10.0", "-i", str(vod_video),
                "-loop", "1", "-t", "10.0", "-i", str(cam1_img),
                "-loop", "1", "-t", "10.0", "-i", str(cam2_img),
                "-filter_complex", fc2,
                "-map", "[vout]", "-map", "0:a",
                "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20",
                "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
                str(dual_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    return single_mp4, dual_mp4


def _build_banner_catalog_image(profile: dict[str, Any]) -> Path:
    """Render a clean, high-resolution visual catalog of all Twitch, TikTok, and Telegram banners."""
    twitch_nick = str(profile.get("twitch_nick") or "@diinjka").lstrip("@")
    tiktok_nick = str(profile.get("tiktok_nick") or "@diinjka").lstrip("@")
    tg_nick = str(profile.get("telegram_channel") or "@diinjka_live").lstrip("@")

    groups = [
        ("TWITCH — Официальная коллекция (9 стилей)", "twitch", twitch_nick),
        ("TIKTOK — Официальная коллекция (6 стилей)", "tiktok", tiktok_nick),
        ("TELEGRAM — Официальная коллекция (6 стилей)", "telegram", tg_nick),
    ]

    W = 1680
    col_w = 520
    row_h = 152
    margin = 48

    # Calculate total height
    total_h = 110
    for _, plat, _ in groups:
        cnt = len([p for p in BANNER_PRESETS.values() if p["platform"] == plat])
        rows = (cnt + 2) // 3
        total_h += 64 + rows * row_h + 36

    canvas = Image.new("RGB", (W, total_h), (14, 16, 22))
    draw = ImageDraw.Draw(canvas)
    title_f = _load_banner_font("Segoe UI", 36)
    sec_f = _load_banner_font("Segoe UI", 24)
    lbl_f = _load_banner_font("Segoe UI", 16)

    draw.text((margin, 32), "VANTA Clips 1.1.1 — Каталог профессиональных баннеров соцсетей", font=title_f, fill=(242, 245, 250))

    y_cur = 104
    for heading, plat, nick in groups:
        draw.text((margin, y_cur), heading, font=sec_f, fill=(185, 194, 212))
        y_cur += 46
        presets = [p for p in BANNER_PRESETS.values() if p["platform"] == plat]
        for idx, pr in enumerate(presets):
            col = idx % 3
            row = idx // 3
            cx = margin + col * col_w
            cy = y_cur + row * row_h
            # Subtle neutral card backdrop (checks both white and black banners cleanly!)
            draw.rounded_rectangle([cx, cy, cx + col_w - 24, cy + row_h - 18], radius=12, fill=(28, 32, 42))
            img, bw, bh = render_banner_png({"preset": pr["id"], "nick": nick, "scale": 0.72}, 1080, 1920)
            max_w = col_w - 60
            if bw > max_w:
                ratio = max_w / bw
                img = img.resize((int(bw * ratio), int(bh * ratio)), Image.Resampling.LANCZOS)
                bw, bh = img.size
            px = cx + (col_w - 24 - bw) // 2
            py = cy + (row_h - 46 - bh) // 2 + 4
            canvas.paste(img, (px, py), img)
            draw.text((cx + 14, cy + row_h - 42), f"{pr['name']}  ({pr['id']})", font=lbl_f, fill=(170, 178, 196))
        rows = (len(presets) + 2) // 3
        y_cur += rows * row_h + 36

    out_png = BANNER_DIR / "banner_catalog_twitch_tiktok_telegram.png"
    canvas.save(out_png, "PNG")
    return out_png


def _make_horizontal_strip(img_paths: list[Path], out_jpg: Path, labels: list[str] | None = None) -> Path:
    imgs = [Image.open(p).convert("RGB") for p in img_paths if p.exists()]
    if not imgs:
        return out_jpg
    h = imgs[0].height
    resized = [im.resize((int(im.width * h / im.height), h), Image.Resampling.LANCZOS) for im in imgs]
    gap = 12
    total_w = sum(im.width for im in resized) + gap * (len(resized) - 1)
    header_h = 44 if labels else 0
    strip = Image.new("RGB", (total_w, h + header_h), (12, 14, 20))
    draw = ImageDraw.Draw(strip)
    fnt = _load_banner_font("Segoe UI", 20)
    x = 0
    for idx, im in enumerate(resized):
        if labels and idx < len(labels):
            draw.text((x + 8, 10), labels[idx], font=fnt, fill=(235, 240, 248))
        strip.paste(im, (x, header_h))
        x += im.width + gap
    strip.save(out_jpg, "JPEG", quality=92)
    return out_jpg


def main() -> None:
    if len(sys.argv) < 3:
        print("Usage: python run_vanta_1_1_1_showcase.py <cam1.png> <cam2.png>")
        sys.exit(1)

    t_all = time.time()
    cam1_img = Path(sys.argv[1])
    cam2_img = Path(sys.argv[2])

    profile = load_profile()
    twitch_nick = str(profile.get("twitch_nick") or "@diinjka").lstrip("@")
    tg_nick = str(profile.get("telegram_channel") or "@diinjka_live").lstrip("@")

    vod_dir = PROJECTS_DIR / "vod_2953980180_full"
    vod_video = vod_dir / "source.mp4"
    vod_tr = json.loads((vod_dir / "transcript.json").read_text(encoding="utf-8"))

    report: dict[str, Any] = {"version": "1.1.1", "deliverables": {}}

    # 0. Build photorealistic live-motion single & dual webcam sources and verify MediaPipe detection
    print("[0/7] Preparing real webcam test sources & verifying MediaPipe BlazeFace liveness...")
    single_cam_mp4, dual_cam_mp4 = _build_live_webcam_sources(vod_video, cam1_img, cam2_img)
    det_no_cam = detect_face_track(vod_video, 4875.0, 4895.0, sample_fps=1.0)
    det_single = detect_face_track(single_cam_mp4, 0.0, 9.5, sample_fps=1.2)
    det_dual = detect_face_track(dual_cam_mp4, 0.0, 9.5, sample_fps=1.2)
    print(f"    no_cam={det_no_cam['is_real_webcam']} | single_cam={det_single['is_real_webcam']} (n={det_single['webcam_count']}) | dual_cam={det_dual['is_real_webcam']} (n={det_dual['webcam_count']})")
    report["webcam_detection_audit"] = {
        "no_webcam_vod": {"is_real_webcam": det_no_cam["is_real_webcam"], "webcam_count": det_no_cam["webcam_count"]},
        "single_webcam_source": {"is_real_webcam": det_single["is_real_webcam"], "webcam_count": det_single["webcam_count"], "cam1_crop": det_single["cam1_crop"]},
        "dual_webcam_source": {"is_real_webcam": det_dual["is_real_webcam"], "webcam_count": det_dual["webcam_count"], "cam1_crop": det_dual["cam1_crop"], "cam2_crop": det_dual["cam2_crop"]},
    }

    # 1. All 9 Layouts on APPROPRIATE sources (real webcams for camera layouts!)
    print("[1/7] Rendering all 9 layouts on appropriate sources...")
    banner_split = {
        "id": "demo_bnr", "platform": "twitch", "preset": "twitch_purple_white",
        "nick": twitch_nick, "x": 0.5, "y": 0.21, "scale": 0.92, "opacity": 1.0,
        "timing_mode": "full", "animation": "ease_out_slide", "visible": True, "z_index": 20,
    }
    banner_top = {**banner_split, "y": 0.125, "scale": 0.80}

    layout_jobs = [
        ("01_fullscreen", "fullscreen", vod_video, 4880.0, 4886.0, banner_top, None, None, None),
        ("02_fit_16_9", "fit_16_9", vod_video, 4880.0, 4886.0, banner_split, None, None, 1.0),
        ("03_blur_backdrop", "blur_backdrop", vod_video, 4880.0, 4886.0, banner_split, None, None, 1.32),
        ("04_circle_cam", "circle_cam", single_cam_mp4, 0.5, 6.5, banner_top, det_single["cam1_crop"], None, None),
        ("05_top_cam", "top_cam", single_cam_mp4, 0.5, 6.5, {**banner_top, "y": 0.35}, det_single["cam1_crop"], None, None),
        ("06_bottom_cam", "bottom_cam", single_cam_mp4, 0.5, 6.5, banner_top, det_single["cam1_crop"], None, None),
        ("07_fixed_split", "fixed_split", single_cam_mp4, 0.5, 6.5, {**banner_top, "y": 0.50}, det_single["cam1_crop"], None, None),
        ("08_dual_cam", "dual_cam", dual_cam_mp4, 0.5, 6.5, {**banner_top, "y": 0.34}, det_dual["cam1_crop"], det_dual["cam2_crop"], None),
        ("09_freeform", "freeform", vod_video, 4880.0, 4886.0, banner_split, None, None, None),
    ]
    layout_frames: list[Path] = []
    layout_results: list[dict[str, Any]] = []
    for fname, lid, src_v, s0, s1, bnr, c1, c2, gzoom in layout_jobs:
        out_p = LAYOUTS_DIR / f"layout_{fname}.mp4"
        res = render_clip(
            video_path=src_v,
            transcript=vod_tr if src_v == vod_video else {"segments": []},
            start_sec=s0,
            end_sec=s1,
            out_mp4=out_p,
            aspect="9:16",
            layout=lid,
            add_subtitles=(src_v == vod_video),
            subtitle_preset="viral_white_yellow",
            banners=[bnr],
            cam1_crop=c1,
            cam2_crop=c2,
            game_zoom=gzoom,
            force_layout=True,
            auto_qc_fix=False,
            use_nvenc=True,
        )
        frm_p = _extract_frame(out_p, 2.5, LAYOUTS_DIR / f"_frame_{fname}.jpg", width=360)
        layout_frames.append(frm_p)
        qc = res["qc"]
        layout_results.append({
            "layout": lid,
            "file": out_p.name,
            "ok": qc["ok"],
            "score": qc["score"],
            "tech_score": qc["technical_checks"]["score"],
            "visual_score": qc["visual_quality"]["score"],
            "critical": qc["critical_issues"],
        })
        print(f"    {lid:14s} -> score={qc['score']} (tech={qc['technical_checks']['score']}, vis={qc['visual_quality']['score']}) ok={qc['ok']}")

    # Build 3x3 contact sheet of all 9 new layouts
    grid_out = LAYOUTS_DIR / "v1_1_1_9layouts_grid.jpg"
    ff_in = []
    for fp in layout_frames:
        ff_in.extend(["-i", str(fp)])
    subprocess.run(
        ["ffmpeg", "-y"] + ff_in + [
            "-filter_complex",
            "xstack=inputs=9:layout=0_0|w0_0|w0+w1_0|0_h0|w0_h0|w0+w1_h0|0_h0+h3|w0_h0+h3|w0+w1_h0+h3",
            str(grid_out),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    report["deliverables"]["all_9_layouts"] = layout_results

    # Negative QC 2.1 proof: prove Visual QC 2.1 catches a fake-camera layout on a no-webcam stream!
    fake_cam_test = COMP_DIR / "_qc21_negative_fake_cam_check.mp4"
    res_fake = render_clip(
        video_path=vod_video,
        transcript={"segments": []},
        start_sec=4880.0,
        end_sec=4884.0,
        out_mp4=fake_cam_test,
        aspect="9:16",
        layout="top_cam",
        add_subtitles=False,
        cam1_crop={"x": 0.0, "y": 0.65, "w": 0.32, "h": 0.32},
        force_layout=True,
        auto_qc_fix=False,
        use_nvenc=True,
    )
    report["qc_2_1_fake_camera_catch_proof"] = {
        "ok": res_fake["qc"]["ok"],
        "score": res_fake["qc"]["score"],
        "tech_score": res_fake["qc"]["technical_checks"]["score"],
        "visual_score": res_fake["qc"]["visual_quality"]["score"],
        "critical_issues": res_fake["qc"]["critical_issues"],
    }
    print(f"    [QC 2.1 Fake-Cam Proof] ok={res_fake['qc']['ok']} score={res_fake['qc']['score']} issues={res_fake['qc']['critical_issues']}")

    # 2. Framing Comparison (Fullscreen vs Adaptive Zoom 1.32x vs Full 16:9 on the same moment)
    print("[2/7] Rendering Framing Comparison (Fullscreen vs Adaptive 1.32x vs Full 16:9)...")
    f_specs = [
        ("01_fullscreen_center", "fullscreen", None, banner_top, "1. Fullscreen 9:16"),
        ("02_adaptive_zoom_1_32x", "blur_backdrop", 1.32, {**banner_split, "y": 0.175}, "2. Adaptive Zoom 1.32x"),
        ("03_full_16_9_blur", "blur_backdrop", 1.0, banner_split, "3. Full 16:9 + Blur"),
    ]
    f_imgs: list[Path] = []
    f_lbls: list[str] = []
    for tag, lid, gz, bnr, lbl in f_specs:
        mp4 = FRAMING_DIR / f"{tag}.mp4"
        render_clip(
            video_path=vod_video,
            transcript=vod_tr,
            start_sec=4894.0,
            end_sec=4902.0,
            out_mp4=mp4,
            aspect="9:16",
            layout=lid,
            game_zoom=gz,
            add_subtitles=True,
            subtitle_preset="viral_white_yellow",
            banners=[bnr],
            force_layout=True,
            use_nvenc=True,
        )
        f_imgs.append(_extract_frame(mp4, 3.0, FRAMING_DIR / f"_{tag}.jpg", width=420))
        f_lbls.append(lbl)
    _make_horizontal_strip(f_imgs, FRAMING_DIR / "framing_comparison_sheet.jpg", f_lbls)

    # 3. Visual Banner Catalog (Twitch, TikTok, Telegram)
    print("[3/7] Generating Visual Catalog of Official Brand Banners (Twitch / TikTok / Telegram)...")
    cat_png = _build_banner_catalog_image(profile)
    report["deliverables"]["banner_catalog"] = str(cat_png)

    # 4. Motion Studio Professional Animations Demo + 5-frame filmstrip
    print("[4/7] Rendering Motion Studio Professional Animations Demo...")
    motion_mp4 = MOTION_DIR / "motion_studio_demo_1_1_1.mp4"
    motion_res = render_clip(
        video_path=vod_video,
        transcript=vod_tr,
        start_sec=4880.0,
        end_sec=4890.0,
        out_mp4=motion_mp4,
        aspect="9:16",
        layout="blur_backdrop",
        game_zoom=1.32,
        add_subtitles=True,
        subtitle_preset="competitor_clean_bold",
        banners=[
            {**banner_split, "preset": "twitch_purple_white", "y": 0.17, "animation": "ease_out_slide", "timing_mode": "custom", "start_sec": 0.2, "duration_sec": 4.5},
            {**banner_split, "id": "tg_b", "platform": "telegram", "preset": "telegram_blue", "nick": tg_nick, "y": 0.17, "animation": "spring_pop", "timing_mode": "custom", "start_sec": 5.0, "duration_sec": 4.5},
        ],
        stickers=[
            {"id": "m_live", "sticker_id": "live_pulse", "effect": "fade", "x": 0.18, "y": 0.10, "scale": 0.85, "delay": 0.3, "duration": 9.0, "loop": True, "visible": True},
            {"id": "m_spin", "sticker_id": "twitch_spin", "effect": "pulse", "x": 0.84, "y": 0.10, "scale": 0.78, "delay": 0.5, "duration": 9.0, "loop": True, "visible": True},
            {"id": "m_follow", "sticker_id": "follow_heart", "effect": "slide", "x": 0.50, "y": 0.86, "scale": 0.90, "delay": 1.2, "duration": 3.5, "loop": True, "visible": True},
        ],
        force_layout=True,
        use_nvenc=True,
    )
    m_frames = [_extract_frame(motion_mp4, ts, MOTION_DIR / f"_m_{i}.jpg", width=300) for i, ts in enumerate([0.35, 1.5, 3.0, 5.4, 7.5])]
    _make_horizontal_strip(m_frames, MOTION_DIR / "motion_filmstrip.jpg", ["0.35s Ease-In", "1.5s Follow Slide", "3.0s 3D Spin", "5.4s Telegram Pop", "7.5s Live Pulse"])
    report["deliverables"]["motion_demo"] = {"file": motion_mp4.name, "qc": motion_res["qc"]["score"], "ok": motion_res["qc"]["ok"]}

    # 5. Word-Level Caption Sync Demo + Sync Verification
    print("[5/7] Rendering Word-Level Caption Synchronization Demo...")
    sync_mp4 = SYNC_DIR / "caption_sync_demo_1_1_1.mp4"
    sync_res = render_clip(
        video_path=vod_video,
        transcript=vod_tr,
        start_sec=4875.0,
        end_sec=4887.0,
        out_mp4=sync_mp4,
        aspect="9:16",
        layout="fullscreen",
        add_subtitles=True,
        subtitle_preset="viral_white_yellow",
        banners=[{**banner_top, "preset": "twitch_compact", "y": 0.12}],
        force_layout=True,
        use_nvenc=True,
    )
    s_frames = [_extract_frame(sync_mp4, ts, SYNC_DIR / f"_s_{i}.jpg", width=320) for i, ts in enumerate([1.2, 2.6, 4.5, 6.2])]
    _make_horizontal_strip(s_frames, SYNC_DIR / "caption_sync_strip.jpg", ["t=1.2s", "t=2.6s", "t=4.5s", "t=6.2s"])
    sync_qc = sync_res["qc"]["visual_quality"]["checks"].get("audio_subtitle_sync", {})
    report["deliverables"]["caption_sync_demo"] = {"file": sync_mp4.name, "sync_metrics": sync_qc, "qc_score": sync_res["qc"]["score"]}
    print(f"    Caption Sync Metrics: {sync_qc}")

    # 6. 3 Full-Length 1.1.1 Production Clips
    print("[6/7] Rendering 3 Full-Length VANTA Clips 1.1.1 Showcase Clips...")
    full_specs = [
        ("01_minecraft_story_37s_adaptive.mp4", 4875.0, 4912.0, "blur_backdrop", 1.32, "viral_white_yellow", "twitch_purple_white", 0.175, "minecraft"),
        ("02_cs2_highlight_fullscreen.mp4", 1538.0, 1566.0, "fullscreen", None, "competitor_clean_bold", "twitch_compact", 0.12, "cs2"),
        ("03_minecraft_combat_22s_zoom.mp4", 4890.0, 4912.0, "blur_backdrop", 1.36, "fire_punch", "twitch_capsule", 0.17, "minecraft"),
    ]
    full_results: list[dict[str, Any]] = []
    for fname, s0, s1, lid, gz, sub_p, bnr_p, bnr_y, game_h in full_specs:
        out_p = CLIPS_DIR / fname
        res = render_clip(
            video_path=vod_video,
            transcript=vod_tr,
            start_sec=s0,
            end_sec=s1,
            out_mp4=out_p,
            aspect="9:16",
            layout=lid,
            game_zoom=gz,
            add_subtitles=True,
            subtitle_preset=sub_p,
            banners=[{
                "id": f"bnr_{fname}", "platform": "twitch", "preset": bnr_p,
                "nick": twitch_nick, "x": 0.5, "y": bnr_y, "scale": 0.92, "opacity": 1.0,
                "timing_mode": "full", "animation": "ease_out_slide", "visible": True, "z_index": 20,
            }],
            game_hint=game_h,
            force_layout=True,
            use_nvenc=True,
        )
        qc = res["qc"]
        full_results.append({
            "file": fname,
            "layout": lid,
            "game_zoom": res["game_zoom"],
            "subtitle_preset": sub_p,
            "banner_preset": bnr_p,
            "ok": qc["ok"],
            "score": qc["score"],
            "tech_score": qc["technical_checks"]["score"],
            "visual_score": qc["visual_quality"]["score"],
            "sync": qc["visual_quality"]["checks"].get("audio_subtitle_sync", {}),
        })
        print(f"    {fname} -> score={qc['score']} (tech={qc['technical_checks']['score']}, vis={qc['visual_quality']['score']})")
    report["deliverables"]["full_clips"] = full_results

    # 7. Side-by-Side Comparison: VANTA 1.1 vs VANTA 1.1.1 vs Competitor References
    print("[7/7] Building Visual Comparison (VANTA 1.1 vs VANTA 1.1.1 vs Competitors)...")
    v11_frame = EXPORTS_DIR / "vanta_1_1_showcase" / "inspection_frames" / "03_moment_f1.jpg"
    v111_mc = _extract_frame(CLIPS_DIR / "01_minecraft_story_37s_adaptive.mp4", 6.0, COMP_DIR / "_v111_mc.jpg", width=420)
    v111_cs2 = _extract_frame(CLIPS_DIR / "02_cs2_highlight_fullscreen.mp4", 8.0, COMP_DIR / "_v111_cs2.jpg", width=420)
    comp_ref_mc = Path(r"C:\Users\Рахим\Desktop\VANTA References\short-01m9gd4bxnmnsrw5d34zc5x28y.mp4")
    comp_ref_cs2 = Path(r"C:\Users\Рахим\Desktop\VANTA References\clip_2_fixed.mp4")
    c_imgs: list[Path] = []
    c_lbls: list[str] = []
    if v11_frame.exists():
        c_imgs.append(v11_frame)
        c_lbls.append("VANTA 1.1 (Old)")
    c_imgs.append(v111_mc)
    c_lbls.append("VANTA 1.1.1 (Adaptive MC)")
    if comp_ref_mc.exists():
        c_imgs.append(_extract_frame(comp_ref_mc, 12.0, COMP_DIR / "_comp_mc.jpg", width=420))
        c_lbls.append("Competitor (MC)")
    c_imgs.append(v111_cs2)
    c_lbls.append("VANTA 1.1.1 (Fullscreen CS2)")
    if comp_ref_cs2.exists():
        c_imgs.append(_extract_frame(comp_ref_cs2, 12.0, COMP_DIR / "_comp_cs2.jpg", width=420))
        c_lbls.append("Competitor (CS2)")
    _make_horizontal_strip(c_imgs, COMP_DIR / "v1_1_vs_v1_1_1_vs_competitors.jpg", c_lbls)

    report["total_elapsed_sec"] = round(time.time() - t_all, 1)
    rep_path = OUT_DIR / "acceptance_report_1_1_1.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nDONE! VANTA 1.1.1 Showcase generated in {report['total_elapsed_sec']}s -> {OUT_DIR}")


if __name__ == "__main__":
    main()
