"""Full 13-step End-to-End Acceptance Test for VANTA Clips 1.0 Personal.

Reuses the existing valid cached Twitch VOD 2953980180 (1h 32m 52s) without re-downloading
or re-transcribing, tests Streamer Profile (@diinjka), Custom Template, 9-stage analysis,
branding overlays + animations + safe zones, AI text command re-editing, manual overlay edit,
MP4 QC, EXE launch from dist/VANTA-Clips-Portable-win64/VANTA-Clips.exe, and persistence.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vanta_backend.ai.agent import VantaAgent
from vanta_backend.ai.analyzer import analyze_moments, search_moments_by_query
from vanta_backend.ai.providers import LLMConfig
from vanta_backend.config import ASSETS_DIR, EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR, ensure_dirs
from vanta_backend.core.branding import (
    check_safe_zone,
    clamp_layer_to_safe_zone,
    list_templates,
    load_profile,
    make_overlay_layer,
    save_profile,
    save_template,
)
from vanta_backend.core.jobs import JobStore
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.video.renderer import render_clip, verify_clip_quality
from vanta_backend.video.thumbnails import generate_clip_thumbnail


def _make_streamer_logo(out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([8, 8, 172, 172], fill=(145, 70, 255, 225), outline=(240, 245, 255, 255), width=6)
    d.polygon([(62, 56), (126, 90), (62, 124)], fill=(255, 255, 255, 255))
    img.save(out_path, "PNG")
    return out_path


def main() -> None:
    ensure_dirs()
    vod_dir = PROJECTS_DIR / "vod_2953980180_full"
    video_path = vod_dir / "source.mp4"
    audio_path = vod_dir / "audio_16k.wav"
    transcript_path = vod_dir / "transcript.json"
    chat_path = vod_dir / "chat.json"

    assert video_path.exists(), f"Cached VOD missing: {video_path}"
    assert transcript_path.exists(), f"Cached transcript missing: {transcript_path}"

    report: dict = {"vod_id": "2953980180", "steps": {}, "clips": []}

    # Step 2 & 3: Configure Streamer Profile (@diinjka) + Logo PNG
    logo_path = _make_streamer_logo(ASSETS_DIR / "diinjka_logo.png")
    profile = save_profile(
        {
            "twitch_nick": "@diinjka",
            "twitch_url": "https://www.twitch.tv/diinjka",
            "tiktok_nick": "@diinjka",
            "telegram_channel": "@diinjka_live",
            "logo_path": str(logo_path),
            "preferred_font": "Segoe UI",
            "safe_zone_platform": "tiktok",
            "auto_apply_profile": True,
            "auto_clip_count": True,
            "normalize_audio": True,
        }
    )
    report["steps"]["profile"] = {"ok": profile["twitch_nick"] == "@diinjka", "twitch_nick": profile["twitch_nick"]}

    # Step 4: Create custom branding template
    custom_overlays = [
        clamp_layer_to_safe_zone(
            make_overlay_layer(
                role="twitch",
                text="Twitch: {twitch}",
                x=0.07,
                y=0.125,
                font_size=36,
                color="#F5F7FC",
                bg_enabled=True,
                bg_color="#11141E",
                bg_opacity=0.80,
                bg_radius=16,
                animation="platinum_shimmer",
                timing_mode="full",
            ),
            "tiktok",
        ),
        clamp_layer_to_safe_zone(
            make_overlay_layer(
                kind="image",
                role="logo",
                image_path=str(logo_path),
                x=0.72,
                y=0.12,
                width=0.11,
                opacity=0.92,
                bg_enabled=False,
                animation="fade_in",
                timing_mode="full",
            ),
            "tiktok",
        ),
        clamp_layer_to_safe_zone(
            make_overlay_layer(
                role="cta",
                text="Смотри стримы на Twitch",
                x=0.07,
                y=0.69,
                font_size=30,
                color="#FFFFFF",
                bg_enabled=True,
                bg_color="#1C1030",
                bg_opacity=0.80,
                bg_radius=14,
                animation="slide_up",
                timing_mode="end_only",
                duration_sec=3.5,
            ),
            "tiktok",
        ),
    ]
    assert all(check_safe_zone(o, "tiktok")["safe"] for o in custom_overlays)

    tpl = save_template(
        {
            "id": "diinjka_personal",
            "name": "diinjka Personal Showcase",
            "description": "Персональный шаблон @diinjka с ником Twitch, логотипом и анимациями",
            "aspect": "9:16",
            "layout": "split",
            "subtitle_preset": "obsidian_minimal",
            "subtitle_scale": 1.05,
            "transition": "fade",
            "sfx_style": "whoosh",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "safe_zone_platform": "tiktok",
            "overlays": custom_overlays,
        }
    )
    save_profile({"default_template_id": tpl["id"]})
    report["steps"]["template"] = {"ok": True, "template_id": tpl["id"], "overlays": len(custom_overlays)}

    # Step 5 & 6: 9-Stage Intelligent Analysis on cached VOD (0 re-download, 0 re-transcription)
    tr = json.loads(transcript_path.read_text(encoding="utf-8"))
    duration = float(tr.get("duration") or 5572.59)
    chat_heat = analyze_chat_heatmap(chat_path, duration)
    t0 = time.time()
    analysis = analyze_moments(
        transcript=tr,
        wav_path=audio_path,
        chat_heatmap=chat_heat,
        game_hint="auto",
        llm_cfg=None,
        top_k=10,
        video_path=video_path,
        auto_count=True,
    )
    analyze_sec = round(time.time() - t0, 2)
    moments = analysis["moments"]
    assert len(moments) >= 3, "Expected at least 3 strong moments"
    report["steps"]["analysis"] = {
        "ok": True,
        "elapsed_sec": analyze_sec,
        "moments_selected": len(moments),
        "stages": analysis["stages"],
    }

    # Test semantic queries requested by user
    q_funny = search_moments_by_query(tr, "самые смешные моменты", duration)
    q_creeper = search_moments_by_query(tr, "испугалась крипера", duration)
    q_teammates = search_moments_by_query(tr, "смешные разговоры с тиммейтами", duration)
    report["steps"]["semantic_queries"] = {
        "funny": len(q_funny),
        "creeper": len(q_creeper),
        "teammates": len(q_teammates),
    }

    # Register project in DB
    store = JobStore()
    proj = store.create_project(
        title="Twitch VOD 2953980180 (VANTA 1.0 Personal Acceptance)",
        source_url="https://www.twitch.tv/videos/2953980180",
        platform="twitch",
        game_hint="auto",
    )
    store.update_project(
        proj["id"],
        video_path=str(video_path),
        audio_path=str(audio_path),
        chat_path=str(chat_path),
        transcript_path=str(transcript_path),
        duration=duration,
        moments_json=json.dumps(moments, ensure_ascii=False),
    )

    # Step 7 & 8: Render top 3 clips with personal branding & individual edit plans
    out_dir = EXPORTS_DIR / "vanta_1_0_acceptance"
    out_dir.mkdir(parents=True, exist_ok=True)
    saved_clips = []
    for idx, m in enumerate(moments[:3]):
        plan = m.get("edit_plan") or {}
        c = store.save_clip(
            project_id=proj["id"],
            title=m["title"],
            description=m.get("explanation", ""),
            start_time=float(m["start"]),
            end_time=float(m["end"]),
            score=float(m["score"]),
            reasons=m.get("reasons", []),
            aspect="9:16",
            layout=plan.get("layout", "blur"),
            timeline={
                "template": tpl["id"],
                "subtitle_preset": plan.get("subtitle_preset", "obsidian_minimal"),
                "subtitle_scale": plan.get("subtitle_scale", 1.05),
                "transition": plan.get("transition", "fade"),
                "sfx_style": plan.get("sfx_style", "whoosh"),
                "add_zoom": plan.get("add_zoom", True),
                "remove_silence": True,
                "normalize_audio": True,
                "safe_zone_platform": "tiktok",
                "overlays": custom_overlays,
            },
        )
        out_mp4 = out_dir / f"clip_{idx+1}_{c['id']}_9x16.mp4"
        r = render_clip(
            video_path=video_path,
            transcript=tr,
            start_sec=float(m["start"]),
            end_sec=float(m["end"]),
            out_mp4=out_mp4,
            aspect="9:16",
            layout=plan.get("layout", "blur"),
            remove_silence=True,
            add_subtitles=True,
            add_zoom=plan.get("add_zoom", True),
            add_sfx=plan.get("sfx_style", "whoosh") != "none",
            use_nvenc=True,
            subtitle_preset=plan.get("subtitle_preset", "obsidian_minimal"),
            subtitle_scale=float(plan.get("subtitle_scale", 1.05)),
            transition=plan.get("transition", "fade"),
            sfx_style=plan.get("sfx_style", "whoosh"),
            overlays=custom_overlays,
            safe_zone_platform="tiktok",
            normalize_audio=True,
            game_hint=str(m.get("game", "auto")),
            clip_title=m["title"],
        )
        thumb = out_dir / f"clip_{idx+1}_{c['id']}.jpg"
        generate_clip_thumbnail(out_mp4, 1.5, m["title"], thumb)
        store.save_clip(
            project_id=proj["id"],
            clip_id=c["id"],
            title=m["title"],
            description=m.get("explanation", ""),
            start_time=float(m["start"]),
            end_time=float(m["end"]),
            score=float(m["score"]),
            reasons=m.get("reasons", []),
            aspect="9:16",
            layout=plan.get("layout", "blur"),
            timeline=c["timeline"],
            export_path=str(out_mp4),
            thumbnail_path=str(thumb),
        )
        qc = verify_clip_quality(out_mp4)
        assert qc["ok"], f"QC failed for {out_mp4}: {qc['issues']}"
        saved_clips.append(c)
        report["clips"].append(
            {
                "clip_id": c["id"],
                "title": m["title"],
                "path": str(out_mp4),
                "size_mb": round(out_mp4.stat().st_size / (1024 * 1024), 2),
                "encoder": r["encoder"],
                "overlays_rendered": r["overlays_rendered"],
                "plan_reason": plan.get("plan_reason", ""),
                "qc": qc,
            }
        )

    # Step 9: Modify clip #1 via AI text command
    agent = VantaAgent(store, LLMConfig("local", "ollama", "qwen2.5:7b", "http://127.0.0.1:11434/v1"), {"use_nvenc": True})
    ai_res = agent.run("Сделай этот клип динамичнее, добавь мой ник Twitch и сделай субтитры крупнее", project_id=proj["id"])
    assert any(t["tool"] == "edit_existing_clip" for t in ai_res.get("trace", []))
    report["steps"]["ai_text_edit"] = {"ok": True, "reply": ai_res["reply"]}

    # Step 10 & 11: Edit text overlay on video + typewriter animation & export
    edited_overlays = list(custom_overlays) + [
        clamp_layer_to_safe_zone(
            make_overlay_layer(
                role="custom",
                text="ЛУЧШИЙ МОМЕНТ СТРИМА",
                x=0.07,
                y=0.22,
                font_size=38,
                color="#FFE66D",
                bg_enabled=True,
                bg_color="#0D1017",
                bg_opacity=0.82,
                animation="typewriter",
                timing_mode="start_only",
                start_sec=0.2,
                duration_sec=4.0,
            ),
            "tiktok",
        )
    ]
    edited_mp4 = out_dir / "clip_1_edited_overlay_9x16.mp4"
    r_ed = render_clip(
        video_path=video_path,
        transcript=tr,
        start_sec=float(moments[0]["start"]),
        end_sec=float(moments[0]["end"]),
        out_mp4=edited_mp4,
        aspect="9:16",
        layout="blur",
        remove_silence=True,
        add_subtitles=True,
        add_zoom=True,
        add_sfx=True,
        use_nvenc=True,
        subtitle_preset="karaoke_gold",
        subtitle_scale=1.18,
        transition="flash",
        sfx_style="pop",
        overlays=edited_overlays,
        safe_zone_platform="tiktok",
        normalize_audio=True,
        clip_title=moments[0]["title"],
    )
    qc_ed = verify_clip_quality(edited_mp4)
    assert qc_ed["ok"], f"Edited clip QC failed: {qc_ed['issues']}"
    report["steps"]["manual_overlay_export"] = {
        "ok": True,
        "path": str(edited_mp4),
        "overlays_rendered": r_ed["overlays_rendered"],
        "qc": qc_ed,
    }

    # Step 1 & 13: Launch built VANTA-Clips.exe directly & verify persistence across restart
    exe_path = ROOT / "dist" / "VANTA-Clips-Portable-win64" / "VANTA-Clips.exe"
    assert exe_path.exists(), f"Built EXE missing: {exe_path}"
    env_vars = dict(**__import__("os").environ, VANTA_DATA_DIR=str(ROOT / "vanta_data"))
    proc = subprocess.Popen(
        [str(exe_path), "--headless", "--port", "8779"],
        cwd=str(exe_path.parent),
        env=env_vars,
    )
    try:
        ready = False
        for _ in range(30):
            time.sleep(0.5)
            try:
                resp = httpx.get("http://127.0.0.1:8779/api/health", timeout=2.0)
                if resp.status_code == 200 and resp.json().get("ok"):
                    ready = True
                    break
            except Exception:
                pass
        assert ready, "VANTA-Clips.exe did not respond on /api/health"
        p_persisted = httpx.get("http://127.0.0.1:8779/api/profile", timeout=3.0).json()["profile"]
        t_persisted = httpx.get("http://127.0.0.1:8779/api/templates", timeout=3.0).json()["templates"]
        c_persisted = httpx.get("http://127.0.0.1:8779/api/clips", timeout=3.0).json()["clips"]
        assert p_persisted["twitch_nick"] == "@diinjka"
        assert any(t["id"] == "diinjka_personal" for t in t_persisted)
        assert len(c_persisted) >= 3
        report["steps"]["exe_launch_and_persistence"] = {
            "ok": True,
            "exe": str(exe_path),
            "persisted_twitch": p_persisted["twitch_nick"],
            "persisted_templates": len(t_persisted),
            "persisted_clips": len(c_persisted),
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    log_path = LOGS_DIR / "vanta_1_0_acceptance.json"
    log_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"ACCEPTANCE_OK log={log_path}")
    print(json.dumps(report["steps"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
