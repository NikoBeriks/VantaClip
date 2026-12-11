"""VANTA Clips 1.1 Comparative Acceptance & Visual Showcase Generator.

Uses existing cached Twitch VOD 2953980180 and secondary stream 4f2990cfa5b7 (zero re-download).
Renders:
  1. Fixed WITH_GEMINI_top1_9x16.mp4 (full 37s story, zero white flash, zero clipped captions, crisp Twitch banner)
  2. 5 distinct high-quality clips from Moment Intelligence V3 + Gemini Free + AI Director 2.0
  3. All 9 Layout Studio layouts (6s NVENC demo each)
  4. Dedicated Social Banners + Smart Captions + Motion Studio animated stickers showcase clip
  5. Secondary stream (4f2990cfa5b7) Moment Intelligence V3 + NVENC clip
  6. Extracts key frames for visual inspection and writes JSON acceptance report.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vanta_backend.ai.analyzer import analyze_moments
from vanta_backend.ai.director import build_director_plan
from vanta_backend.ai.providers import LLMConfig
from vanta_backend.config import EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR
from vanta_backend.core.branding import load_profile
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.video.layouts import LAYOUT_CATALOG
from vanta_backend.video.renderer import render_clip

OUT_DIR = EXPORTS_DIR / "vanta_1_1_showcase"
LAYOUTS_DIR = OUT_DIR / "all_9_layouts"
FRAMES_DIR = OUT_DIR / "inspection_frames"
OUT_DIR.mkdir(parents=True, exist_ok=True)
LAYOUTS_DIR.mkdir(parents=True, exist_ok=True)
FRAMES_DIR.mkdir(parents=True, exist_ok=True)


def extract_frames(mp4: Path, prefix: str, timestamps: list[float]) -> list[str]:
    paths: list[str] = []
    for i, ts in enumerate(timestamps):
        out_img = FRAMES_DIR / f"{prefix}_f{i}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(mp4), "-frames:v", "1", "-q:v", "3", "-vf", "scale=540:-2", str(out_img)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if out_img.exists():
            paths.append(str(out_img))
    return paths


def main() -> None:
    t_all = time.time()
    profile = load_profile()
    vod_dir = PROJECTS_DIR / "vod_2953980180_full"
    vod_video = vod_dir / "source.mp4"
    vod_wav = vod_dir / "audio_16k.wav"
    vod_tr = json.loads((vod_dir / "transcript.json").read_text(encoding="utf-8"))
    vod_dur = float(vod_tr.get("duration") or 5572.0)
    vod_chat = analyze_chat_heatmap(vod_dir / "chat.json", vod_dur) if (vod_dir / "chat.json").exists() else []

    report: dict = {"clips": [], "layouts": [], "second_stream": None, "old_vs_new": {}}

    # 1. Run Moment Intelligence V3 + Gemini Free (cached/free only) on VOD 2953980180
    print("[1/5] Running Moment Intelligence V3 + Gemini Free (gemini-3.5-flash) on VOD 2953980180...")
    llm_cfg = LLMConfig(mode="hybrid", provider="gemini", model="gemini-3.5-flash", base_url="https://generativelanguage.googleapis.com/v1beta", free_only=True)
    t0 = time.time()
    analysis = analyze_moments(
        transcript=vod_tr,
        wav_path=vod_wav,
        chat_heatmap=vod_chat,
        game_hint="auto",
        llm_cfg=llm_cfg,
        top_k=8,
        min_clip_sec=18.0,
        max_clip_sec=90.0,
        video_path=vod_video,
        auto_count=False,
        free_only=True,
        engine_mode="v3",
    )
    moments = analysis["moments"]
    print(f"    Found {len(moments)} moments in {time.time() - t0:.1f}s (llm_used={analysis['llm_used']}, has_webcam={analysis['has_webcam']})")

    # 2. Fixed WITH_GEMINI_top1_9x16.mp4 (exact 4875.0 - 4912.0s = 37.0s full story!)
    print("[2/5] Rendering FIXED WITH_GEMINI_top1_9x16.mp4 (full 37s story, zero white flash, zero clipped captions)...")
    fixed_top1_path = OUT_DIR / "01_WITH_GEMINI_top1_9x16_FIXED_v1_1.mp4"
    fixed_plan = build_director_plan(
        {"game": "minecraft", "moment_category": "humor", "score": 85.0, "title": "Внезапное нападение во время разговора про спать"},
        profile=profile,
        has_webcam=False,
        mode="auto",
    )
    r_fix = render_clip(
        video_path=vod_video,
        transcript=vod_tr,
        start_sec=4875.0,
        end_sec=4912.0,
        out_mp4=fixed_top1_path,
        aspect="9:16",
        layout="blur_backdrop",
        remove_silence=False,
        add_subtitles=True,
        add_zoom=False,
        add_sfx=False,
        use_nvenc=True,
        subtitle_preset="viral_white_yellow",
        subtitle_scale=1.0,
        transition="none",
        sfx_style="none",
        banners=fixed_plan["banners"],
        stickers=fixed_plan["stickers"],
        game_hint="minecraft",
    )
    extract_frames(fixed_top1_path, "01_fixed_top1", [0.05, 6.0, 18.0, 32.0])
    report["old_vs_new"] = {
        "old_file": "WITH_GEMINI_top1_9x16.mp4 (v1.0)",
        "old_duration_sec": 15.4,
        "old_defects": ["White flash at frame 0", "Truncated from 37s to 15.4s", "Clipped subtitles left & right", "Aggressive crop", "Plain nick box + random logo circle"],
        "new_file": str(fixed_top1_path),
        "new_duration_sec": r_fix["qc"]["probe"]["duration"],
        "new_qc_ok": r_fix["qc"]["ok"],
        "new_qc_score": r_fix["qc"]["score"],
        "new_sub_clipped": (r_fix.get("subtitle_metrics") or {}).get("clipped", False),
    }
    report["clips"].append({"name": fixed_top1_path.name, "title": "FIXED Top-1 (37s full story)", "dur": r_fix["qc"]["probe"]["duration"], "qc": r_fix["qc"]})
    print(f"    FIXED Top-1 done: dur={r_fix['qc']['probe']['duration']:.1f}s, qc_ok={r_fix['qc']['ok']}, score={r_fix['qc']['score']}")

    # 3. Render 5 distinct top moments with varied AI Director 2.0 styles, banners, captions & stickers
    print("[3/5] Rendering 5 distinct top moments from VOD 2953980180...")
    showcase_configs = [
        {"layout": "fit_16_9", "sub": "competitor_clean_bold", "banner": "twitch_purple_white", "sticker": "twitch_spin", "effect": "rotate"},
        {"layout": "blur_backdrop", "sub": "obsidian_gold", "banner": "twitch_obsidian_premium", "sticker": "reaction_haha", "effect": "bounce"},
        {"layout": "blur_backdrop", "sub": "twitch_purple_pop", "banner": "twitch_capsule", "sticker": "live_pulse", "effect": "pulse"},
        {"layout": "fit_16_9", "sub": "fire_punch", "banner": "twitch_glass", "sticker": "reaction_omg", "effect": "pop"},
        {"layout": "blur_backdrop", "sub": "cyber_ice", "banner": "twitch_purple", "sticker": "gaming_clutch", "effect": "neon"},
    ]
    nick = str(profile.get("twitch_nick") or "diinjka").lstrip("@")
    for idx, m in enumerate(moments[:5]):
        cfg = showcase_configs[idx % len(showcase_configs)]
        out_p = OUT_DIR / f"0{idx + 2}_moment_{idx + 1}_{cfg['layout']}.mp4"
        bnr = [{
            "id": f"bnr_{idx}", "platform": "twitch", "preset": cfg["banner"], "nick": nick,
            "x": 0.5, "y": 0.225, "scale": 1.0, "opacity": 0.98, "timing_mode": "full", "animation": "fade_in", "visible": True, "z_index": 20,
        }]
        stk = [{
            "id": f"stk_{idx}", "sticker_id": cfg["sticker"], "effect": cfg["effect"],
            "x": 0.84, "y": 0.225, "scale": 0.78, "opacity": 0.95, "delay": 1.0, "duration": 4.0, "loop": True, "z_index": 25, "visible": True,
        }]
        r_m = render_clip(
            video_path=vod_video,
            transcript=vod_tr,
            start_sec=float(m["start"]),
            end_sec=float(m["end"]),
            out_mp4=out_p,
            aspect="9:16",
            layout=cfg["layout"],
            remove_silence=False,
            add_subtitles=True,
            add_zoom=False,
            add_sfx=False,
            use_nvenc=True,
            subtitle_preset=cfg["sub"],
            transition="none",
            sfx_style="none",
            banners=bnr,
            stickers=stk,
            game_hint=str(m.get("game") or "auto"),
        )
        dur_m = r_m["qc"]["probe"]["duration"]
        if idx < 2:
            extract_frames(out_p, f"0{idx + 2}_moment", [0.05, min(5.0, dur_m * 0.4), min(12.0, dur_m * 0.75)])
        report["clips"].append({"name": out_p.name, "title": m.get("title"), "start": m["start"], "end": m["end"], "dur": dur_m, "qc": r_m["qc"]})
        print(f"    Clip {idx + 1}/5 ({out_p.name}): dur={dur_m:.1f}s, qc_ok={r_m['qc']['ok']}, score={r_m['qc']['score']}")

    # 4. Render demonstration of ALL 9 Layout Studio layouts (6s NVENC each)
    print("[4/5] Rendering all 9 Layout Studio layouts (6s NVENC demos)...")
    demo_s, demo_e = 4878.0, 4884.0
    for i, lay in enumerate(LAYOUT_CATALOG, 1):
        lid = lay["id"]
        out_l = LAYOUTS_DIR / f"layout_{i:02d}_{lid}.mp4"
        bnr = [{
            "id": f"bnr_l_{i}", "platform": "twitch", "preset": "twitch_purple_white", "nick": nick,
            "x": 0.5, "y": 0.225 if lid in ("fit_16_9", "blur_backdrop") else 0.125,
            "scale": 0.92, "opacity": 0.98, "timing_mode": "full", "animation": "fade_in", "visible": True, "z_index": 20,
        }]
        r_l = render_clip(
            video_path=vod_video,
            transcript=vod_tr,
            start_sec=demo_s,
            end_sec=demo_e,
            out_mp4=out_l,
            aspect="9:16",
            layout=lid,
            force_layout=True,  # Explicitly showcase all 9 layouts
            remove_silence=False,
            add_subtitles=True,
            add_zoom=False,
            add_sfx=False,
            use_nvenc=True,
            subtitle_preset="viral_white_yellow",
            transition="none",
            sfx_style="none",
            banners=bnr,
        )
        report["layouts"].append({"layout_id": lid, "name": lay["name"], "file": out_l.name, "qc_ok": r_l["qc"]["ok"], "qc_score": r_l["qc"]["score"]})
        print(f"    Layout {i}/9 ({lid}): qc_ok={r_l['qc']['ok']}")

    # 5. Secondary stream test (4f2990cfa5b7)
    print("[5/5] Testing VANTA 1.1 on secondary stream (4f2990cfa5b7)...")
    sec_dir = PROJECTS_DIR / "4f2990cfa5b7"
    if (sec_dir / "source.mp4").exists() and (sec_dir / "transcript.json").exists():
        sec_tr = json.loads((sec_dir / "transcript.json").read_text(encoding="utf-8"))
        sec_an = analyze_moments(
            transcript=sec_tr,
            wav_path=sec_dir / "audio_16k.wav",
            chat_heatmap=[],
            game_hint="auto",
            llm_cfg=None,  # Fast local V3 verification on second stream
            top_k=3,
            video_path=sec_dir / "source.mp4",
            free_only=True,
            engine_mode="v3",
        )
        if sec_an["moments"]:
            sm = sec_an["moments"][0]
            sec_out = OUT_DIR / "07_second_stream_4f2990cfa5b7_v1_1.mp4"
            sec_plan = sm["edit_plan"]
            r_sec = render_clip(
                video_path=sec_dir / "source.mp4",
                transcript=sec_tr,
                start_sec=float(sm["start"]),
                end_sec=float(sm["end"]),
                out_mp4=sec_out,
                aspect="9:16",
                layout=sec_plan["layout_id"],
                remove_silence=False,
                add_subtitles=True,
                add_zoom=False,
                add_sfx=False,
                use_nvenc=True,
                subtitle_preset=sec_plan["subtitle_preset"],
                transition="none",
                sfx_style="none",
                banners=sec_plan["banners"],
                stickers=sec_plan["stickers"],
            )
            extract_frames(sec_out, "07_second_stream", [0.05, 5.0])
            report["second_stream"] = {
                "project": "4f2990cfa5b7",
                "moments_found": len(sec_an["moments"]),
                "top_title": sm.get("title"),
                "file": str(sec_out),
                "dur": r_sec["qc"]["probe"]["duration"],
                "qc_ok": r_sec["qc"]["ok"],
                "qc_score": r_sec["qc"]["score"],
            }
            print(f"    Second stream done: dur={r_sec['qc']['probe']['duration']:.1f}s, qc_ok={r_sec['qc']['ok']}")

    report["total_elapsed_sec"] = round(time.time() - t_all, 1)
    rep_path = LOGS_DIR / "vanta_1_1_showcase_report.json"
    rep_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"ALL DONE in {report['total_elapsed_sec']}s! Report: {rep_path}")


if __name__ == "__main__":
    main()
