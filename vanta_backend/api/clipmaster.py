"""Desktop-only routes protected by Gateway's cookie, host and origin checks."""
import json
import threading
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import Field, ValidationError

from ..ai.clipmaster import Run, RetryLater
from ..ai.clipmaster_pipeline import run_clipmaster_stream_pipeline
from ..core.jobs import JobCancelledError, _connect
from ..core.clipmaster_errors import record_failure
from ..native import clipmaster as cm, editing
from ..native.contract import Fault, Key, Model, ProjectId, Proposal, SkillRead, Target, TOOLS, require

_AUTO_CANCEL_EVENTS: dict[str, threading.Event] = {}
_AUTO_LOCK = threading.Lock()


_PAUSING = set()


def cancel_auto_job(job_id: str, pause=False) -> bool:
    with _AUTO_LOCK:
        ev = _AUTO_CANCEL_EVENTS.get(job_id)
        if ev is not None:
            if pause:
                _PAUSING.add(job_id)
            else:
                _PAUSING.discard(job_id)
            ev.set()
            return True
    return False


class Route(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            request.state.service = request.app.state.gateway.service
            try:
                return await handler(request)
            except Fault as exc:
                raise HTTPException(409, dict(code=exc.code, hint=exc.hint)) from None
            except (ValidationError, ValueError, IndexError, KeyError):
                raise HTTPException(422, "invalid_parameters") from None
        return guarded


router = APIRouter(prefix="/api/native/clipmaster", route_class=Route)


@router.post("/read")
def read(request: Request, body: SkillRead):
    result = cm.read(request.state.service, body.model_dump())
    return result if body.proposal or body.selection else {"skill": result}


@router.post("/run")
def run(request: Request, body: Run):
    return request.state.service.clipmaster_runs.execute(body)


@router.get("/runs/{run_id}")
def status(request: Request, run_id: str):
    return request.state.service.clipmaster_runs.status(run_id)


@router.post("/runs/{run_id}/cancel")
def cancel(request: Request, run_id: str):
    return request.state.service.clipmaster_runs.cancel(run_id)


class Create(TOOLS["create_clip"][0]):
    idempotency_key: Key


@router.post("/target")
def create_target(request: Request, body: Create):
    """Reuse create_clip so a desktop-only project can keep its legacy clips untouched."""
    service = request.state.service
    key = cm.digest(["target", body.project_id, body.idempotency_key])
    fingerprint = cm.digest(body.model_dump())
    with service.locks[int(key[:2], 16) % len(service.locks)]:
        with _connect(service.store.db_path) as db:
            prior = db.execute("SELECT digest,result FROM clipmaster_edits WHERE key=?", (key,)).fetchone()
        if prior:
            require(prior["digest"] == fingerprint, "idempotency_conflict")
            return dict(json.loads(prior["result"]), reused=True)
        project = service.store.get_project(body.project_id)
        require(project, "not_found")
        cm.source_stamp(project, service.roots())
        result = dict(project_id=body.project_id, version=1, reused=False)
        clip = editing.operate(service.store, project, None, "create_clip", body.model_dump(), lambda: {},
                               receipt=(key, fingerprint, result))
        return dict(result, clip_id=clip["clip_id"])


class Apply(Target):
    clipmaster: Proposal


@router.post("/apply")
def apply(request: Request, body: Apply):
    return cm.apply(request.state.service, body.model_dump(), "desktop", lambda: None)


@router.post("/jobs/{operation}")
def submit(request: Request, operation: Literal["render_preview", "render_clip", "run_visual_qc",
                                               "verify_subtitle_sync"], body: dict):
    svc = request.state.service
    args = TOOLS[operation][0].model_validate(body).model_dump()
    if "clip_id" in args:
        clip = svc.queue.check_targets(args)[0]
        require(clip["timeline"].get("native_clipmaster"), "clipmaster_required")
        cm.preflight(svc, svc.store.get_project(clip["project_id"]), clip, operation == "render_preview")
    else:
        require(svc.queue.render(args["render_id"])["metadata"].get("clipmaster"), "clipmaster_required")
    return svc.queue.submit(operation, args, client_id="desktop_clipmaster")


class AutoStreamRequest(Model):
    author_login: Annotated[str, Field(pattern="^[a-zA-Z0-9_]{1,25}$")] | None = None
    mode: Literal["smart", "full"] = "smart"
    project_id: ProjectId | None = None
    source_url: Annotated[str, Field(max_length=512)] | None = None
    aspect: Literal["9:16", "16:9", "1:1"] = "9:16"
    max_clips: Annotated[int, Field(ge=1, le=8)] = 3
    max_candidates: Annotated[int, Field(ge=3, le=16)] = 10
    consent_cloud_text: bool = False
    consent_cloud_media: bool = False
    include_audio: bool = False
    categories: list[Literal["funny", "story", "emotional", "sad", "dialogue", "epic",
                             "heartfelt", "unexpected", "insight"]] = Field(default_factory=list, max_length=9)
    enable_captions: bool = True
    enable_sfx: bool = True
    enable_brand: bool = True
    enable_motion: bool = False
    enable_dynamic_framing: bool = False
    auto_render: bool = True
    max_qc_iterations: Annotated[int, Field(ge=0, le=2)] = 2


@router.get("/vod")
def vod_info(source: str):
    from ..ingest.stream import vod_metadata, StreamError
    try:
        return vod_metadata(source)
    except (StreamError, OSError, ValueError):
        raise HTTPException(422,"Не удалось получить данные Twitch. Можно указать ник вручную.") from None


@router.post("/auto")
def auto_stream(request: Request, body: AutoStreamRequest):
    """Launch automated multi-stage ClipMaster stream analysis, editing, render, and Visual QC."""
    require(bool(body.project_id) != bool(body.source_url and body.source_url.strip()),
            "invalid_parameters", "Supply either project_id or source_url")
    svc = request.state.service
    store = svc.store
    pid = body.project_id
    src_label = body.source_url.strip() if body.source_url else f"project:{pid}"
    if pid:
        proj = store.get_project(pid)
        require(proj, "not_found")
        with _connect(store.db_path) as db:
            require(not db.execute("SELECT 1 FROM project_archive WHERE project_id=?", (pid,)).fetchone(),
                    "archived","Сначала восстановите исходник")
    else:
        proj = store.create_project(title="ClipMaster: " + src_label[:48], source_url=src_label)
        pid = proj["id"]
    try:
        from ..ingest.stream import vod_metadata, VOD
        author = vod_metadata(src_label,fetch=False)
        if body.author_login and VOD.fullmatch(src_label):
            author.update(login=body.author_login,channel="https://www.twitch.tv/"+body.author_login)
        job = store.create_job("clipmaster_auto", src_label, project_id=pid,
                               checkpoint={"request": body.model_dump(),"author":author})
    except ValueError as exc:
        if str(exc) != "project_busy":
            raise
        raise HTTPException(409,"У проекта есть незавершённое задание") from None
    return schedule_auto(svc, job["id"])


def schedule_auto(svc, job_id):
    store = svc.store
    cancel_ev = threading.Event()
    with _AUTO_LOCK:
        job = store.get_job(job_id)
        if not job or job_id in _AUTO_CANCEL_EVENTS or job["status"] not in ("queued","failed","paused","interrupted"):
            raise HTTPException(409, "Нельзя возобновить это задание")
        pid = job["project_id"]
        cp = job["checkpoint"]
        if "request" not in cp:
            raise HTTPException(409,"Старое задание без параметров. Запустите ClipMaster из проекта.")
        with _connect(store.db_path) as db:
            if db.execute("""SELECT 1 FROM jobs WHERE project_id=? AND id<>? AND status IN
                         ('queued','running','paused','interrupted','cancelling')""",(pid,job_id)).fetchone():
                raise HTTPException(409,"У проекта есть другое задание")
        body = AutoStreamRequest.model_validate(cp["request"])
        _AUTO_CANCEL_EVENTS[job_id] = cancel_ev
        store.update_job(job_id,status="queued",error=None,message="Ожидание рабочего потока")

    def _worker():
        from ..core.jobs import check_cancelled
        last_stage = "starting"
        def persist():
            store.update_job(job_id,checkpoint=cp)

        def progress(stage,pct,msg):
            nonlocal last_stage
            last_stage = stage
            check_cancelled(cancel_ev)
            if "CPU" in msg and "Whisper" in msg:
                cp["notice"] = "Whisper работает на CPU"
                persist()
            store.update_job(job_id,stage=stage,progress=pct,message=msg)

        try:
            check_cancelled(cancel_ev)
            store.update_job(job_id,status="running",stage="starting",progress=.01,message="Запуск ClipMaster")
            args = body.model_dump()
            args.pop("author_login",None)
            args["project_id"] = pid
            result = run_clipmaster_stream_pipeline(svc, **args, checkpoint=cp,persist=persist,
                                                    progress_cb=progress,cancel_event=cancel_ev)
            check_cancelled(cancel_ev)
            cp["clipmaster_result"] = result
            count = len(result["clips"])
            review = result.get("needs_review", 0)
            message = ("Готово" if body.auto_render else "Планы созданы") + f" · {count-review} · {result['ai_mode']}"
            if review:
                message += f" · Требуют проверки {review}"
            if not count and result.get("empty_reason"):
                message += " · " + result["empty_reason"]
            if result["errors"]:
                message += " · " + ", ".join(result["errors"])
            store.update_job(job_id,status="completed",stage="done",progress=1,message=message,checkpoint=cp)
        except JobCancelledError:
            with _AUTO_LOCK:
                pause = job_id in _PAUSING
            store.update_job(job_id,status="paused" if pause else "cancelled",
                             message="Приостановлено" if pause else "Отменено")
        except RetryLater as exc:
            store.update_job(job_id,status="paused",message=str(exc),checkpoint=cp)
        except Exception as exc:
            detail = record_failure(exc, last_stage, job=job_id, project=pid)
            if isinstance(exc,(RuntimeError,Fault)):
                detail = str(exc)
            if "https://" in detail:
                detail = "Ошибка подключения к провайдеру"
            store.update_job(job_id,status="failed",error=detail[:500],message="Ошибка ClipMaster")
        finally:
            with _AUTO_LOCK:
                _AUTO_CANCEL_EVENTS.pop(job_id,None)
                _PAUSING.discard(job_id)
    svc.api._EXECUTOR.submit(_worker,_measure_job=job_id)
    return {"job_id":job_id,"project_id":pid,"status":"queued"}


class SelfCorrectRequest(Model):
    clip_id: str
    qc_report: dict[str, Any]
    sync_report: dict[str, Any] | None = None
    max_iterations: Annotated[int, Field(ge=1, le=2)] = 2


@router.post("/self-correct")
def self_correct(request: Request, body: SelfCorrectRequest):
    """Apply bounded post-render QC self-correction (max 2 iterations)."""
    return cm.post_render_self_correct(
        request.state.service,
        body.clip_id,
        body.qc_report,
        sync_report=body.sync_report,
        max_iterations=body.max_iterations,
    )
