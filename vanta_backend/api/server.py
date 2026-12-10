"""FastAPI REST server, background batch worker, crash recovery, and media streaming."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..ai.agent import VantaAgent
from ..ai.analyzer import analyze_moments, search_moments_by_query
from ..ai.providers import LLMConfig, PROVIDER_DEFAULTS
from ..ai.transcriber import transcribe_audio_chunked
from ..config import (
    APP_NAME,
    APP_VERSION,
    BASE_DIR,
    DEFAULT_SETTINGS,
    EXPORTS_DIR,
    PROJECTS_DIR,
    SETTINGS_PATH,
    ensure_dirs,
)
from ..core.hardware import get_system_status
from ..core.jobs import JobStore
from ..core.secrets import SecretStore
from ..ingest.chat import analyze_chat_heatmap
from ..ingest.downloader import ingest_source
from ..services.monitor import StreamMonitorService
from ..services.telegram_bot import send_message_to_telegram, send_video_to_telegram
from ..video.renderer import render_clip
from ..video.thumbnails import generate_clip_metadata, generate_clip_thumbnail

ensure_dirs()
store = JobStore()
secrets = SecretStore()
_SETTINGS_LOCK = threading.Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vanta-worker")


def load_settings() -> dict[str, Any]:
    with _SETTINGS_LOCK:
        cfg = dict(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                cfg.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        return cfg


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _SETTINGS_LOCK:
        cfg = dict(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                cfg.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        cfg.update({k: v for k, v in patch.items() if v is not None})
        SETTINGS_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg


def _build_llm_cfg(settings: dict[str, Any]) -> LLMConfig:
    prov = settings.get("ai_provider", "ollama")
    defaults = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["ollama"])
    return LLMConfig(
        mode=settings.get("ai_mode", "hybrid"),
        provider=prov,
        model=settings.get("ai_model") or defaults["default_model"],
        base_url=settings.get("ai_base_url") or defaults["base_url"],
    )


def _run_pipeline_job(job_id: str, start_sec: float | None = None, end_sec: float | None = None, auto_render: bool = True) -> None:
    job = store.get_job(job_id)
    if not job:
        return
    proj_id = job.get("project_id")
    if not proj_id:
        proj = store.create_project(title="Новый проект", source_url=job["source"])
        proj_id = proj["id"]
        store.update_job(job_id, project_id=proj_id)
    else:
        proj = store.get_project(proj_id)  # type: ignore[assignment]

    settings = load_settings()
    checkpoint = dict(job.get("checkpoint") or {})
    proj_dir = PROJECTS_DIR / proj_id
    proj_dir.mkdir(parents=True, exist_ok=True)

    try:
        store.update_job(job_id, status="running", stage="downloading", progress=0.05, message="Загрузка медиа...")

        # Stage 1: Ingest
        if not checkpoint.get("ingested"):
            sec_range = (start_sec, end_sec) if (start_sec is not None and end_sec is not None) else None
            ing = ingest_source(
                proj_id,
                job["source"],
                progress_cb=lambda p, msg: store.update_job(job_id, progress=round(0.05 + p * 0.25, 3), message=msg),
                download_section=sec_range,
            )
            store.update_project(
                proj_id,
                title=ing["title"],
                platform=ing["platform"],
                video_path=ing["video_path"],
                audio_path=ing["audio_path"],
                chat_path=ing["chat_path"],
                duration=ing["media_info"]["duration"],
                game_hint=ing["game_hint"] if proj.get("game_hint", "auto") == "auto" else proj["game_hint"],
            )
            checkpoint["ingested"] = True
            checkpoint["chapters"] = ing.get("chapters", [])
            store.update_job(job_id, checkpoint=checkpoint, progress=0.30)

        proj = store.get_project(proj_id)  # type: ignore[assignment]

        # Stage 2: Transcribe (chunked + cached)
        store.update_job(job_id, stage="transcribing", progress=0.32, message="Распознавание речи (Whisper RU)...")
        if not checkpoint.get("transcribed"):
            tr = transcribe_audio_chunked(
                Path(proj["audio_path"]),
                proj_dir,
                preferred_model=settings.get("whisper_model", "medium"),
                language=settings.get("whisper_language", "ru"),
                use_cuda=bool(settings.get("use_cuda", True)),
                progress_cb=lambda p, msg: store.update_job(job_id, progress=round(0.32 + p * 0.35, 3), message=msg),
            )
            store.update_project(proj_id, transcript_path=str(proj_dir / "transcript.json"))
            checkpoint["transcribed"] = True
            store.update_job(job_id, checkpoint=checkpoint, progress=0.67)
        else:
            tr = json.loads((proj_dir / "transcript.json").read_text(encoding="utf-8"))

        # Stage 3: Analyze moments
        store.update_job(job_id, stage="analyzing", progress=0.70, message="Анализ смысла, юмора, чата и игрового контекста...")
        if not checkpoint.get("analyzed"):
            chat_heat = analyze_chat_heatmap(Path(proj["chat_path"]), float(proj["duration"] or 0.0))
            analysis = analyze_moments(
                transcript=tr,
                wav_path=Path(proj["audio_path"]),
                chat_heatmap=chat_heat,
                game_hint=proj.get("game_hint", "auto"),
                chapters=checkpoint.get("chapters"),
                llm_cfg=_build_llm_cfg(settings),
            )
            store.update_project(proj_id, moments_json=json.dumps(analysis["moments"], ensure_ascii=False))
            (proj_dir / "heatmap.json").write_text(json.dumps(analysis["heatmap"]), encoding="utf-8")
            checkpoint["analyzed"] = True
            store.update_job(job_id, checkpoint=checkpoint, progress=0.80)
        else:
            analysis = {"moments": proj.get("moments") or []}

        # Stage 4: Auto-render top moments
        if auto_render and not checkpoint.get("rendered"):
            store.update_job(job_id, stage="rendering", progress=0.82, message="Автоматический монтаж лучших клипов (NVENC)...")
            top_moments = (analysis.get("moments") or [])[:3]
            aspect = settings.get("default_aspect", "9:16")
            for idx, m in enumerate(top_moments):
                meta = generate_clip_metadata(m.get("title", f"Clip {idx+1}"), m.get("text", ""), m.get("game", "auto"))
                clip = store.save_clip(
                    project_id=proj_id,
                    title=meta["title"],
                    description=meta["description"],
                    start_time=float(m["start"]),
                    end_time=float(m["end"]),
                    score=float(m.get("score", 50.0)),
                    reasons=m.get("reasons", []),
                    aspect=aspect,
                    layout="split",
                )
                out_mp4 = EXPORTS_DIR / proj_id / f"{clip['id']}_{aspect.replace(':', 'x')}.mp4"
                render_clip(
                    video_path=Path(proj["video_path"]),
                    transcript=tr,
                    start_sec=float(m["start"]),
                    end_sec=float(m["end"]),
                    out_mp4=out_mp4,
                    aspect=aspect,
                    layout="split",
                    use_nvenc=bool(settings.get("use_nvenc", True)),
                )
                thumb_path = EXPORTS_DIR / proj_id / f"{clip['id']}.jpg"
                try:
                    generate_clip_thumbnail(out_mp4, 1.5, meta["title"], thumb_path)
                except Exception:
                    thumb_path = None  # type: ignore[assignment]
                store.save_clip(
                    project_id=proj_id,
                    clip_id=clip["id"],
                    title=meta["title"],
                    description=meta["description"],
                    start_time=float(m["start"]),
                    end_time=float(m["end"]),
                    score=float(m.get("score", 50.0)),
                    reasons=m.get("reasons", []),
                    aspect=aspect,
                    layout="split",
                    export_path=str(out_mp4),
                    thumbnail_path=str(thumb_path) if thumb_path else None,
                )
                if settings.get("telegram_auto_send") and settings.get("telegram_chat_id"):
                    send_video_to_telegram(out_mp4, meta["title"], settings["telegram_chat_id"], secrets)
                store.update_job(job_id, progress=round(0.82 + 0.16 * ((idx + 1) / max(len(top_moments), 1)), 3))
            checkpoint["rendered"] = True
            store.update_job(job_id, checkpoint=checkpoint)

        store.update_job(job_id, status="completed", stage="done", progress=1.0, message="Готово")
        if settings.get("telegram_auto_send") and settings.get("telegram_chat_id"):
            send_message_to_telegram(f"VANTA Clips: проект '{proj['title']}' успешно обработан!", settings["telegram_chat_id"], secrets)
    except Exception as exc:
        store.update_job(job_id, status="failed", error=str(exc), message=f"Ошибка: {exc}")


def _enqueue_from_monitor(url: str, platform: str) -> None:
    proj = store.create_project(title=f"Auto Stream ({platform})", source_url=url, platform=platform)
    job = store.create_job("pipeline", url, project_id=proj["id"])
    _EXECUTOR.submit(_run_pipeline_job, job["id"], None, None, True)


monitor_service = StreamMonitorService(store, _enqueue_from_monitor, interval_sec=load_settings().get("monitor_interval_sec", 120))

app = FastAPI(title=APP_NAME, version=APP_VERSION)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def _on_startup() -> None:
    recoverable = store.mark_interrupted_on_startup()
    for j in recoverable:
        if j["status"] == "queued":
            _EXECUTOR.submit(_run_pipeline_job, j["id"], None, None, True)
    monitor_service.start()


class ImportRequest(BaseModel):
    sources: list[str] = Field(..., min_length=1)
    game_hint: str = "auto"
    auto_render: bool = True
    start_sec: float | None = None
    end_sec: float | None = None


class SearchRequest(BaseModel):
    query: str


class ClipSaveRequest(BaseModel):
    project_id: str
    clip_id: str | None = None
    title: str
    description: str = ""
    start_time: float
    end_time: float
    aspect: str = "9:16"
    layout: str = "split"
    timeline: dict[str, Any] = Field(default_factory=dict)


class RenderRequest(BaseModel):
    aspect: str = "9:16"
    layout: str = "split"
    remove_silence: bool = True
    add_subtitles: bool = True
    add_zoom: bool = True
    add_sfx: bool = True


class AgentRequest(BaseModel):
    goal: str
    project_id: str | None = None


class SecretsRequest(BaseModel):
    secrets: dict[str, str]


class MonitorCreateRequest(BaseModel):
    platform: str
    channel: str
    auto_process: bool = True


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "app": APP_NAME, "version": APP_VERSION}


@app.get("/api/hardware")
def hardware_status() -> dict[str, Any]:
    return get_system_status().to_dict()


@app.get("/api/settings")
def get_settings_ep() -> dict[str, Any]:
    return {"settings": load_settings(), "secrets_configured": secrets.list_configured(), "providers": PROVIDER_DEFAULTS}


@app.post("/api/settings")
def update_settings_ep(patch: dict[str, Any]) -> dict[str, Any]:
    return {"settings": save_settings(patch)}


@app.post("/api/secrets")
def update_secrets_ep(req: SecretsRequest) -> dict[str, Any]:
    for k, v in req.secrets.items():
        secrets.set_secret(k, v)
    return {"ok": True, "secrets_configured": secrets.list_configured()}


@app.post("/api/jobs/import")
def import_sources_ep(req: ImportRequest) -> dict[str, Any]:
    created = []
    for src in req.sources:
        s = src.strip()
        if not s:
            continue
        proj = store.create_project(title=Path(s).name if "://" not in s else s, source_url=s, game_hint=req.game_hint)
        job = store.create_job("pipeline", s, project_id=proj["id"])
        _EXECUTOR.submit(_run_pipeline_job, job["id"], req.start_sec, req.end_sec, req.auto_render)
        created.append(job)
    return {"jobs": created}


@app.get("/api/jobs")
def list_jobs_ep() -> dict[str, Any]:
    return {"jobs": store.list_jobs()}


@app.post("/api/jobs/{job_id}/resume")
def resume_job_ep(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    store.update_job(job_id, status="queued", error=None, message="Возобновление задачи...")
    _EXECUTOR.submit(_run_pipeline_job, job_id, None, None, True)
    return {"ok": True, "job": store.get_job(job_id)}


@app.get("/api/projects")
def list_projects_ep() -> dict[str, Any]:
    return {"projects": store.list_projects()}


@app.get("/api/projects/{project_id}")
def get_project_ep(project_id: str) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj:
        raise HTTPException(404, "Project not found")
    proj_dir = PROJECTS_DIR / project_id
    heatmap = []
    hp = proj_dir / "heatmap.json"
    if hp.exists():
        heatmap = json.loads(hp.read_text(encoding="utf-8"))
    transcript_preview = []
    tp = proj.get("transcript_path")
    if tp and Path(tp).exists():
        tr = json.loads(Path(tp).read_text(encoding="utf-8"))
        transcript_preview = (tr.get("segments") or [])[:250]
    clips = store.list_clips(project_id)
    return {"project": proj, "heatmap": heatmap, "transcript": transcript_preview, "clips": clips}


@app.post("/api/projects/{project_id}/search")
def search_project_ep(project_id: str, req: SearchRequest) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj or not proj.get("transcript_path"):
        raise HTTPException(404, "Project or transcript not found")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8"))
    hits = search_moments_by_query(tr, req.query, duration=float(proj.get("duration") or 0.0))
    return {"hits": hits}


@app.post("/api/projects/{project_id}/analyze")
def reanalyze_project_ep(project_id: str) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj or not proj.get("transcript_path"):
        raise HTTPException(404, "Project or transcript not found")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8"))
    chat_heat = analyze_chat_heatmap(Path(proj["chat_path"]), float(proj.get("duration") or 0.0))
    res = analyze_moments(
        tr,
        Path(proj["audio_path"]),
        chat_heat,
        game_hint=proj.get("game_hint", "auto"),
        llm_cfg=_build_llm_cfg(load_settings()),
    )
    store.update_project(project_id, moments_json=json.dumps(res["moments"], ensure_ascii=False))
    return res


@app.post("/api/clips")
def save_clip_ep(req: ClipSaveRequest) -> dict[str, Any]:
    clip = store.save_clip(
        project_id=req.project_id,
        clip_id=req.clip_id,
        title=req.title,
        description=req.description,
        start_time=req.start_time,
        end_time=req.end_time,
        aspect=req.aspect,
        layout=req.layout,
        timeline=req.timeline,
    )
    return {"clip": clip}


@app.post("/api/clips/{clip_id}/render")
def render_clip_ep(clip_id: str, req: RenderRequest) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Clip not found")
    proj = store.get_project(clip["project_id"])
    if not proj or not proj.get("video_path"):
        raise HTTPException(404, "Source video missing")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8")) if proj.get("transcript_path") else {"segments": []}
    out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip_id}_{req.aspect.replace(':', 'x')}.mp4"
    res = render_clip(
        video_path=Path(proj["video_path"]),
        transcript=tr,
        start_sec=float(clip["start_time"]),
        end_sec=float(clip["end_time"]),
        out_mp4=out_mp4,
        aspect=req.aspect,
        layout=req.layout,
        remove_silence=req.remove_silence,
        add_subtitles=req.add_subtitles,
        add_zoom=req.add_zoom,
        add_sfx=req.add_sfx,
        use_nvenc=bool(load_settings().get("use_nvenc", True)),
    )
    thumb_path = EXPORTS_DIR / proj["id"] / f"{clip_id}.jpg"
    try:
        generate_clip_thumbnail(out_mp4, 1.5, clip["title"], thumb_path)
    except Exception:
        thumb_path = None  # type: ignore[assignment]
    updated = store.save_clip(
        project_id=proj["id"],
        clip_id=clip_id,
        title=clip["title"],
        description=clip.get("description", ""),
        start_time=clip["start_time"],
        end_time=clip["end_time"],
        score=clip.get("score", 0.0),
        reasons=clip.get("reasons", []),
        aspect=req.aspect,
        layout=req.layout,
        timeline=clip.get("timeline", {}),
        export_path=str(out_mp4),
        thumbnail_path=str(thumb_path) if thumb_path else None,
    )
    return {"clip": updated, "render": res}


@app.post("/api/clips/{clip_id}/telegram")
def send_clip_telegram_ep(clip_id: str) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    if not clip or not clip.get("export_path"):
        raise HTTPException(400, "Clip is not rendered yet")
    chat_id = load_settings().get("telegram_chat_id", "")
    return send_video_to_telegram(Path(clip["export_path"]), clip["title"], chat_id=chat_id, secrets=secrets)


@app.post("/api/agent/run")
def run_agent_ep(req: AgentRequest) -> dict[str, Any]:
    settings = load_settings()
    agent = VantaAgent(store=store, llm_cfg=_build_llm_cfg(settings), settings=settings)
    return agent.run(req.goal, project_id=req.project_id)


@app.get("/api/monitors")
def list_monitors_ep() -> dict[str, Any]:
    return {"monitors": store.list_monitors()}


@app.post("/api/monitors")
def add_monitor_ep(req: MonitorCreateRequest) -> dict[str, Any]:
    return {"monitor": store.add_monitor(req.platform, req.channel, req.auto_process)}


@app.delete("/api/monitors/{monitor_id}")
def delete_monitor_ep(monitor_id: str) -> dict[str, Any]:
    store.delete_monitor(monitor_id)
    return {"ok": True}


@app.post("/api/monitors/check")
def check_monitors_ep() -> dict[str, Any]:
    return {"results": monitor_service.check_once()}


@app.get("/api/media/file")
def serve_media_file(path: str) -> FileResponse:
    p = Path(path).resolve()
    allowed_roots = [PROJECTS_DIR.resolve(), EXPORTS_DIR.resolve()]
    if not any(str(p).startswith(str(r)) for r in allowed_roots) or not p.exists():
        raise HTTPException(403, "Access denied or file not found")
    return FileResponse(p)


FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
