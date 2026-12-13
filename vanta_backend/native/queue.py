"""Persistent job admission, recovery and execution on the desktop's one worker."""
import hashlib
import json
import shutil
import threading
import time
from uuid import uuid4

from ..config import DATA_DIR, EXPORTS_DIR, PROJECTS_DIR, SFX_DIR, PROFILE_PATH
from ..core.jobs import JobCancelledError, _connect
from ..video.subtitles import verify_audio_subtitle_sync
from ..video.visual_qc import run_visual_qc_v2
from ..video.renderer import ASPECT_DIMENSIONS
from . import editing, media, clipmaster
from .bridge import atomic
from .contract import require, Fault, TOOLS

ACTIVE = ("queued", "running", "paused", "interrupted")
CANCELLABLE_RUNNING_STAGES = ("starting", "importing", "transcribing", "analyzing", "rendering", "batch")
RENDERS = ("batch_render", "render_clip", "render_preview")
INSPECT = ("run_visual_qc", "verify_subtitle_sync")


def cleanup_orphaned_temp_files(store=None) -> dict[str, int]:
    """Safely remove orphaned temporary files left behind by an unclean crash.
    Never deletes active jobs, source videos, finished clips, model cache, or user data.
    """
    removed_files = 0
    removed_dirs = 0
    reclaimed_bytes = 0

    def _safe_unlink(p):
        nonlocal removed_files, reclaimed_bytes
        try:
            if p.is_file() and not p.is_symlink():
                reclaimed_bytes += p.stat().st_size
                p.unlink()
                removed_files += 1
        except OSError:
            pass

    def _safe_rmtree(d):
        nonlocal removed_dirs, reclaimed_bytes
        try:
            if d.is_dir() and not d.is_symlink():
                for child in d.rglob("*"):
                    if child.is_file():
                        try:
                            reclaimed_bytes += child.stat().st_size
                        except OSError:
                            pass
                shutil.rmtree(d, ignore_errors=True)
                removed_dirs += 1
        except OSError:
            pass

    # 1. Orphaned atomic write *.tmp files directly inside DATA_DIR
    if DATA_DIR.is_dir():
        for entry in DATA_DIR.iterdir():
            if entry.is_file() and entry.name.endswith(".tmp"):
                _safe_unlink(entry)

    # 2. Orphaned *.tmp and incomplete audio_16k.tmp.wav inside project folders
    #    (Never touches source.mp4, audio_16k.wav, transcript.json, transcript_chunks/, chat.json, etc.)
    if PROJECTS_DIR.is_dir():
        for proj_dir in PROJECTS_DIR.iterdir():
            if not proj_dir.is_dir():
                continue
            for entry in proj_dir.iterdir():
                if entry.is_file() and (entry.name.endswith(".tmp") or entry.name.endswith(".tmp.wav")):
                    _safe_unlink(entry)

    # 3. Orphaned render temp files & uncommitted native render directories
    committed_renders: set[str] = set()
    active_render_ids: set[str] = set()
    try:
        with _connect() as db:
            row_check = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='native_renders'"
            ).fetchone()
            if row_check:
                committed_renders = {r[0] for r in db.execute("SELECT id FROM native_renders").fetchall()}
            for r in db.execute(
                "SELECT checkpoint_json FROM jobs WHERE status IN ('queued','running','paused','interrupted')"
            ).fetchall():
                try:
                    cp = json.loads(r[0] or "{}")
                    for item in (cp.get("result") or {}).get("renders") or []:
                        if item.get("render_id"):
                            active_render_ids.add(str(item["render_id"]))
                except Exception:
                    pass
    except Exception:
        # If DB cannot be read, do not touch EXPORTS_DIR/native at all.
        return {"removed_files": removed_files, "removed_dirs": removed_dirs, "reclaimed_bytes": reclaimed_bytes}

    if EXPORTS_DIR.is_dir():
        for entry in EXPORTS_DIR.iterdir():
            if entry.is_file() and (entry.name.endswith(".tmp") or entry.name.endswith(".tmp.mp4")):
                _safe_unlink(entry)
            elif entry.is_dir() and entry.name.startswith(".work_"):
                _safe_rmtree(entry)

        native_dir = EXPORTS_DIR / "native"
        if native_dir.is_dir():
            for entry in native_dir.iterdir():
                if not entry.is_dir():
                    if entry.is_file() and entry.name.endswith(".tmp"):
                        _safe_unlink(entry)
                    continue
                rid = entry.name
                if rid not in committed_renders and rid not in active_render_ids:
                    # Uncommitted partial render left from a crash — safe to remove
                    _safe_rmtree(entry)
                else:
                    # Committed render: only clean scratch .work_* and *.tmp.mp4 inside it
                    for sub in entry.iterdir():
                        if sub.is_dir() and sub.name.startswith(".work_"):
                            _safe_rmtree(sub)
                        elif sub.is_file() and (sub.name.endswith(".tmp") or sub.name.endswith(".tmp.mp4")):
                            _safe_unlink(sub)

    return {"removed_files": removed_files, "removed_dirs": removed_dirs, "reclaimed_bytes": reclaimed_bytes}


def status(job, result=False):
    data = dict(job_id=job["id"], **media.pick(job, "project_id kind status stage progress created_at updated_at"))
    if job["kind"].startswith("mcp:"):
        if job["error"]:
            data["error"] = {"code": job["error"]}
        if result:
            data["result"] = job["checkpoint"].get("result")
    return data


def targets(a):
    return a["clips"] if "clips" in a else [media.pick(a, "clip_id expected_version")]


class Queue:
    def __init__(self, service):
        self.service = service
        self.api = service.api
        self.store = self.api.store
        self.lock = threading.RLock()
        self.cancel_events: dict[str, threading.Event] = {}
        with _connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS native_keys (
                    key TEXT PRIMARY KEY, digest TEXT NOT NULL, job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS native_renders (
                    id TEXT PRIMARY KEY, project_id TEXT, clip_id TEXT, version INTEGER,
                    preview INTEGER, meta TEXT, created REAL);
            """)

    def render(self, rid):
        with _connect() as db:
            row = db.execute("SELECT * FROM native_renders WHERE id=?", (rid,)).fetchone()
        require(row, "render_not_found")
        return {
            **media.pick(dict(row), "id project_id clip_id version preview created"), "metadata": json.loads(row["meta"])}

    def folder(self, rid):
        return media.inside(EXPORTS_DIR / "native" / rid, EXPORTS_DIR)

    def output(self, rid):
        self.render(rid)
        return media.media_file(self.folder(rid) / "clip.mp4", [EXPORTS_DIR])

    def check_targets(self, a, db=None):
        clips = []
        for target in targets(a):
            if db is not None:
                row = db.execute("SELECT id,project_id,timeline_json FROM clips WHERE id=?",
                                 (target["clip_id"],)).fetchone()
                c = dict(row, timeline=json.loads(row["timeline_json"])) if row else None
            else:
                c = self.store.get_clip(target["clip_id"])
            require(c and editing.version(c), "native_clip_required", "Duplicate legacy clips first")
            require(editing.version(c) == target["expected_version"], "version_conflict")
            clips.append(c)
        require(len({c["project_id"] for c in clips}) == 1 and len({c["id"] for c in clips}) == len(clips))
        return clips

    def _authorize_job(self, name, actor):
        # Reserved internal actor. authenticate_client can only return known MCP IDs.
        if actor == "desktop_clipmaster":
            require(name in ("render_preview", "render_clip", "run_visual_qc", "verify_subtitle_sync"),
                    "permission_denied")
        else:
            self.service.authorize(name, actor)

    def submit(self, name, args, client_id=None):
        a = dict(args)
        key = a.pop("idempotency_key")
        digest = hashlib.sha256(json.dumps([name, a, client_id] if client_id else [name, a], sort_keys=True).encode()).hexdigest()
        with self.lock, _connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM native_keys WHERE key=?", (key,)).fetchone()
            if prior:
                require(prior["digest"] == digest, "idempotency_conflict")
                return {"job_id": prior["job_id"], "reused": True}
            same = db.execute("""SELECT id FROM jobs WHERE kind=? AND source=?
                AND status IN ('queued','running','paused','interrupted')""", ("mcp:"+name, digest)).fetchone()
            if same:
                db.execute("INSERT INTO native_keys VALUES (?,?,?)", (key, digest, same["id"]))
                return {"job_id": same["id"], "reused": True}
            pid = a.get("project_id")
            now = time.time()
            cp = {"args": a}
            if client_id is not None:
                cp["client_id"] = client_id
            if name in RENDERS:
                pid = self.check_targets(a, db)[0]["project_id"]
            elif name in INSPECT:
                pid = self.render(a["render_id"])["project_id"]
            elif name.startswith("import_"):
                if name == "import_local_video":
                    media.media_file(a["path"], self.service.roots())
                else:
                    require(media.VOD.fullmatch(a["url"]), "unsupported_vod")
                if not pid:
                    pid = uuid4().hex[:12]
                    db.execute("INSERT INTO projects(id,title,source_url,platform,game_hint,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                               (pid, "VANTA MCP", a.get("url", ""), "local", "auto", now, now))
                else:
                    row = db.execute("SELECT video_path FROM projects WHERE id=?", (pid,)).fetchone()
                    require(row and not row[0] and not media.project_dir(pid).exists(), "project_not_empty")
            else:
                row = db.execute("SELECT video_path FROM projects WHERE id=?", (pid,)).fetchone()
                require(row and row[0], "unavailable")
            busy = db.execute("""SELECT kind,checkpoint_json FROM jobs WHERE project_id=?
                AND status IN ('queued','running','paused','interrupted')""", (pid,)).fetchall()
            require(not busy or all(r["kind"].startswith("mcp:") and not r["kind"].startswith("mcp:import")
                    for r in busy) and not name.startswith("import"), "project_busy")
            if name in RENDERS:
                ids = {x["clip_id"] for x in targets(a)}
                for r in busy:
                    if r["kind"][4:] in RENDERS:
                        require(ids.isdisjoint(x["clip_id"] for x in targets(json.loads(r["checkpoint_json"])["args"])),
                                "render_already_queued")
            require(db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0] < 32,
                    "queue_full")
            jid = uuid4().hex[:12]
            db.execute("""INSERT INTO jobs(id,project_id,kind,source,status,stage,checkpoint_json,created_at,updated_at)
                       VALUES (?,?,?,?,'queued','init',?,?,?)""", (jid, pid, "mcp:"+name, digest, json.dumps(cp), now, now))
            db.execute("INSERT INTO native_keys VALUES (?,?,?)", (key, digest, jid))
        self.api._EXECUTOR.submit(self.run, jid)
        return dict(job_id=jid, project_id=pid, reused=False)

    def control(self, action, jid, client_id=None):
        with self.lock:
            j = self.store.get_job(jid)
            require(j and j["kind"].startswith("mcp:"), "desktop_job", "Use desktop controls")
            require(client_id is None or j["checkpoint"].get("client_id") == client_id, "permission_denied")
            s = j["status"]
            if action == "resume_job":
                require(s in ("paused", "interrupted", "failed"), "invalid_state")
                eff_client = client_id if client_id is not None else j["checkpoint"].get("client_id")
                self._authorize_job(j["kind"][4:], eff_client)
                with _connect() as db:
                    require(not db.execute("""SELECT id FROM jobs WHERE project_id=? AND id<>?
                        AND status IN ('queued','running')""", (j["project_id"], jid)).fetchone(), "project_busy")
                self.store.update_job(jid, status="queued", error=None)
                self.api._EXECUTOR.submit(self.run, jid)
            elif action == "pause_job":
                require(s == "queued", "pause_unsupported", "Only queued jobs can pause")
                self.store.update_job(jid, status="paused")
            elif action == "cancel_job":
                require(s in ACTIVE, "invalid_state")
                if s == "running":
                    if j["stage"] == "cancelling":
                        return status(j)
                    require(j["stage"] in CANCELLABLE_RUNNING_STAGES, "cancel_unsupported",
                            "This finalizing stage cannot be safely cancelled")
                    ev = self.cancel_events.get(jid)
                    if ev is not None:
                        ev.set()
                    self.store.update_job(jid, stage="cancelling")
                else:
                    self.store.update_job(jid, status="cancelled")
            else:
                raise Fault("invalid_action")
            return status(self.store.get_job(jid))

    def run(self, jid):
        cancel_event = threading.Event()
        with self.lock:
            j = self.store.get_job(jid)
            if j["status"] != "queued":
                return
            self.cancel_events[jid] = cancel_event
            self.store.update_job(jid, status="running", stage="starting")
        name, pid, cp = j["kind"][4:], j["project_id"], j["checkpoint"]
        a = cp["args"]
        job_client = cp.get("client_id")

        def step(stage, progress):
            with self.lock:
                require(not cancel_event.is_set() and self.store.get_job(jid)["stage"] != "cancelling", "cancelled")
                self._authorize_job(name, job_client)
                self.store.update_job(jid, stage=stage, progress=round(progress, 4), checkpoint=cp)

        try:
            self._authorize_job(name, job_client)
            TOOLS[name][0].model_validate(dict(a, idempotency_key="stored"))
            hw = self.api.get_system_status()
            require(hw.ram_available_gb >= 2, "low_ram")
            if name in RENDERS or name == "analyze_stream":
                require(not hw.gpu.vram_total_mb or hw.gpu.vram_free_mb >= (1400 if name == "analyze_stream" else 512),
                        "low_vram")
            p = self.store.get_project(pid)
            require(p, "not_found")
            media.local(PROFILE_PATH)
            if name in INSPECT:
                step("inspection", .1)
                result = self.inspect(name, a["render_id"])
            elif name in RENDERS:
                clips = self.check_targets(a)
                result = cp.setdefault("result", {"renders": []})
                for i, c in enumerate(clips):
                    if i < len(result["renders"]):
                        continue
                    step("batch" if i+1 < len(clips) else "rendering", i/len(clips))
                    self.export(p, c, a, name == "render_preview", cp, jid, cancel_event=cancel_event)
                step("finalizing", .99)
            elif name == "analyze_stream":
                result = self.analyze(p, step, cancel_event=cancel_event)
            else:
                result = self.ingest(p, a, step, cancel_event=cancel_event)
            cp["result"] = result
            self.store.update_job(jid, status="completed", stage="done", progress=1., checkpoint=cp)
        except JobCancelledError:
            self.store.update_job(jid, status="cancelled", stage="cancelled", error="cancelled")
        except Exception as exc:
            code = exc.code if isinstance(exc, Fault) else "engine_error"
            self.store.update_job(jid, status="cancelled" if code == "cancelled" else "failed",
                                  stage="cancelled" if code == "cancelled" else j.get("stage", "failed"),
                                  error=code)
        finally:
            with self.lock:
                self.cancel_events.pop(jid, None)

    def ingest(self, p, a, step, cancel_event=None):
        pid = p["id"]
        if p["video_path"]:
            return {"project_id": pid}
        folder = media.project_dir(pid)
        if folder.is_dir():
            for entry in folder.iterdir():
                media.local(entry)
        for f in ("source.mp4", "audio_16k.wav", "chat.json"):
            media.local(folder / f)
        source = str(media.media_file(a["path"], self.service.roots())) if "path" in a else a["url"]
        require("path" in a or media.VOD.fullmatch(source), "unsupported_vod")
        step("importing", .01)
        ing = self.api.ingest_source(
            pid, source, progress_cb=lambda v, _: step("importing", v*.98), cancel_event=cancel_event
        )
        media.media_file(ing["video_path"], [folder, *self.service.roots()])
        atomic(folder / "chapters.json", json.dumps(ing.get("chapters", [])).encode())
        self.store.update_project(pid, **media.pick(ing, "title platform video_path audio_path chat_path game_hint"),
                                  duration=ing["media_info"]["duration"])
        return dict(project_id=pid, media=ing["media_info"])

    def analyze(self, p, step, cancel_event=None):
        folder = media.project_dir(p["id"])
        video = media.video(p, self.service.roots())
        audio = media.local(folder / "audio_16k.wav")
        require(audio.is_file(), "missing_audio")
        for f in ("transcript.json", "transcript_chunks", "chat.json"):
            media.local(folder / f)
        if (folder / "transcript_chunks").exists():
            for chunk in (folder / "transcript_chunks").iterdir():
                media.local(chunk)
        cfg = self.api.load_settings()
        step("transcribing", .05)
        tr = self.api.transcribe_audio_chunked(audio, folder, preferred_model=cfg["whisper_model"],
            language=cfg["whisper_language"], use_cuda=cfg["use_cuda"], allow_cpu=cfg.get("whisper_cpu_fallback",True),
            progress_cb=lambda v, _: step("transcribing", .05 + v*.6),
            cancel_event=cancel_event)
        step("analyzing", .7)
        prof = self.api.load_profile()
        events = []
        analysis = self.api.analyze_moments(tr, audio,
            self.api.analyze_chat_heatmap(folder / "chat.json", p["duration"]),
            game_hint=p["game_hint"], chapters=media.load(p, "chapters.json", []),
            llm_cfg=None, free_only=True, video_path=video, event_sink=events,
            min_clip_sec=float(prof.get("target_clip_min_sec", 18)),
            max_clip_sec=float(prof.get("target_clip_max_sec", 50)),
            auto_count=bool(prof.get("auto_clip_count", True)), preference_weights=self.store.get_preference_weights(),
            cancel_event=cancel_event)
        step("saving", .97)
        for filename, rows in (("timeline_events", events), ("heatmap", analysis["heatmap"]),
                               ("analysis_stages", analysis.get("stages", []))):
            atomic(folder / (filename + ".json"), json.dumps(rows).encode())
        self.store.update_project(p["id"], transcript_path=str(folder / "transcript.json"),
                                  moments_json=json.dumps(analysis["moments"]))
        return dict(project_id=p["id"], count=len(analysis["moments"]), engine=analysis["engine_version"])

    def export(self, p, c, a, preview, cp, jid, cancel_event=None):
        clipmaster.preflight(self.service, p, c, preview)
        plan = editing.validate(editing.read_plan(c), p["duration"])
        if preview:
            editing.trim(plan, a["start"], min(a["start"]+a["seconds"], editing.duration(plan["segments"])))
            plan = editing.validate(plan, p["duration"])
        video = media.video(p, self.service.roots())
        opts = editing.render_args(plan, media.load(p, "transcript.json", {}) if plan["add_subtitles"] else {})
        if c["timeline"].get("editor_document"):
            from . import document
            require(c["timeline"].get("base_kind")=="clean","studio_base_required")
            timeline = document.rebase(c,plan,"preview",{},p["duration"]) if preview else c["timeline"]
            opts = document.options(timeline["editor_document"],0.,p["duration"])
        if plan["mix"]["cues"]:
            for key in ("whoosh", "pop", "impact", "riser", "ding"):
                media.local(SFX_DIR / (key+".wav"))
        rid = uuid4().hex[:12]
        folder = self.folder(rid)
        folder.mkdir(parents=True, exist_ok=False)
        out = folder / "clip.mp4"
        try:
            meta = self.api.render_clip(
                video, out_mp4=out, use_nvenc=True, game_hint=p["game_hint"] or "auto",
                cancel_event=cancel_event, **opts
            )
            require(not cancel_event or not cancel_event.is_set(), "cancelled")
            if c["timeline"].get("native_clipmaster"):
                current = self.store.get_clip(c["id"])
                require(current and editing.version(current) == editing.version(c), "version_conflict")
                clipmaster.preflight(self.service, self.store.get_project(p["id"]), current, preview)
            require(out.is_file() and out.stat().st_size, "render_failed")
            caption = folder / ".work_clip" / "captions.ass"
            if caption.is_file():
                shutil.copyfile(caption, folder / "clip.ass")
        except BaseException:
            # Remove unfinished/partial render folder so no corrupted export remains
            shutil.rmtree(folder, ignore_errors=True)
            raise
        meta.pop("export_path", None)
        if c["timeline"].get("native_clipmaster"):
            meta["clipmaster"] = dict(snapshot=c["timeline"]["native_clipmaster"]["snapshot"],
                                      status="needs_review", visual="unknown", audio="unknown")
        meta["planned_duration"] = editing.duration(plan["segments"])
        meta["output_start"] = a.get("start", 0)
        cp["result"]["renders"].append(dict(render_id=rid, clip_id=c["id"], version=editing.version(c)))
        with _connect() as db:
            db.execute("INSERT INTO native_renders VALUES(?,?,?,?,?,?,?)",
                       (rid, p["id"], c["id"], editing.version(c), int(preview), json.dumps(meta), time.time()))
            if not preview:
                db.execute("UPDATE clips SET export_path=? WHERE id=? AND json_extract(timeline_json, '$.native_version')=?",
                           (str(out), c["id"], editing.version(c)))
            db.execute("UPDATE jobs SET checkpoint_json=? WHERE id=?", (json.dumps(cp), jid))

    def inspect(self, name, rid):
        mp4 = self.output(rid)
        ass = media.local(mp4.with_suffix(".ass"))
        if name == "verify_subtitle_sync":
            require(ass.is_file(), "unavailable", "Render with timed captions first")
            result = verify_audio_subtitle_sync(mp4, ass)
            require(result.get("checked") and result.get("cue_count"), "unavailable")
            return result
        m = self.render(rid)["metadata"]
        w, h = ASPECT_DIMENSIONS[m["aspect"]]
        qc = run_visual_qc_v2(mp4, expected_w=w, expected_h=h, planned_dur=m["planned_duration"],
            geometry=m["geometry"], layer_boxes=m["layer_boxes"], subtitle_metrics=m["subtitle_metrics"],
            ass_path=ass if ass.is_file() else None)
        m["qc"] = qc
        if "clipmaster" in m:
            m["clipmaster"].update(technical="pass" if qc["technical_checks"]["ok"] else "fail",
                sampled_visual="pass" if qc["visual_quality"]["ok"] else "fail",
                status="needs_review", semantic="unknown", audio="unknown")
        with _connect() as db:
            db.execute("UPDATE native_renders SET meta=? WHERE id=?", (json.dumps(m), rid))
        return qc

