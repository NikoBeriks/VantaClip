"""Full 1h 32m 52s Twitch VOD E2E pipeline test (no hardcoded timecodes).

Processes https://www.twitch.tv/videos/2953980180 completely:
1. Full video + audio + full Twitch chat download (cached/resumable)
2. Full Russian speech transcription on GTX 1660 SUPER CUDA (10-min chunks)
3. Multi-level 9-factor moment analysis + anti-noise filters + query search
4. Automatic rendering of top clips (NVENC, bt709, dynamic zoom, transitions, ASS subtitles, SFX)
5. Automated QC verification + AI Agent frame inspection & natural-language re-edit
6. Cache hit verification + hardware telemetry log (RAM, VRAM, GPU temp)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vanta_backend.ai.agent import VantaAgent
from vanta_backend.ai.analyzer import analyze_moments, search_moments_by_query
from vanta_backend.ai.providers import LLMConfig
from vanta_backend.ai.transcriber import transcribe_audio_chunked
from vanta_backend.config import DEFAULT_SETTINGS, EXPORTS_DIR, LOGS_DIR, PROJECTS_DIR, ensure_dirs
from vanta_backend.core.hardware import get_system_status
from vanta_backend.core.jobs import JobStore
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.ingest.downloader import ingest_source
from vanta_backend.video.renderer import render_clip, verify_clip_quality
from vanta_backend.video.thumbnails import generate_clip_metadata, generate_clip_thumbnail

VOD_URL = "https://www.twitch.tv/videos/2953980180"
PROJECT_ID = "vod_2953980180_full"


def snap_hw(label: str) -> dict:
    st = get_system_status()
    rec = {
        "stage": label,
        "ts": round(time.time(), 2),
        "ram_avail_gb": st.ram_available_gb,
        "ram_used_pct": st.ram_used_percent,
        "vram_free_mb": st.gpu.vram_free_mb,
        "vram_total_mb": st.gpu.vram_total_mb,
        "gpu_temp_c": st.gpu.temperature_c,
        "gpu_util_pct": st.gpu.utilization_pct,
    }
    print(
        f"[HW {label}] RAM={rec['ram_avail_gb']}GB free ({rec['ram_used_pct']}%) | "
        f"VRAM={rec['vram_free_mb']}/{rec['vram_total_mb']}MB | "
        f"GPU={rec['gpu_temp_c']}C ({rec['gpu_util_pct']}%)",
        flush=True,
    )
    return rec


def main() -> None:
    ensure_dirs()
    t_all = time.time()
    telemetry = [snap_hw("start")]
    store = JobStore()

    # Create or reuse deterministic full-VOD project
    proj = store.get_project(PROJECT_ID)
    if not proj:
        # Insert directly with deterministic ID via save pattern
        import sqlite3
        from vanta_backend.config import DB_PATH

        now = time.time()
        with sqlite3.connect(str(DB_PATH)) as conn:
            conn.execute(
                """INSERT OR IGNORE INTO projects (id, title, source_url, platform, game_hint, created_at, updated_at)
                   VALUES (?, ?, ?, 'twitch', 'auto', ?, ?)""",
                (PROJECT_ID, "Full Twitch VOD 2953980180", VOD_URL, now, now),
            )
        proj = store.get_project(PROJECT_ID)

    # 1. Full Ingest (entire 1h 32m 52s stream, no download_section!)
    t0 = time.time()
    ing = ingest_source(
        PROJECT_ID,
        VOD_URL,
        max_height=720,
        download_section=None,
        progress_cb=lambda p, msg: print(f"  [INGEST {int(p*100):3d}%] {msg}", flush=True) if int(p * 100) % 10 == 0 else None,
    )
    t_ingest = round(time.time() - t0, 2)
    chat_msgs = json.loads(Path(ing["chat_path"]).read_text(encoding="utf-8"))
    print(
        f"INGEST DONE in {t_ingest}s: title={ing['title']!r} dur={ing['media_info']['duration']:.1f}s "
        f"res={ing['media_info']['width']}x{ing['media_info']['height']} chat_msgs={len(chat_msgs)} chapters={len(ing['chapters'])}",
        flush=True,
    )
    store.update_project(
        PROJECT_ID,
        title=ing["title"],
        platform="twitch",
        video_path=ing["video_path"],
        audio_path=ing["audio_path"],
        chat_path=ing["chat_path"],
        duration=ing["media_info"]["duration"],
        game_hint=ing["game_hint"],
    )
    telemetry.append(snap_hw("after_ingest"))

    # 2. Full Russian Speech Transcription (chunked 10-min, CUDA int8_float16)
    proj_dir = PROJECTS_DIR / PROJECT_ID
    t0 = time.time()
    tr = transcribe_audio_chunked(
        Path(ing["audio_path"]),
        proj_dir,
        preferred_model="medium",
        language="ru",
        use_cuda=True,
        progress_cb=lambda p, msg: print(f"  [WHISPER {int(p*100):3d}%] {msg}", flush=True),
    )
    t_whisper = round(time.time() - t0, 2)
    store.update_project(PROJECT_ID, transcript_path=str(proj_dir / "transcript.json"))
    print(
        f"WHISPER DONE in {t_whisper}s: model={tr['model']} device={tr['device']} "
        f"segments={len(tr['segments'])} dur={tr['duration']:.1f}s",
        flush=True,
    )
    telemetry.append(snap_hw("after_whisper"))

    # Verify cache hit (no reprocessing)
    t_c0 = time.time()
    tr_cached = transcribe_audio_chunked(Path(ing["audio_path"]), proj_dir, preferred_model="medium", language="ru", use_cuda=True)
    t_cache = round(time.time() - t_c0, 3)
    assert len(tr_cached["segments"]) == len(tr["segments"])
    print(f"CACHE CHECK: transcript reload took {t_cache}s (0 chunks reprocessed)", flush=True)

    # 3. Full Multi-Level Analysis (no hardcoded timecodes)
    t0 = time.time()
    chat_heat = analyze_chat_heatmap(Path(ing["chat_path"]), float(ing["media_info"]["duration"]))
    analysis = analyze_moments(
        transcript=tr,
        wav_path=Path(ing["audio_path"]),
        chat_heatmap=chat_heat,
        game_hint=ing["game_hint"],
        chapters=ing["chapters"],
        top_k=12,
    )
    t_analyze = round(time.time() - t0, 2)
    store.update_project(PROJECT_ID, moments_json=json.dumps(analysis["moments"], ensure_ascii=False))
    (proj_dir / "heatmap.json").write_text(json.dumps(analysis["heatmap"]), encoding="utf-8")
    print(f"ANALYZE DONE in {t_analyze}s: found {len(analysis['moments'])} top moments", flush=True)
    for idx, m in enumerate(analysis["moments"][:6]):
        print(
            f"  #{idx+1} score={m['score']} [{m['start']:.1f}-{m['end']:.1f}s] ({m['game']}) "
            f"{m['title']} | {m.get('explanation', '')}",
            flush=True,
        )
    telemetry.append(snap_hw("after_analyze"))

    # 3b. Arbitrary Russian Query Search Verification
    query_results = {}
    for q in ("смешной момент", "крипер", "сарказм", "клатч"):
        hits = search_moments_by_query(tr, q, duration=float(ing["media_info"]["duration"]), max_results=3)
        query_results[q] = [{"start": h["start"], "end": h["end"], "score": h["score"], "title": h["title"]} for h in hits]
        print(f"  QUERY '{q}': {len(hits)} hits", flush=True)

    # 4. Auto-Render Top 4 Moments + Thumbnails + Self-QC
    t0 = time.time()
    rendered_clips = []
    templates = ["vanta_obsidian", "gaming_split", "hype_shorts", "vanta_obsidian"]
    for idx, m in enumerate(analysis["moments"][:4]):
        tpl = templates[idx % len(templates)]
        meta = generate_clip_metadata(m["title"], m["text"], m.get("game", "auto"))
        clip = store.save_clip(
            project_id=PROJECT_ID,
            title=meta["title"],
            description=meta["description"],
            start_time=float(m["start"]),
            end_time=float(m["end"]),
            score=float(m["score"]),
            reasons=m.get("reasons", []),
            aspect="9:16",
            layout="split",
            timeline={"template": tpl},
        )
        out_mp4 = EXPORTS_DIR / PROJECT_ID / f"clip_{idx+1}_{clip['id']}_9x16.mp4"
        r = render_clip(
            video_path=Path(ing["video_path"]),
            transcript=tr,
            start_sec=float(m["start"]),
            end_sec=float(m["end"]),
            out_mp4=out_mp4,
            aspect="9:16",
            layout="split",
            remove_silence=True,
            add_subtitles=True,
            add_zoom=True,
            add_sfx=True,
            use_nvenc=True,
            template=tpl,
        )
        thumb = EXPORTS_DIR / PROJECT_ID / f"clip_{idx+1}_{clip['id']}.jpg"
        generate_clip_thumbnail(out_mp4, 1.5, meta["title"], thumb)
        qc = verify_clip_quality(out_mp4)
        store.save_clip(
            project_id=PROJECT_ID,
            clip_id=clip["id"],
            title=meta["title"],
            description=meta["description"],
            start_time=float(m["start"]),
            end_time=float(m["end"]),
            score=float(m["score"]),
            reasons=m.get("reasons", []),
            aspect="9:16",
            layout="split",
            timeline={"template": tpl},
            export_path=str(out_mp4),
            thumbnail_path=str(thumb),
        )
        rendered_clips.append({"clip_id": clip["id"], "title": meta["title"], "template": tpl, "render": r, "qc": qc})
        print(
            f"  CLIP #{idx+1} [{r['encoder']}] {out_mp4.name} | QC={'OK' if qc['ok'] else qc['issues']} "
            f"| {qc['probe'].get('width')}x{qc['probe'].get('height')} {qc['probe'].get('duration', 0):.1f}s vol={qc.get('mean_volume_db')}dB",
            flush=True,
        )
    t_render = round(time.time() - t0, 2)
    telemetry.append(snap_hw("after_render"))

    # 5. AI Agent Frame Inspection + Natural-Language Re-Edit Test
    agent = VantaAgent(
        store,
        LLMConfig(mode="local", provider="ollama", model="qwen2.5:7b", base_url="http://127.0.0.1:11434/v1"),
        DEFAULT_SETTINGS,
    )
    ag_frames = agent.run("Проверь кадры и визуальную динамику лучшего момента", project_id=PROJECT_ID)
    ag_reedit = agent.run("Перемонтируй последний клип в 16:9 с плавным зумом и шаблоном cinema_wide", project_id=PROJECT_ID)
    print(f"AGENT FRAMES: {ag_frames['reply']}", flush=True)
    print(f"AGENT RE-EDIT: {ag_reedit['reply']}", flush=True)
    telemetry.append(snap_hw("end"))

    report = {
        "vod_url": VOD_URL,
        "project_id": PROJECT_ID,
        "title": ing["title"],
        "duration_sec": ing["media_info"]["duration"],
        "chat_messages": len(chat_msgs),
        "transcript_segments": len(tr["segments"]),
        "whisper_model": tr["model"],
        "whisper_device": tr["device"],
        "timings_sec": {
            "ingest": t_ingest,
            "whisper": t_whisper,
            "cache_reload": t_cache,
            "analyze": t_analyze,
            "render_4_clips": t_render,
            "total": round(time.time() - t_all, 2),
        },
        "top_moments": analysis["moments"][:8],
        "query_results": query_results,
        "rendered_clips": rendered_clips,
        "agent_frames_reply": ag_frames["reply"],
        "agent_reedit_reply": ag_reedit["reply"],
        "telemetry": telemetry,
    }
    log_path = LOGS_DIR / "full_vod_e2e.json"
    log_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FULL VOD E2E REPORT SAVED -> {log_path} (total {report['timings_sec']['total']}s)", flush=True)


if __name__ == "__main__":
    main()
