"""Persistent SQLite job queue, project store, and crash-recovery checkpoints."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..config import DB_PATH, ensure_dirs

_DB_LOCK = threading.Lock()
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class JobCancelledError(RuntimeError):
    """Raised when an active job is cooperatively or forcefully cancelled."""


def check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelledError("cancelled")


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate a child process and its Windows process tree cleanly."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
                timeout=10,
            )
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=3)
        except Exception:
            pass


def run_cancellable_subprocess(
    cmd: list[str],
    cancel_event: threading.Event | None = None,
    cwd: str | None = None,
    capture_stderr: bool = True,
    text: bool = True,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Run a subprocess while polling cancel_event so FFmpeg/yt-dlp can be cancelled cleanly."""
    check_cancelled(cancel_event)
    from .resources import limits
    threads = limits()[2]
    flags = _NO_WINDOW
    if cmd[0] == "ffmpeg":
        cmd = [cmd[0], "-filter_threads", str(threads), "-filter_complex_threads", str(threads), *cmd[1:]]
        if threads <= 2:
            flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture_stderr else subprocess.DEVNULL,
        text=text,
        creationflags=flags,
    )
    stderr_chunks: list[str | bytes] = []

    def _drain_stderr():
        if proc.stderr is None:
            return
        try:
            while data := proc.stderr.read(8192):
                stderr_chunks[:] = [data]
        except Exception:
            pass

    drain = threading.Thread(target=_drain_stderr, daemon=True)
    drain.start()
    start_t = time.monotonic()
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                kill_process_tree(proc)
                drain.join(timeout=2)
                raise JobCancelledError("cancelled")
            if timeout is not None and (time.monotonic() - start_t) > timeout:
                kill_process_tree(proc)
                drain.join(timeout=2)
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(0.1)
    except BaseException:
        if proc.poll() is None:
            kill_process_tree(proc)
        drain.join(timeout=2)
        raise
    drain.join(timeout=2)
    err_out = ("".join(stderr_chunks) if text else b"".join(stderr_chunks)) if stderr_chunks else ("" if text else b"")
    return subprocess.CompletedProcess(cmd, proc.returncode, "", err_out)


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


class JobStore:
    """Thread-safe SQLite store for jobs, projects, clips, and stream monitors."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._init_schema()

    def _init_schema(self) -> None:
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source_url TEXT,
                    platform TEXT,
                    video_path TEXT,
                    audio_path TEXT,
                    chat_path TEXT,
                    duration REAL DEFAULT 0,
                    game_hint TEXT DEFAULT 'auto',
                    transcript_path TEXT,
                    moments_json TEXT DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    project_id TEXT,
                    kind TEXT NOT NULL,
                    source TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress REAL DEFAULT 0.0,
                    message TEXT DEFAULT '',
                    checkpoint_json TEXT DEFAULT '{}',
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    score REAL DEFAULT 0.0,
                    reasons_json TEXT DEFAULT '[]',
                    aspect TEXT DEFAULT '9:16',
                    layout TEXT DEFAULT 'split',
                    timeline_json TEXT DEFAULT '{}',
                    export_path TEXT,
                    thumbnail_path TEXT,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS studio_drafts (
                    clip_id TEXT REFERENCES clips(id) ON DELETE CASCADE,
                    session TEXT, revision INTEGER, sequence INTEGER, body TEXT, updated REAL,
                    PRIMARY KEY(clip_id,session)
                );
                CREATE TABLE IF NOT EXISTS project_archive (
                    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                    archived_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS file_operations (
                    id TEXT PRIMARY KEY, phase TEXT NOT NULL, manifest TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_metrics (
                    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, data TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monitors (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    auto_process INTEGER DEFAULT 1,
                    last_stream_id TEXT,
                    last_checked REAL DEFAULT 0,
                    status TEXT DEFAULT 'idle'
                );

                CREATE TABLE IF NOT EXISTS agent_messages (
                    id TEXT PRIMARY KEY,
                    project_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    trace_json TEXT DEFAULT '[]',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS processed_streams (
                    stream_id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT DEFAULT '',
                    processed_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clip_feedback (
                    id TEXT PRIMARY KEY,
                    clip_id TEXT NOT NULL,
                    project_id TEXT,
                    rating INTEGER NOT NULL,
                    features_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                """
            )

    def create_project(self, title: str, source_url: str = "", platform: str = "local", game_hint: str = "auto") -> dict[str, Any]:
        pid = uuid.uuid4().hex[:12]
        now = time.time()
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO projects (id, title, source_url, platform, game_hint, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (pid, title, source_url, platform, game_hint, now, now),
            )
        return self.get_project(pid)  # type: ignore[return-value]

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_project(project_id)
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [project_id]
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with _DB_LOCK, _connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["moments"] = json.loads(d.pop("moments_json", "[]") or "[]")
            return d

    def list_projects(self) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["moments"] = json.loads(d.pop("moments_json", "[]") or "[]")
                out.append(d)
            return out

    def create_job(self, kind: str, source: str, project_id: str | None = None, checkpoint: dict | None = None) -> dict[str, Any]:
        jid = uuid.uuid4().hex[:12]
        now = time.time()
        with _DB_LOCK, _connect(self.db_path) as conn:
            if kind == "clipmaster_auto":
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("""SELECT 1 FROM jobs WHERE project_id=? AND status IN
                        ('queued','running','paused','interrupted','cancelling')""",(project_id,)).fetchone():
                    raise ValueError("project_busy")
            conn.execute(
                """INSERT INTO jobs (id, project_id, kind, source, status, stage, progress, checkpoint_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'queued', 'init', 0.0, ?, ?, ?)""",
                (jid, project_id, kind, source, json.dumps(checkpoint or {}), now, now),
            )
        return self.get_job(jid)  # type: ignore[return-value]

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        if "stage" in fields:
            from .resources import stage
            stage(fields["stage"])
        if "checkpoint" in fields:
            fields["checkpoint_json"] = json.dumps(fields.pop("checkpoint"))
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with _DB_LOCK, _connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["checkpoint"] = json.loads(d.pop("checkpoint_json", "{}") or "{}")
            return d

    def list_jobs(self) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["checkpoint"] = json.loads(d.pop("checkpoint_json", "{}") or "{}")
                out.append(d)
            return out

    def list_recoverable_jobs(self) -> list[dict[str, Any]]:
        """Find jobs that were running or queued when the app previously exited/crashed."""
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status IN ('running', 'queued', 'interrupted') ORDER BY created_at ASC"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["checkpoint"] = json.loads(d.pop("checkpoint_json", "{}") or "{}")
                out.append(d)
            return out

    def mark_interrupted_on_startup(self) -> list[dict[str, Any]]:
        """Mark stale 'running' jobs from a crashed session as 'interrupted' so they can resume."""
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute("UPDATE jobs SET status = 'interrupted', updated_at = ? WHERE status = 'running'", (time.time(),))
        return self.list_recoverable_jobs()

    def save_clip(self, project_id: str, title: str, start_time: float, end_time: float, score: float = 0.0,
                  reasons: list[str] | None = None, aspect: str = "9:16", layout: str = "split",
                  description: str = "", timeline: dict | None = None, export_path: str | None = None,
                  thumbnail_path: str | None = None, clip_id: str | None = None,
                  expected_version: int | None = None, edit_receipt=None, draft=None) -> dict[str, Any]:
        cid = clip_id or uuid.uuid4().hex[:12]
        now = time.time()
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT timeline_json FROM clips WHERE id=?", (cid,)).fetchone()
            if edit_receipt:
                if bool(row) != bool(clip_id):
                    raise ValueError("Clip identity conflict")
                key, fingerprint, result = edit_receipt
                receipt = json.dumps(dict(result, clip_id=cid))
                conn.execute("INSERT INTO clipmaster_edits VALUES(?,?,?,?,?)",
                             (key, fingerprint, receipt, cid, row[0] if row else None))
            current = json.loads(row[0]).get("native_version") if row else None
            if draft:
                if not row:
                    raise ValueError("Нарезка уже удалена")
                session, sequence = draft
                conn.execute("DELETE FROM studio_drafts WHERE clip_id=? AND session=? AND sequence<=?",
                             (cid,session,sequence))
                conn.execute("UPDATE studio_drafts SET revision=? WHERE clip_id=? AND session=? AND revision=?",
                             ((expected_version or 0)+1,cid,session,expected_version or 0))
            if current != expected_version or (row and not clip_id):
                raise ValueError("Clip revision conflict")
            conn.execute(
                """INSERT INTO clips
                   (id, project_id, title, description, start_time, end_time, score, reasons_json,
                    aspect, layout, timeline_json, export_path, thumbnail_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET title=excluded.title,description=excluded.description,
                   start_time=excluded.start_time,end_time=excluded.end_time,score=excluded.score,
                   reasons_json=excluded.reasons_json,aspect=excluded.aspect,layout=excluded.layout,
                   timeline_json=excluded.timeline_json,export_path=excluded.export_path,
                   thumbnail_path=excluded.thumbnail_path""",
                (
                    cid, project_id, title, description, start_time, end_time, score,
                    json.dumps(reasons or [], ensure_ascii=False), aspect, layout,
                    json.dumps(timeline or {}, ensure_ascii=False), export_path, thumbnail_path, now,
                ),
            )
        return self.get_clip(cid)  # type: ignore[return-value]

    def get_clip(self, clip_id: str) -> dict[str, Any] | None:
        with _DB_LOCK, _connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["reasons"] = json.loads(d.pop("reasons_json", "[]") or "[]")
            d["timeline"] = json.loads(d.pop("timeline_json", "{}") or "{}")
            return d

    def list_clips(self, project_id: str) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM clips WHERE project_id = ? ORDER BY created_at DESC", (project_id,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["reasons"] = json.loads(d.pop("reasons_json", "[]") or "[]")
                d["timeline"] = json.loads(d.pop("timeline_json", "{}") or "{}")
                out.append(d)
            return out

    def list_all_clips(self, limit: int = 120) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute(
                """SELECT c.*, p.title AS project_title, p.game_hint AS project_game
                   FROM clips c LEFT JOIN projects p ON p.id = c.project_id
                   ORDER BY c.created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["reasons"] = json.loads(d.pop("reasons_json", "[]") or "[]")
                d["timeline"] = json.loads(d.pop("timeline_json", "{}") or "{}")
                out.append(d)
            return out

    def delete_clip(self, clip_id: str) -> bool:
        with _DB_LOCK, _connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
            return cur.rowcount > 0

    def is_stream_processed(self, stream_id: str) -> bool:
        if not stream_id:
            return False
        with _DB_LOCK, _connect(self.db_path) as conn:
            row = conn.execute("SELECT 1 FROM processed_streams WHERE stream_id = ?", (stream_id,)).fetchone()
            return row is not None

    def mark_stream_processed(self, stream_id: str, platform: str, channel: str, url: str, title: str = "") -> None:
        if not stream_id:
            return
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO processed_streams (stream_id, platform, channel, url, title, processed_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (stream_id, platform, channel, url, title, time.time()),
            )

    def list_processed_streams(self, limit: int = 50) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM processed_streams ORDER BY processed_at DESC LIMIT ?", (limit,)
                ).fetchall()
            ]

    def save_clip_feedback(
        self,
        clip_id: str,
        rating: int,
        project_id: str | None = None,
        features: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Upsert a legacy vote or a versioned rating in the same local history."""
        r_val = int(rating) if isinstance((features or {}).get("v2"), dict) else (1 if int(rating) >= 0 else -1)
        fid = f"fb_{clip_id}"
        now = time.time()
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO clip_feedback (id, clip_id, project_id, rating, features_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (fid, clip_id, project_id or "", r_val, json.dumps(features or {}, ensure_ascii=False), now),
            )
        return {"id": fid, "clip_id": clip_id, "rating": r_val, "features": features or {}, "created_at": now}

    def list_clip_feedback(self, limit: int = 200) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM clip_feedback ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["features"] = json.loads(d.pop("features_json", "{}") or "{}")
                out.append(d)
            return out

    def reset_clip_feedback(self):
        with _DB_LOCK, _connect(self.db_path) as conn:
            return conn.execute("DELETE FROM clip_feedback").rowcount

    def get_preference_weights(self) -> dict[str, float]:
        """Compute normalized streamer preference weights from Like/Dislike history."""
        rows = self.list_clip_feedback(limit=200)
        if sum("v2" not in row["features"] for row in rows) < 2:
            return {}
        sums: dict[str, float] = {}
        counts: dict[str, int] = {}
        for row in rows:
            sign = 1.0 if int(row.get("rating", 1)) > 0 else -1.0
            feats = row.get("features") or {}
            if "v2" in feats:
                continue
            for k, v in feats.items():
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                sums[k] = sums.get(k, 0.0) + sign * fv
                counts[k] = counts.get(k, 0) + 1
        return {k: round(max(-1.0, min(1.0, sums[k] / max(1, counts[k]))), 4) for k in sums}

    def add_monitor(self, platform: str, channel: str, auto_process: bool = True) -> dict[str, Any]:
        mid = uuid.uuid4().hex[:10]
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO monitors (id, platform, channel, enabled, auto_process) VALUES (?, ?, ?, 1, ?)",
                (mid, platform, channel.strip(), 1 if auto_process else 0),
            )
        return {"id": mid, "platform": platform, "channel": channel.strip(), "enabled": 1, "auto_process": int(auto_process)}

    def list_monitors(self) -> list[dict[str, Any]]:
        with _DB_LOCK, _connect(self.db_path) as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM monitors ORDER BY channel ASC").fetchall()]

    def update_monitor(self, monitor_id: str, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [monitor_id]
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(f"UPDATE monitors SET {cols} WHERE id = ?", vals)

    def delete_monitor(self, monitor_id: str) -> None:
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute("DELETE FROM monitors WHERE id = ?", (monitor_id,))

    def add_agent_message(self, project_id: str | None, role: str, content: str, trace: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        mid = uuid.uuid4().hex[:12]
        now = time.time()
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO agent_messages (id, project_id, role, content, trace_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (mid, project_id or "global", role, content, json.dumps(trace or [], ensure_ascii=False), now),
            )
        return {"id": mid, "project_id": project_id or "global", "role": role, "content": content, "trace": trace or [], "created_at": now}

    def list_agent_messages(self, project_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        pid = project_id or "global"
        with _DB_LOCK, _connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM agent_messages WHERE project_id = ? ORDER BY created_at ASC LIMIT ?",
                (pid, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["trace"] = json.loads(d.pop("trace_json", "[]") or "[]")
                out.append(d)
            return out

    def clear_agent_messages(self, project_id: str | None = None) -> None:
        pid = project_id or "global"
        with _DB_LOCK, _connect(self.db_path) as conn:
            conn.execute("DELETE FROM agent_messages WHERE project_id = ?", (pid,))
