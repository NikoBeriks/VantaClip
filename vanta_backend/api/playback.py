"""Same-origin desktop playback. Never place local paths or bearer tokens in clip URLs."""
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from ..config import EXPORTS_DIR, PROJECTS_DIR, ASSETS_DIR
from ..native import media
from ..native.contract import Fault
from ..core.jobs import _connect

router = APIRouter()
TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
         ".webm": "video/webm", ".mkv": "video/x-matroska", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
         ".webp": "image/webp", ".mp3": "audio/mpeg", ".wav": "audio/wav"}


def interval(header, size):
    """Single inclusive HTTP range. Ignore multipart requests instead of amplifying reads."""
    if not header or "," in header or not header.lower().startswith("bytes="):
        return None
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", header.strip(), re.I)
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    first = int(start) if start else max(0, size - int(end))
    last = min(size - 1, int(end)) if start and end else size - 1
    if first > last:
        raise ValueError
    return first, last


class MediaResponse(Response):
    def __init__(self, path, roots):
        super().__init__()
        self.path, self.roots = path, roots

    async def __call__(self, scope, receive, send):
        # Keep the same verified Win32 handle open even on seek, client disconnect and cancellation.
        request = Request(scope)
        try:
            with media.open_verified_readonly(self.path, self.roots) as file:
                stat = os.fstat(file.fileno())
                size = stat.st_size
                tag = f'"{stat.st_ino:x}-{stat.st_mtime_ns:x}-{size:x}"'
                headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, no-store",
                           "ETag": tag, "Content-Type": TYPES[self.path.suffix.lower()],
                           "Cross-Origin-Resource-Policy": "same-origin"}
                try:
                    span = interval(request.headers.get("range"), size) if request.headers.get("if-range", tag) == tag else None
                except ValueError:
                    headers["Content-Range"] = f"bytes */{size}"
                    return await Response(status_code=416, headers=headers)(scope, receive, send)
                first, last = span or (0, size - 1)
                if span:
                    headers["Content-Range"] = f"bytes {first}-{last}/{size}"
                remaining = last - first + 1
                headers["Content-Length"] = str(remaining)
                file.seek(first)
                response = Response(status_code=206 if span else 200, headers=headers)
                await send({"type": "http.response.start", "status": response.status_code,
                            "headers": response.raw_headers})
                if request.method != "HEAD":
                    while remaining:
                        block = await run_in_threadpool(file.read, min(256 * 1024, remaining))
                        if not block:
                            break
                        remaining -= len(block)
                        await send({"type": "http.response.body", "body": block, "more_body": True})
                await send({"type": "http.response.body", "body": b""})
        except Fault:
            await Response(status_code=404)(scope, receive, send)


def export_file(store, cid, thumb=False):
    clip = store.get_clip(cid)
    raw = clip and clip.get("thumbnail_path" if thumb else "export_path")
    if not raw:
        raise HTTPException(404, "Файл ещё не создан")
    path = Path(raw)
    pid = clip["project_id"]
    try:
        media.project_dir(pid)
        if path.suffix.lower() not in ({".jpg", ".jpeg", ".png", ".webp"} if thumb else {".mp4"}):
            raise HTTPException(415, "Неподдерживаемый формат")
        # A portable library can move. Only rebase the known per-project or registered native layout.
        if path.parent.name == pid and path.parent.parent.name.lower() == "exports":
            path = EXPORTS_DIR / pid / path.name
        elif path.parent.parent.name == "native" and path.name == "clip.mp4":
            with _connect(store.db_path) as db:
                if not db.execute("SELECT 1 FROM native_renders WHERE id=? AND clip_id=? AND project_id=?",
                                  (path.parent.name, cid, pid)).fetchone():
                    raise HTTPException(404, "Нет записи рендера")
            path = EXPORTS_DIR / "native" / path.parent.name / path.name
        media.inside(path, EXPORTS_DIR)
        if path.is_file() and path.stat().st_size:
            return path
    except (Fault, OSError):
        pass
    raise HTTPException(404, "Файл отсутствует, занят или недоступен")


@router.api_route("/api/media/file", methods=["GET", "HEAD"])
def legacy_file(path: str):
    p = Path(path)
    roots = [PROJECTS_DIR, EXPORTS_DIR, ASSETS_DIR]
    if p.suffix.lower() not in TYPES or not any(p.is_relative_to(r) for r in roots):
        raise HTTPException(403, "Недоступный путь")
    return MediaResponse(p, roots)


@router.api_route("/api/native/media/{cid}/{kind}", methods=["GET", "HEAD"])
def playback(request: Request, cid: str, kind: Literal["video", "thumbnail"]):
    return MediaResponse(export_file(request.app.state.gateway.service.store, cid, kind == "thumbnail"), [EXPORTS_DIR])


@router.api_route("/api/native/project/{pid}/source", methods=["GET", "HEAD"])
def project_source_playback(request: Request, pid: str):
    proj = request.app.state.gateway.service.store.get_project(pid)
    raw = proj and proj.get("video_path")
    if not raw:
        raise HTTPException(404, "Исходное видео проекта удалено или недоступно")
    path = Path(raw)
    try:
        media.project_dir(pid)
        if path.suffix.lower() not in TYPES:
            raise HTTPException(415, "Неподдерживаемый формат")
        if path.parent.name == pid and path.parent.parent.name.lower() == "projects":
            path = PROJECTS_DIR / pid / path.name
        media.inside(path, PROJECTS_DIR)
        if path.is_file() and path.stat().st_size:
            return MediaResponse(path, [PROJECTS_DIR])
    except (Fault, OSError):
        pass
    raise HTTPException(404, "Исходное видео проекта удалено или находится вне библиотеки")


@router.get("/api/native/media/{cid}/info/detail")
def details(request: Request, cid: str):
    path = export_file(request.app.state.gateway.service.store, cid)
    try:
        with media.open_verified_readonly(path, [EXPORTS_DIR]):
            return media.probe_media(path)
    except Exception:
        raise HTTPException(422, "Не удалось прочитать метаданные MP4") from None


@router.get("/api/native/media/{cid}/info/frames")
def timestamps(request: Request, cid: str):
    import av
    path = export_file(request.app.state.gateway.service.store, cid)
    try:
        with media.open_verified_readonly(path, [EXPORTS_DIR]) as f, av.open(f, format="mp4") as source:
            times = set()
            for packet in source.demux(video=0):
                if packet.pts is not None:
                    times.add(round(float(packet.pts * packet.time_base) - (source.start_time or 0) / 1e6, 6))
                if len(times) > 120000:
                    raise ValueError
            return sorted(t for t in times if t >= 0)
    except Exception:
        raise HTTPException(422, "Не удалось получить таймкоды кадров") from None


def choose_file(save=False):
    # Native Windows dialogs, no WebView file:// access or JS filesystem bridge.
    from tkinter import Tk, filedialog
    root = Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        if save:
            return filedialog.asksaveasfilename(parent=root, title="Экспортировать копию под новым именем",
                                                 defaultextension=".mp4", filetypes=[("MP4", "*.mp4")])
        return filedialog.askopenfilename(parent=root, title="Открыть запись",
                                          filetypes=[("Видео", "*.mp4 *.mov *.webm *.mkv *.m4v")])
    finally:
        root.destroy()


@router.post("/api/native/media/pick")
def pick_source():
    name = choose_file()
    return {"path": str(Path(name)) if name else ""}


@router.post("/api/native/media/{cid}/{action}")
def desktop_action(request: Request, cid: str, action: Literal["open", "reveal", "export"]):
    path = export_file(request.app.state.gateway.service.store, cid)
    try:
        with media.open_verified_readonly(path, [EXPORTS_DIR]) as f:
            if action == "open":
                os.startfile(str(path))
            elif action == "reveal":
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
            else:
                name = choose_file(True)
                if not name:
                    return {"ok": False}
                dest = media.local(Path(name))
                if dest.suffix.lower() != ".mp4" or any(dest.is_relative_to(r) for r in (PROJECTS_DIR, EXPORTS_DIR)):
                    raise HTTPException(409, "Выберите папку вне библиотеки и расширение .mp4")
                with dest.open("xb") as target:
                    shutil.copyfileobj(f, target, 1024 * 1024)
    except (OSError, Fault):
        raise HTTPException(409, "Не удалось открыть файл или имя уже занято") from None
    return {"ok": True}
