"""Real E2E verification script against Twitch VOD https://www.twitch.tv/videos/2953980180."""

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
from vanta_backend.config import DEFAULT_SETTINGS, EXPORTS_DIR, PROJECTS_DIR
from vanta_backend.core.hardware import get_system_status
from vanta_backend.core.jobs import JobStore
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.ingest.downloader import ingest_source, probe_media
from vanta_backend.video.renderer import render_clip
from vanta_backend.video.thumbnails import generate_clip_thumbnail


def main() -> None:
    t0 = time.time()
    hw_before = get_system_status()
    print(f"HW_BEFORE: ram_avail={hw_before.ram_available_gb}GB, vram_free={hw_before.gpu.vram_free_mb}MB")

    store = JobStore()
    url = "https://www.twitch.tv/videos/2953980180"
    proj = store.create_project("E2E Twitch 2953980180", url, "twitch")
    pid = proj["id"]

    # 1. Ingest (0..150s covers Minecraft + Counter-Strike chapters)
    ing = ingest_source(pid, url, download_section=(0, 150))
    print(
        f"INGEST: title={ing['title']!r} dur={ing['media_info']['duration']}s "
        f"game_hint={ing['game_hint']} chat_bytes={Path(ing['chat_path']).stat().st_size}"
    )
    store.update_project(
        pid,
        title=ing["title"],
        video_path=ing["video_path"],
        audio_path=ing["audio_path"],
        chat_path=ing["chat_path"],
        duration=ing["media_info"]["duration"],
        game_hint=ing["game_hint"],
    )

    # 2. Transcribe Russian on CUDA
    proj_dir = PROJECTS_DIR / pid
    tr = transcribe_audio_chunked(
        Path(ing["audio_path"]),
        proj_dir,
        preferred_model="small",
        language="ru",
        use_cuda=True,
    )
    store.update_project(pid, transcript_path=str(proj_dir / "transcript.json"))
    print(f"TRANSCRIPT: model={tr['model']} device={tr['device']} segments={len(tr['segments'])}")
    for s in tr["segments"][:5]:
        print(f"  SEG {s['start']:.1f}-{s['end']:.1f}: {s['text'][:80]}")

    # 3. Analyze moments + query search
    chat_heat = analyze_chat_heatmap(Path(ing["chat_path"]), ing["media_info"]["duration"])
    analysis = analyze_moments(
        tr,
        Path(ing["audio_path"]),
        chat_heat,
        game_hint=ing["game_hint"],
        chapters=ing["chapters"],
        top_k=3,
    )
    store.update_project(pid, moments_json=json.dumps(analysis["moments"], ensure_ascii=False))
    print(f"MOMENTS: count={len(analysis['moments'])}")
    for m in analysis["moments"]:
        print(f"  MOMENT score={m['score']} {m['start']}-{m['end']}s | {m['title']} | {m['reasons']}")

    # 4. Render 9:16, 16:9, 1:1
    top_m = analysis["moments"][0] if analysis["moments"] else {"start": 10.0, "end": 35.0, "title": "E2E Highlight"}
    for aspect in ("9:16", "16:9", "1:1"):
        out_mp4 = EXPORTS_DIR / pid / f"e2e_{aspect.replace(':', 'x')}.mp4"
        r = render_clip(
            Path(ing["video_path"]),
            tr,
            float(top_m["start"]),
            float(top_m["end"]),
            out_mp4,
            aspect=aspect,
            layout="split",
            use_nvenc=True,
        )
        pr = probe_media(out_mp4)
        print(f"RENDER {aspect}: encoder={r['encoder']} face_found={r['face_found']} probe={pr}")

    thumb = EXPORTS_DIR / pid / "e2e_thumb.jpg"
    generate_clip_thumbnail(EXPORTS_DIR / pid / "e2e_9x16.mp4", 1.5, top_m["title"], thumb)
    print(f"THUMB: exists={thumb.exists()} bytes={thumb.stat().st_size}")

    # 5. Agent test
    agent = VantaAgent(
        store,
        LLMConfig(mode="local", provider="ollama", model="qwen2.5:7b", base_url="http://127.0.0.1:11434/v1"),
        DEFAULT_SETTINGS,
    )
    ag_res = agent.run("Найди момент и смонтируй клип в 9:16", project_id=pid)
    print(f"AGENT: mode={ag_res['mode']} reply={ag_res['reply']}")

    hw_after = get_system_status()
    print(f"HW_AFTER: ram_avail={hw_after.ram_available_gb}GB, vram_free={hw_after.gpu.vram_free_mb}MB")
    print(f"ELAPSED_SEC: {round(time.time() - t0, 2)}")


if __name__ == "__main__":
    main()
