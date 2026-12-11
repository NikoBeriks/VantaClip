"""VANTA Clips 1.1.2 — Final Visual Polish Acceptance & 1.1.1 vs 1.1.2 Comparison Generator.

Renders 3 full-length 1.1.2 clips on the EXACT same source moments as VANTA Clips 1.1.1:
  1. 01_minecraft_story_37s (4875.0 .. 4912.0) — dynamic intra-clip composition, Active Pill Purple, rotating Twitch/TikTok/Telegram banners (+26% adaptive)
  2. 02_cs2_highlight_28s   (1538.0 .. 1566.0) — dynamic intra-clip composition, Active Pill Yellow, rotating Twitch/TikTok/Telegram banners (+22% adaptive)
  3. 03_minecraft_combat_22s(4890.0 .. 4912.0) — dynamic intra-clip composition, Active Pill Emerald, rotating Twitch/TikTok/Telegram banners (+26% adaptive)

Also verifies:
  - Webcam deduplication inside gameplay (`top_cam` & `dual_cam` on real webcam test sources)
  - Real-audio synchronization (speech-band cross-correlation lag + onset error + Faster Whisper ASR re-verification on rendered MP4 audio)
  - Side-by-side 1.1.1 vs 1.1.2 visual comparison sheets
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

from vanta_backend.config import EXPORTS_DIR, PROJECTS_DIR
from vanta_backend.core.branding import load_profile
from vanta_backend.video.banners import _load_banner_font, build_rotating_profile_banners
from vanta_backend.video.renderer import render_clip
from vanta_backend.video.subtitles import verify_asr_word_sync

OUT_DIR = EXPORTS_DIR / "vanta_1_1_2_showcase"
CLIPS_DIR = OUT_DIR / "full_clips"
COMP_DIR = OUT_DIR / "comparison"
WEBCAM_DIR = OUT_DIR / "webcam_dedup"
V111_CLIPS_DIR = EXPORTS_DIR / "vanta_1_1_1_showcase" / "full_clips"
V111_WEBCAM_SRC = EXPORTS_DIR / "vanta_1_1_1_showcase" / "_webcam_sources"

for d in (OUT_DIR, CLIPS_DIR, COMP_DIR, WEBCAM_DIR):
    d.mkdir(parents=True, exist_ok=True)


def _extract_frame(mp4: Path, ts: float, out_jpg: Path, width: int = 400) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(mp4),
            "-frames:v", "1", "-q:v", "2", "-vf", f"scale={width}:-2", str(out_jpg),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return out_jpg


def _make_strip(images: list[Path], out_path: Path, labels: list[str], title: str = "") -> Path:
    pil_imgs = [Image.open(p).convert("RGB") for p in images if p.exists()]
    if not pil_imgs:
        return out_path
    max_h = max(im.height for im in pil_imgs)
    gap = 16
    top_hdr = 44 if title else 0
    lbl_h = 40
    total_w = sum(im.width for im in pil_imgs) + gap * (len(pil_imgs) + 1)
    canvas = Image.new("RGB", (total_w, top_hdr + max_h + lbl_h + 24), (11, 13, 18))
    draw = ImageDraw.Draw(canvas)
    f_title = _load_banner_font("Segoe UI", 22)
    f_lbl = _load_banner_font("Segoe UI", 17)
    if title:
        draw.text((gap, 10), title, font=f_title, fill=(235, 238, 245))
    x = gap
    for im, lbl in zip(pil_imgs, labels):
        canvas.paste(im, (x, top_hdr + 8))
        draw.text((x + 6, top_hdr + max_h + 14), lbl, font=f_lbl, fill=(225, 230, 240))
        x += im.width + gap
    canvas.save(out_path, "JPEG", quality=92)
    return out_path


def main() -> None:
    t_all = time.time()
    profile = load_profile()
    vod_dir = PROJECTS_DIR / "vod_2953980180_full"
    vod_video = vod_dir / "source.mp4"
    vod_tr = json.loads((vod_dir / "transcript.json").read_text(encoding="utf-8"))
    assert vod_video.exists(), f"Missing cached VOD: {vod_video}"

    report: dict[str, Any] = {
        "version": "1.1.2",
        "source_vod": str(vod_video),
        "profile_handles": {
            "twitch_nick": profile.get("twitch_nick"),
            "tiktok_nick": profile.get("tiktok_nick"),
            "telegram_channel": profile.get("telegram_channel"),
        },
        "full_clips": [],
        "webcam_dedup": {},
        "comparisons": [],
    }

    # 1. Render 3 improved full-length 1.1.2 clips on the EXACT same moments as 1.1.1
    specs = [
        (
            "01_minecraft_story_37s_1_1_2.mp4",
            "01_minecraft_story_37s_adaptive.mp4",
            4875.0,
            4912.0,
            "active_word_pill",
            "minecraft",
            [3.0, 12.5, 24.0],
        ),
        (
            "02_cs2_highlight_28s_1_1_2.mp4",
            "02_cs2_highlight_fullscreen.mp4",
            1538.0,
            1566.0,
            "pill_viral_yellow",
            "cs2",
            [3.5, 11.5, 20.0],
        ),
        (
            "03_minecraft_combat_22s_1_1_2.mp4",
            "03_minecraft_combat_22s_zoom.mp4",
            4890.0,
            4912.0,
            "pill_neon_mint",
            "minecraft",
            [3.0, 10.5, 17.5],
        ),
    ]

    print("[1/3] Rendering 3 Full-Length VANTA Clips 1.1.2 Showcase Clips...")
    for fname_new, fname_old, s0, s1, sub_p, game_h, sample_ts in specs:
        out_p = CLIPS_DIR / fname_new
        dur = s1 - s0
        rot_banners = build_rotating_profile_banners(
            profile,
            layout_id="blur_backdrop",
            aspect="9:16",
            clip_dur=dur,
        )
        res = render_clip(
            video_path=vod_video,
            transcript=vod_tr,
            start_sec=s0,
            end_sec=s1,
            out_mp4=out_p,
            aspect="9:16",
            layout="auto",
            add_subtitles=True,
            subtitle_preset=sub_p,
            banners=rot_banners,
            game_hint=game_h,
            enable_dynamic_composition=True,
            trim_stream_borders=True,
            use_nvenc=True,
        )
        # Deep real-audio ASR word-level sync check on the rendered MP4's actual audio!
        ass_p = out_p.parent / f".work_{out_p.stem}" / "captions.ass"
        asr_sync = verify_asr_word_sync(out_p, ass_p, language="ru")

        qc = res["qc"]
        entry = {
            "file": fname_new,
            "moment": [s0, s1],
            "duration_sec": round(dur, 1),
            "layout": res["layout"],
            "game_zoom": res["game_zoom"],
            "subtitle_preset": sub_p,
            "dynamic_composition": res.get("dynamic_composition"),
            "border_trim": (res.get("framing_plan") or {}).get("clean_game_roi"),
            "banner_slots": [
                {
                    "platform": b.get("platform"),
                    "t0": b.get("t0"),
                    "t1": b.get("t1"),
                    "w": b.get("w"),
                    "h": b.get("h"),
                    "effective_scale": b.get("effective_scale"),
                }
                for b in (res.get("banner_boxes") or [])
            ],
            "qc_ok": qc["ok"],
            "qc_score": qc["score"],
            "tech_score": qc["technical_checks"]["score"],
            "visual_score": qc["visual_quality"]["score"],
            "real_audio_sync": qc["visual_quality"]["checks"].get("audio_subtitle_sync", {}),
            "asr_word_sync": asr_sync,
            "warnings": qc.get("warnings", []),
            "critical_issues": qc.get("critical_issues", []),
        }
        report["full_clips"].append(entry)
        print(
            f"  {fname_new}: score={qc['score']} ok={qc['ok']} "
            f"dyn_segs={len((res.get('dynamic_composition') or {}).get('segments') or [])} "
            f"lag={entry['real_audio_sync'].get('estimated_lag_ms')}ms "
            f"asr_med={asr_sync.get('median_word_offset_ms')}ms "
            f"banners={len(entry['banner_slots'])}"
        )

        # Build side-by-side comparison sheet vs 1.1.1 at identical timestamps
        old_p = V111_CLIPS_DIR / fname_old
        imgs: list[Path] = []
        lbls: list[str] = []
        for idx, ts in enumerate(sample_ts):
            if old_p.exists():
                f_old = _extract_frame(old_p, ts, COMP_DIR / f"_{out_p.stem}_old_{idx}.jpg", width=360)
                imgs.append(f_old)
                lbls.append(f"1.1.1 @ {ts:.1f}s")
            f_new = _extract_frame(out_p, ts, COMP_DIR / f"_{out_p.stem}_new_{idx}.jpg", width=360)
            imgs.append(f_new)
            lbls.append(f"1.1.2 @ {ts:.1f}s")
        sheet = _make_strip(
            imgs,
            COMP_DIR / f"compare_{out_p.stem}.jpg",
            lbls,
            title=f"VANTA 1.1.1 vs 1.1.2 — {fname_new} ({sub_p})",
        )
        report["comparisons"].append(str(sheet))

    # 2. Verify Webcam Deduplication inside Gameplay (`top_cam` + `dual_cam`)
    print("[2/3] Verifying Webcam Deduplication on Real Webcam Sources...")
    single_src = V111_WEBCAM_SRC / "single_webcam_source.mp4"
    dual_src = V111_WEBCAM_SRC / "dual_webcam_source.mp4"
    wc_imgs: list[Path] = []
    wc_lbls: list[str] = []
    for tag, src_p, lid in [
        ("top_cam_dedup", single_src, "top_cam"),
        ("circle_cam_dedup", single_src, "circle_cam"),
        ("dual_cam_dedup", dual_src, "dual_cam"),
    ]:
        if not src_p.exists():
            continue
        out_wc = WEBCAM_DIR / f"{tag}.mp4"
        res_wc = render_clip(
            video_path=src_p,
            transcript=vod_tr,
            start_sec=0.0,
            end_sec=6.0,
            out_mp4=out_wc,
            aspect="9:16",
            layout=lid,
            add_subtitles=False,
            force_layout=True,
            use_nvenc=True,
        )
        cam_auth = res_wc["qc"]["visual_quality"]["checks"].get("camera_authenticity", {})
        report["webcam_dedup"][tag] = {
            "layout": lid,
            "cam_deduplicated": res_wc.get("cam_deduplicated"),
            "game_src_crop": (res_wc["geometry"]["boxes"].get("game") or {}).get("src_crop"),
            "qc_ok": res_wc["qc"]["ok"],
            "qc_score": res_wc["qc"]["score"],
            "camera_authenticity": cam_auth,
        }
        wc_imgs.append(_extract_frame(out_wc, 2.5, WEBCAM_DIR / f"_{tag}.jpg", width=360))
        wc_lbls.append(f"{lid} (dedup={res_wc.get('cam_deduplicated')})")
        print(f"  {tag}: dedup={res_wc.get('cam_deduplicated')} score={res_wc['qc']['score']} ok={res_wc['qc']['ok']}")

    if wc_imgs:
        _make_strip(wc_imgs, WEBCAM_DIR / "webcam_dedup_proof.jpg", wc_lbls, title="VANTA 1.1.2 — Zero Webcam Duplication Inside Gameplay")

    report["total_elapsed_sec"] = round(time.time() - t_all, 1)
    rep_path = OUT_DIR / "acceptance_report_1_1_2.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[3/3] DONE in {report['total_elapsed_sec']}s -> {rep_path}")


if __name__ == "__main__":
    main()
