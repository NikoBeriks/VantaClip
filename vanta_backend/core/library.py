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
    if re.fullmatch(r"editable/[a-f0-9]{12}_\d+_\d+\.mp4", rel):
        return "editable"
    if re.fullmatch(r"editable/[a-f0-9]{12}_base\.mp4", rel):
        return "result"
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
    if rel in ("chat.json.done","author.json"):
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
    total = unused = editable = 0
    chosen, kept = [], []
    for folder in roots:
        for path in files(folder):
            kind = category(project, path, root)
            info = stamp(path)
            total += info[2]
            if kind == "editable":
                editable += info[2]
            if kind in ("temporary", "cache") and not busy:
                unused += info[2]
            remove = action == "delete" or (action == "discard_sources" and kind == "editable") or (
                action in ("clean","finish") and kind in ("temporary", "cache")) or (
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
                count=len(ready), drafts=len(clips)-len(ready), size=total, editable=editable, unused=unused, state=state,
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
        if action in ("finish", "discard_sources"):
            from .resources import guard
            try:
                guard(min_ram_gb=0.5)
            except TypeError:
                guard()
            for pid in ids:
                if action == "discard_sources":
                    ensure(not db.execute("""SELECT 1 FROM clips WHERE project_id=? AND
                        json_extract(timeline_json,'$.editor_document') IS NOT NULL AND
                        json_extract(timeline_json,'$.export_version') IS NOT json_extract(timeline_json,'$.native_version')""",
                        (pid,)).fetchone(),"Сначала экспортируйте все изменения Studio")
                    if _has_table(db,"studio_drafts"):
                        ensure(not db.execute("""SELECT 1 FROM studio_drafts d JOIN clips c ON d.clip_id=c.id
                              WHERE c.project_id=? AND d.revision=coalesce(json_extract(c.timeline_json,'$.native_version'),0)""",
                              (pid,)).fetchone(),"Сначала сохраните черновики Studio")
                validate_outputs(store, db, pid, handles)
        op = uuid4().hex
        db.execute("INSERT INTO file_operations VALUES(?,?,?,?)", (op, "prepared", json.dumps(manifest), time.time()))
        db.commit()
        try:
            db.execute("BEGIN IMMEDIATE")
            ensure(plan(db, ids, action)["token"] == token, "Состав изменился")
            # Freeze manifest before creating legacy fragments. These files are never staged.
            if action == "finish":
                from .fragments import capture
                for pid in ids:
                    project = store.get_project(pid)
                    if project.get("video_path"):
                        for clip in store.list_clips(pid):
                            if clip["timeline"].get("base_kind") != "baked":
                                capture(clip, project["video_path"])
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


def _sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _is_inside_dir(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def scan_legacy_external(store) -> dict:
    """Detect projects/clips pointing to files outside current DATA_DIR (e.g. dev vanta_data)."""
    from ..config import PROJECTS_DIR as _PROJ_DIR, EXPORTS_DIR as _EXP_DIR, DATA_DIR as _DATA_DIR
    external_projects = []
    with _connect(store.db_path) as db:
        for p in db.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall():
            pid = p["id"]
            proj_files = []
            for col in ("video_path", "audio_path", "chat_path", "transcript_path"):
                raw = p[col]
                if not raw:
                    continue
                src = Path(raw)
                if not _is_inside_dir(src, _DATA_DIR):
                    proj_files.append({
                        "table": "projects", "id": pid, "col": col, "src": str(src),
                        "exists": src.is_file() and not src.is_symlink(),
                        "bytes": src.stat().st_size if src.is_file() else 0,
                        "dst": str(_PROJ_DIR / pid / src.name),
                    })
            clip_files = []
            for c in db.execute("SELECT id, export_path, thumbnail_path FROM clips WHERE project_id=?", (pid,)).fetchall():
                cid = c["id"]
                for col in ("export_path", "thumbnail_path"):
                    raw = c[col]
                    if not raw:
                        continue
                    src = Path(raw)
                    if not _is_inside_dir(src, _DATA_DIR):
                        clip_files.append({
                            "table": "clips", "id": cid, "col": col, "src": str(src),
                            "exists": src.is_file() and not src.is_symlink(),
                            "bytes": src.stat().st_size if src.is_file() else 0,
                            "dst": str(_EXP_DIR / pid / src.name),
                        })
            if proj_files or clip_files:
                external_projects.append({
                    "id": pid,
                    "title": p["title"],
                    "files": proj_files + clip_files,
                    "bytes": sum(f["bytes"] for f in proj_files + clip_files if f["exists"]),
                    "missing": sum(1 for f in proj_files + clip_files if not f["exists"]),
                })
    return {
        "count": len(external_projects),
        "projects": external_projects,
        "total_bytes": sum(x["bytes"] for x in external_projects),
    }


def import_legacy_external(store) -> dict:
    """Safely copy external legacy project/clip files into DATA_DIR with SHA-256 verification and transactional DB update.

    Originals outside DATA_DIR are NEVER modified or deleted. Path security (media.inside) remains intact.
    """
    import shutil as _shutil
    from ..config import DATA_DIR as _DATA_DIR

    scan_res = scan_legacy_external(store)
    if not scan_res["projects"]:
        return {"ok": True, "imported_projects": 0, "copied_files": 0, "verified_sha256": 0, "skipped_missing": 0}

    copied = 0
    verified = 0
    skipped_missing = 0
    updates: list[tuple[str, str, str, str]] = []
    audit_entries: list[dict] = []
    src_hash_cache: dict[str, str] = {}

    for proj in scan_res["projects"]:
        for item in proj["files"]:
            src = Path(item["src"])
            dst = Path(item["dst"])
            if not item["exists"] or not src.is_file() or src.is_symlink():
                skipped_missing += 1
                continue
            media.inside(dst, _DATA_DIR)
            dst.parent.mkdir(parents=True, exist_ok=True)
            src_key = str(src.resolve())
            src_sha = src_hash_cache.get(src_key)
            if src_sha is None:
                src_sha = _sha256_file(src)
                src_hash_cache[src_key] = src_sha

            if dst.is_file() and _sha256_file(dst) == src_sha:
                verified += 1
            else:
                tmp = dst.with_suffix(dst.suffix + ".vanta_import_tmp")
                try:
                    _shutil.copy2(src, tmp)
                    dst_sha = _sha256_file(tmp)
                    if dst_sha != src_sha:
                        tmp.unlink(missing_ok=True)
                        raise RuntimeError(f"SHA-256 mismatch while importing {src.name}")
                    tmp.replace(dst)
                    copied += 1
                    verified += 1
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise

            if item["col"] == "export_path":
                src_ass = src.with_suffix(".ass")
                if src_ass.is_file() and not src_ass.is_symlink():
                    dst_ass = dst.with_suffix(".ass")
                    media.inside(dst_ass, _DATA_DIR)
                    ass_sha = _sha256_file(src_ass)
                    if not (dst_ass.is_file() and _sha256_file(dst_ass) == ass_sha):
                        tmp_ass = dst_ass.with_suffix(".ass.vanta_import_tmp")
                        _shutil.copy2(src_ass, tmp_ass)
                        if _sha256_file(tmp_ass) != ass_sha:
                            tmp_ass.unlink(missing_ok=True)
                            raise RuntimeError(f"SHA-256 mismatch while importing {src_ass.name}")
                        tmp_ass.replace(dst_ass)

            updates.append((item["table"], item["col"], str(dst), item["id"]))
            audit_entries.append({"src": str(src), "dst": str(dst), "sha256": src_sha})

    op_id = "leg_" + uuid4().hex[:12]
    with _connect(store.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            for table, col, new_path, row_id in updates:
                if table == "projects" and col in ("video_path", "audio_path", "chat_path", "transcript_path"):
                    db.execute(f"UPDATE projects SET {col}=? WHERE id=?", (new_path, row_id))
                elif table == "clips" and col in ("export_path", "thumbnail_path"):
                    db.execute(f"UPDATE clips SET {col}=? WHERE id=?", (new_path, row_id))
            if _has_table(db, "file_operations"):
                db.execute(
                    "INSERT INTO file_operations VALUES(?,?,?,?)",
                    (op_id, "legacy_imported", json.dumps({"entries": audit_entries}), time.time()),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise

    return {
        "ok": True,
        "op_id": op_id,
        "imported_projects": len(scan_res["projects"]),
        "copied_files": copied,
        "verified_sha256": verified,
        "skipped_missing": skipped_missing,
    }
