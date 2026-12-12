"""Backend adapter shared by every stdio client. Desktop owns all grants."""
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time

from pydantic import ValidationError, Field

from . import editing, media
from .bridge import atomic, configs
from .contract import Model, TOOLS, ROLES, Fault, require
from .queue import Queue, status
from ..config import DATA_DIR, APP_VERSION, TEMPLATES_PATH, PROFILE_PATH
from ..core.jobs import _connect
from ..video.layouts import LAYOUT_BY_ID

POLICY = DATA_DIR / "agents.json"


class Policy(Model):
    enabled: bool = False
    permissions: list[str] = Field(default_factory=lambda: ["Read"], max_length=6)
    sources: list[str] = Field(default_factory=list, max_length=32)


def clean(data):
    """Never echo generic exception text, private paths or configured credentials."""
    if isinstance(data, dict):
        return {k: clean(v) for k, v in data.items()
                if not re.search(r"password|secret|api.?key|token|_path$|^path$|authorization", k, re.I)}
    if isinstance(data, (tuple, list)):
        return [clean(v) for v in data]
    if isinstance(data, float) and not math.isfinite(data):
        return None
    if isinstance(data, str):
        return re.sub(r"(?i)(?:AIza[\w-]{25,}|sk-[\w-]{16,}|(?:bearer|password|token|api[_-]?key)[\s:=]+\S+)",
                      "[redacted]", data[:2048])
    return data


class Service:
    def __init__(self, api):
        self.api = api
        self.store = api.store
        self.sessions = {}
        self.guard = threading.RLock()
        self.locks = [threading.RLock() for _ in range(64)]
        self.policy = Policy()
        try:
            self.policy = Policy.model_validate_json(media.local(POLICY).read_bytes())
        except (ValueError, Fault, OSError):
            pass
        self.queue = Queue(self)
        with _connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS native_history (ts REAL, session TEXT, tool TEXT, outcome TEXT)")

    def roots(self):
        return [Path(p) for p in self.policy.sources]

    def configure(self, policy):
        require(set(policy.permissions) <= set(ROLES))
        for value in policy.sources:
            p = media.local(value)
            require(p != Path(p.anchor) and (p.is_dir() or p.is_file() and p.suffix.lower() in media.VIDEO))
        with self.guard:
            atomic(POLICY, policy.model_dump_json().encode())
            self.policy = policy

    def allowed(self, name):
        role = TOOLS[name][1]
        grants = self.policy.permissions
        return (self.policy.enabled and "Read" in grants and role in grants
                and (name not in ("batch_render", "render_clip") or "Render" in grants)
                and (name != "save_template" or "Edit" in grants))

    def authorize(self, name):
        require(self.allowed(name), "permission_denied", "Change permissions locally in VANTA settings")

    def history(self, a):
        with _connect() as db:
            rows = db.execute("SELECT * FROM native_history ORDER BY rowid DESC LIMIT ? OFFSET ?",
                              (a["limit"], a["offset"])).fetchall()
            return dict(items=[dict(r) for r in rows], offset=a["offset"],
                        total=db.execute("SELECT count(*) FROM native_history").fetchone()[0])

    def session_list(self):
        with self.guard:
            self.sessions = {k: v for k, v in self.sessions.items() if time.time()-v["last"] < 65}
            return list(self.sessions.values())

    def capabilities(self):
        return {n: role for n, (_, role, _) in TOOLS.items() if self.allowed(n)}

    def panel(self):
        return dict(policy=self.policy.model_dump(), version=APP_VERSION, sessions=self.session_list(),
                    tools={n: v[1] for n, v in TOOLS.items()}, available=list(self.capabilities()),
                    history=self.history(dict(limit=16, offset=0))["items"], configs=configs(),
                    jobs=[status(j) for j in self.store.list_jobs()[:12]])

    def handle(self, msg):
        sid = msg["session"]
        label = hashlib.sha256(sid.encode()).hexdigest()[:10]
        with self.guard:
            if msg["op"] == "close":
                self.sessions.pop(sid, None)
                return {}
            self.sessions[sid] = dict(id=label, protocol=msg.get("protocol"), last=time.time())
        if msg["op"] == "session":
            return {"tools": list(self.capabilities())}
        name = msg["name"]
        if name not in TOOLS:
            return {"error": {"code": "unknown_tool"}}
        outcome = "ok"
        try:
            self.authorize(name)
            a = TOOLS[name][0].model_validate(msg["args"]).model_dump()
            data = self.dispatch(name, a)
            self.authorize(name)
            images = data.pop("_images", [])
            result = {"data": clean(data)}
            require(len(json.dumps(result, ensure_ascii=False).encode()) <= 450000, "result_too_large",
                    "Reduce page size or narrow time range")
            if images:
                result["_images"] = images
            return result
        except Fault as exc:
            outcome = exc.code
            return {"error": {"code": exc.code, "hint": exc.hint}}
        except (ValidationError, IndexError, ValueError, KeyError):
            outcome = "invalid_parameters"
            return {"error": {"code": outcome, "hint": "Check schema, indices and current version"}}
        except Exception:
            outcome = "operation_failed"
            return {"error": {"code": outcome, "hint": "Check media availability and backend dependencies"}}
        finally:
            with _connect() as db:
                db.execute("INSERT INTO native_history VALUES(?,?,?,?)", (time.time(), label, name, outcome))
                db.execute("DELETE FROM native_history WHERE rowid <= (SELECT max(rowid)-2000 FROM native_history)")

    def dispatch(self, name, a):
        api = self.api
        if name in ("list_templates", "apply_template", "save_template"):
            path = media.local(TEMPLATES_PATH)
            if path.exists():
                contents = json.loads(path.read_text(encoding="utf-8"))
                require(isinstance(contents, list) and contents, "template_store_unavailable")
        if name in ("get_streamer_profile", "list_motion_presets"):
            media.local(PROFILE_PATH)
        if name in ("get_app_status", "get_server_info"):
            return dict(version=APP_VERSION, transport="stdio", sessions=self.session_list(), free_only=True,
                        worker_limit=1, backend="online")
        if name == "list_capabilities":
            return dict(tools=self.capabilities(), layouts=list(LAYOUT_BY_ID), aspects=list(api.EXPORT_FORMATS),
                        max_clip_seconds=300, max_frames=9, schema_version=1)
        if name == "get_resource_usage":
            return api.get_system_status().to_dict()
        if name == "get_operation_history":
            return self.history(a)
        if name == "list_projects":
            return media.page([media.project_summary(p) for p in self.store.list_projects()], a)
        if name == "create_project":
            return media.project_summary(self.store.create_project(a["title"]))
        if name == "list_jobs":
            with _connect() as db:
                rows = db.execute("SELECT id FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                                  (a["limit"], a["offset"])).fetchall()
                total = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            return dict(total=total, offset=a["offset"], items=[status(self.store.get_job(r[0])) for r in rows])
        if "job_id" in a:
            if name.startswith("get_"):
                j = self.store.get_job(a["job_id"])
                require(j, "not_found")
                return status(j, name == "get_job_result")
            return self.queue.control(name, a["job_id"])
        if "idempotency_key" in a:
            return self.queue.submit(name, a)
        if name == "compare_renders":
            return {"items": [self.queue.render(rid) for rid in a["render_ids"]]}
        if "render_id" in a:
            rid = a["render_id"]
            if name == "inspect_render":
                return media.frames(self.queue.output(rid), a["times"])
            if name == "get_export_path":
                require(not self.queue.render(rid)["preview"], "preview_only")
                return {"export": str(self.queue.output(rid))}
            return self.queue.render(rid)
        if name == "list_caption_styles":
            return {"items": api.list_subtitle_presets()}
        if name == "list_banner_presets":
            return {"items": api.list_banner_presets(), "animations": editing.ANIMATIONS}
        if name == "list_motion_presets":
            return dict(stickers=api.STICKER_CATALOG, effects=api.MOTION_EFFECTS, saved=list(editing.saved_assets()))
        if name == "get_streamer_profile":
            return editing.profile()
        if name == "list_templates":
            return media.page([media.pick(t, "id name layout aspect subtitle_preset") for t in api.list_templates()], a)
        pid = a.get("project_id")
        if "clip_id" in a:
            clip = self.store.get_clip(a["clip_id"])
            require(clip, "not_found")
            pid = clip["project_id"]
        p = self.store.get_project(pid)
        require(p, "not_found")
        if name in ("get_project", "get_project_assets", "get_project_state"):
            with _connect() as db:
                renders = db.execute("""SELECT id AS render_id,clip_id,version,preview,created FROM native_renders
                    WHERE project_id=? ORDER BY created DESC LIMIT ? OFFSET ?""", (pid, a["limit"], a["offset"]))
                assets = [dict(row) for row in renders]
            return dict(**media.project_summary(p),
                        renders=assets,
                        clips=media.page([editing.summary(c) for c in self.store.list_clips(pid)], a))
        if "clip_id" in a or name == "create_clip":
            with self.locks[int(pid, 16) % len(self.locks)]:
                c = self.store.get_clip(a["clip_id"]) if "clip_id" in a else None
                require(name == "create_clip" or c and c["project_id"] == pid, "not_found")
                result = editing.operate(self.store, p, c, name, a, lambda: media.load(p, "transcript.json", {}))
            if name == "preview_clip":
                with _connect() as db:
                    row = db.execute("""SELECT id FROM native_renders WHERE clip_id=? AND version=?
                        ORDER BY created DESC LIMIT 1""", (c["id"], result["version"])).fetchone()
                if row:
                    result["render_id"] = row[0]
                    result["view"] = "render"
                    length = self.queue.render(row[0])["metadata"]["planned_duration"]
                    result.update(media.frames(self.queue.output(row[0]), [length*t for t in (.1,.5,.9)], True))
                else:
                    result["view"] = "source_storyboard"
                    segs = result["plan"]["segments"]
                    result.update(media.frames(media.video(p, self.roots()),
                        [(s["start"]+s["end"])/2 for s in segs[:9]], True))
            return result
        if name in ("inspect_frames", "get_contact_sheet", "get_media_info"):
            path = media.video(p, self.roots())
            if name == "get_media_info":
                return media.probe_media(path)
            return media.frames(path, a["times"], name == "get_contact_sheet")
        return media.evidence(p, name, a)

