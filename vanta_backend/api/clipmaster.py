"""Desktop-only routes protected by Gateway's cookie, host and origin checks."""
import json
import threading
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import Field, ValidationError

from ..ai.clipmaster import Run
from ..ai.clipmaster_pipeline import run_clipmaster_stream_pipeline
from ..core.jobs import JobCancelledError, _connect
from ..native import clipmaster as cm, editing
from ..native.contract import Fault, Key, Model, ProjectId, Proposal, SkillRead, Target, TOOLS, require

_AUTO_CANCEL_EVENTS: dict[str, threading.Event] = {}
_AUTO_LOCK = threading.Lock()


def cancel_auto_job(job_id: str) -> bool:
    with _AUTO_LOCK:
        ev = _AUTO_CANCEL_EVENTS.get(job_id)
        if ev is not None:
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
    project_id: ProjectId | None = None
    source_url: Annotated[str, Field(max_length=512)] | None = None
    aspect: Literal["9:16", "16:9", "1:1"] = "9:16"
    max_clips: Annotated[int, Field(ge=1, le=8)] = 3
    max_candidates: Annotated[int, Field(ge=3, le=16)] = 10
    consent_cloud_text: bool = False
    consent_cloud_media: bool = False
    enable_captions: bool = True
    enable_sfx: bool = True
    enable_brand: bool = False
    enable_motion: bool = False
    enable_dynamic_framing: bool = True
    auto_render: bool = True
    max_qc_iterations: Annotated[int, Field(ge=0, le=2)] = 2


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
    else:
        proj = store.create_project(title="ClipMaster: " + src_label[:48], source_url=src_label)
        pid = proj["id"]
    job = store.create_job("clipmaster_auto", src_label, project_id=pid)
    job_id = job["id"]
    cancel_ev = threading.Event()
    with _AUTO_LOCK:
        _AUTO_CANCEL_EVENTS[job_id] = cancel_ev

    def _worker():
        try:
            store.update_job(job_id, status="running", stage="starting", progress=0.02, message="Запуск ClipMaster 1.3...")
            res = run_clipmaster_stream_pipeline(
                svc,
                project_id=pid,
                source_url=None if body.project_id else src_label,
                aspect=body.aspect,
                max_clips=body.max_clips,
                max_candidates=body.max_candidates,
                consent_cloud_text=body.consent_cloud_text,
                consent_cloud_media=body.consent_cloud_media,
                enable_captions=body.enable_captions,
                enable_sfx=body.enable_sfx,
                enable_brand=body.enable_brand,
                enable_motion=body.enable_motion,
                enable_dynamic_framing=body.enable_dynamic_framing,
                auto_render=body.auto_render,
                max_qc_iterations=body.max_qc_iterations,
                progress_cb=lambda st, p, msg: store.update_job(job_id, stage=st, progress=p, message=msg),
                cancel_event=cancel_ev,
            )
            store.update_job(
                job_id,
                project_id=res["project_id"],
                status="completed",
                stage="done",
                progress=1.0,
                message=f"ClipMaster готов: {len(res['clips'])} клипов ({res['ai_mode']})",
                checkpoint={"clipmaster_result": res},
            )
        except JobCancelledError:
            store.update_job(job_id, status="cancelled", message="ClipMaster отменён пользователем")
        except Exception as exc:
            store.update_job(job_id, status="failed", error=str(exc), message=f"Ошибка ClipMaster: {exc}")
        finally:
            with _AUTO_LOCK:
                _AUTO_CANCEL_EVENTS.pop(job_id, None)

    svc.api._EXECUTOR.submit(_worker)
    return {"job_id": job_id, "project_id": pid, "status": "queued"}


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
