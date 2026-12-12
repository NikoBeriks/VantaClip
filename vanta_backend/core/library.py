"""Reversible file staging with one durable decision point in the existing WAL database."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

from ..config import DATA_DIR, PROJECTS_DIR, EXPORTS_DIR, PROFILE_PATH, TEMPLATES_PATH, SETTINGS_PATH
from ..native import media
from ..native.contract import Fault
from .jobs import _connect

ACTIVE = ("queued", "running", "paused", "interrupted", "cancelling")
STAGE = DATA_DIR / ".reclaim"


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def files(root):
    root = media.local(root)
    if root.is_dir():
        for item in sorted(root.iterdir()):
            item = media.local(item)
            if item.is_dir():
                yield from files(item)
            elif item.is_file():
                yield item


def stamp(path):
    s = path.stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def category(project, path, source_dir):
    rel = path.relative_to(source_dir).as_posix() if path.is_relative_to(source_dir) else ""
    if rel == "source.mp4" and project["platform"] in ("twitch", "youtube", "kick", "web") \
            and project["source_url"].startswith(("https://", "http://")) and Path(project["video_path"] or "") == path:
        return "source"
    if rel == "audio_16k.wav" and Path(project["audio_path"] or "") == path:
        return "audio"
    if rel in ("audio_16k.tmp.wav", "source.mp4.part", "source.mp4.ytdl"):
        return "temporary"
    if re.fullmatch(r"stream14/(?:chunk|cut)_[a-f0-9]{16}/(?:\d+\.ts(?:\.part)?|input\.m3u8|audio_16k(?:\.tmp)?\.wav|proxy\.mp4|frames\.raw|cut\.mp4)", rel):
        return "cache"
    if path.is_relative_to(EXPORTS_DIR):
        if path.parent.name.startswith(".work_") and re.fullmatch(r"trimmed\.mp4|banner_\d+\.png", path.name):
            return "temporary"
        if path.name.endswith(".tmp.mp4"):
            return "temporary"
        if path.suffix.lower() in (".mp4", ".jpg", ".jpeg", ".png", ".ass", ".srt", ".vtt", ".webp"):
            return "result"
    if re.fullmatch(r"(?:transcript_chunks/|stream14/(?:chunk_[a-f0-9]{16}/)?(?:transcript_chunks/)?)?"
                    r"(?:transcript|chunk_\d+|chat|heatmap|audio_events|visual_events|chapters|analysis|analysis_stages|discovery14|moments|timeline_events|ranking|state|stream|candidates|result)\.json", rel):
        return "analysis"
    if rel == "chat.json.done":
        return "analysis"
    return "unknown"


def references(db, pid):
    # Protect even indirect imported assets in other timelines, job inputs and global templates.
    paths = set()

    def visit(value):
        if isinstance(value, dict):
            for v in value.values():
                visit(v)
        elif isinstance(value, list):
            for v in value:
                visit(v)
        elif isinstance(value, str) and value:
            if value.startswith(("{", "[")):
                try:
                    visit(json.loads(value))
                except ValueError:
                    pass
            elif Path(value).is_absolute():
                paths.add(Path(value))

    for query in ("SELECT source_url FROM projects",
                  "SELECT video_path,audio_path,chat_path,transcript_path,moments_json FROM projects WHERE id<>?",
                  "SELECT export_path,thumbnail_path,timeline_json FROM clips WHERE project_id<>?",
                  "SELECT source,checkpoint_json FROM jobs WHERE project_id IS NOT ?"):
        for row in db.execute(query, (pid,) if "?" in query else ()):
            visit(list(row))
    for config in (PROFILE_PATH, SETTINGS_PATH, TEMPLATES_PATH):
        if config.is_file():
            visit(json.loads(config.read_text(encoding="utf-8-sig")))
    return paths


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def scan(db, project, action=None):
    pid = project["id"]
    root = media.project_dir(pid)
    ensure(not db.execute("SELECT id FROM projects WHERE lower(id)=lower(?) AND id<>?",(pid,pid)).fetchone(),
           "Одинаковые имена каталогов Windows")
    ensure(pid.lower() != "native", "Конфликт имён каталога")
    rendered = list(db.execute("SELECT id,preview FROM native_renders WHERE project_id=?", (pid,))) if _has_table(db, "native_renders") else []
    roots = [root, EXPORTS_DIR / pid]
    for row in rendered:
        ensure(media.PROJECT_ID_RE.fullmatch(row["id"]), "Повреждён идентификатор рендера")
        roots.append(EXPORTS_DIR / "native" / row["id"])
    clips = list(db.execute("SELECT * FROM clips WHERE project_id=? ORDER BY created_at DESC", (pid,)))
    busy = db.execute("SELECT 1 FROM jobs WHERE project_id=? AND status IN (?,?,?,?,?)",
                      (pid, *ACTIVE)).fetchone() is not None
    archived = db.execute("SELECT 1 FROM project_archive WHERE project_id=?", (pid,)).fetchone() is not None
    if action:
        ensure(not busy, "Сначала завершите или отмените задания проекта")
        ensure(not archived or action != "finish", "Проект уже в архиве")
    protected = references(db, pid) if action else set()
    total = unused = 0
    chosen, kept = [], []
    for folder in roots:
        for path in files(folder):
            kind = category(project, path, root)
            info = stamp(path)
            total += info[2]
            if kind in ("temporary", "cache") and not busy:
                unused += info[2]
            remove = action == "delete" or kind in ("temporary", "cache") or (
                action == "finish" and kind in ("source", "audio"))
            if not action or not remove:
                continue
            item = dict(path=path.relative_to(DATA_DIR).as_posix(), kind=kind, stamp=info, bytes=info[2])
            if kind == "unknown" or path in protected:
                kept.append(item)
            else:
                chosen.append(item)
    chosen.sort(key=lambda item:item["path"])
    kept.sort(key=lambda item:item["path"])
    ready = [c for c in clips if c["export_path"]]
    state = "busy" if busy else "archive" if archived else "completed" if ready else "active"
    return dict(id=pid, title=project["title"], updated_at=project["updated_at"], duration=project["duration"],
                count=len(ready), drafts=len(clips)-len(ready), size=total, unused=unused, state=state,
                archived=archived, thumb=next((c["id"] for c in ready if c["thumbnail_path"]), None),
                restorable=bool(re.fullmatch(r"https://(?:www\.)?twitch\.tv/videos/\d{1,20}", project["source_url"] or "")
                                and not project["video_path"]), files=chosen, preserved=kept)


def plan(db, ids, action):
    ensure(len(set(ids)) == len(ids), "Повтор проекта")
    rows = []
    for pid in sorted(ids):
        p = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        ensure(p, "Проект не найден")
        rows.append(scan(db, p, action))
    manifest = dict(action=action, projects=rows)
    token = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return dict(**manifest, token=token, bytes=sum(f["bytes"] for r in rows for f in r["files"]))


def validate_outputs(store, db, pid, handles):
    from ..api.playback import export_file
    clips = list(db.execute("SELECT id,export_path,timeline_json FROM clips WHERE project_id=?", (pid,)))
    ensure(clips and all(c["export_path"] for c in clips),
           "Нужны готовые MP4 для всех клипов. Проверьте незавершённые планы.")
    for c in clips:
        path = export_file(store, c["id"])
        ensure(path.is_relative_to(EXPORTS_DIR/pid) or
               (path.parent.parent==EXPORTS_DIR/"native" and db.execute(
                   "SELECT 1 FROM native_renders WHERE id=? AND project_id=? AND clip_id=? AND preview=0",
                   (path.parent.name,pid,c["id"])).fetchone()),"Проверьте принадлежность MP4 проекту")
        handles.enter_context(media.open_verified_readonly(path, [EXPORTS_DIR]))
        info = media.probe_media(path)
        plan_data = json.loads(c["timeline_json"] or "{}").get("native_plan") or {}
        if plan_data.get("segments"):
            planned = sum(s["end"]-s["start"] for s in plan_data["segments"])
            ensure(abs(planned-info["duration"])<=.35, "Длительность MP4 не совпадает с планом")
        ensure(info["duration"] > 0 and info["vcodec"] == "h264" and info["acodec"] == "aac",
               "Требуется читаемый MP4 с H.264 и AAC")
        # A readable moov atom alone does not establish that the last frames survived.
        check = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                                "-map", "0:v:0", "-map", "0:a:0", "-abort_on", "empty_output_stream", "-f", "null", "-"],
                               capture_output=True, timeout=600, creationflags=subprocess.CREATE_NO_WINDOW)
        ensure(not check.returncode and not check.stderr, "Ошибка декодирования готового MP4")


def entries(operation, manifest):
    ensure(re.fullmatch("[a-f0-9]{32}", operation), "Некорректная операция")
    stage = media.inside(STAGE / operation, DATA_DIR)
    index = 0
    for project in manifest["projects"]:
        for item in project["files"]:
            src = media.local(DATA_DIR / item["path"])
            ensure(src.is_relative_to(PROJECTS_DIR) or src.is_relative_to(EXPORTS_DIR), "Недопустимый путь")
            yield src, media.inside(stage / str(index), stage), item["stamp"]
            index += 1


def recover(db):
    for op in db.execute("SELECT * FROM file_operations WHERE phase IN ('prepared','committed')").fetchall():
        purge = op["phase"] == "committed"
        for src, temp, expected in entries(op["id"], json.loads(op["manifest"])):
            if temp.exists():
                ensure(stamp(temp) == expected, "Подмена файла в журнале")
                if purge:
                    temp.unlink()
                else:
                    ensure(not src.exists(), "Конфликт восстановления. Нужна проверка журнала.")
                    temp.rename(src)
            elif not purge:
                ensure(src.exists() and stamp(src) == expected, "Пропал файл из журнала")
        stage = STAGE / op["id"]
        if stage.exists():
            stage.rmdir()
        db.execute("UPDATE file_operations SET phase=? WHERE id=?", ("purged" if purge else "rolled_back", op["id"]))
        db.commit()


def apply(store, ids, action, token):
    with _connect(store.db_path) as db, ExitStack() as handles:
        recover(db)
        manifest = plan(db, ids, action)
        ensure(token == manifest["token"], "Состав изменился. Повторите просмотр.")
        if action == "finish":
            from .resources import guard
            try:
                guard(min_ram_gb=0.5)
            except TypeError:
                guard()
            for pid in ids:
                validate_outputs(store, db, pid, handles)
        op = uuid4().hex
        db.execute("INSERT INTO file_operations VALUES(?,?,?,?)", (op, "prepared", json.dumps(manifest), time.time()))
        db.commit()
        try:
            db.execute("BEGIN IMMEDIATE")
            ensure(plan(db, ids, action)["token"] == token, "Состав изменился")
            media.inside(STAGE / op, DATA_DIR).mkdir(parents=True, exist_ok=False)
            for src, temp, expected in entries(op, manifest):
                ensure(stamp(src) == expected, "Изменился файл")
                src.rename(temp)
                ensure(stamp(temp) == expected, "Подмена файла")
            for row in manifest["projects"]:
                pid = row["id"]
                if action == "finish":
                    db.execute("INSERT INTO project_archive VALUES(?,?)", (pid, time.time()))
                    for item in row["files"]:
                        column = {"source": "video_path", "audio": "audio_path"}.get(item["kind"])
                        if column:
                            db.execute(f"UPDATE projects SET {column}=NULL WHERE id=?", (pid,))
                if action == "delete":
                    if _has_table(db, "native_keys"):
                        db.execute("DELETE FROM native_keys WHERE job_id IN (SELECT id FROM jobs WHERE project_id=?)", (pid,))
                    if _has_table(db, "clipmaster_edits"):
                        db.execute("DELETE FROM clipmaster_edits WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
                    for table in ("native_renders", "jobs", "agent_messages", "clip_feedback"):
                        if _has_table(db, table):
                            db.execute(f"DELETE FROM {table} WHERE project_id=?", (pid,))
                    db.execute("DELETE FROM projects WHERE id=?", (pid,))
            db.execute("UPDATE file_operations SET phase='committed' WHERE id=?", (op,))
            db.commit()
        finally:
            db.rollback()
            recover(db)
        return {"ok": True, "bytes": manifest["bytes"], "operation": op}
