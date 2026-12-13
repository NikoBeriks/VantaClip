"""FastAPI REST server, background batch worker, crash recovery, and media streaming."""

from __future__ import annotations

import asyncio
import json
from functools import wraps
import shutil
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from ..native import bridge, editing, gateway
from .clipmaster import schedule_auto, cancel_auto_job as cancel_clipmaster_auto_job, router as clipmaster_router
from ..native.contract import Fault
from fastapi.responses import Response
from .library import router as library_router, restoring, start_restore
from .playback import router as playback_router
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..ai.agent import VantaAgent
from ..ai import moment_semantics as semantics
from ..ai.analyzer import analyze_moments, search_moments_by_query
from ..ai.director import build_director_plan
from ..ai.moment_intelligence import COMPONENT_LICENSES, extract_moment_features
from ..ai.providers import GEMINI_DEPRECATED_FREE_MODELS, LLMConfig, PROVIDER_DEFAULTS, UnifiedLLMClient, get_quota_status
from ..ai.transcriber import transcribe_audio_chunked
from ..config import (
    APP_NAME,
    APP_VERSION,
    ASSETS_DIR,
    BASE_DIR,
    CACHE_DIR,
    DATA_DIR,
    DEFAULT_SETTINGS,
    EXPORTS_DIR,
    PROJECTS_DIR,
    SETTINGS_PATH,
    ensure_dirs,
)
from ..core.branding import (
    AVAILABLE_FONTS,
    COMPOSITION_MODES,
    OVERLAY_ANIMATIONS,
    SAFE_ZONES,
    TIMING_MODES,
    check_safe_zone,
    clamp_layer_to_safe_zone,
    compose_smart_overlays,
    delete_template,
    duplicate_template,
    get_template,
    list_templates,
    load_profile,
    save_profile,
    save_template,
)
from ..core.hardware import get_system_status
from ..core.jobs import JobStore, JobCancelledError, check_cancelled
from ..core.secrets import SecretStore
from ..ingest.chat import analyze_chat_heatmap
from ..ingest.downloader import ingest_source
from ..services.monitor import StreamMonitorService
from ..services.telegram_bot import send_message_to_telegram, send_video_to_telegram
from ..video.banners import BANNER_PRESETS, list_banner_presets, render_banner_thumbnail_bytes
from ..video.layouts import (
    EXPORT_FORMATS,
    LAYOUT_CATALOG,
    compute_layout_geometry,
    delete_custom_layout,
    load_custom_layouts,
    save_custom_layout,
)
from ..video.motion_studio import (
    MOTION_EFFECTS,
    STICKER_CATALOG,
    STICKER_CATEGORIES,
    SUPPORTED_IMPORT_EXTS,
    render_sticker_animated_webp_bytes,
)
from ..video.renderer import STYLE_TEMPLATES, render_clip, verify_clip_quality
from ..video.subtitles import SUBTITLE_PRESETS, list_subtitle_presets
from ..video.thumbnails import generate_clip_metadata, generate_clip_thumbnail

ensure_dirs()
store = JobStore()
secrets = SecretStore()
_SETTINGS_LOCK = threading.Lock()


class SharedWorker(ThreadPoolExecutor):
    def __init__(self):
        super().__init__(max_workers=1, thread_name_prefix="vanta-worker")
        self.pending = set()
        self.guard = threading.Lock()

    def submit(self, fn, /, *args, **kwargs):
        from ..core.resources import measured
        jid = kwargs.pop("_measure_job", None)
        if args and (fn is _run_pipeline_job or getattr(fn, "__qualname__", "") == "Queue.run"):
            jid = args[0]
        if jid:
            task = super().submit(measured, store, jid, load_settings(), fn, *args, **kwargs)
        else:
            task = super().submit(fn, *args, **kwargs)
        with self.guard:
            self.pending.add(task)
        task.add_done_callback(self.finished)
        return task

    def finished(self, task):
        with self.guard:
            self.pending.discard(task)

    def busy(self):
        with self.guard:
            return bool(self.pending)


_EXECUTOR = SharedWorker()


def serialized(fn):
    @wraps(fn)
    def execute(*args, **kwargs):
        if threading.current_thread().name.startswith("vanta-worker"):
            return fn(*args, **kwargs)
        return _EXECUTOR.submit(fn, *args, **kwargs).result()
    return execute


def load_settings() -> dict[str, Any]:
    with _SETTINGS_LOCK:
        cfg = dict(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                cfg.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        cfg["free_only"] = True
        if (DATA_DIR / ".qa-copy").is_file():
            cfg["telegram_auto_send"] = False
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
        cfg["free_only"] = True
        if cfg.get("performance_mode") not in ("max","balanced","background","eco"):
            raise HTTPException(422,"Неизвестный режим")
        if type(cfg.get("stream_cache_mb")) is not int or not 128 <= cfg["stream_cache_mb"] <= 4096:
            raise HTTPException(422,"Лимит кэша от 128 до 4096 МиБ")
        bridge.atomic(SETTINGS_PATH,json.dumps(cfg,ensure_ascii=False,indent=2).encode())
        return cfg


def _build_llm_cfg(settings: dict[str, Any]) -> LLMConfig:
    prov = settings.get("ai_provider", "gemini")
    defaults = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["gemini"])
    model = settings.get("ai_model") or defaults["default_model"]
    free_only = bool(settings.get("free_only", True))
    return LLMConfig(
        mode=settings.get("ai_mode", "hybrid"),
        provider=prov,
        model=model,
        base_url=settings.get("ai_base_url") or defaults["base_url"],
        free_only=free_only,
    )


_legacy_cancel: dict[str,threading.Event] = {}


def _run_pipeline_job(job_id: str, start_sec=None, end_sec=None, auto_render=True):
    cancel = _legacy_cancel[job_id] = threading.Event()
    try:
        job = store.get_job(job_id)
        if job and job["status"]=="queued":
            args = job["checkpoint"].get("import_args",[start_sec,end_sec,auto_render])
            _legacy_pipeline(job_id,*args,cancel)
    finally:
        _legacy_cancel.pop(job_id,None)


def _legacy_pipeline(job_id, start_sec, end_sec, auto_render, cancel):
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
        from ..core.resources import guard
        guard(cancel)
        if job["status"] != "queued":
            return
        store.update_job(job_id, status="running", stage="downloading", progress=0.05, message="Загрузка медиа...")

        # Stage 1: Ingest
        if not checkpoint.get("ingested"):
            sec_range = (start_sec, end_sec) if (start_sec is not None and end_sec is not None) else None
            ing = ingest_source(
                proj_id,
                job["source"],
                progress_cb=lambda p, msg: store.update_job(job_id, progress=round(0.05 + p * 0.25, 3), message=msg),
                download_section=sec_range, cancel_event=cancel,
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
            checkpoint["author"] = ing.get("author") or {}
            if checkpoint["author"]:
                bridge.atomic(proj_dir/"author.json",json.dumps(checkpoint["author"],ensure_ascii=False).encode())
            checkpoint["chapters"] = ing.get("chapters", [])
            store.update_job(job_id, checkpoint=checkpoint, progress=0.30)

        proj = store.get_project(proj_id)  # type: ignore[assignment]

        # Stage 2: Transcribe (chunked + cached)
        store.update_job(job_id, stage="transcribing", progress=0.32, message="Распознавание речи (Whisper RU)...")
        if not checkpoint.get("transcribed"):
            tr = transcribe_audio_chunked(
                Path(proj["audio_path"]),
                proj_dir,
                preferred_model=settings.get("whisper_model", "medium"), cancel_event=cancel,
                allow_cpu=settings.get("whisper_cpu_fallback",True),
                language=settings.get("whisper_language", "ru"),
                use_cuda=bool(settings.get("use_cuda", True)),
                progress_cb=lambda p, msg: store.update_job(job_id, progress=round(0.32 + p * 0.35, 3), message=msg),
            )
            store.update_project(proj_id, transcript_path=str(proj_dir / "transcript.json"))
            checkpoint["transcribed"] = True
            store.update_job(job_id, checkpoint=checkpoint, progress=0.67)
        else:
            tr = json.loads((proj_dir / "transcript.json").read_text(encoding="utf-8"))

        # Stage 3: Analyze moments (9-stage intelligent pipeline)
        if store.get_job(job_id).get("status") in ("paused", "cancelled"):  # type: ignore[union-attr]
            return
        store.update_job(job_id, stage="analyzing", progress=0.70, message="9-этапный интеллектуальный анализ диалогов, юмора и кадров...")
        profile = load_profile()
        if proj["platform"]=="twitch":
            profile = dict(profile,twitch_nick=(checkpoint.get("author") or {}).get("login",""))
        if not checkpoint.get("analyzed"):
            chat_heat = analyze_chat_heatmap(Path(proj["chat_path"]), float(proj["duration"] or 0.0))
            analysis = analyze_moments(
                transcript=tr,
                wav_path=Path(proj["audio_path"]),
                chat_heatmap=chat_heat,
                game_hint=proj.get("game_hint", "auto"),
                chapters=checkpoint.get("chapters"), cancel_event=cancel,
                llm_cfg=_build_llm_cfg(settings),
                min_clip_sec=float(profile.get("target_clip_min_sec", 18)),
                max_clip_sec=float(profile.get("target_clip_max_sec", 50)),
                video_path=Path(proj["video_path"]) if proj.get("video_path") else None,
                auto_count=bool(profile.get("auto_clip_count", True)),
                preference_weights=store.get_preference_weights(),
                free_only=bool(settings.get("free_only", True)),
            )
            store.update_project(proj_id, moments_json=json.dumps(analysis["moments"], ensure_ascii=False))
            (proj_dir / "heatmap.json").write_text(json.dumps(analysis["heatmap"]), encoding="utf-8")
            (proj_dir / "analysis_stages.json").write_text(json.dumps(analysis.get("stages") or [], ensure_ascii=False, indent=2), encoding="utf-8")
            checkpoint["analyzed"] = True
            store.update_job(job_id, checkpoint=checkpoint, progress=0.80)
        else:
            analysis = {"moments": proj.get("moments") or []}

        # Stage 4: Auto-render top moments with Streamer Profile + Default Template + Individual Edit Plan
        if store.get_job(job_id).get("status") in ("paused", "cancelled"):  # type: ignore[union-attr]
            return
        if auto_render and not checkpoint.get("rendered"):
            store.update_job(job_id, stage="rendering", progress=0.82, message="Автоматический монтаж с персональным оформлением (NVENC)...")
            top_moments = (analysis.get("moments") or [])[:4]
            tpl_obj = get_template(str(profile.get("default_template_id", "vanta_obsidian")))
            aspect = str(profile.get("export_format") or settings.get("default_aspect", "9:16"))
            safe_zone = str(profile.get("safe_zone_platform", "tiktok"))
            for idx, m in enumerate(top_moments):
                if store.get_job(job_id).get("status") in ("paused", "cancelled"):  # type: ignore[union-attr]
                    return
                meta = generate_clip_metadata(m.get("title", f"Clip {idx+1}"), m.get("text", ""), m.get("game", "auto"))
                plan = m.get("edit_plan") or {}
                layout = str(plan.get("layout") or (tpl_obj or {}).get("layout") or "split")
                sub_preset = str(plan.get("subtitle_preset") or profile.get("subtitle_preset") or "obsidian_minimal")
                sub_scale = float(plan.get("subtitle_scale") or (tpl_obj or {}).get("subtitle_scale") or 1.0)
                transition = str(plan.get("transition") or (tpl_obj or {}).get("transition") or "fade")
                sfx_style = str(plan.get("sfx_style") or (tpl_obj or {}).get("sfx_style") or "whoosh")
                add_zoom = bool(plan.get("add_zoom", (tpl_obj or {}).get("add_zoom", True)))
                overlays = list((tpl_obj or {}).get("overlays") or [])
                if not overlays and profile.get("auto_apply_profile", True) and profile.get("twitch_nick"):
                    overlays = compose_smart_overlays(
                        profile,
                        mode=str(plan.get("composition_mode") or profile.get("edit_style", "auto")),
                        platform=safe_zone,
                        has_webcam=bool((m.get("visual") or {}).get("face_detected", False)),
                        game=str(m.get("game", proj.get("game_hint", "auto"))),
                        clip_title=meta["title"],
                    )
                timeline = {
                    "author": checkpoint.get("author"),
                    "moment_category": m.get("moment_category") or m.get("category"),
                    "template": (tpl_obj or {}).get("id", "vanta_obsidian"),
                    "subtitle_preset": sub_preset,
                    "subtitle_scale": sub_scale,
                    "transition": transition,
                    "sfx_style": sfx_style,
                    "remove_silence": True,
                    "add_subtitles": True,
                    "add_zoom": add_zoom,
                    "normalize_audio": bool(profile.get("normalize_audio", True)),
                    "denoise_audio": bool(profile.get("denoise_audio", False)),
                    "safe_zone_platform": safe_zone,
                    "overlays": overlays,
                    "edit_plan": plan,
                }
                clip = store.save_clip(
                    project_id=proj_id,
                    title=meta["title"],
                    description=meta["description"],
                    start_time=float(m["start"]),
                    end_time=float(m["end"]),
                    score=float(m.get("score", 50.0)),
                    reasons=m.get("reasons", []),
                    aspect=aspect,
                    layout=layout,
                    timeline=timeline,
                )
                out_mp4 = EXPORTS_DIR / proj_id / f"{clip['id']}_{aspect.replace(':', 'x')}.mp4"
                from ..core.fragments import capture
                capture(clip, proj["video_path"], cancel=cancel)
                render_clip(
                    video_path=Path(proj["video_path"]), cancel_event=cancel,
                    transcript=tr,
                    start_sec=float(m["start"]),
                    end_sec=float(m["end"]),
                    out_mp4=out_mp4,
                    aspect=aspect,
                    layout=layout,
                    remove_silence=True,
                    add_subtitles=True,
                    add_zoom=add_zoom,
                    add_sfx=sfx_style != "none",
                    use_nvenc=bool(settings.get("use_nvenc", True)),
                    subtitle_preset=sub_preset,
                    subtitle_scale=sub_scale,
                    transition=transition,
                    sfx_style=sfx_style,
                    overlays=overlays,
                    safe_zone_platform=safe_zone,
                    normalize_audio=timeline["normalize_audio"],
                    denoise_audio=timeline["denoise_audio"],
                    game_hint=str(m.get("game", proj.get("game_hint", "auto"))),
                    clip_title=meta["title"],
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
                    layout=layout,
                    timeline=timeline,
                    export_path=str(out_mp4),
                    thumbnail_path=str(thumb_path) if thumb_path else None,
                )
                if settings.get("telegram_auto_send") and settings.get("telegram_chat_id"):
                    send_video_to_telegram(out_mp4, meta["title"], settings["telegram_chat_id"], secrets)
                store.update_job(job_id, progress=round(0.82 + 0.16 * ((idx + 1) / max(len(top_moments), 1)), 3))
            checkpoint["rendered"] = True
            store.update_job(job_id, checkpoint=checkpoint)

        check_cancelled(cancel)
        store.update_job(job_id, status="completed", stage="done", progress=1.0, message="Готово")
        if settings.get("telegram_auto_send") and settings.get("telegram_chat_id"):
            send_message_to_telegram(f"VANTA Clips: проект '{proj['title']}' успешно обработан!", settings["telegram_chat_id"], secrets)
    except JobCancelledError:
        store.update_job(job_id,status="cancelled",message="Задача отменена")
    except Exception as exc:
        store.update_job(job_id, status="failed", error=str(exc), message=f"Ошибка: {exc}")


def _enqueue_from_monitor(url: str, platform: str) -> None:
    proj = store.create_project(title=f"Auto Stream ({platform})", source_url=url, platform=platform)
    job = store.create_job("pipeline", url, project_id=proj["id"])
    _EXECUTOR.submit(_run_pipeline_job, job["id"], None, None, True)


QA_COPY = (DATA_DIR / ".qa-copy").is_file()
monitor_service = StreamMonitorService(store, _enqueue_from_monitor, interval_sec=load_settings().get("monitor_interval_sec", 120))

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    runtime = getattr(_app.state, "gateway", None)
    idle = None
    from ..core.library import recover
    from ..core.jobs import _connect
    try:
        with _connect(store.db_path) as db:
            recover(db)
        recoverable = store.mark_interrupted_on_startup()
    except sqlite3.Error:
        if runtime:
            runtime.startup_error = 32
            bridge.log("recovery", "sqlite")
        raise
    for j in recoverable:
        if j["status"] == "queued":
            if QA_COPY or j["kind"] in ("restore", "clipmaster_auto"):
                store.update_job(j["id"], status="interrupted", message="Подтвердите возобновление после перезапуска")
            elif j["kind"].startswith("mcp:"):
                if runtime:
                    _EXECUTOR.submit(runtime.service.queue.run, j["id"])
            elif not runtime or runtime.persistent:
                _EXECUTOR.submit(_run_pipeline_job, j["id"], None, None, True)
            else:
                runtime.legacy_queue.append(j["id"])
    if not QA_COPY and (not runtime or runtime.persistent):
        monitor_service.start()
    try:
        if runtime:
            bridge.publish(runtime.port, runtime.key)
            idle = asyncio.create_task(runtime.idle())
        yield
    finally:
        if idle:
            idle.cancel()
        monitor_service.stop()


app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=_lifespan)
gateway.install(app)
app.include_router(clipmaster_router)
app.include_router(playback_router)
app.include_router(library_router)
from . import studio
app.include_router(studio.router)


def native_control(action, jid):
    try:
        return {"ok": True, "job": app.state.gateway.service.queue.control(action, jid)}
    except Fault as exc:
        raise HTTPException(409, exc.code) from None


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
    expected_version: int | None = None


class RenderRequest(BaseModel):
    aspect: str = "9:16"
    layout: str = "blur_backdrop"
    remove_silence: bool = False
    add_subtitles: bool = True
    add_zoom: bool = False
    add_sfx: bool = False
    subtitle_preset: str = "viral_white_yellow"
    subtitle_scale: float = 1.0
    transition: str = "none"
    sfx_style: str = "none"
    censor_profanity: bool = False
    template: str | None = None
    custom_subtitles: list[dict[str, Any]] | None = None
    overlays: list[dict[str, Any]] | None = None
    banners: list[dict[str, Any]] | None = None
    stickers: list[dict[str, Any]] | None = None
    split_ratio: float | None = None
    cam1_crop: dict[str, float] | None = None
    cam2_crop: dict[str, float] | None = None
    custom_regions: list[dict[str, Any]] | None = None
    force_layout: bool = False
    game_zoom: float | None = None
    enable_dynamic_composition: bool = False
    rotate_banners: bool = False
    safe_zone_platform: str = "tiktok"
    normalize_audio: bool = True
    denoise_audio: bool = False
    volume_gain: float = 1.0
    cut_ranges: list[list[float]] | None = None
    music_path: str | None = None
    music_volume: float = 0.12
    music_rights_confirmed: bool = False


class BatchRenderRequest(BaseModel):
    moments: list[dict[str, Any]] = Field(..., min_length=1)
    aspect: str = "9:16"
    layout: str = "split"
    template: str = "vanta_obsidian"
    subtitle_preset: str = "obsidian_minimal"
    subtitle_scale: float = 1.0
    transition: str = "fade"
    sfx_style: str = "whoosh"
    remove_silence: bool = True
    add_subtitles: bool = True
    add_zoom: bool = True
    safe_zone_platform: str = "tiktok"
    overlays: list[dict[str, Any]] | None = None


class SmartComposeRequest(BaseModel):
    mode: str = "auto"
    platform: str = "tiktok"
    has_webcam: bool = False
    game: str = "auto"
    clip_title: str = ""


class SafeZoneCheckRequest(BaseModel):
    layer: dict[str, Any]
    platform: str = "tiktok"
    auto_fix: bool = False


class AnalyzeRequest(BaseModel):
    auto_count: bool = True
    top_k: int = 12


class FeedbackRequest(BaseModel):
    rating: int = Field(ge=-1, le=5, strict=True)
    scale: int | None = None
    interest: int | None = Field(default=None, ge=1, le=5, strict=True)
    editing_score: int | None = Field(default=None, ge=1, le=5, strict=True)
    reasons: list[str] = Field(default_factory=list, max_length=13)
    start_ms: int | None = Field(default=None, ge=0)
    project_id: str | None = None
    features: dict[str, float] | None = None


class ProviderCheckRequest(BaseModel):
    mode: str | None = None
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None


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
    from ..ai.providers import unbilled_key_verified
    return {
        "settings": load_settings(),
        "secrets_configured": secrets.list_configured(),
        "providers": PROVIDER_DEFAULTS,
        "gemini_unbilled_confirmed": unbilled_key_verified(secrets.get_secret("gemini_api_key"), secrets),
    }


@app.get("/api/presets")
def get_presets_ep() -> dict[str, Any]:
    return {
        "subtitle_presets": {k: v["label"] for k, v in SUBTITLE_PRESETS.items()},
        "style_templates": STYLE_TEMPLATES,
        "transitions": ["none", "fade", "flash"],
        "sfx_styles": ["none", "whoosh", "pop", "impact", "riser", "ding"],
    }


@app.post("/api/providers/test")
def test_provider_ep(req: ProviderCheckRequest) -> dict[str, Any]:
    settings = load_settings()
    prov = req.provider or settings.get("ai_provider", "ollama")
    defaults = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["ollama"])
    cfg = LLMConfig(
        mode=req.mode or settings.get("ai_mode", "hybrid"),
        provider=prov,
        model=req.model or settings.get("ai_model") or defaults["default_model"],
        base_url=req.base_url or settings.get("ai_base_url") or defaults["base_url"],
    )
    return UnifiedLLMClient(cfg, secrets=secrets).test_connection()


@app.post("/api/providers/models")
def list_provider_models_ep(req: ProviderCheckRequest) -> dict[str, Any]:
    settings = load_settings()
    prov = req.provider or settings.get("ai_provider", "ollama")
    defaults = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["ollama"])
    cfg = LLMConfig(
        mode=req.mode or settings.get("ai_mode", "hybrid"),
        provider=prov,
        model=req.model or settings.get("ai_model") or defaults["default_model"],
        base_url=req.base_url or settings.get("ai_base_url") or defaults["base_url"],
        free_only=bool(settings.get("free_only", True)),
    )
    return UnifiedLLMClient(cfg, secrets=secrets).list_models()


@app.get("/api/ai/quota")
def ai_quota_ep() -> dict[str, Any]:
    return get_quota_status()


@app.post("/api/ai/select-best-free")
def select_best_free_ep(req: ProviderCheckRequest) -> dict[str, Any]:
    settings = load_settings()
    prov = req.provider or settings.get("ai_provider", "gemini")
    defaults = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["gemini"])
    cfg = LLMConfig(
        mode="hybrid",
        provider=prov,
        model=req.model or defaults["default_model"],
        base_url=req.base_url or defaults["base_url"],
        free_only=True,
    )
    return UnifiedLLMClient(cfg, secrets=secrets).select_best_free_model()


@app.post("/api/settings")
def update_settings_ep(patch: dict[str, Any]) -> dict[str, Any]:
    return {"settings": save_settings(patch)}


@app.post("/api/secrets")
def update_secrets_ep(req: SecretsRequest) -> dict[str, Any]:
    from ..ai.providers import unbilled_key_verified
    for k, v in req.secrets.items():
        if k == "gemini_unbilled_attestation_sha256":
            continue
        secrets.set_secret(k, v)
    return {
        "ok": True,
        "secrets_configured": secrets.list_configured(),
        "gemini_unbilled_confirmed": unbilled_key_verified(secrets.get_secret("gemini_api_key"), secrets),
    }


class GeminiUnbilledRequest(BaseModel):
    confirmed: bool


@app.post("/api/secrets/gemini-unbilled")
def confirm_gemini_unbilled_ep(req: GeminiUnbilledRequest) -> dict[str, Any]:
    import hashlib
    from ..ai.providers import unbilled_key_verified
    if req.confirmed:
        key = secrets.get_secret("gemini_api_key")
        if not key:
            raise HTTPException(400, "Сначала сохраните Gemini API Key в защищённом хранилище DPAPI.")
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        secrets.set_secret("gemini_unbilled_attestation_sha256", digest)
    else:
        secrets.set_secret("gemini_unbilled_attestation_sha256", "")
    return {
        "ok": True,
        "gemini_unbilled_confirmed": unbilled_key_verified(secrets.get_secret("gemini_api_key"), secrets),
    }


@app.post("/api/jobs/import")
def import_sources_ep(req: ImportRequest) -> dict[str, Any]:
    created = []
    for src in req.sources:
        s = src.strip()
        if not s:
            continue
        proj = store.create_project(title=Path(s).name if "://" not in s else s, source_url=s, game_hint=req.game_hint)
        job = store.create_job("pipeline", s, project_id=proj["id"],
                               checkpoint={"import_args":[req.start_sec,req.end_sec,req.auto_render]})
        _EXECUTOR.submit(_run_pipeline_job, job["id"], req.start_sec, req.end_sec, req.auto_render)
        created.append(job)
    return {"jobs": created}


@app.get("/api/jobs")
def list_jobs_ep(compact: bool = False) -> dict[str, Any]:
    from ..core.jobs import _connect
    jobs = store.list_jobs()
    with _connect(store.db_path) as db:
        for j in jobs:
            row = db.execute("SELECT data FROM job_metrics WHERE job_id=?", (j["id"],)).fetchone()
            if row:
                j["metrics"] = json.loads(row[0])
            if compact:
                checkpoint = j["checkpoint"]
                result = checkpoint.get("clipmaster_result") or {}
                project = db.execute("SELECT title FROM projects WHERE id=?",(j["project_id"],)).fetchone()
                j.update(project_title=project[0] if project else None,author=(checkpoint.get("author") or {}).get("login"),
                         processing_mode=(checkpoint.get("request") or {}).get("mode"),
                         candidates=result.get("candidates_discovered",len(checkpoint["ranking"]) if checkpoint.get("ranking") is not None else None))
                j["checkpoint"] = {"notice":checkpoint.get("notice"),"clipmaster_result":{
                    "status":result.get("status"),"clips":[{"status":c.get("status")} for c in result.get("clips",[])]}}
    return {"jobs": jobs}


@app.post("/api/jobs/{job_id}/resume")
def resume_job_ep(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if job and job["kind"].startswith("mcp:"):
        return native_control("resume_job", job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    from ..core.jobs import _connect
    with _connect(store.db_path) as db:
        if job["kind"] != "restore" and db.execute("SELECT 1 FROM project_archive WHERE project_id=?",
                                                   (job["project_id"],)).fetchone():
            raise HTTPException(409,"Сначала восстановите исходник")
    if job["status"] not in ("interrupted", "failed", "paused"):
        raise HTTPException(409, "Недоступно для этого состояния")
    if job["kind"] == "clipmaster_auto":
        return schedule_auto(app.state.gateway.service,job_id)
    if job["kind"] == "restore":
        store.update_job(job_id, status="queued", error=None)
        start_restore(app.state.gateway.service, job_id)
        return {"ok": True}
    store.update_job(job_id, status="queued", error=None, message="Возобновление задачи...")
    _EXECUTOR.submit(_run_pipeline_job, job_id, None, None, True)
    return {"ok": True, "job": store.get_job(job_id)}


@app.post("/api/jobs/{job_id}/pause")
def pause_job_ep(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if job and job["kind"].startswith("mcp:"):
        return native_control("pause_job", job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["kind"] != "clipmaster_auto" or not cancel_clipmaster_auto_job(job_id,pause=True):
        raise HTTPException(409,"Приостановка недоступна на этом этапе")
    store.update_job(job_id,message="Завершаем текущую операцию для паузы")
    return {"ok": True, "job": store.get_job(job_id)}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job_ep(job_id: str) -> dict[str, Any]:
    job = store.get_job(job_id)
    if job and job["kind"].startswith("mcp:"):
        return native_control("cancel_job", job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] in ("completed","cancelled"):
        raise HTTPException(409,"Задание уже завершено")
    if job_id in _legacy_cancel:
        event = _legacy_cancel.get(job_id)
        if event:
            event.set()
    if job["kind"] == "restore" and job_id in restoring:
        restoring[job_id].set()
    if job["kind"] == "clipmaster_auto":
        cancel_clipmaster_auto_job(job_id)
    store.update_job(job_id, status="cancelled", message="Задача отменена пользователем")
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
    vp_str = str(proj.get("video_path") or "")
    src_path = Path(vp_str) if vp_str else None
    src_available = False
    if src_path and src_path.is_file():
        try:
            if src_path.parent.name == project_id and src_path.parent.parent.name.lower() == "projects":
                src_path = PROJECTS_DIR / project_id / src_path.name
            src_available = src_path.is_file() and src_path.resolve().is_relative_to(PROJECTS_DIR.resolve())
        except OSError:
            src_available = False
    return {
        "project": proj,
        "source_available": src_available,
        "heatmap": heatmap,
        "transcript": transcript_preview,
        "clips": clips,
    }


@app.post("/api/projects/{project_id}/search")
def search_project_ep(project_id: str, req: SearchRequest) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj or not proj.get("transcript_path"):
        raise HTTPException(404, "Project or transcript not found")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8"))
    hits = search_moments_by_query(tr, req.query, duration=float(proj.get("duration") or 0.0))
    return {"hits": hits}


@app.post("/api/projects/{project_id}/analyze")
@serialized
def reanalyze_project_ep(project_id: str, req: AnalyzeRequest | None = None) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj or not proj.get("transcript_path"):
        raise HTTPException(404, "Project or transcript not found")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8"))
    chat_heat = analyze_chat_heatmap(Path(proj["chat_path"]), float(proj.get("duration") or 0.0))
    prof = load_profile()
    settings = load_settings()
    res = analyze_moments(
        tr,
        Path(proj["audio_path"]),
        chat_heat,
        game_hint=proj.get("game_hint", "auto"),
        llm_cfg=_build_llm_cfg(settings),
        top_k=(req.top_k if req else 12),
        min_clip_sec=float(prof.get("target_clip_min_sec", 18)),
        max_clip_sec=float(prof.get("target_clip_max_sec", 50)),
        video_path=Path(proj["video_path"]) if proj.get("video_path") else None,
        auto_count=(req.auto_count if req else bool(prof.get("auto_clip_count", True))),
        preference_weights=store.get_preference_weights(),
        free_only=bool(settings.get("free_only", True)),
    )
    store.update_project(project_id, moments_json=json.dumps(res["moments"], ensure_ascii=False))
    return res


@app.get("/api/clips")
def list_all_clips_ep(compact: bool=False) -> dict[str, Any]:
    if not compact:
        return {"clips": store.list_all_clips(limit=-1)}
    from ..core.jobs import _connect
    with _connect(store.db_path) as db:
        rows = db.execute("""SELECT c.id,c.project_id,c.title,c.description,c.start_time,c.end_time,
                c.score,c.reasons_json,c.aspect,c.layout,c.export_path,c.thumbnail_path,c.created_at,
                p.title AS project_title,p.video_path,
                json_extract(c.timeline_json,'$.author','$.moment_category','$.category','$.review_required',
                    '$.native_version','$.export_version','$.base_kind','$.native_plan.segments','$.categories','$.axes','$.semantic_qc','$.analysis_version') AS info,
                (SELECT status FROM jobs WHERE project_id=c.project_id ORDER BY created_at DESC LIMIT 1) AS job
                FROM clips c JOIN projects p ON p.id=c.project_id ORDER BY c.created_at DESC""")
        clips = []
        for row in rows:
            c = dict(row)
            c["reasons"] = json.loads(c.pop("reasons_json") or "[]")
            author,category,legacy,review,version,exported,kind,segments,categories,axes,semantic_qc,analysis_version = json.loads(c.pop("info"))
            video,job = c.pop("video_path"),c.pop("job")
            status = None
            if not c["export_path"]:
                if job in ("queued","running","cancelling"):
                    status = "Обрабатывается"
                elif job=="failed":
                    status = "Ошибка"
                elif not video:
                    from ..core.fragments import folder
                    try:
                        if not any(folder(c).glob(c["id"]+"_*.mp4")):
                            status = "Исходник недоступен"
                    except (OSError,Fault):
                        status = "Исходник недоступен"
            elif not Path(c["export_path"]).is_file():
                status = "MP4 недоступен"
            c["timeline"] = dict(author=author,moment_category=category or legacy,studio_status=status,
                                 categories=categories or [],axes=axes,semantic_qc=semantic_qc,analysis_version=analysis_version,
                                 native_plan=dict(segments=segments),review_required=review,native_version=version,
                                 export_version=exported,editor_document=bool(kind))
            clips.append(c)
    return {"clips":clips}


@app.delete("/api/clips/{clip_id}")
def delete_clip_ep(clip_id: str) -> dict[str, Any]:
    from ..core.jobs import _connect
    with _connect(store.db_path) as db:
        if _EXECUTOR.busy() or db.execute("""SELECT 1 FROM jobs JOIN clips USING(project_id)
                WHERE clips.id=? AND jobs.status IN ('queued','running','paused','interrupted','cancelling')""",
                (clip_id,)).fetchone():
            raise HTTPException(409,"Нельзя удалять клип занятого проекта")
    ok = store.delete_clip(clip_id)
    if not ok:
        raise HTTPException(404, "Clip not found")
    return {"ok": True}


@app.post("/api/clips/{clip_id}/feedback")
def clip_feedback_ep(clip_id: str, req: FeedbackRequest) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    feats = req.features
    if feats and "v2" in feats:
        raise HTTPException(422, "Зарезервированный признак")
    if req.scale == 5:
        if req.rating < 1 or not set(req.reasons) <= set(semantics.FEEDBACK_REASONS):
            raise HTTPException(422, "Некорректная оценка")
        pid = clip["project_id"] if clip else req.project_id
        project = store.get_project(pid) if pid else None
        timeline = (clip or {}).get("timeline") or {}
        start = timeline.get("moment_start_ms",round(clip["start_time"]*1000)) if clip else req.start_ms
        if not project or (not clip and clip_id != f"moment_{pid}_{start}"):
            raise HTTPException(404, "Неизвестный источник")
        moment = next((m for m in project["moments"] if round(m["start"]*1000) == start), None)
        if not clip and not moment:
            raise HTTPException(404, "Момент изменился, обновите список")
        if not clip and req.editing_score is not None:
            raise HTTPException(422, "Оцените монтаж в библиотеке клипов")
        duration = (clip["end_time"]-clip["start_time"] if clip else moment["end"]-moment["start"])
        content = ["category:"+k for k in (moment or timeline).get("categories", []) if k in semantics.CATEGORIES]
        content.append("duration:"+semantics.duration_band(duration))
        styles = []
        plan = ((clip or {}).get("timeline") or {}).get("native_plan")
        if plan:
            styles = semantics.edit_features(plan, (moment or timeline).get("director", {}))
        feats = {"v2": dict(start_ms=start, overall=req.rating, interest=req.interest,
                            editing_score=req.editing_score, reasons=list(dict.fromkeys(req.reasons)),
                            content=content, editing=styles)}
        req.project_id = pid
    elif req.scale is not None or req.rating not in (-1, 1):
        raise HTTPException(422, "Укажите scale=5 для пятибалльной оценки")
    if not feats and clip:
        tl = clip.get("timeline") or {}
        feats = tl.get("features") or extract_moment_features(
            {"score_breakdown": tl.get("score_breakdown") or {}, "modality_scores": tl.get("modality_scores") or {}}
        )
    saved = store.save_clip_feedback(
        clip_id=clip_id,
        rating=req.rating,
        project_id=req.project_id or (clip["project_id"] if clip else None),
        features=feats,
    )
    return {"ok": True, "feedback": saved, "preference_weights": store.get_preference_weights()}


@app.get("/api/intelligence/preferences")
def read_preferences():
    rows = store.list_clip_feedback()
    return dict(weights=semantics.preference_profile(rows), reasons=semantics.FEEDBACK_REASONS,
                ratings={r["clip_id"]: r["features"]["v2"] for r in rows if isinstance(r["features"].get("v2"), dict)})


@app.post("/api/intelligence/preferences/reset")
def reset_preferences():
    return {"removed": store.reset_clip_feedback()}


@app.get("/api/intelligence/status")
def intelligence_status_ep() -> dict[str, Any]:
    settings = load_settings()
    return {
        "engine": "VANTA Moment Intelligence",
        "free_only": bool(settings.get("free_only", True)),
        "components": COMPONENT_LICENSES,
        "feedback_count": len(store.list_clip_feedback()),
        "preference_weights": store.get_preference_weights(),
    }


@app.post("/api/clips")
def save_clip_ep(req: ClipSaveRequest) -> dict[str, Any]:
    existing = store.get_clip(req.clip_id) if req.clip_id else None
    if existing and existing["timeline"].get("editor_document"):
        raise HTTPException(409, "Сохраните изменения через VANTA Studio 2.0")
    if any(k.startswith("native_") or k in ("editor_document","base_kind","studio_backup") for k in req.timeline):
        raise HTTPException(409, "Reserved native_ timeline keys cannot be written directly")
    warnings: list[str] = []
    if existing and existing["timeline"].get("native_version"):
        cur_ver = int(existing["timeline"]["native_version"])
        if req.expected_version is not None and req.expected_version != cur_ver:
            raise HTTPException(409, f"version_conflict: expected {req.expected_version}, current {cur_ver}")
        proj = store.get_project(existing["project_id"])
        src_dur = float(proj["duration"]) if proj and proj.get("duration") else 0.0
        try:
            merged_tl, warnings = editing.merge_studio_edits(
                existing, req.start_time, req.end_time, req.aspect, req.layout, req.timeline, src_dur
            )
            plan = merged_tl["native_plan"]
            clip = store.save_clip(
                project_id=existing["project_id"],
                clip_id=existing["id"],
                title=req.title,
                description=req.description or existing.get("description", ""),
                start_time=min(s["start"] for s in plan["segments"]),
                end_time=max(s["end"] for s in plan["segments"]),
                score=existing.get("score", 0.0),
                reasons=existing.get("reasons", []),
                aspect=plan["aspect"],
                layout=plan["layout"],
                timeline=merged_tl,
                export_path=existing.get("export_path"),
                thumbnail_path=existing.get("thumbnail_path"),
                expected_version=cur_ver,
            )
        except Fault as exc:
            raise HTTPException(400, f"{exc.code}: {exc.hint}") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"clip": clip, "warnings": warnings}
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
        export_path=existing.get("export_path") if existing else None,
        thumbnail_path=existing.get("thumbnail_path") if existing else None,
        score=existing["score"] if existing else 0.,
        reasons=existing["reasons"] if existing else [],
    )
    return {"clip": clip, "warnings": warnings}


@app.post("/api/clips/{clip_id}/render")
@serialized
def render_clip_ep(clip_id: str, req: RenderRequest) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    if not clip:
        raise HTTPException(404, "Clip not found")
    if clip["timeline"].get("editor_document"):
        with studio.errors():
            return studio.render(app.state.gateway.api,clip_id,editing.version(clip))
    proj = store.get_project(clip["project_id"])
    if not proj or not proj.get("video_path") or not Path(proj["video_path"]).is_file():
        raise HTTPException(
            409,
            "Откройте клип в Studio и сохраните монтаж на основе чистого фрагмента или готового MP4.",
        )
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8")) if proj.get("transcript_path") and Path(proj["transcript_path"]).is_file() else {"segments": []}
    tl_existing = dict(clip.get("timeline") or {})
    if tl_existing.get("native_version"):
        if tl_existing.get("native_clipmaster"):
            from ..native.clipmaster import preflight
            try:
                preflight(app.state.gateway.service, proj, clip)
            except Fault as exc:
                raise HTTPException(409, exc.code) from None
        cur_ver = int(tl_existing["native_version"])
        plan = editing.validate(editing.read_plan(clip), float(proj.get("duration") or 0.0))
        opts = editing.render_args(plan, tr if plan["add_subtitles"] else {})
        # Preserve Studio-authored overlays, custom banners (e.g. custom nick/opacity), custom subtitles & cuts
        eff_overlays = req.overlays if req.overlays is not None else tl_existing.get("overlays")
        if eff_overlays:
            opts["overlays"] = eff_overlays
        eff_cuts = req.cut_ranges if req.cut_ranges is not None else tl_existing.get("cut_ranges")
        if eff_cuts:
            opts["cut_ranges"] = eff_cuts
        eff_custom_subs = req.custom_subtitles or tl_existing.get("custom_subtitles")
        if eff_custom_subs:
            opts["custom_subtitles"] = eff_custom_subs
        if req.remove_silence:
            opts["remove_silence"] = True
        studio_banners = req.banners if req.banners is not None else tl_existing.get("banners")
        if studio_banners:
            opts["banners"] = [b for b in studio_banners if b.get("visible", True) is not False]
        studio_stickers = req.stickers if req.stickers is not None else tl_existing.get("stickers")
        if studio_stickers:
            opts["stickers"] = [s for s in studio_stickers if s.get("visible", True) is not False]
        rid = uuid.uuid4().hex[:12]
        folder = EXPORTS_DIR / "native" / rid
        folder.mkdir(parents=True, exist_ok=True)
        out_mp4 = folder / "clip.mp4"
        res = render_clip(
            video_path=Path(proj["video_path"]),
            out_mp4=out_mp4,
            use_nvenc=bool(load_settings().get("use_nvenc", True)),
            safe_zone_platform=req.safe_zone_platform,
            game_hint=str(proj.get("game_hint", "auto")),
            clip_title=clip["title"],
            **opts,
        )
        caption = folder / ".work_clip" / "captions.ass"
        if caption.is_file():
            shutil.copyfile(caption, folder / "clip.ass")
        thumb_path = EXPORTS_DIR / proj["id"] / f"{clip_id}.jpg"
        try:
            generate_clip_thumbnail(out_mp4, 1.5, clip["title"], thumb_path)
        except Exception:
            thumb_path = None  # type: ignore[assignment]
        res_meta = dict(res)
        if tl_existing.get("native_clipmaster"):
            res_meta["clipmaster"] = dict(snapshot=tl_existing["native_clipmaster"]["snapshot"],
                                          status="needs_review", visual="unknown", audio="unknown")
        res_meta.pop("export_path", None)
        res_meta["planned_duration"] = editing.duration(plan["segments"])
        res_meta["output_start"] = 0
        from ..core.jobs import _connect as _db_connect
        with _db_connect(store.db_path) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS native_renders (
                    id TEXT PRIMARY KEY, project_id TEXT, clip_id TEXT, version INTEGER,
                    preview INTEGER, meta TEXT, created REAL)"""
            )
            db.execute(
                "INSERT INTO native_renders VALUES(?,?,?,?,?,?,?)",
                (rid, proj["id"], clip_id, cur_ver, 0, json.dumps(res_meta), time.time()),
            )
            db.execute(
                "UPDATE clips SET export_path=?, thumbnail_path=? WHERE id=? AND json_extract(timeline_json, '$.native_version')=?",
                (str(out_mp4), str(thumb_path) if thumb_path else clip.get("thumbnail_path"), clip_id, cur_ver),
            )
        updated = store.get_clip(clip_id) or clip
        qc = verify_clip_quality(out_mp4)
        return {"clip": updated, "render": res, "qc": qc, "render_id": rid}
    eff_overlays = req.overlays if req.overlays is not None else tl_existing.get("overlays")
    eff_banners = req.banners if req.banners is not None else tl_existing.get("banners")
    eff_stickers = req.stickers if req.stickers is not None else tl_existing.get("stickers")
    eff_cuts = req.cut_ranges if req.cut_ranges is not None else tl_existing.get("cut_ranges")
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
        subtitle_preset=req.subtitle_preset,
        subtitle_scale=req.subtitle_scale,
        transition=req.transition,
        sfx_style=req.sfx_style,
        censor_profanity=req.censor_profanity,
        custom_subtitles=req.custom_subtitles or tl_existing.get("custom_subtitles"),
        template=req.template,
        overlays=eff_overlays,
        banners=eff_banners,
        stickers=eff_stickers,
        split_ratio=req.split_ratio if req.split_ratio is not None else tl_existing.get("split_ratio"),
        cam1_crop=req.cam1_crop or tl_existing.get("cam1_crop"),
        cam2_crop=req.cam2_crop or tl_existing.get("cam2_crop"),
        custom_regions=req.custom_regions or tl_existing.get("custom_regions"),
        force_layout=req.force_layout,
        game_zoom=req.game_zoom if req.game_zoom is not None else tl_existing.get("game_zoom"),
        enable_dynamic_composition=req.enable_dynamic_composition,
        rotate_banners=req.rotate_banners,
        safe_zone_platform=req.safe_zone_platform,
        normalize_audio=req.normalize_audio,
        denoise_audio=req.denoise_audio,
        volume_gain=req.volume_gain,
        cut_ranges=eff_cuts,
        game_hint=str(proj.get("game_hint", "auto")),
        clip_title=clip["title"],
        music_path=req.music_path or tl_existing.get("music_path"),
        music_volume=req.music_volume,
        music_rights_confirmed=bool(req.music_rights_confirmed or tl_existing.get("music_rights_confirmed", False)),
    )
    thumb_path = EXPORTS_DIR / proj["id"] / f"{clip_id}.jpg"
    try:
        generate_clip_thumbnail(out_mp4, 1.5, clip["title"], thumb_path)
    except Exception:
        thumb_path = None  # type: ignore[assignment]
    tl = dict(tl_existing)
    tl.update(
        {
            "subtitle_preset": req.subtitle_preset,
            "subtitle_scale": req.subtitle_scale,
            "transition": req.transition,
            "sfx_style": req.sfx_style,
            "censor_profanity": req.censor_profanity,
            "template": req.template,
            "remove_silence": req.remove_silence,
            "add_subtitles": req.add_subtitles,
            "add_zoom": req.add_zoom,
            "safe_zone_platform": req.safe_zone_platform,
            "normalize_audio": req.normalize_audio,
            "denoise_audio": req.denoise_audio,
            "volume_gain": req.volume_gain,
        }
    )
    if eff_overlays is not None:
        tl["overlays"] = eff_overlays
    if eff_banners is not None:
        tl["banners"] = eff_banners
    if eff_stickers is not None:
        tl["stickers"] = eff_stickers
    if req.split_ratio is not None:
        tl["split_ratio"] = req.split_ratio
    if eff_cuts is not None:
        tl["cut_ranges"] = eff_cuts
    if req.custom_subtitles is not None:
        tl["custom_subtitles"] = req.custom_subtitles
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
        timeline=tl,
        export_path=str(out_mp4),
        thumbnail_path=str(thumb_path) if thumb_path else None,
    )
    qc = verify_clip_quality(out_mp4)
    return {"clip": updated, "render": res, "qc": qc}


@app.get("/api/clips/{clip_id}/qc")
@serialized
def clip_qc_ep(clip_id: str) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    if not clip or not clip.get("export_path"):
        raise HTTPException(404, "Clip or exported MP4 not found")
    return verify_clip_quality(Path(clip["export_path"]))


@app.post("/api/projects/{project_id}/batch-render")
@serialized
def batch_render_ep(project_id: str, req: BatchRenderRequest) -> dict[str, Any]:
    proj = store.get_project(project_id)
    if not proj or not proj.get("video_path"):
        raise HTTPException(404, "Project or video missing")
    tr = json.loads(Path(proj["transcript_path"]).read_text(encoding="utf-8")) if proj.get("transcript_path") else {"segments": []}
    results = []
    use_nvenc = bool(load_settings().get("use_nvenc", True))
    prof = load_profile()
    tpl_obj = get_template(req.template) or get_template(str(prof.get("default_template_id", "vanta_obsidian")))
    base_overlays = req.overlays if req.overlays is not None else ((tpl_obj or {}).get("overlays") or [])
    for idx, m in enumerate(req.moments[:10]):
        title = str(m.get("title") or f"Клип #{idx + 1}")
        start_t = float(m.get("start", 0.0))
        end_t = float(m.get("end", start_t + 25.0))
        meta = generate_clip_metadata(title, str(m.get("text", "")), str(m.get("game", proj.get("game_hint", "auto"))))
        clip = store.save_clip(
            project_id=project_id,
            title=meta["title"],
            description=meta["description"],
            start_time=start_t,
            end_time=end_t,
            score=float(m.get("score", 70.0)),
            reasons=m.get("reasons") or [],
            aspect=req.aspect,
            layout=req.layout,
            timeline={
                "template": req.template,
                "subtitle_preset": req.subtitle_preset,
                "subtitle_scale": req.subtitle_scale,
                "transition": req.transition,
                "sfx_style": req.sfx_style,
                "remove_silence": req.remove_silence,
                "add_subtitles": req.add_subtitles,
                "add_zoom": req.add_zoom,
                "safe_zone_platform": req.safe_zone_platform,
                "overlays": base_overlays,
            },
        )
        out_mp4 = EXPORTS_DIR / project_id / f"{clip['id']}_{req.aspect.replace(':', 'x')}.mp4"
        from ..core.fragments import capture
        capture(clip, proj["video_path"])
        r = render_clip(
            video_path=Path(proj["video_path"]),
            transcript=tr,
            start_sec=start_t,
            end_sec=end_t,
            out_mp4=out_mp4,
            aspect=req.aspect,
            layout=req.layout,
            remove_silence=req.remove_silence,
            add_subtitles=req.add_subtitles,
            add_zoom=req.add_zoom,
            add_sfx=req.sfx_style != "none",
            use_nvenc=use_nvenc,
            subtitle_preset=req.subtitle_preset,
            subtitle_scale=req.subtitle_scale,
            transition=req.transition,
            sfx_style=req.sfx_style,
            template=req.template,
            overlays=base_overlays,
            safe_zone_platform=req.safe_zone_platform,
            normalize_audio=bool(prof.get("normalize_audio", True)),
            denoise_audio=bool(prof.get("denoise_audio", False)),
            game_hint=str(m.get("game", proj.get("game_hint", "auto"))),
            clip_title=meta["title"],
        )
        thumb_path = EXPORTS_DIR / project_id / f"{clip['id']}.jpg"
        try:
            generate_clip_thumbnail(out_mp4, 1.5, meta["title"], thumb_path)
        except Exception:
            thumb_path = None  # type: ignore[assignment]
        updated = store.save_clip(
            project_id=project_id,
            clip_id=clip["id"],
            title=meta["title"],
            description=meta["description"],
            start_time=start_t,
            end_time=end_t,
            score=float(m.get("score", 70.0)),
            reasons=m.get("reasons") or [],
            aspect=req.aspect,
            layout=req.layout,
            timeline=clip.get("timeline", {}),
            export_path=str(out_mp4),
            thumbnail_path=str(thumb_path) if thumb_path else None,
        )
        qc = verify_clip_quality(out_mp4)
        results.append({"clip": updated, "render": r, "qc": qc})
    return {"ok": True, "count": len(results), "results": results}


@app.post("/api/clips/{clip_id}/telegram")
def send_clip_telegram_ep(clip_id: str) -> dict[str, Any]:
    clip = store.get_clip(clip_id)
    if not clip or not clip.get("export_path"):
        raise HTTPException(400, "Clip is not rendered yet")
    chat_id = load_settings().get("telegram_chat_id", "")
    return send_video_to_telegram(Path(clip["export_path"]), clip["title"], chat_id=chat_id, secrets=secrets)


@app.post("/api/agent/run")
@serialized
def run_agent_ep(req: AgentRequest) -> dict[str, Any]:
    settings = load_settings()
    agent = VantaAgent(store=store, llm_cfg=_build_llm_cfg(settings), settings=settings)
    return agent.run(req.goal, project_id=req.project_id)


@app.get("/api/agent/history")
def agent_history_ep(project_id: str | None = None) -> dict[str, Any]:
    return {"messages": store.list_agent_messages(project_id)}


@app.delete("/api/agent/history")
def clear_agent_history_ep(project_id: str | None = None) -> dict[str, Any]:
    store.clear_agent_messages(project_id)
    return {"ok": True}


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


@app.get("/api/profile")
def get_profile_ep() -> dict[str, Any]:
    return {"profile": load_profile()}


@app.post("/api/profile")
def save_profile_ep(patch: dict[str, Any]) -> dict[str, Any]:
    return {"profile": save_profile(patch)}


@app.get("/api/branding/meta")
def branding_meta_ep() -> dict[str, Any]:
    return {
        "safe_zones": SAFE_ZONES,
        "animations": OVERLAY_ANIMATIONS,
        "timing_modes": TIMING_MODES,
        "composition_modes": COMPOSITION_MODES,
        "fonts": AVAILABLE_FONTS,
    }


@app.post("/api/branding/smart-compose")
def smart_compose_ep(req: SmartComposeRequest) -> dict[str, Any]:
    overlays = compose_smart_overlays(
        load_profile(),
        mode=req.mode,
        platform=req.platform,
        has_webcam=req.has_webcam,
        game=req.game,
        clip_title=req.clip_title,
    )
    return {"overlays": overlays}


@app.post("/api/branding/safe-zone-check")
def safe_zone_check_ep(req: SafeZoneCheckRequest) -> dict[str, Any]:
    chk = check_safe_zone(req.layer, req.platform)
    fixed = clamp_layer_to_safe_zone(req.layer, req.platform) if req.auto_fix else req.layer
    return {**chk, "layer": fixed}


@app.get("/api/templates")
def list_templates_ep() -> dict[str, Any]:
    return {"templates": list_templates()}


@app.post("/api/templates")
def save_template_ep(tpl: dict[str, Any]) -> dict[str, Any]:
    return {"template": save_template(tpl)}


@app.post("/api/templates/{template_id}/duplicate")
def duplicate_template_ep(template_id: str) -> dict[str, Any]:
    dup = duplicate_template(template_id)
    if not dup:
        raise HTTPException(404, "Template not found")
    return {"template": dup}


@app.delete("/api/templates/{template_id}")
def delete_template_ep(template_id: str) -> dict[str, Any]:
    if not delete_template(template_id):
        raise HTTPException(404, "Template not found")
    return {"ok": True}


@app.post("/api/assets/upload")
async def upload_asset_ep(file: UploadFile = File(...)) -> dict[str, Any]:
    ext = Path(file.filename or "asset.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(400, "Поддерживаются только PNG, JPG, WebP и GIF изображения")
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"asset_{uuid.uuid4().hex[:10]}{ext}"
    dest = ASSETS_DIR / fname
    content = await file.read()
    if len(content) > 15 * 1024 * 1024:
        raise HTTPException(400, "Файл превышает лимит 15 МБ")
    dest.write_bytes(content)
    return {"ok": True, "path": str(dest), "filename": fname}


@app.get("/api/autopilot/status")
def autopilot_status_ep() -> dict[str, Any]:
    return {
        "paused": monitor_service.is_paused(),
        "monitors": store.list_monitors(),
        "processed_streams": store.list_processed_streams(),
        "jobs": store.list_jobs()[:30],
    }


@app.post("/api/autopilot/pause")
def autopilot_pause_ep() -> dict[str, Any]:
    monitor_service.pause()
    return {"ok": True, "paused": True}


@app.post("/api/autopilot/resume")
def autopilot_resume_ep() -> dict[str, Any]:
    monitor_service.resume()
    return {"ok": True, "paused": False}


@app.get("/api/diagnostics")
def diagnostics_ep() -> dict[str, Any]:
    hw = get_system_status()
    disk = shutil.disk_usage(str(DATA_DIR))
    checks = {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "yt_dlp": bool(shutil.which("yt-dlp")),
        "cuda": bool(hw.gpu.cuda_devices > 0),
        "nvenc": bool(hw.gpu.nvenc_h264),
        "software_fallback_ready": bool(shutil.which("ffmpeg")),
        "disk_free_gb": round(disk.free / (1024 ** 3), 2),
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "ram_available_gb": hw.ram_available_gb,
        "vram_free_mb": hw.gpu.vram_free_mb,
    }
    return {"ok": checks["ffmpeg"] and checks["ffprobe"] and checks["yt_dlp"], "checks": checks, "hardware": hw.to_dict()}


def _dir_size_mb(p: Path) -> float:
    if not p.exists():
        return 0.0
    total = 0
    for f in p.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


@app.get("/api/storage/stats")
def storage_stats_ep() -> dict[str, Any]:
    temp_bytes = 0
    for w in EXPORTS_DIR.rglob(".work_*"):
        if w.is_dir():
            for f in w.rglob("*"):
                if f.is_file():
                    temp_bytes += f.stat().st_size
    return {
        "projects_mb": _dir_size_mb(PROJECTS_DIR),
        "exports_mb": _dir_size_mb(EXPORTS_DIR),
        "cache_mb": _dir_size_mb(CACHE_DIR),
        "assets_mb": _dir_size_mb(ASSETS_DIR),
        "temp_work_mb": round(temp_bytes / (1024 * 1024), 2),
    }


@app.post("/api/storage/cleanup")
def storage_cleanup_ep():
    raise HTTPException(409, "Выберите проект и подтвердите список временных файлов в разделе «Проекты».")


# --- VANTA 1.1 Unified Visual Studio Endpoints ---
@app.get("/api/studio/catalog")
def studio_catalog_ep() -> dict[str, Any]:
    """Unified catalog for Layout Studio, Smart Captions, Social Banners, and Motion Studio."""
    custom_stickers = []
    stk_dir = ASSETS_DIR / "stickers"
    if stk_dir.exists():
        for f in sorted(stk_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in SUPPORTED_IMPORT_EXTS:
                custom_stickers.append({"id": f"custom_{f.stem}", "name": f.name, "category": "custom", "asset_path": str(f)})
    return {
        "layouts": LAYOUT_CATALOG,
        "custom_layouts": load_custom_layouts(),
        "export_formats": list(EXPORT_FORMATS.values()),
        "subtitle_styles": list_subtitle_presets(),
        "banner_presets": list_banner_presets(),
        "sticker_categories": STICKER_CATEGORIES,
        "stickers": STICKER_CATALOG + custom_stickers,
        "motion_effects": MOTION_EFFECTS,
        "safe_zones": SAFE_ZONES,
        "profile": load_profile(),
    }


@app.get("/api/studio/banners/preview/{preset_id}")
def banner_preview_ep(preset_id: str, nick: str | None = None) -> Response:
    prof = load_profile()
    eff_nick = (nick or str(prof.get("twitch_nick") or "")).lstrip("@")
    data = render_banner_thumbnail_bytes(preset_id, nick=eff_nick)
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/studio/banners/rotating")
def rotating_banners_ep(layout_id: str = "blur_backdrop", aspect: str = "9:16", clip_dur: float = 30.0) -> dict[str, Any]:
    from ..video.banners import build_rotating_profile_banners

    prof = load_profile()
    items = build_rotating_profile_banners(prof, layout_id=layout_id, aspect=aspect, clip_dur=clip_dur)
    return {"banners": items, "count": len(items)}


@app.get("/api/studio/stickers/preview/{sticker_id}")
def sticker_preview_ep(sticker_id: str) -> Response:
    data = render_sticker_animated_webp_bytes(sticker_id, size=144, frames=10)
    return Response(content=data, media_type="image/webp", headers={"Cache-Control": "public, max-age=600"})


@app.post("/api/studio/stickers/upload")
async def upload_sticker_ep(file: UploadFile = File(...)) -> dict[str, Any]:
    ext = Path(file.filename or "sticker.png").suffix.lower()
    if ext not in SUPPORTED_IMPORT_EXTS:
        raise HTTPException(400, f"Неподдерживаемый формат: {ext}. Разрешены: {', '.join(sorted(SUPPORTED_IMPORT_EXTS))}")
    stk_dir = ASSETS_DIR / "stickers"
    stk_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = f"stk_{uuid.uuid4().hex[:8]}"
    dst = stk_dir / f"{safe_stem}{ext}"
    dst.write_bytes(await file.read())
    return {"ok": True, "sticker": {"id": safe_stem, "name": file.filename or dst.name, "category": "custom", "asset_path": str(dst)}}


@app.get("/api/studio/layouts")
def list_studio_layouts_ep() -> dict[str, Any]:
    return {"layouts": LAYOUT_CATALOG, "custom_layouts": load_custom_layouts(), "export_formats": list(EXPORT_FORMATS.values())}


@app.post("/api/studio/layouts")
def save_studio_layout_ep(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "layout": save_custom_layout(payload)}


@app.delete("/api/studio/layouts/{layout_id}")
def delete_studio_layout_ep(layout_id: str) -> dict[str, Any]:
    return {"ok": delete_custom_layout(layout_id)}


@app.post("/api/studio/director/plan")
def studio_director_plan_ep(payload: dict[str, Any]) -> dict[str, Any]:
    prof = load_profile()
    mode = str(payload.get("mode") or "auto")
    tpl_id = payload.get("template_id")
    tpl = get_template(str(tpl_id)) if tpl_id else None
    plan = build_director_plan(
        moment=payload.get("moment") or {"game": payload.get("game", "auto"), "moment_category": payload.get("category", "humor")},
        profile=prof,
        has_webcam=bool(payload.get("has_webcam", False)),
        mode=mode,
        template=tpl,
        aspect=payload.get("aspect"),
        manual_overrides=payload.get("overrides"),
    )
    geom = compute_layout_geometry(
        plan["layout_id"],
        aspect=plan["aspect"],
        split_ratio=plan.get("split_ratio"),
        custom_regions=plan.get("custom_regions"),
    )
    return {"ok": True, "plan": plan, "geometry": geom}


FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
