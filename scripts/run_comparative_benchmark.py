"""Comparative benchmark: legacy_9factor vs v1_spectral vs v2 (YAMNet ONNX + Comedy + MediaPipe Tasks + HUD OCR)
on cached Twitch VOD 2953980180 (1h32m52s) and secondary cached recording 4f2990cfa5b7.
Renders real MP4 clips for side-by-side human inspection and runs automated QC.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from vanta_backend.ai.analyzer import analyze_moments
from vanta_backend.ai.providers import LLMConfig
from vanta_backend.config import EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR
from vanta_backend.core.branding import compose_smart_overlays, get_template, load_profile
from vanta_backend.core.secrets import SecretStore
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.video.renderer import render_clip, verify_clip_quality


def run_benchmark() -> None:
    proj_dir = PROJECTS_DIR / "vod_2953980180_full"
    tr = json.loads((proj_dir / "transcript.json").read_text(encoding="utf-8"))
    wav_path = proj_dir / "audio_16k.wav"
    vid_path = proj_dir / "source.mp4"
    chat_path = proj_dir / "chat.json"
    duration = float(tr.get("duration") or 5572.5)
    chat_heat = analyze_chat_heatmap(chat_path, duration)

    out_dir = EXPORTS_DIR / "comparison_2953980180"
    out_dir.mkdir(parents=True, exist_ok=True)

    secrets = SecretStore()
    has_gemini = bool(secrets.get_secret("gemini_api_key", env_fallback="GEMINI_API_KEY"))

    modes = [
        ("legacy_9factor", None),
        ("v1_spectral", None),
        ("v2", None),
    ]
    if has_gemini:
        modes.append(
            (
                "v2_gemini_free",
                LLMConfig(
                    mode="hybrid",
                    provider="gemini",
                    model="gemini-2.5-flash",
                    base_url="https://generativelanguage.googleapis.com/v1beta",
                    free_only=True,
                ),
            )
        )

    results: dict[str, Any] = {
        "vod_id": "2953980180",
        "duration_sec": duration,
        "gemini_key_present": has_gemini,
        "engines": {},
        "rendered_clips": [],
        "secondary_check": {},
    }

    for label, llm_cfg in modes:
        eng_mode = "v2" if label == "v2_gemini_free" else label
        t0 = time.time()
        res = analyze_moments(
            transcript=tr,
            wav_path=wav_path,
            chat_heatmap=chat_heat,
            game_hint="auto",
            llm_cfg=llm_cfg,
            top_k=8,
            min_clip_sec=18.0,
            max_clip_sec=50.0,
            video_path=vid_path,
            auto_count=True,
            free_only=True,
            engine_mode=eng_mode,
        )
        elapsed = round(time.time() - t0, 2)
        moments = res["moments"]
        results["engines"][label] = {
            "elapsed_sec": elapsed,
            "acoustic_backend": res.get("acoustic_backend"),
            "has_webcam": res.get("has_webcam"),
            "llm_used": res.get("llm_used"),
            "moments_count": len(moments),
            "timeline_summary": res.get("timeline_summary"),
            "top_moments": [
                {
                    "start": m["start"],
                    "end": m["end"],
                    "dur": round(m["end"] - m["start"], 1),
                    "score": m["score"],
                    "title": m.get("title", ""),
                    "reasons": m.get("reasons", []),
                    "text_preview": str(m.get("text", ""))[:140],
                }
                for m in moments[:5]
            ],
        }
        print(f"[{label}] elapsed={elapsed}s moments={len(moments)} acoustic={res.get('acoustic_backend')} webcam={res.get('has_webcam')}")
        for i, m in enumerate(moments[:3], 1):
            print(f"  #{i} {m['start']:.1f}-{m['end']:.1f}s score={m['score']} | {m.get('title','')[:60]} | {m.get('reasons', [])[:3]}")

    # Render comparative MP4s with streamer profile & safe zones
    prof = load_profile()
    tpl = get_template(prof.get("default_template_id", "vanta_obsidian"))
    overlays = (tpl or {}).get("overlays") or compose_smart_overlays(prof, mode="auto", platform="tiktok", game="auto")

    render_plan: list[tuple[str, dict[str, Any], str]] = []
    for eng_name in ("legacy_9factor", "v1_spectral"):
        ms = results["engines"][eng_name]["top_moments"]
        if ms:
            render_plan.append((f"{eng_name}_top1_9x16.mp4", ms[0], "9:16"))
    v2_key = "v2_gemini_free" if "v2_gemini_free" in results["engines"] else "v2"
    v2_ms = results["engines"][v2_key]["top_moments"]
    for idx, m in enumerate(v2_ms[:3], 1):
        aspect = "16:9" if idx == 3 else "9:16"
        render_plan.append((f"{v2_key}_top{idx}_{aspect.replace(':', 'x')}.mp4", m, aspect))

    for fname, m, aspect in render_plan:
        out_mp4 = out_dir / fname
        t_r = time.time()
        r_info = render_clip(
            video_path=vid_path,
            transcript=tr,
            start_sec=float(m["start"]),
            end_sec=float(m["end"]),
            out_mp4=out_mp4,
            aspect=aspect,
            layout="blur" if aspect == "9:16" else "full",
            remove_silence=True,
            add_subtitles=True,
            add_zoom=True,
            add_sfx=True,
            use_nvenc=True,
            subtitle_preset="obsidian_minimal",
            overlays=overlays,
            safe_zone_platform="tiktok",
            normalize_audio=True,
            game_hint="cs2",
            clip_title=m["title"],
        )
        qc = verify_clip_quality(out_mp4)
        rec = {
            "file": str(out_mp4),
            "aspect": aspect,
            "start": m["start"],
            "end": m["end"],
            "score": m["score"],
            "encoder": r_info["encoder"],
            "render_sec": round(time.time() - t_r, 2),
            "size_mb": round(out_mp4.stat().st_size / 1_048_576, 2),
            "qc": qc,
        }
        results["rendered_clips"].append(rec)
        print(f"RENDERED {fname}: {rec['size_mb']} MB in {rec['render_sec']}s | enc={rec['encoder']} | QC ok={qc['ok']}")

    # Secondary recording generalization check (4f2990cfa5b7)
    sec_dir = PROJECTS_DIR / "4f2990cfa5b7"
    if (sec_dir / "transcript.json").exists() and (sec_dir / "audio_16k.wav").exists():
        sec_tr = json.loads((sec_dir / "transcript.json").read_text(encoding="utf-8"))
        sec_dur = float(sec_tr.get("duration") or 150.0)
        sec_chat = analyze_chat_heatmap(sec_dir / "chat.json", sec_dur)
        t_s = time.time()
        sec_res = analyze_moments(
            transcript=sec_tr,
            wav_path=sec_dir / "audio_16k.wav",
            chat_heatmap=sec_chat,
            game_hint="auto",
            top_k=5,
            video_path=sec_dir / "source.mp4",
            auto_count=True,
            free_only=True,
            engine_mode="v2",
        )
        results["secondary_check"] = {
            "project_id": "4f2990cfa5b7",
            "duration_sec": sec_dur,
            "elapsed_sec": round(time.time() - t_s, 2),
            "acoustic_backend": sec_res.get("acoustic_backend"),
            "has_webcam": sec_res.get("has_webcam"),
            "moments_count": len(sec_res["moments"]),
            "top_moment": sec_res["moments"][0]["title"] if sec_res["moments"] else None,
        }
        print("SECONDARY CHECK:", results["secondary_check"])

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    rep_path = LOGS_DIR / "comparative_benchmark.json"
    rep_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved benchmark report:", rep_path)


if __name__ == "__main__":
    run_benchmark()
