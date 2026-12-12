"""Independent QA acceptance test suite for VANTA Clips 1.2 Native MCP.

Covers:
- A02: All 78 tool schemas + positive & negative dispatch coverage
- A03: Output-time track remapping (words, banners, SFX, reorder, split, remove, version conflict)
- A04: Default-off policy, role matrix, revocation after tools/list, isolated data dir
- Section 6: Unified Editing Plan across Studio UI, Gemini AI Director, and MCP
- A13: Concurrent version conflicts, stale render protection, SQLite integrity_check
- A14: Job idempotency, pause/resume/cancel semantics & honest unsupported errors
- A15: Gateway Host/Origin/Cookie/HMAC/nonce/ticket/settings-header security & secret redaction
- A16: Path traversal, prefix-sibling, UNC, ADS, reserved names, fake container, hardlink, junction
"""

from __future__ import annotations

import concurrent.futures
import json
import math
import os
import secrets
import sqlite3
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from vanta_backend.native import bridge, editing, media
from vanta_backend.native.contract import ROLES, TOOLS, Crop, Fault, Plan
from vanta_backend.native.gateway import Gateway
from vanta_backend.native.service import Policy, Service, clean


# ---------------------------------------------------------------------------
# Helpers & isolated test harness
# ---------------------------------------------------------------------------

def _make_tiny_mp4(path: Path, duration: float = 4.0) -> Path:
    """Create a real 4-second MP4 with video + sine audio using FFmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=duration={duration}:size=640x360:rate=25",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return path


def _setup_isolated_service(tmp_path: Path, monkeypatch):
    """Redirect DATA_DIR / JobStore / native paths to tmp_path without touching user data."""
    from vanta_backend import config
    from vanta_backend.api import server as api_server
    from vanta_backend.core import branding, jobs
    from vanta_backend.native import queue as native_queue
    from vanta_backend.native import service as native_service

    data_dir = (tmp_path / "VANTA QA Тест").resolve()
    projects_dir = data_dir / "projects"
    exports_dir = data_dir / "exports"
    assets_dir = data_dir / "assets"
    sfx_dir = data_dir / "sfx"
    cache_dir = data_dir / "cache"
    logs_dir = data_dir / "logs"
    for d in (data_dir, projects_dir, exports_dir, assets_dir, sfx_dir, cache_dir, logs_dir):
        d.mkdir(parents=True, exist_ok=True)

    db_path = data_dir / "vanta.db"
    profile_path = data_dir / "streamer_profile.json"
    templates_path = data_dir / "user_templates.json"
    policy_path = data_dir / "agents.json"

    # Patch module-level path bindings across config, branding, jobs, media, editing, service, queue, server
    for mod in (config, media, editing, native_service, native_queue, api_server, branding):
        for attr, val in (
            ("DATA_DIR", data_dir),
            ("PROJECTS_DIR", projects_dir),
            ("EXPORTS_DIR", exports_dir),
            ("ASSETS_DIR", assets_dir),
            ("SFX_DIR", sfx_dir),
            ("CACHE_DIR", cache_dir),
            ("LOGS_DIR", logs_dir),
            ("DB_PATH", db_path),
            ("PROFILE_PATH", profile_path),
            ("TEMPLATES_PATH", templates_path),
        ):
            if hasattr(mod, attr):
                monkeypatch.setattr(mod, attr, val)

    monkeypatch.setattr(jobs, "DB_PATH", db_path)
    monkeypatch.setattr(native_service, "POLICY", policy_path)
    monkeypatch.setattr(native_service, "CLIENT_TOKENS_PATH", data_dir / "client_tokens.dpapi")
    monkeypatch.setattr(bridge, "DESCRIPTOR", data_dir / "runtime.dpapi")

    # Save a clean test profile with handles
    branding.save_profile({
        "twitch_nick": "vanta_qa_twitch",
        "tiktok_nick": "vanta_qa_tiktok",
        "telegram_channel": "vanta_qa_tg",
        "youtube_channel": "vanta_qa_yt",
    })
    # Ensure default templates file exists
    branding.list_templates()

    # Patch _connect default db_path in jobs, service, queue
    orig_connect = jobs._connect
    def _patched_connect(p=None):
        return orig_connect(p or db_path)
    monkeypatch.setattr(jobs, "_connect", _patched_connect)
    monkeypatch.setattr(native_service, "_connect", _patched_connect)
    monkeypatch.setattr(native_queue, "_connect", _patched_connect)

    store = jobs.JobStore(db_path)
    monkeypatch.setattr(api_server, "store", store)

    svc = Service(api_server)
    return svc, store, api_server, data_dir


def _call(svc: Service, name: str, args: dict | None = None, sid: str = "sess_qa_1"):
    return svc.handle({"op": "tool", "session": sid, "protocol": "2025-03-26", "name": name, "args": args or {}})


# ---------------------------------------------------------------------------
# A02: Schema validation & boundaries
# ---------------------------------------------------------------------------

def test_a02_tool_registry_count_and_strict_schemas():
    assert len(TOOLS) == 78

    for name, (model, role, desc) in TOOLS.items():
        assert role in ROLES, f"Invalid role for {name}: {role}"
        assert desc and isinstance(desc, str)
        schema = model.model_json_schema()
        assert schema.get("additionalProperties") is False, f"{name} must forbid unknown fields"
        with pytest.raises(ValidationError):
            model.model_validate({"__unknown_field__": 123})

    # NaN / Inf rejection
    with pytest.raises(ValidationError):
        Crop.model_validate({"x": float("nan"), "y": 0.0, "w": 0.5, "h": 0.5})
    with pytest.raises(ValidationError):
        Crop.model_validate({"x": 0.0, "y": float("inf"), "w": 0.5, "h": 0.5})
    # Crop out of bounds & min size
    with pytest.raises(ValidationError):
        Crop.model_validate({"x": 0.7, "y": 0.0, "w": 0.5, "h": 0.5})
    with pytest.raises(ValidationError):
        Crop.model_validate({"x": 0.0, "y": 0.0, "w": 0.15, "h": 0.5})
    assert Crop.model_validate({"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}).w == 0.5

    # Plan minimal valid & invalid color/enum/empty word
    minimal = Plan.model_validate({"schema_version": 1, "segments": [{"start": 10.0, "end": 20.0}]})
    assert minimal.layout == "blur_backdrop"
    assert minimal.aspect == "9:16"
    with pytest.raises(ValidationError):
        Plan.model_validate({"segments": [{"start": 10.0, "end": 20.0}], "highlight": "not-a-color"})
    with pytest.raises(ValidationError):
        Plan.model_validate({"segments": [{"start": 10.0, "end": 20.0}], "aspect": "21:9"})
    with pytest.raises(ValidationError):
        Plan.model_validate({"segments": [{"start": 10.0, "end": 20.0}], "words": [{"start": 0.0, "end": 1.0, "text": ""}]})


# ---------------------------------------------------------------------------
# A03: Output-time track remapping (reorder, split, remove, version conflict)
# ---------------------------------------------------------------------------

def test_a03_remap_reorder_split_remove_and_conflict(tmp_path: Path, monkeypatch):
    svc, store, _, _ = _setup_isolated_service(tmp_path, monkeypatch)
    plan = Plan(
        segments=[{"start": 100.0, "end": 110.0}, {"start": 150.0, "end": 160.0}],
        words=[{"start": 12.0, "end": 13.0, "text": "привет"}],
        layers=[{"kind": "banner", "preset": "twitch_purple_white", "animation": "fade_in", "start": 8.0, "end": 14.0}],
        mix={"normalize_audio": True, "denoise_audio": False, "volume_gain": 1.0, "cues": [{"at": 11.0, "style": "whoosh"}]},
    ).model_dump()

    # Reorder: [150..160) first, [100..110) second
    editing.remap(plan, [{"start": 150.0, "end": 160.0}, {"start": 100.0, "end": 110.0}])
    assert len(plan["words"]) == 1
    assert plan["words"][0]["start"] == pytest.approx(2.0)
    assert plan["words"][0]["end"] == pytest.approx(3.0)
    assert len(plan["mix"]["cues"]) == 1
    assert plan["mix"]["cues"][0]["at"] == pytest.approx(1.0)
    # Banner [8..14] spanned [108..110] (now [18..20]) and [150..154] (now [0..4])
    assert len(plan["layers"]) == 2
    assert (plan["layers"][0]["start"], plan["layers"][0]["end"]) == (pytest.approx(0.0), pytest.approx(4.0))
    assert (plan["layers"][1]["start"], plan["layers"][1]["end"]) == (pytest.approx(18.0), pytest.approx(20.0))

    # Now split at 5.0 (inside [150..160)) and remove segment 1 ([155..160))
    plan["segments"] = [{"start": 150.0, "end": 155.0}, {"start": 155.0, "end": 160.0}, {"start": 100.0, "end": 110.0}]
    editing.remap(plan, [plan["segments"][0], plan["segments"][2]])
    assert all(w["start"] >= 0 and w["end"] <= 15.0 for w in plan["words"])
    assert all(l["start"] >= 0 and l["end"] <= 15.0 for l in plan["layers"])
    assert all(c["at"] >= 0 for c in plan["mix"]["cues"])
    assert editing.duration(plan["segments"]) == pytest.approx(15.0)
    editing.validate(plan, 300.0)

    # Version conflict leaves old JSON and version intact
    proj = store.create_project("Remap Proj", "", "local")
    store.update_project(proj["id"], duration=300.0)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))
    created = _call(svc, "create_clip", {"project_id": proj["id"], "title": "C1", "start": 100.0, "end": 120.0})["data"]
    cid = created["clip_id"]
    before = store.get_clip(cid)
    err = _call(svc, "trim_clip", {"clip_id": cid, "expected_version": 99, "start": 0.0, "end": 10.0})
    assert err["error"]["code"] == "version_conflict"
    after = store.get_clip(cid)
    assert after["timeline"] == before["timeline"]


# ---------------------------------------------------------------------------
# A04: Default-off, Role Matrix, Revocation after tools/list
# ---------------------------------------------------------------------------

def test_a04_permissions_default_off_and_revocation(tmp_path: Path, monkeypatch):
    svc, _, _, _ = _setup_isolated_service(tmp_path, monkeypatch)

    # 1. Disabled by default
    assert svc.policy.enabled is False
    assert svc.handle({"op": "session", "session": "s1"})["tools"] == []
    assert _call(svc, "get_app_status")["error"]["code"] == "permission_denied"

    # 2. Read only
    svc.configure(Policy(enabled=True, permissions=["Read"], sources=[]))
    read_tools = svc.handle({"op": "session", "session": "s1"})["tools"]
    assert "get_app_status" in read_tools
    assert "create_project" not in read_tools
    assert "render_clip" not in read_tools
    assert _call(svc, "get_app_status")["data"]["backend"] == "online"
    assert _call(svc, "create_project", {"title": "Blocked"})["error"]["code"] == "permission_denied"

    # 3. Export without Render cannot render_clip or batch_render
    svc.configure(Policy(enabled=True, permissions=["Read", "Export"], sources=[]))
    assert not svc.allowed("render_clip")
    assert not svc.allowed("batch_render")
    assert svc.allowed("get_export_path")

    # 4. Manage without Edit cannot save_template
    svc.configure(Policy(enabled=True, permissions=["Read", "Manage"], sources=[]))
    assert not svc.allowed("save_template")
    assert svc.allowed("pause_job")

    # 5. Revocation after tools/list rejects direct tool call
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))
    assert len(svc.handle({"op": "session", "session": "s1"})["tools"]) == 78
    svc.configure(Policy(enabled=True, permissions=["Read"], sources=[]))
    assert _call(svc, "create_project", {"title": "AfterRevoke"})["error"]["code"] == "permission_denied"


# ---------------------------------------------------------------------------
# A02 + Full 78-tool positive & negative dispatch matrix
# ---------------------------------------------------------------------------

def test_all_78_tools_positive_and_negative(tmp_path: Path, monkeypatch):
    svc, store, api_server, data_dir = _setup_isolated_service(tmp_path, monkeypatch)

    # Stub heavy background executor submission so job submission tests are instant & deterministic
    submitted_jobs = []
    monkeypatch.setattr(api_server._EXECUTOR, "submit", lambda fn, *a, **kw: submitted_jobs.append((fn, a, kw)))

    allowed_root = data_dir / "approved_videos"
    src_mp4 = _make_tiny_mp4(allowed_root / "sample.mp4", duration=20.0)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[str(allowed_root)]))

    # Prepare a rich project with real video, transcript, chat, timeline_events, moments, and 2 renders
    p = store.create_project("QA Stream", "https://twitch.tv/videos/123456", "twitch", game_hint="minecraft")
    pid = p["id"]
    pdir = data_dir / "projects" / pid
    pdir.mkdir(parents=True, exist_ok=True)
    proj_vid = pdir / "source.mp4"
    proj_vid.write_bytes(src_mp4.read_bytes())
    (pdir / "transcript.json").write_text(json.dumps({
        "segments": [
            {
                "start": 1.0, "end": 4.0, "text": "Привет мир тест",
                "words": [
                    {"start": 1.0, "end": 1.8, "word": "Привет"},
                    {"start": 2.0, "end": 2.8, "word": "мир"},
                    {"start": 3.0, "end": 3.8, "word": "тест"},
                ],
            },
            {
                "start": 5.0, "end": 9.0, "text": "Крипер взорвал дом",
                "words": [
                    {"start": 5.0, "end": 6.0, "word": "Крипер"},
                    {"start": 6.2, "end": 7.4, "word": "взорвал"},
                    {"start": 7.6, "end": 8.8, "word": "дом"},
                ],
            },
        ]
    }, ensure_ascii=False), encoding="utf-8")
    (pdir / "chat.json").write_text(json.dumps([
        {"offset_sec": 2.0, "text": "АХАХАХ КРИПЕР", "emotes": 2},
        {"offset_sec": 6.0, "text": "KEKW", "emotes": 1},
    ], ensure_ascii=False), encoding="utf-8")
    (pdir / "timeline_events.json").write_text(json.dumps([
        {"start": 1.5, "end": 3.5, "modality": "audio_event", "label": "laughter", "confidence": 0.9},
        {"start": 5.0, "end": 7.0, "modality": "scene", "label": "cut", "confidence": 0.85},
    ]), encoding="utf-8")
    moments = [
        {
            "title": "Смешной крипер", "start": 1.0, "end": 9.0, "score": 88.5, "game": "minecraft",
            "text": "Крипер взорвал дом", "reasons": ["humor", "chat_spike"],
            "edit_plan": {
                "layout": "blur_backdrop", "aspect": "9:16", "subtitle_preset": "viral_white_yellow",
                "banners": [{"platform": "twitch", "preset": "twitch_purple_white", "start_sec": 0.5, "duration_sec": 3.0, "animation": "fade_in"}],
                "add_sfx": True, "sfx_style": "whoosh",
            },
        },
        {
            "title": "Второй момент", "start": 10.0, "end": 18.0, "score": 74.0, "game": "minecraft",
            "text": "Второй фрагмент", "reasons": ["action"],
        },
    ]
    store.update_project(
        pid, duration=20.0, video_path=str(proj_vid),
        transcript_path=str(pdir / "transcript.json"),
        chat_path=str(pdir / "chat.json"),
        moments_json=json.dumps(moments, ensure_ascii=False),
    )

    # Register 2 real render artifacts for render inspection/comparison tools
    rid1, rid2 = "aaaaaaaa0001", "aaaaaaaa0002"
    for rid in (rid1, rid2):
        rfolder = data_dir / "exports" / "native" / rid
        rfolder.mkdir(parents=True, exist_ok=True)
        (rfolder / "clip.mp4").write_bytes(src_mp4.read_bytes())
        with sqlite3.connect(data_dir / "vanta.db") as db:
            db.execute(
                "INSERT INTO native_renders VALUES(?,?,?,?,?,?,?)",
                (rid, pid, "bbbbbbbb0001", 1, 0, json.dumps({"aspect": "9:16", "planned_duration": 4.0}), time.time()),
            )

    pos_called = set()
    neg_called = set()

    def ok(name, args=None):
        res = _call(svc, name, args or {})
        assert "error" not in res, f"{name} positive failed: {res}"
        pos_called.add(name)
        return res["data"]

    def fail(name, args=None, expected_code=None):
        res = _call(svc, name, args or {})
        assert "error" in res, f"{name} negative unexpectedly succeeded: {res}"
        if expected_code:
            assert res["error"]["code"] == expected_code, f"{name} got {res['error']} expected {expected_code}"
        neg_called.add(name)
        return res["error"]

    bad_id = "000000000000"

    # --- System & Read ---
    ok("get_app_status"); fail("get_app_status", {"extra": 1})
    ok("get_server_info"); fail("get_server_info", {"extra": 1})
    ok("list_capabilities"); fail("list_capabilities", {"extra": 1})
    ok("get_resource_usage"); fail("get_resource_usage", {"extra": 1})
    ok("list_projects"); fail("list_projects", {"limit": 999})
    ok("get_project", {"project_id": pid}); fail("get_project", {"project_id": bad_id}, "not_found")
    ok("get_project_assets", {"project_id": pid}); fail("get_project_assets", {"project_id": bad_id}, "not_found")
    ok("get_project_state", {"project_id": pid}); fail("get_project_state", {"project_id": bad_id}, "not_found")
    ok("get_operation_history"); fail("get_operation_history", {"offset": -1})
    empty_p = ok("create_project", {"title": "Empty QA Project"})
    fail("create_project", {"title": ""})

    # --- Ingest & Analysis ---
    imp_s = ok("import_stream", {"url": "https://www.twitch.tv/videos/987654321", "project_id": empty_p["id"], "idempotency_key": "k_imp_s"})
    fail("import_stream", {"url": "https://evil.example.com/v.mp4", "idempotency_key": "k_imp_s_bad"}, "unsupported_vod")
    empty_p2 = ok("create_project", {"title": "Empty QA Local"})
    ok("import_local_video", {"path": str(src_mp4), "project_id": empty_p2["id"], "idempotency_key": "k_imp_l"})
    fail("import_local_video", {"path": r"C:\Windows\System32\cmd.exe", "idempotency_key": "k_imp_l_bad"}, "access_denied")
    ok("get_media_info", {"project_id": pid}); fail("get_media_info", {"project_id": empty_p["id"]}, "unavailable")
    ana_job = ok("analyze_stream", {"project_id": pid, "idempotency_key": "k_ana_1"})
    fail("analyze_stream", {"project_id": empty_p["id"], "idempotency_key": "k_ana_bad"}, "unavailable")

    # --- Evidence & Frames ---
    ok("find_moments", {"project_id": pid, "query": "крипер"}); fail("find_moments", {"project_id": empty_p["id"]}, "unavailable")
    ok("get_moment", {"project_id": pid, "moment_index": 0}); fail("get_moment", {"project_id": pid, "moment_index": 99})
    ok("get_moment_context", {"project_id": pid, "moment_index": 0, "padding": 2}); fail("get_moment_context", {"project_id": pid, "moment_index": 99})
    ok("compare_moments", {"project_id": pid, "indices": [0, 1]}); fail("compare_moments", {"project_id": pid, "indices": [0]})
    ok("get_transcript", {"project_id": pid, "start": 0, "seconds": 10}); fail("get_transcript", {"project_id": bad_id}, "not_found")
    ok("get_word_timestamps", {"project_id": pid, "start": 0, "seconds": 10}); fail("get_word_timestamps", {"project_id": bad_id}, "not_found")
    ok("get_audio_events", {"project_id": pid, "start": 0, "seconds": 10}); fail("get_audio_events", {"project_id": bad_id}, "not_found")
    ok("get_visual_events", {"project_id": pid, "start": 0, "seconds": 10}); fail("get_visual_events", {"project_id": bad_id}, "not_found")
    ok("get_chat_events", {"project_id": pid, "start": 0, "seconds": 10}); fail("get_chat_events", {"project_id": pid, "start": 100, "seconds": 10}, "unavailable")
    fr = _call(svc, "inspect_frames", {"project_id": pid, "times": [1.0, 2.0]})
    assert "error" not in fr and len(fr["_images"]) == 2
    pos_called.add("inspect_frames")
    fail("inspect_frames", {"project_id": pid, "times": []})
    cs = _call(svc, "get_contact_sheet", {"project_id": pid, "times": [1.0, 2.0]})
    assert "error" not in cs and len(cs["_images"]) == 1
    pos_called.add("get_contact_sheet")
    fail("get_contact_sheet", {"project_id": pid, "times": [1.0] * 10})

    # --- Clip & Timeline Editing ---
    c = ok("create_clip", {"project_id": pid, "title": "QA Clip", "start": 1.0, "end": 11.0})
    fail("create_clip", {"project_id": pid, "title": "Short", "start": 1.0, "end": 1.2}, "invalid_duration")
    cid, ver = c["clip_id"], c["version"]

    ok("get_clip", {"clip_id": cid}); fail("get_clip", {"clip_id": bad_id}, "not_found")
    ok("get_timeline", {"clip_id": cid}); fail("get_timeline", {"clip_id": bad_id}, "not_found")
    dup = ok("duplicate_clip", {"clip_id": cid, "expected_version": ver, "title": "QA Copy"})
    fail("duplicate_clip", {"clip_id": cid, "expected_version": 999, "title": "Bad"}, "version_conflict")

    ver = ok("update_timeline", {"clip_id": cid, "expected_version": ver, "segments": [{"start": 1.0, "end": 6.0}, {"start": 8.0, "end": 13.0}]})["version"]
    fail("update_timeline", {"clip_id": cid, "expected_version": ver, "segments": [{"start": 1.0, "end": 8.0}, {"start": 5.0, "end": 10.0}]}, "source_range_conflict")
    ver = ok("reorder_segments", {"clip_id": cid, "expected_version": ver, "order": [1, 0]})["version"]
    fail("reorder_segments", {"clip_id": cid, "expected_version": ver, "order": [0, 0]})
    ver = ok("split_clip", {"clip_id": cid, "expected_version": ver, "at": 2.5})["version"]
    fail("split_clip", {"clip_id": cid, "expected_version": ver, "at": 999.0}, "invalid_split")
    ver = ok("remove_segment", {"clip_id": cid, "expected_version": ver, "index": 0})["version"]
    fail("remove_segment", {"clip_id": cid, "expected_version": ver, "index": 99})
    ver = ok("trim_clip", {"clip_id": cid, "expected_version": ver, "start": 0.5, "end": 6.5})["version"]
    fail("trim_clip", {"clip_id": cid, "expected_version": ver, "start": 5.0, "end": 2.0})

    # --- Layout, Crops, Framing, Aspect, Director ---
    ver = ok("set_layout", {"clip_id": cid, "expected_version": ver, "layout": "fixed_split", "split_ratio": 0.4})["version"]
    fail("set_layout", {"clip_id": cid, "expected_version": ver, "layout": "invalid_layout"})
    ver = ok("set_game_crop", {"clip_id": cid, "expected_version": ver, "crop": {"x": 0.05, "y": 0.05, "w": 0.8, "h": 0.8}})["version"]
    fail("set_game_crop", {"clip_id": cid, "expected_version": ver, "crop": {"x": 0.8, "y": 0.0, "w": 0.5, "h": 0.5}})
    ver = ok("set_camera_crop", {"clip_id": cid, "expected_version": ver, "camera": 1, "crop": {"x": 0.0, "y": 0.0, "w": 0.3, "h": 0.3}})["version"]
    fail("set_camera_crop", {"clip_id": cid, "expected_version": ver, "camera": 3, "crop": None})
    ver = ok("set_camera_crop", {"clip_id": cid, "expected_version": ver, "camera": 1, "crop": None})["version"]
    ver = ok("set_export_format", {"clip_id": cid, "expected_version": ver, "aspect": "9:16"})["version"]
    fail("set_export_format", {"clip_id": cid, "expected_version": ver, "aspect": "3:2"})
    ver = ok("set_dynamic_framing", {"clip_id": cid, "expected_version": ver, "framing": {
        "enable_dynamic_pan": True, "enable_dynamic_composition": True,
        "composition_segments": [
            {"start": 0.0, "end": 3.0, "layout": "blur_backdrop", "game_zoom": 1.1, "focus_cx_norm": 0.5},
            {"start": 3.0, "end": 6.0, "layout": "fullscreen", "game_zoom": 1.2, "focus_cx_norm": 0.6},
        ],
    }})["version"]
    fail("set_dynamic_framing", {"clip_id": cid, "expected_version": ver, "framing": {
        "composition_segments": [{"start": 0.0, "end": 2.0, "layout": "fullscreen"}]
    }}, "incomplete_shot_track")
    ver = ok("apply_director_plan", {"clip_id": cid, "expected_version": ver, "moment_index": 0})["version"]
    fail("apply_director_plan", {"clip_id": cid, "expected_version": ver})

    # --- Captions ---
    ok("list_caption_styles"); fail("list_caption_styles", {"extra": 1})
    ok("get_captions", {"clip_id": cid}); fail("get_captions", {"clip_id": bad_id}, "not_found")
    ver = ok("set_caption_style", {"clip_id": cid, "expected_version": ver, "subtitle_preset": "pill_viral_yellow", "subtitle_scale": 1.1})["version"]
    fail("set_caption_style", {"clip_id": cid, "expected_version": ver, "subtitle_preset": "nonexistent_style"}, "unknown_caption_style")
    ver = ok("edit_captions", {"clip_id": cid, "expected_version": ver, "words": [
        {"start": 0.5, "end": 1.5, "text": "Привет"}, {"start": 1.6, "end": 2.5, "text": "QA"}
    ]})["version"]
    fail("edit_captions", {"clip_id": cid, "expected_version": ver, "words": [{"start": 2.0, "end": 1.0, "text": "Bad"}]})
    ver = ok("set_caption_position", {"clip_id": cid, "expected_version": ver, "bottom": 0.30})["version"]
    fail("set_caption_position", {"clip_id": cid, "expected_version": ver, "bottom": 0.95})
    ver = ok("set_caption_timing", {"clip_id": cid, "expected_version": ver, "index": 0, "start": 0.4, "end": 1.4})["version"]
    fail("set_caption_timing", {"clip_id": cid, "expected_version": ver, "index": 99, "start": 0.4, "end": 1.4})
    ver = ok("set_caption_visibility", {"clip_id": cid, "expected_version": ver, "add_subtitles": True})["version"]
    fail("set_caption_visibility", {"clip_id": cid, "expected_version": ver, "add_subtitles": "yes"})
    ver = ok("configure_caption_highlight", {"clip_id": cid, "expected_version": ver, "highlight": "#FF00AA"})["version"]
    fail("configure_caption_highlight", {"clip_id": cid, "expected_version": ver, "highlight": "red"})

    # --- Banners, Stickers, Motion, Profile, Templates, Audio ---
    ok("list_banner_presets"); fail("list_banner_presets", {"extra": 1})
    ok("list_motion_presets"); fail("list_motion_presets", {"extra": 1})
    ok("get_streamer_profile"); fail("get_streamer_profile", {"extra": 1})
    ver = ok("add_banner", {"clip_id": cid, "expected_version": ver, "layer": {
        "kind": "banner", "preset": "twitch_purple_white", "animation": "fade_in", "start": 0.5, "end": 3.0, "x": 0.5, "y": 0.15, "scale": 1.0
    }})["version"]
    fail("add_banner", {"clip_id": cid, "expected_version": ver, "layer": {
        "kind": "sticker", "preset": "twitch_spin", "animation": "pop", "start": 0.5, "end": 2.0
    }})
    ver = ok("add_sticker", {"clip_id": cid, "expected_version": ver, "layer": {
        "kind": "sticker", "preset": "twitch_spin", "animation": "pop", "start": 1.0, "end": 3.0, "x": 0.8, "y": 0.2, "scale": 1.0
    }})["version"]
    fail("add_sticker", {"clip_id": cid, "expected_version": ver, "layer": {
        "kind": "sticker", "preset": "nonexistent_sticker", "animation": "pop", "start": 1.0, "end": 3.0
    }}, "unknown_sticker_or_effect")
    ver = ok("set_animation", {"clip_id": cid, "expected_version": ver, "index": 0, "animation": "spring_pop"})["version"]
    fail("set_animation", {"clip_id": cid, "expected_version": ver, "index": 99, "animation": "spring_pop"})
    ver = ok("update_overlay", {"clip_id": cid, "expected_version": ver, "index": 0, "layer": {
        "kind": "banner", "preset": "twitch_purple_white", "animation": "ease_out_slide", "start": 1.0, "end": 4.0, "x": 0.5, "y": 0.18, "scale": 1.0
    }})["version"]
    fail("update_overlay", {"clip_id": cid, "expected_version": ver, "index": 99, "layer": {
        "kind": "banner", "preset": "twitch_purple_white", "animation": "fade_in", "start": 1.0, "end": 4.0
    }})
    # Remove all banners before enabling rotate_banners
    while any(l["kind"] == "banner" for l in ok("get_clip", {"clip_id": cid})["plan"]["layers"]):
        idx = next(i for i, l in enumerate(ok("get_clip", {"clip_id": cid})["plan"]["layers"]) if l["kind"] == "banner")
        ver = ok("remove_overlay", {"clip_id": cid, "expected_version": ver, "index": idx})["version"]
    fail("remove_overlay", {"clip_id": cid, "expected_version": ver, "index": 99})
    ver = ok("configure_rotating_banners", {"clip_id": cid, "expected_version": ver, "rotate_banners": True})["version"]
    fail("configure_rotating_banners", {"clip_id": cid, "expected_version": ver, "rotate_banners": "true"})

    tpls = ok("list_templates")
    fail("list_templates", {"limit": 0})
    saved_tpl = ok("save_template", {"clip_id": cid, "expected_version": ver, "name": "QA Saved Style"})
    fail("save_template", {"clip_id": cid, "expected_version": 999, "name": "Bad"}, "version_conflict")
    ver = ok("apply_template", {"clip_id": cid, "expected_version": ver, "template_id": saved_tpl["template_id"]})["version"]
    fail("apply_template", {"clip_id": cid, "expected_version": ver, "template_id": "missing_tpl"}, "not_found")
    ver = ok("configure_audio_mix", {"clip_id": cid, "expected_version": ver, "mix": {
        "normalize_audio": True, "denoise_audio": False, "volume_gain": 1.15, "cues": [{"at": 0.5, "style": "pop"}]
    }})["version"]
    fail("configure_audio_mix", {"clip_id": cid, "expected_version": ver, "mix": {
        "volume_gain": 5.0
    }})

    # --- Preview, Render, Inspect, QC, Jobs ---
    prev = _call(svc, "preview_clip", {"clip_id": cid})
    assert "error" not in prev and prev["data"]["view"] == "source_storyboard" and prev["_images"]
    pos_called.add("preview_clip")
    fail("preview_clip", {"clip_id": bad_id}, "not_found")

    rp = ok("render_preview", {"clip_id": cid, "expected_version": ver, "idempotency_key": "k_rp_1", "start": 0, "seconds": 5})
    fail("render_preview", {"clip_id": cid, "expected_version": 999, "idempotency_key": "k_rp_bad"}, "version_conflict")
    # Cancel earlier queued analyze job so project is not busy when testing resume_job
    ok("cancel_job", {"job_id": ana_job["job_id"]})
    # Pause, resume, then cancel preview job so clip isn't busy for render_clip
    ok("pause_job", {"job_id": rp["job_id"]})
    ok("resume_job", {"job_id": rp["job_id"]})
    ok("cancel_job", {"job_id": rp["job_id"]})

    rc = ok("render_clip", {"clip_id": cid, "expected_version": ver, "idempotency_key": "k_rc_1"})
    fail("render_clip", {"clip_id": cid, "expected_version": 999, "idempotency_key": "k_rc_bad_ver"}, "version_conflict")
    ok("cancel_job", {"job_id": rc["job_id"]})

    br = ok("batch_render", {"clips": [{"clip_id": cid, "expected_version": ver}, {"clip_id": dup["clip_id"], "expected_version": dup["version"]}], "idempotency_key": "k_br_1"})
    fail("batch_render", {"clips": [], "idempotency_key": "k_br_bad"})
    ok("cancel_job", {"job_id": br["job_id"]})

    ir = _call(svc, "inspect_render", {"render_id": rid1, "times": [1.0]})
    assert "error" not in ir and len(ir["_images"]) == 1
    pos_called.add("inspect_render")
    fail("inspect_render", {"render_id": bad_id, "times": [1.0]}, "render_not_found")

    ok("run_visual_qc", {"render_id": rid1, "idempotency_key": "k_qc_1"})
    fail("run_visual_qc", {"render_id": bad_id, "idempotency_key": "k_qc_bad"}, "render_not_found")
    ok("verify_subtitle_sync", {"render_id": rid1, "idempotency_key": "k_sync_1"})
    fail("verify_subtitle_sync", {"render_id": bad_id, "idempotency_key": "k_sync_bad"}, "render_not_found")
    ok("compare_renders", {"render_ids": [rid1, rid2]})
    fail("compare_renders", {"render_ids": [rid1]})
    ep = ok("get_export_path", {"render_id": rid1})
    assert ep["export"].endswith("clip.mp4")
    fail("get_export_path", {"render_id": bad_id}, "render_not_found")
    ok("get_render_metadata", {"render_id": rid1})
    fail("get_render_metadata", {"render_id": bad_id}, "render_not_found")

    ok("list_jobs"); fail("list_jobs", {"limit": 100})
    ok("get_job_status", {"job_id": ana_job["job_id"]}); fail("get_job_status", {"job_id": bad_id}, "not_found")
    ok("get_job_progress", {"job_id": ana_job["job_id"]}); fail("get_job_progress", {"job_id": bad_id}, "not_found")
    ok("get_job_result", {"job_id": ana_job["job_id"]}); fail("get_job_result", {"job_id": bad_id}, "not_found")
    fail("pause_job", {"job_id": bad_id}, "desktop_job")
    fail("resume_job", {"job_id": bad_id}, "desktop_job")
    fail("cancel_job", {"job_id": bad_id}, "desktop_job")

    # Verify 100% coverage of all 78 tools!
    assert pos_called == set(TOOLS), f"Missing positive tests: {set(TOOLS) - pos_called}"
    assert neg_called == set(TOOLS), f"Missing negative tests: {set(TOOLS) - neg_called}"


# ---------------------------------------------------------------------------
# Section 6: Unified Editing Plan (Studio UI + Gemini AI Director + MCP)
# ---------------------------------------------------------------------------

def test_section6_unified_plan_studio_mcp_roundtrip_and_legacy_backup(tmp_path: Path, monkeypatch):
    svc, store, api_server, _ = _setup_isolated_service(tmp_path, monkeypatch)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))
    proj = store.create_project("Unified Proj", "", "local")
    store.update_project(proj["id"], duration=120.0)

    # 1. MCP creates clip (v1) with custom highlight & bottom safe zone
    c = _call(svc, "create_clip", {"project_id": proj["id"], "title": "MCP Clip", "start": 10.0, "end": 25.0})["data"]
    cid = c["clip_id"]
    v2 = _call(svc, "configure_caption_highlight", {"clip_id": cid, "expected_version": 1, "highlight": "#00FFAA"})["data"]["version"]
    v3 = _call(svc, "set_caption_position", {"clip_id": cid, "expected_version": v2, "bottom": 0.32})["data"]["version"]
    assert v3 == 3

    # 2. Studio opens clip and saves manual edits with expected_version=3
    client = TestClient(api_server.app)
    res = client.post("/api/clips", json={
        "project_id": proj["id"],
        "clip_id": cid,
        "expected_version": 3,
        "title": "MCP Clip Edited In Studio",
        "start_time": 12.0,
        "end_time": 26.0,
        "aspect": "9:16",
        "layout": "fullscreen",
        "timeline": {
            "subtitle_preset": "pill_viral_yellow",
            "subtitle_scale": 1.2,
            "add_subtitles": True,
            "normalize_audio": True,
            "denoise_audio": True,
            "volume_gain": 1.3,
            "sfx_style": "impact",
        },
    })
    assert res.status_code == 200, res.text
    saved = res.json()["clip"]
    assert saved["timeline"]["native_version"] == 4

    # 3. MCP reads updated plan and sees Studio changes AND preserved MCP fields!
    tl = _call(svc, "get_timeline", {"clip_id": cid})["data"]
    assert tl["version"] == 4
    assert tl["title"] == "MCP Clip Edited In Studio"
    assert tl["plan"]["layout"] == "fullscreen"
    assert tl["plan"]["subtitle_preset"] == "pill_viral_yellow"
    assert tl["plan"]["subtitle_scale"] == pytest.approx(1.2)
    assert tl["plan"]["mix"]["denoise_audio"] is True
    assert tl["plan"]["mix"]["volume_gain"] == pytest.approx(1.3)
    assert tl["plan"]["segments"] == [{"start": 12.0, "end": 26.0}]
    # MCP-only fields preserved!
    assert tl["plan"]["highlight"] == "#00FFAA"
    assert tl["plan"]["bottom"] == pytest.approx(0.32)

    # 4. Stale expected_version from Studio rejected with 409
    stale = client.post("/api/clips", json={
        "project_id": proj["id"], "clip_id": cid, "expected_version": 3,
        "title": "Stale", "start_time": 12.0, "end_time": 26.0, "aspect": "9:16", "layout": "fullscreen", "timeline": {},
    })
    assert stale.status_code == 409

    # 5. Legacy 1.1.2 clip migration creates legacy_backup and explicit warning
    legacy = store.save_clip(
        project_id=proj["id"], title="Legacy 1.1.2", start_time=5.0, end_time=15.0,
        layout="blur_backdrop", aspect="9:16",
        timeline={"overlays": [{"id": "o1", "text": "Old"}], "cut_ranges": [[1.0, 2.0]], "remove_silence": True},
    )
    migrated_tl, warnings = editing.merge_studio_edits(
        legacy, 5.0, 15.0, "9:16", "blur_backdrop", {"subtitle_preset": "viral_white_yellow"}, 120.0
    )
    assert migrated_tl["native_version"] == 1
    assert migrated_tl["legacy_backup"]["overlays"][0]["text"] == "Old"
    assert any("legacy_backup" in w for w in warnings)


# ---------------------------------------------------------------------------
# A13: Concurrent version conflict & SQLite integrity
# ---------------------------------------------------------------------------

def test_a13_concurrent_version_conflict_and_sqlite_integrity(tmp_path: Path, monkeypatch):
    svc, store, _, data_dir = _setup_isolated_service(tmp_path, monkeypatch)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))
    proj = store.create_project("Conc Proj", "", "local")
    store.update_project(proj["id"], duration=120.0)
    cid = _call(svc, "create_clip", {"project_id": proj["id"], "title": "Race", "start": 10.0, "end": 25.0})["data"]["clip_id"]

    def worker(aspect):
        return _call(svc, "set_export_format", {"clip_id": cid, "expected_version": 1, "aspect": aspect})

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, "16:9")
        f2 = pool.submit(worker, "1:1")
        r1, r2 = f1.result(), f2.result()

    outcomes = [("ok" if "data" in r else r["error"]["code"]) for r in (r1, r2)]
    assert sorted(outcomes) == ["ok", "version_conflict"], f"Unexpected race outcomes: {outcomes}"

    with sqlite3.connect(data_dir / "vanta.db") as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


# ---------------------------------------------------------------------------
# A14: Idempotency, pause/resume/cancel honesty
# ---------------------------------------------------------------------------

def test_a14_idempotency_and_job_control(tmp_path: Path, monkeypatch):
    svc, store, api_server, _ = _setup_isolated_service(tmp_path, monkeypatch)
    monkeypatch.setattr(api_server._EXECUTOR, "submit", lambda *a, **kw: None)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))

    p = store.create_project("Job Proj", "", "local")
    pid = p["id"]
    store.update_project(pid, duration=30.0, video_path="dummy.mp4")

    # Idempotency reuse & conflict
    j1 = _call(svc, "analyze_stream", {"project_id": pid, "idempotency_key": "idem_1"})["data"]
    assert j1["reused"] is False
    j2 = _call(svc, "analyze_stream", {"project_id": pid, "idempotency_key": "idem_1"})["data"]
    assert j2["reused"] is True and j2["job_id"] == j1["job_id"]
    conflict = _call(svc, "import_stream", {"url": "https://youtu.be/dQw4w9WgXcQ", "idempotency_key": "idem_1"})
    assert conflict["error"]["code"] == "idempotency_conflict"

    # Pause queued -> paused -> resume -> queued
    assert _call(svc, "pause_job", {"job_id": j1["job_id"]})["data"]["status"] == "paused"
    assert _call(svc, "resume_job", {"job_id": j1["job_id"]})["data"]["status"] == "queued"

    # Running in finalizing stage cannot pause or cancel (atomic commit stage)
    store.update_job(j1["job_id"], status="running", stage="finalizing")
    assert _call(svc, "pause_job", {"job_id": j1["job_id"]})["error"]["code"] == "pause_unsupported"
    assert _call(svc, "cancel_job", {"job_id": j1["job_id"]})["error"]["code"] == "cancel_unsupported"

    # Running in rendering, importing, analyzing, and transcribing stages transitions to cancelling
    for stg in ("importing", "transcribing", "analyzing", "rendering"):
        store.update_job(j1["job_id"], status="running", stage=stg)
        assert _call(svc, "cancel_job", {"job_id": j1["job_id"]})["data"]["stage"] == "cancelling"


# ---------------------------------------------------------------------------
# A15: Gateway Security (Host, Origin, Cookie, HMAC, Nonce, Ticket) & Redaction
# ---------------------------------------------------------------------------

def test_a15_gateway_security_and_secret_redaction(tmp_path: Path, monkeypatch):
    svc, _, api_server, _ = _setup_isolated_service(tmp_path, monkeypatch)
    fake_server = SimpleNamespace(should_exit=False)
    gw = Gateway(api_server, 18765, fake_server, persistent=True)
    gw.service = svc
    monkeypatch.setattr(api_server.app.state, "gateway", gw, raising=False)

    client = TestClient(api_server.app, base_url="http://127.0.0.1:18765")

    # 1. Wrong Host header -> 403
    assert client.get("/api/native", headers={"host": "evil.local:18765"}).status_code == 403
    # 2. Missing cookie -> 403
    assert client.get("/api/native").status_code == 403
    # 3. Cross-site Origin -> 403
    assert client.get("/api/native", headers={"origin": "https://evil.com"}, cookies={f"vanta_18765": gw.cookie}).status_code == 403
    # 4. POST /api/native without X-Vanta-Local: settings -> 403
    assert client.post(
        "/api/native",
        json={"enabled": True, "permissions": ["Read"], "sources": []},
        headers={"origin": "http://127.0.0.1:18765"},
        cookies={f"vanta_18765": gw.cookie},
    ).status_code == 403
    # 5. Valid POST /api/native with cookie + origin + X-Vanta-Local -> 200
    ok_resp = client.post(
        "/api/native",
        json={"enabled": True, "permissions": ["Read"], "sources": []},
        headers={"origin": "http://127.0.0.1:18765", "x-vanta-local": "settings"},
        cookies={f"vanta_18765": gw.cookie},
    )
    assert ok_resp.status_code == 200 and ok_resp.json()["policy"]["enabled"] is True

    # 6. Signed IPC /_native: bad signature -> 400, valid -> 200, nonce replay -> 403, expired ts -> 403
    nonce = secrets.token_hex(16)
    good_raw = bridge.pack({"op": "ping", "nonce": nonce, "ts": time.time()}, gw.key)
    bad_raw = b"\x00" * 32 + good_raw[32:]
    assert client.post("/_native", content=bad_raw, headers={"content-type": "application/octet-stream"}).status_code == 400
    assert client.post("/_native", content=good_raw, headers={"content-type": "application/octet-stream"}).status_code == 200
    # Replay exact same nonce -> 403
    assert client.post("/_native", content=good_raw, headers={"content-type": "application/octet-stream"}).status_code == 403
    # Expired timestamp -> 403
    old_raw = bridge.pack({"op": "ping", "nonce": secrets.token_hex(16), "ts": time.time() - 120}, gw.key)
    assert client.post("/_native", content=old_raw, headers={"content-type": "application/octet-stream"}).status_code == 403
    # Origin header on /_native -> 403
    fresh_raw = bridge.pack({"op": "ping", "nonce": secrets.token_hex(16), "ts": time.time()}, gw.key)
    assert client.post("/_native", content=fresh_raw, headers={"content-type": "application/octet-stream", "origin": "http://127.0.0.1:18765"}).status_code == 403

    # 7. One-use desktop ticket works once, then rejected on a fresh unauthenticated client
    t_raw = bridge.pack({"op": "window", "session": "win1", "nonce": secrets.token_hex(16), "ts": time.time()}, gw.key)
    t_resp = client.post("/_native", content=t_raw, headers={"content-type": "application/octet-stream"})
    assert t_resp.status_code == 200
    ticket = bridge.unpack(t_resp.content, gw.key)["result"]["ticket"]
    r_first = client.get(f"/_window/{ticket}", follow_redirects=False)
    assert r_first.status_code == 307
    fresh_client = TestClient(api_server.app, base_url="http://127.0.0.1:18765")
    assert fresh_client.get(f"/_window/{ticket}", follow_redirects=False).status_code == 403

    # 8. Secret redaction
    cleaned = clean({
        "title": "My key AIzaSyD123456789012345678901234567890 and sk-abcdef12345678901234",
        "api_key": "should_be_removed",
        "video_path": "C:\\secret\\path.mp4",
        "safe": "ok",
    })
    assert "api_key" not in cleaned and "video_path" not in cleaned
    assert "AIza" not in cleaned["title"] and "sk-abcdef" not in cleaned["title"]
    assert "[redacted]" in cleaned["title"]


# ---------------------------------------------------------------------------
# A16: Path traversal, prefix sibling, UNC, ADS, reserved, fake container, hardlink, junction
# ---------------------------------------------------------------------------

def test_a16_filesystem_boundary_defenses(tmp_path: Path):
    root = (tmp_path / "allowed").resolve()
    sibling = (tmp_path / "allowed_evil").resolve()
    root.mkdir()
    sibling.mkdir()

    good_vid = _make_tiny_mp4(root / "ok.mp4", duration=1.5)
    sib_vid = _make_tiny_mp4(sibling / "evil.mp4", duration=1.5)
    fake_vid = root / "fake.mp4"
    fake_vid.write_bytes(b"NOT_A_VALID_MP4_CONTAINER_HEADER")

    # Valid file inside root passes
    assert media.media_file(good_vid, [root]) == good_vid

    # Sibling with shared prefix rejected
    with pytest.raises(Fault) as e:
        media.media_file(sib_vid, [root])
    assert e.value.code == "access_denied"

    # Path traversal rejected
    with pytest.raises(Fault):
        media.media_file(str(root / ".." / "allowed_evil" / "evil.mp4"), [root])

    # UNC path rejected
    with pytest.raises(Fault):
        media.local(r"\\127.0.0.1\c$\Windows\win.ini")

    # Alternate Data Stream (ADS) rejected
    with pytest.raises(Fault):
        media.local(str(good_vid) + ":hidden")

    # Reserved Windows device name rejected
    with pytest.raises(Fault):
        media.local(str(root / "CON.mp4"))

    # Fake container rejected
    with pytest.raises(Fault) as e:
        media.media_file(fake_vid, [root])
    assert e.value.code == "unsupported_container"

    # Hardlink rejected (st_nlink > 1)
    hardlink = root / "hard.mp4"
    os.link(good_vid, hardlink)
    try:
        with pytest.raises(Fault) as e:
            media.media_file(hardlink, [root])
        assert e.value.code == "hard_link"
    finally:
        hardlink.unlink(missing_ok=True)

    # Junction (reparse point) rejected
    junc = root / "junc_dir"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(sibling)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with pytest.raises(Fault) as e:
            media.media_file(junc / "evil.mp4", [root])
        assert e.value.code == "reparse_point"
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junc)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------------------
# Hardening #1: Legacy Project ID compatibility (e.g. vod_2953980180_full)
# ---------------------------------------------------------------------------

def test_hardening_legacy_project_ids_and_path_safety(tmp_path: Path, monkeypatch):
    svc, store, _, data_dir = _setup_isolated_service(tmp_path, monkeypatch)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))

    legacy_id = "vod_2953980180_full"
    pdir = data_dir / "projects" / legacy_id
    vid = _make_tiny_mp4(pdir / "source.mp4", duration=4.0)
    now = time.time()
    with sqlite3.connect(data_dir / "vanta.db") as db:
        db.execute(
            "INSERT INTO projects(id,title,source_url,platform,video_path,duration,game_hint,moments_json,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (legacy_id, "Legacy VOD", "", "twitch", str(vid), 4.0, "minecraft",
             json.dumps([{"title": "Funny", "start": 0.5, "end": 3.5, "score": 90, "text": "test", "reasons": ["ok"]}]),
             now, now),
        )

    # Read, probe, moments, and clip creation all succeed on legacy ID
    assert _call(svc, "get_project", {"project_id": legacy_id})["data"]["id"] == legacy_id
    assert _call(svc, "get_media_info", {"project_id": legacy_id})["data"]["duration"] >= 3.5
    assert _call(svc, "find_moments", {"project_id": legacy_id})["data"]["total"] == 1
    created = _call(svc, "create_clip", {"project_id": legacy_id, "title": "Legacy Clip", "start": 0.5, "end": 3.5})
    assert "data" in created and created["data"]["version"] == 1

    # Path traversal / reserved names are still strictly rejected
    for bad_id in ("../escape", "a/b", "CON", "bad.id", "_leading", "a:b"):
        res = _call(svc, "get_project", {"project_id": bad_id})
        assert "error" in res


# ---------------------------------------------------------------------------
# Hardening #4: Separate Codex & Antigravity permissions + cryptographic token auth
# ---------------------------------------------------------------------------

def test_hardening_separate_client_permissions_and_token_auth(tmp_path: Path, monkeypatch):
    from vanta_backend.native.service import ClientPolicy

    svc, store, _, _ = _setup_isolated_service(tmp_path, monkeypatch)
    svc.configure(Policy(
        enabled=True,
        permissions=["Read"],
        clients={
            "codex": ClientPolicy(enabled=True, permissions=["Read"]),
            "antigravity": ClientPolicy(enabled=True, permissions=list(ROLES)),
        },
        sources=[],
    ))

    def _call_with(token, name, args=None, extra=None):
        msg = {"op": "tool", "session": "s_" + (token or "none")[:8], "protocol": "2025-11-25",
               "name": name, "args": args or {}}
        if token is not None:
            msg["client_token"] = token
        if extra:
            msg.update(extra)
        return svc.handle(msg)

    # 1. Spoofed plain client name without cryptographic token is REJECTED
    spoof = _call_with(None, "get_app_status", extra={"client": "antigravity", "client_id": "antigravity"})
    assert spoof["error"]["code"] == "client_auth_required"

    # 2. Invalid token is REJECTED
    bad = _call_with("0" * 64, "get_app_status")
    assert bad["error"]["code"] == "client_auth_required"

    # 3. Codex (Read-only) can read status/projects, CANNOT create_project
    codex_tok = svc.client_tokens["codex"]
    agy_tok = svc.client_tokens["antigravity"]
    st_codex = _call_with(codex_tok, "get_app_status")
    assert st_codex["data"]["client"] == "codex"
    assert _call_with(codex_tok, "create_project", {"title": "Denied"})["error"]["code"] == "permission_denied"

    # 4. Antigravity (full grants) CAN create_project on the same backend
    created = _call_with(agy_tok, "create_project", {"title": "Allowed By AGY"})
    assert created["data"]["title"] == "Allowed By AGY"
    # Codex sees the project created by Antigravity (shared backend)
    listed = _call_with(codex_tok, "list_projects")
    assert any(p["title"] == "Allowed By AGY" for p in listed["data"]["items"])

    # 5. Rotating Codex token invalidates old Codex token immediately without affecting Antigravity
    new_codex_tok = svc.rotate_client_token("codex")
    assert new_codex_tok != codex_tok
    assert _call_with(codex_tok, "get_app_status")["error"]["code"] == "client_auth_required"
    assert _call_with(new_codex_tok, "get_app_status")["data"]["client"] == "codex"
    assert _call_with(agy_tok, "get_app_status")["data"]["client"] == "antigravity"


# ---------------------------------------------------------------------------
# Hardening #2: Active cancellation of download, analysis, and FFmpeg render
# ---------------------------------------------------------------------------

def test_hardening_active_cancellation_and_no_corrupted_exports(tmp_path: Path, monkeypatch):
    import threading
    from vanta_backend.core.jobs import JobCancelledError, run_cancellable_subprocess
    from vanta_backend.video import renderer

    # 1. Cancellable subprocess kills active FFmpeg cleanly
    ev = threading.Event()
    out_tmp = tmp_path / "cancel_out.mp4"
    def _trigger_cancel():
        time.sleep(0.35)
        ev.set()
    threading.Thread(target=_trigger_cancel, daemon=True).start()
    with pytest.raises(JobCancelledError):
        run_cancellable_subprocess(
            ["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "testsrc=duration=60:size=640x360:rate=25",
             "-c:v", "libx264", "-preset", "slow", str(out_tmp)],
            cancel_event=ev,
        )

    # 2. Active Queue render cancellation removes unfinished export folder (no corrupted clip.mp4)
    svc, store, _, data_dir = _setup_isolated_service(tmp_path, monkeypatch)
    svc.configure(Policy(enabled=True, permissions=list(ROLES), sources=[]))
    proj = store.create_project("Cancel Render", "", "local")
    pid = proj["id"]
    vid = _make_tiny_mp4(data_dir / "projects" / pid / "source.mp4", duration=4.0)
    store.update_project(pid, video_path=str(vid), duration=4.0)
    cid = _call(svc, "create_clip", {"project_id": pid, "title": "CancelMe", "start": 0.0, "end": 4.0})["data"]["clip_id"]
    _call(svc, "set_caption_visibility", {"clip_id": cid, "expected_version": 1, "add_subtitles": False})

    started = threading.Event()
    orig_render = svc.api.render_clip
    def _slow_render(*args, cancel_event=None, **kwargs):
        started.set()
        for _ in range(50):
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelledError("cancelled")
            time.sleep(0.05)
        return orig_render(*args, cancel_event=cancel_event, **kwargs)

    monkeypatch.setattr(svc.api, "render_clip", _slow_render)
    job = _call(svc, "render_clip", {"clip_id": cid, "expected_version": 2, "idempotency_key": "cancel_r1"})["data"]
    assert started.wait(timeout=5.0)
    c_res = _call(svc, "cancel_job", {"job_id": job["job_id"]})
    assert "data" in c_res
    # Wait for worker thread to finish cancellation
    deadline = time.monotonic() + 5.0
    st = None
    while time.monotonic() < deadline:
        st = _call(svc, "get_job_status", {"job_id": job["job_id"]})["data"]
        if st["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert st["status"] == "cancelled"
    # Unfinished native export directory must be completely cleaned up
    native_dir = data_dir / "exports" / "native"
    assert not native_dir.exists() or list(native_dir.iterdir()) == []


# ---------------------------------------------------------------------------
# Hardening #3: Safe automatic cleanup of orphaned temp files after crash
# ---------------------------------------------------------------------------

def test_hardening_orphan_temp_cleanup_preserves_user_data(tmp_path: Path, monkeypatch):
    from vanta_backend.native.queue import cleanup_orphaned_temp_files

    svc, store, _, data_dir = _setup_isolated_service(tmp_path, monkeypatch)
    proj = store.create_project("Keep Me", "", "local")
    pid = proj["id"]
    pdir = data_dir / "projects" / pid
    pdir.mkdir(parents=True, exist_ok=True)

    # Valuable user data & caches that MUST be preserved
    src_mp4 = pdir / "source.mp4"
    src_mp4.write_bytes(b"real_source")
    wav_ok = pdir / "audio_16k.wav"
    wav_ok.write_bytes(b"real_wav")
    tr_ok = pdir / "transcript.json"
    tr_ok.write_text('{"segments":[]}', encoding="utf-8")
    model_cache = data_dir / "cache" / "yamnet.onnx"
    model_cache.write_bytes(b"model_weights")

    # Committed render that MUST be preserved (except its internal .work_clip scratch)
    good_rid = "a1b2c3d4e5f6"
    good_dir = data_dir / "exports" / "native" / good_rid
    (good_dir / ".work_clip").mkdir(parents=True, exist_ok=True)
    (good_dir / ".work_clip" / "trimmed.mp4").write_bytes(b"scratch")
    good_mp4 = good_dir / "clip.mp4"
    good_mp4.write_bytes(b"finished_clip")
    with sqlite3.connect(data_dir / "vanta.db") as db:
        db.execute("INSERT INTO native_renders VALUES(?,?,?,?,?,?,?)",
                   (good_rid, pid, "111111111111", 1, 0, "{}", time.time()))

    # Orphaned temp files that MUST be removed
    orphan_root_tmp = data_dir / "deadbeef.tmp"
    orphan_root_tmp.write_bytes(b"partial_atomic")
    orphan_wav_tmp = pdir / "audio_16k.tmp.wav"
    orphan_wav_tmp.write_bytes(b"partial_wav")
    orphan_render_dir = data_dir / "exports" / "native" / "deadbeef0000"
    orphan_render_dir.mkdir(parents=True, exist_ok=True)
    (orphan_render_dir / "clip.tmp.mp4").write_bytes(b"corrupt_partial")

    report = cleanup_orphaned_temp_files(store)
    assert report["removed_files"] >= 2
    assert report["removed_dirs"] >= 2

    # Orphans gone
    assert not orphan_root_tmp.exists()
    assert not orphan_wav_tmp.exists()
    assert not orphan_render_dir.exists()
    assert not (good_dir / ".work_clip").exists()

    # User data, finished clips, models, and DB preserved
    assert src_mp4.exists()
    assert wav_ok.exists()
    assert tr_ok.exists()
    assert model_cache.exists()
    assert good_mp4.exists()
    assert (data_dir / "vanta.db").exists()


# ---------------------------------------------------------------------------
# Hardening #5: Windows TOCTOU handle verification & share-mode lock
# ---------------------------------------------------------------------------

def test_hardening_windows_toctou_handle_verification(tmp_path: Path):
    good = _make_tiny_mp4(tmp_path / "toctou_ok.mp4", duration=2.0)
    with media.open_verified_readonly(good, [tmp_path]) as fh:
        hdr = fh.read(12)
        assert hdr[4:8] == b"ftyp"
        # While verified handle is open with FILE_SHARE_READ only, concurrent write/delete must fail on Windows
        if os.name == "nt":
            with pytest.raises(PermissionError):
                good.unlink()
            with pytest.raises(PermissionError):
                good.open("ab").close()


# ---------------------------------------------------------------------------
# Hardening #7: PyAV + Python 3.14 audio decoding compatibility
# ---------------------------------------------------------------------------

def test_hardening_pyav_python314_audio_decode_compat(tmp_path: Path):
    import numpy as np
    from vanta_backend.ai.transcriber import decode_audio_compat, install_faster_whisper_audio_patch

    mp4 = _make_tiny_mp4(tmp_path / "audio_test.mp4", duration=2.0)
    arr = decode_audio_compat(mp4, sampling_rate=16000)
    assert isinstance(arr, np.ndarray) and arr.dtype == np.float32
    assert len(arr) > 20000

    # Verify patched faster_whisper.audio.decode_audio works directly on string paths on Python 3.14 + av 19.1.0
    install_faster_whisper_audio_patch()
    import faster_whisper.audio as fwa
    arr2 = fwa.decode_audio(str(mp4), sampling_rate=16000)
    assert isinstance(arr2, np.ndarray) and arr2.dtype == np.float32
    assert len(arr2) > 20000


# ---------------------------------------------------------------------------
# Hardening #8: Worker graceful shutdown must be bounded (Windows wait_closed hang)
# ---------------------------------------------------------------------------

def test_hardening_worker_bounded_graceful_shutdown_and_descriptor_cleanup(tmp_path: Path, monkeypatch):
    import types
    import uvicorn
    import vanta

    captured = {}
    events = []

    class FakeServer:
        def __init__(self, config):
            captured["config"] = config

        def run(self, sockets=None):
            events.append("run")
            # Simulate descriptor created during lifespan startup
            fake_desc.write_bytes(b"active")

    class FakeExecutor:
        def shutdown(self, wait=True):
            events.append(("executor_shutdown", fake_desc.exists()))

    fake_desc = tmp_path / "runtime.dpapi"
    monkeypatch.setattr(vanta, "DATA_DIR", tmp_path)
    monkeypatch.setattr(vanta, "ensure_dirs", lambda: None)
    monkeypatch.setattr(vanta.bridge, "DESCRIPTOR", fake_desc)
    monkeypatch.setattr(uvicorn, "Server", FakeServer)

    from vanta_backend.api import server as api_mod
    monkeypatch.setattr(api_mod, "_EXECUTOR", FakeExecutor())

    args = types.SimpleNamespace(port=0, headless=False)
    vanta.worker(args)

    cfg = captured["config"]
    assert cfg.timeout_graceful_shutdown is not None, "timeout_graceful_shutdown must be bounded to avoid Windows wait_closed() hang"
    assert 1 <= cfg.timeout_graceful_shutdown <= 10
    assert not fake_desc.exists(), "runtime.dpapi must be removed on worker exit"
    assert ("executor_shutdown", False) in events, "runtime.dpapi should be unlinked before waiting for executor shutdown"


