"""Backend adapter shared by every stdio client. Desktop owns all grants."""
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import secrets
import threading
import time

from pydantic import ValidationError, Field

from . import editing, media, clipmaster
from .bridge import atomic, configs
from .contract import Model, TOOLS, ROLES, Fault, require
from .queue import Queue, status
from ..config import DATA_DIR, APP_VERSION, TEMPLATES_PATH, PROFILE_PATH
from ..core.jobs import _connect
from ..core.secrets import _dpapi_encrypt, _dpapi_decrypt
from ..video.layouts import LAYOUT_BY_ID

POLICY = DATA_DIR / "agents.json"
CLIENT_TOKENS_PATH = DATA_DIR / "client_tokens.dpapi"
KNOWN_CLIENTS = ("codex", "antigravity")


class ClientPolicy(Model):
    enabled: bool = False
    permissions: list[str] = Field(default_factory=lambda: ["Read"], max_length=6)


class Policy(Model):
    enabled: bool = False
    permissions: list[str] = Field(default_factory=lambda: ["Read"], max_length=6)
    clients: dict[str, ClientPolicy] | None = None
    sources: list[str] = Field(default_factory=list, max_length=32)


def _load_or_init_client_tokens(path: Path) -> dict[str, str]:
    """Load or generate per-client 256-bit cryptographic tokens stored under Windows DPAPI."""
    tokens: dict[str, str] = {}
    try:
        if path.is_file():
            raw = _dpapi_decrypt(media.local(path).read_bytes())
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict):
                for cid in KNOWN_CLIENTS:
                    val = data.get(cid)
                    if isinstance(val, str) and len(val) >= 32:
                        tokens[cid] = val
    except Exception as exc:
        # Never overwrite an unreadable vault after moving to another account.
        raise RuntimeError("client_tokens_unreadable") from exc
    if path.exists() and not tokens:
        raise RuntimeError("client_tokens_invalid")
    changed = False
    for cid in KNOWN_CLIENTS:
        if cid not in tokens:
            tokens[cid] = secrets.token_hex(32)
            changed = True
    if changed:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic(path, _dpapi_encrypt(json.dumps(tokens).encode("utf-8")))
        except Exception:
            pass
    return tokens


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
        self.client_tokens = _load_or_init_client_tokens(CLIENT_TOKENS_PATH)
        self.queue = Queue(self)
        from ..ai.clipmaster import Runs
        self.clipmaster_runs = Runs(self)
        with _connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS clipmaster_edits (
                key TEXT PRIMARY KEY, digest TEXT, result TEXT, clip_id TEXT, previous TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS native_history (ts REAL, session TEXT, tool TEXT, outcome TEXT)")

    def _effective_clients(self) -> dict[str, ClientPolicy]:
        if self.policy.clients is not None:
            out = {}
            for cid in KNOWN_CLIENTS:
                out[cid] = self.policy.clients.get(cid, ClientPolicy())
            return out
        # Legacy single-policy compatibility when clients map has not been customized yet.
        return {
            cid: ClientPolicy(enabled=self.policy.enabled, permissions=list(self.policy.permissions))
            for cid in KNOWN_CLIENTS
        }

    def authenticate_client(self, msg: dict) -> str | None:
        """Identify local client strictly by cryptographic per-client token.
        Never trusts plain client names supplied by the caller.
        """
        token = msg.get("client_token")
        if not isinstance(token, str) or not token:
            return None
        for cid, expected in self.client_tokens.items():
            if hmac.compare_digest(token, expected):
                return cid
        return "invalid"

    def rotate_client_token(self, client_id: str) -> str:
        require(client_id in KNOWN_CLIENTS, "invalid_client")
        with self.guard:
            self.client_tokens[client_id] = secrets.token_hex(32)
            atomic(CLIENT_TOKENS_PATH, _dpapi_encrypt(json.dumps(self.client_tokens).encode("utf-8")))
            return self.client_tokens[client_id]

    def roots(self):
        return [Path(p) for p in self.policy.sources]

    def configure(self, policy):
        require(set(policy.permissions) <= set(ROLES))
        if policy.clients is not None:
            require(set(policy.clients.keys()) <= set(KNOWN_CLIENTS), "invalid_client")
            for cp in policy.clients.values():
                require(set(cp.permissions) <= set(ROLES))
        for value in policy.sources:
            p = media.local(value)
            require(p != Path(p.anchor) and (p.is_dir() or p.is_file() and p.suffix.lower() in media.VIDEO))
        with self.guard:
            atomic(POLICY, policy.model_dump_json().encode())
            self.policy = policy

    def allowed(self, name, client_id: str | None = None):
        role = TOOLS[name][1]
        if not self.policy.enabled:
            return False
        if client_id == "invalid":
            return False
        if self.policy.clients is not None:
            # When per-client permissions are configured, a verified client token is mandatory.
            if client_id not in KNOWN_CLIENTS:
                return False
            cp = self.policy.clients.get(client_id)
            if not cp or not cp.enabled:
                return False
            grants = cp.permissions
        else:
            grants = self.policy.permissions
        return ("Read" in grants and role in grants
                and (name not in ("batch_render", "render_clip") or "Render" in grants)
                and (name != "save_template" or "Edit" in grants))

    def authorize(self, name, client_id: str | None = None):
        if client_id == "invalid" or (self.policy.clients is not None and client_id not in KNOWN_CLIENTS):
            require(False, "client_auth_required", "Configure local client token in VANTA MCP settings")
        require(self.allowed(name, client_id), "permission_denied", "Change permissions locally in VANTA settings")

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

    def capabilities(self, client_id: str | None = None):
        return {n: role for n, (_, role, _) in TOOLS.items() if self.allowed(n, client_id)}

    def panel(self):
        pol = self.policy.model_dump()
        eff_clients = {cid: cp.model_dump() for cid, cp in self._effective_clients().items()}
        pol["clients"] = eff_clients
        per_client_avail = {cid: list(self.capabilities(cid)) for cid in KNOWN_CLIENTS}
        union_avail = sorted({t for tools in per_client_avail.values() for t in tools})
        return dict(policy=pol, version=APP_VERSION, sessions=self.session_list(),
                    tools={n: v[1] for n, v in TOOLS.items()}, available=union_avail,
                    client_available=per_client_avail,
                    history=self.history(dict(limit=16, offset=0))["items"],
                    configs=configs(self.client_tokens),
                    jobs=[status(j) for j in self.store.list_jobs()[:12]])

    def handle(self, msg):
        sid = msg["session"]
        client_id = self.authenticate_client(msg)
        label = (f"{client_id}:" if client_id in KNOWN_CLIENTS else "") + hashlib.sha256(sid.encode()).hexdigest()[:10]
        with self.guard:
            if msg["op"] == "close":
                self.sessions.pop(sid, None)
                return {}
            self.sessions[sid] = dict(
                id=label,
                client=client_id if client_id in KNOWN_CLIENTS else "unauthenticated",
                protocol=msg.get("protocol"),
                last=time.time(),
            )
        if msg["op"] == "session":
            return {"tools": list(self.capabilities(client_id)),
                    "client": client_id if client_id in KNOWN_CLIENTS else "unauthenticated"}
        name = msg["name"]
        if name not in TOOLS:
            return {"error": {"code": "unknown_tool"}}
        outcome = "ok"
        try:
            self.authorize(name, client_id)
            a = TOOLS[name][0].model_validate(msg["args"]).model_dump()
            data = self.dispatch(name, a, client_id=client_id)
            self.authorize(name, client_id)
            images = data.pop("_images", [])
            # Restore only verified store content after the generic 2048-character media scrub.
            trusted = data.pop("_trusted_skill", None) if name == "list_capabilities" else None
            result = {"data": clean(data)}
            if trusted:
                result["data"]["clipmaster"]["skill"] = trusted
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

    def dispatch(self, name, a, client_id: str | None = None):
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
                        worker_limit=1, backend="online",
                        client=client_id if client_id in KNOWN_CLIENTS else "unauthenticated")
        if name == "list_capabilities":
            if a.get("clipmaster") is not None:
                cm = clipmaster.read(self, a["clipmaster"])
                if not any(a["clipmaster"].values()):
                    cm = {"skill": cm}
                return dict(clipmaster=cm, _trusted_skill=cm.pop("skill", None), tools=self.capabilities(client_id))
            return dict(tools=self.capabilities(client_id), layouts=list(LAYOUT_BY_ID), aspects=list(api.EXPORT_FORMATS),
                        max_clip_seconds=300, max_frames=9, schema_version=1,
                        client=client_id if client_id in KNOWN_CLIENTS else "unauthenticated")
        if name == "apply_director_plan" and a.get("clipmaster"):
            return clipmaster.apply(self, a, client_id or "legacy", lambda: self.authorize(name, client_id))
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
            job = self.store.get_job(a["job_id"])
            require(job and job["kind"].startswith("mcp:"), "desktop_job", "Use desktop controls")
            require(job["checkpoint"].get("client_id") == client_id, "permission_denied")
            return self.queue.control(name, a["job_id"], client_id=client_id)
        if "idempotency_key" in a:
            return self.queue.submit(name, a, client_id=client_id)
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
            lock_idx = hashlib.sha256(pid.encode("utf-8")).digest()[0] % len(self.locks)
            with self.locks[lock_idx]:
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

