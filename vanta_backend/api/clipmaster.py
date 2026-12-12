"""Desktop-only routes protected by Gateway's cookie, host and origin checks."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import ValidationError

from ..ai.clipmaster import Run
from ..native import clipmaster as cm, editing
from ..core.jobs import _connect
import json
from ..native.contract import Fault, Key, Model, Proposal, SkillRead, Target, TOOLS, require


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
