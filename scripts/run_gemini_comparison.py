"""Real comparative benchmark: Moment Intelligence V2 (no Gemini) vs V2 + Gemini 3.5 Flash Free Multimodal.

- Reads the user's saved DPAPI Gemini API key from the installed VANTA Clips data directory (never logs or writes it).
- Verifies strict Free Only guard (0 paid requests, paid models blocked).
- Runs real multimodal analysis on Twitch VOD 2953980180 (1h 32m 52s) with and without Gemini.
- Renders comparative MP4 clips with NVENC, subtitles, overlays, and automated QC.
- Copies best clips to the installed app's exports folder for easy inspection.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from vanta_backend.ai.analyzer import analyze_moments
from vanta_backend.ai.providers import LLMConfig, UnifiedLLMClient, get_quota_status
from vanta_backend.config import EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR
from vanta_backend.core.branding import compose_smart_overlays, get_template, load_profile
from vanta_backend.core.secrets import SecretStore
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.video.renderer import render_clip, verify_clip_quality


def verify_zero_paid_guard() -> dict[str, Any]:
    """Verify paid providers and paid-only Gemini models are strictly blocked in Free Only mode."""
    checks = [
        ("gemini", "gemini-2.5-pro"),
        ("gemini", "gemini-3.1-pro-preview"),
        ("gemini", "gemini-4-neon"),
        ("gemini", "gemini-4-argon"),
        ("openai", "gpt-4o-mini"),
        ("anthropic", "claude-3-5-sonnet-latest"),
        ("openrouter", "openai/gpt-4o"),
    ]
    results = []
    all_blocked = True
    for prov, model in checks:
        cfg = LLMConfig(mode="hybrid", provider=prov, model=model, base_url="https://example.invalid", free_only=True)
        ok, reason = UnifiedLLMClient(cfg).is_available()
        if ok:
            all_blocked = False
        results.append({"provider": prov, "model": model, "blocked": not ok, "reason": reason})
    return {"all_paid_blocked": all_blocked, "checks": results}


def run_comparison() -> None:
    installed_data = Path(os.environ.get("LOCALAPPDATA", "")) / "VANTA Clips" / "data"
    installed_secrets = SecretStore(installed_data / "secrets.dpapi")
    gemini_key = installed_secrets.get_secret("gemini_api_key", env_fallback="GEMINI_API_KEY")
    if not gemini_key:
        raise RuntimeError("Saved gemini_api_key not found in installed VANTA Clips secrets.dpapi")
    # Inject into current process env only (never printed or persisted)
    os.environ["GEMINI_API_KEY"] = gemini_key

    print("=== [1/5] Verifying Free Only / Zero Paid Requests Guard ===", flush=True)
    guard_report = verify_zero_paid_guard()
    print(f"All paid models blocked: {guard_report['all_paid_blocked']}", flush=True)
    assert guard_report["all_paid_blocked"], "Paid model was not blocked!"

    # Auto-select best free multimodal Gemini model via live API
    base_cfg = LLMConfig(
        mode="hybrid",
        provider="gemini",
        model="gemini-3.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        free_only=True,
    )
    best_info = UnifiedLLMClient(base_cfg).select_best_free_model()
    selected_model = best_info.get("recommended_model") or "gemini-3.5-flash"
    print(f"Selected best free multimodal Gemini model: {selected_model} (from {best_info.get('models')})", flush=True)

    gemini_cfg = LLMConfig(
        mode="hybrid",
        provider="gemini",
        model=selected_model,
        base_url="https://generativelanguage.googleapis.com/v1beta",
        free_only=True,
    )

    proj_dir = PROJECTS_DIR / "vod_2953980180_full"
    tr = json.loads((proj_dir / "transcript.json").read_text(encoding="utf-8"))
    wav_path = proj_dir / "audio_16k.wav"
    vid_path = proj_dir / "source.mp4"
    chat_path = proj_dir / "chat.json"
    duration = float(tr.get("duration") or 5572.5)
    chat_heat = analyze_chat_heatmap(chat_path, duration)

    quota_before = get_quota_status()

    report: dict[str, Any] = {
        "vod_id": "2953980180",
        "duration_sec": duration,
        "selected_free_model": selected_model,
        "available_free_models": best_info.get("models") or [],
        "zero_paid_guard": guard_report,
        "runs": {},
        "rendered_clips": [],
        "best_clips_dir": "",
    }

    for label, llm_cfg in [("v2_without_gemini", None), ("v2_with_gemini_free", gemini_cfg)]:
        print(f"\n=== Running {label} on VOD 2953980180 ({duration/60:.1f} min) ===", flush=True)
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
            engine_mode="v2",
        )
        elapsed = round(time.time() - t0, 2)
        moments = res["moments"]
        report["runs"][label] = {
            "elapsed_sec": elapsed,
            "acoustic_backend": res.get("acoustic_backend"),
            "has_webcam": res.get("has_webcam"),
            "llm_used": res.get("llm_used"),
            "llm_provider": res.get("llm_provider"),
            "llm_model": res.get("llm_model"),
            "tournament_matchups": res.get("tournament_matchups", 0),
            "quota_exhausted": res.get("quota_exhausted", False),
            "quota_notice": res.get("quota_notice", ""),
            "moments_count": len(moments),
            "stages": res.get("stages") or [],
            "top_moments": [
                {
                    "start": m["start"],
                    "end": m["end"],
                    "dur": round(m["end"] - m["start"], 1),
                    "score": m["score"],
                    "title": m.get("title", ""),
                    "category": m.get("moment_category", ""),
                    "comedic_device": m.get("comedic_device", ""),
                    "tournament_wins": m.get("tournament_wins", 0),
                    "llm_verified": bool(m.get("llm_verified")),
                    "setup": m.get("setup_summary", ""),
                    "punchline": m.get("punchline_summary", ""),
                    "explanation": m.get("explanation", ""),
                    "edit_plan": m.get("edit_plan") or {},
                    "text_preview": str(m.get("text", ""))[:180],
                }
                for m in moments[:6]
            ],
        }
        print(
            f"[{label}] elapsed={elapsed}s llm_used={res.get('llm_used')} model={res.get('llm_model')} "
            f"matchups={res.get('tournament_matchups', 0)} moments={len(moments)} notice={res.get('quota_notice', '')}",
            flush=True,
        )
        if label == "v2_with_gemini_free" and not res.get("llm_used"):
            raise RuntimeError(f"Expected Gemini Free Multimodal to execute, but llm_used=False! notice={res.get('quota_notice')}")
        for i, m in enumerate(moments[:4], 1):
            print(
                f"  #{i} {m['start']:.1f}-{m['end']:.1f}s score={m['score']} cat={m.get('moment_category','-')} "
                f"wins={m.get('tournament_wins',0)} | {m.get('title','')[:65]}",
                flush=True,
            )

    quota_after = get_quota_status()
    report["quota_before"] = quota_before
    report["quota_after"] = quota_after

    # Render comparative clips side-by-side
    out_dir = EXPORTS_DIR / "comparison_gemini_vs_local"
    out_dir.mkdir(parents=True, exist_ok=True)
    best_dir = installed_data / "exports" / "best_clips_gemini"
    best_dir.mkdir(parents=True, exist_ok=True)
    report["best_clips_dir"] = str(best_dir)

    prof = load_profile()
    tpl = get_template(prof.get("default_template_id", "vanta_obsidian"))
    base_overlays = (tpl or {}).get("overlays") or compose_smart_overlays(prof, mode="auto", platform="tiktok", game="auto")

    render_jobs: list[tuple[str, str, dict[str, Any]]] = []
    no_gem_ms = report["runs"]["v2_without_gemini"]["top_moments"]
    gem_ms = report["runs"]["v2_with_gemini_free"]["top_moments"]
    for i, m in enumerate(no_gem_ms[:2], 1):
        render_jobs.append(("without_gemini", f"NO_GEMINI_top{i}_9x16.mp4", m))
    for i, m in enumerate(gem_ms[:3], 1):
        render_jobs.append(("with_gemini", f"WITH_GEMINI_top{i}_9x16.mp4", m))

    print(f"\n=== Rendering {len(render_jobs)} comparative clips (NVENC) ===", flush=True)
    for group, fname, m in render_jobs:
        plan = m.get("edit_plan") or {}
        out_mp4 = out_dir / fname
        t_r = time.time()
        r_info = render_clip(
            video_path=vid_path,
            transcript=tr,
            start_sec=float(m["start"]),
            end_sec=float(m["end"]),
            out_mp4=out_mp4,
            aspect="9:16",
            layout=str(plan.get("layout") or "blur"),
            remove_silence=True,
            add_subtitles=True,
            add_zoom=bool(plan.get("add_zoom", True)),
            add_sfx=str(plan.get("sfx_style", "whoosh")) != "none",
            use_nvenc=True,
            subtitle_preset=str(plan.get("subtitle_preset") or "obsidian_minimal"),
            subtitle_scale=float(plan.get("subtitle_scale") or 1.0),
            transition=str(plan.get("transition") or "fade"),
            sfx_style=str(plan.get("sfx_style") or "whoosh"),
            overlays=base_overlays,
            safe_zone_platform="tiktok",
            normalize_audio=True,
            game_hint="cs2",
            clip_title=m["title"],
        )
        qc = verify_clip_quality(out_mp4)
        rec = {
            "group": group,
            "file": str(out_mp4),
            "start": m["start"],
            "end": m["end"],
            "score": m["score"],
            "title": m["title"],
            "category": m.get("category", ""),
            "encoder": r_info["encoder"],
            "render_sec": round(time.time() - t_r, 2),
            "size_mb": round(out_mp4.stat().st_size / 1_048_576, 2),
            "qc": qc,
        }
        report["rendered_clips"].append(rec)
        print(f"RENDERED {fname}: {rec['size_mb']} MB in {rec['render_sec']}s | enc={rec['encoder']} | QC={qc['ok']}", flush=True)
        # Copy all comparative clips into best_dir for side-by-side user viewing
        shutil.copy2(out_mp4, best_dir / fname)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    rep_path = LOGS_DIR / "gemini_comparison_report.json"
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copy2(rep_path, best_dir / "comparison_report.json")
    print(f"\nDONE! Saved report to {rep_path} and clips to {best_dir}", flush=True)


if __name__ == "__main__":
    run_comparison()
