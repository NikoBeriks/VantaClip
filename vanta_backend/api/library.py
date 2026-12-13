"""Only the cookie-authenticated desktop can change library lifecycle."""
import re
import threading
import time
from uuid import uuid4
from subprocess import SubprocessError
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..core import library
from ..core.jobs import JobCancelledError, _connect
from ..ingest.downloader import ingest_source
from ..native import media
from ..native.contract import Fault

router = APIRouter(prefix="/api/native/library")
restoring = {}


class Operation(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["delete", "finish", "clean", "discard_sources"]
    token: str = ""


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=160)


@router.get("")
def catalog(request: Request):
    store = request.app.state.gateway.service.store
    rows = []
    with _connect(store.db_path) as db:
        for p in db.execute("SELECT * FROM projects ORDER BY updated_at DESC"):
            try:
                rows.append(library.scan(db, p))
            except (OSError, ValueError, Fault):
                rows.append(dict(id=p["id"], title=p["title"], updated_at=p["updated_at"], size=0,
                                 duration=p["duration"], count=0, state="blocked", archived=False, unused=0))
    return dict(projects=rows, bytes=sum(row["size"] for row in rows))


@router.get("/legacy")
def legacy_scan(request: Request):
    return library.scan_legacy_external(request.app.state.gateway.service.store)


@router.post("/legacy/import")
def legacy_import(request: Request):
    gateway = request.app.state.gateway
    if not gateway.maintenance or gateway.api._EXECUTOR.busy():
        raise HTTPException(409, "Дождитесь завершения активной задачи")
    try:
        return library.import_legacy_external(gateway.service.store)
    except (OSError, RuntimeError, Fault) as exc:
        raise HTTPException(409, f"Ошибка безопасного импорта: {exc}") from None


@router.post("/plan")
def preview(request: Request, body: Operation):
    try:
        with _connect(request.app.state.gateway.service.store.db_path) as db:
            return library.plan(db, body.ids, body.action)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except (OSError, Fault):
        raise HTTPException(409, "Проверьте доступ и расположение файлов") from None


@router.post("/apply")
def execute(request: Request, body: Operation):
    gateway = request.app.state.gateway
    if not gateway.maintenance or gateway.api._EXECUTOR.busy():
        raise HTTPException(409, "Дождитесь завершения активной задачи")
    try:
        return library.apply(gateway.service.store, body.ids, body.action, body.token)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except (RuntimeError, SubprocessError) as exc:
        detail = str(exc) if str(exc) in ("low_ram","low_disk") else "Не удалось проверить целостность MP4"
        raise HTTPException(409,detail) from None
    except (OSError, Fault):
        raise HTTPException(409, "Файл занят или недоступен. Проверьте журнал операций.") from None


@router.post("/{pid}/rename")
def rename(request: Request, pid: str, body: Title):
    if not body.title.strip() or not request.app.state.gateway.service.store.update_project(pid, title=body.title.strip()):
        raise HTTPException(422, "Проверьте название и проект")
    return {"ok": True}


@router.post("/{pid}/restore")
def restore(request: Request, pid: str):
    svc = request.app.state.gateway.service
    store = svc.store
    with _connect(store.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not p or not library.scan(db, p)["restorable"] or db.execute(
                "SELECT 1 FROM jobs WHERE project_id=? AND status IN (?,?,?,?,?)", (pid, *library.ACTIVE)).fetchone():
            raise HTTPException(409, "Восстановление для этого проекта недоступно")
        # Never overwrite an existing local import.
        folder = media.project_dir(pid)
        for name in ("source.mp4", "audio_16k.wav", "chat.json"):
            media.local(folder / name)
        jid = uuid4().hex[:12]
        db.execute("""INSERT INTO jobs(id, project_id, kind, source, status, stage, created_at, updated_at)
                      VALUES(?,?, 'restore',?, 'queued','init',?,?)""", (jid, pid, p["source_url"], time.time(), time.time()))
    start_restore(svc, jid)
    return {"job_id": jid}


def start_restore(svc, jid):
    store = svc.store
    cancel = restoring[jid] = threading.Event()

    def work():
        j = store.get_job(jid)
        pid = j["project_id"]
        try:
            if j["status"] != "queued" or cancel.is_set():
                return
            store.update_job(jid, status="running", stage="connecting")
            if not re.fullmatch(r"https://(?:www\.)?twitch\.tv/videos/\d{1,20}", j["source"]):
                raise ValueError
            result = ingest_source(pid, j["source"], max_height=10000, cancel_event=cancel,
                                   progress_cb=lambda n, msg: store.update_job(jid, stage="ingesting", progress=n, message=msg))
            if cancel.is_set():
                raise JobCancelledError()
            length = result["media_info"]["duration"]
            original = store.get_project(pid)["duration"]
            if not length or (original and abs(original - length) > 1):
                raise ValueError
            with _connect(store.db_path) as db:
                db.execute("UPDATE projects SET video_path=?,audio_path=?,chat_path=?,duration=? WHERE id=?",
                           (result["video_path"], result["audio_path"], result["chat_path"], length, pid))
                db.execute("DELETE FROM project_archive WHERE project_id=?", (pid,))
                db.execute("UPDATE jobs SET status='completed',stage='done',progress=1,message=? WHERE id=?",
                           ("Исходник восстановлен. Создайте новый план для новой ревизии источника.", jid))
        except JobCancelledError:
            store.update_job(jid, status="cancelled")
        except Exception:
            store.update_job(jid, status="failed", error="Проверьте доступность Twitch VOD, длительность и свободное место")
        finally:
            restoring.pop(jid, None)
    svc.api._EXECUTOR.submit(work, _measure_job=jid)
