"""Unit & integration tests for VANTA Clips core, analyzer, video pipeline, and API."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from vanta_backend.ai.analyzer import analyze_moments, search_moments_by_query
from vanta_backend.ai.providers import LLMConfig, UnifiedLLMClient
from vanta_backend.api.server import app
from vanta_backend.core.hardware import get_system_status, pick_whisper_config
from vanta_backend.core.jobs import JobStore
from vanta_backend.core.secrets import SecretStore, redact_secret
from vanta_backend.ingest.chat import analyze_chat_heatmap
from vanta_backend.video.sfx import ensure_sfx_pack
from vanta_backend.video.subtitles import generate_word_highlight_ass


def test_hardware_detection():
    st = get_system_status()
    assert st.ram_total_gb > 0
    model, dev, ctype = pick_whisper_config("medium", use_cuda=True)
    assert model == "medium"
    assert dev in ("cuda", "cpu")
    assert ctype in ("int8_float16", "int8")


def test_secrets_dpapi_and_redaction(tmp_path: Path):
    store = SecretStore(tmp_path / "sec.dpapi")
    store.set_secret("openai_api_key", "sk-test-1234567890")
    assert store.get_secret("openai_api_key") == "sk-test-1234567890"
    flags = store.list_configured()
    assert flags["openai_api_key"] is True
    assert "sk-test-1234567890" not in json.dumps(flags)
    assert "***REDACTED***" in redact_secret("Error with sk-test-1234567890", "sk-test-1234567890")


def test_job_crash_recovery(tmp_path: Path):
    js = JobStore(tmp_path / "test.db")
    proj = js.create_project("Test Stream", "https://twitch.tv/videos/123", "twitch")
    job = js.create_job("pipeline", "https://twitch.tv/videos/123", project_id=proj["id"])
    js.update_job(job["id"], status="running", stage="transcribing", checkpoint={"ingested": True})
    rec = js.mark_interrupted_on_startup()
    assert len(rec) == 1
    assert rec[0]["status"] == "interrupted"
    assert rec[0]["checkpoint"]["ingested"] is True


def test_analyzer_russian_mc_and_cs2(tmp_path: Path):
    chat_file = tmp_path / "chat.json"
    chat_file.write_text(
        json.dumps([
            {"offset_sec": 12.0, "user": "u1", "text": "АХАХАХ КРИПЕР ВЗОРВАЛ ДОМ", "emotes": 2},
            {"offset_sec": 14.0, "user": "u2", "text": "KEKW", "emotes": 1},
            {"offset_sec": 55.0, "user": "u3", "text": "CLUTCH 1v4 AWP!", "emotes": 1},
        ]),
        encoding="utf-8",
    )
    heat = analyze_chat_heatmap(chat_file, 90.0)
    assert len(heat) > 0

    transcript = {
        "duration": 90.0,
        "segments": [
            {"start": 5.0, "end": 12.0, "text": "Смотри я строю дом в майнкрафт, а там крипер сзади!"},
            {"start": 12.0, "end": 22.0, "text": "Ахахах офигеть он взорвал всё! Это жесть прикол!"},
            {"start": 45.0, "end": 56.0, "text": "Ребята, это клатч 1v4 с авик на миду в CS2, хэдшот!"},
            {"start": 56.0, "end": 65.0, "text": "Не может быть, легенда! Бомба разминирована!"},
        ],
    }
    wav_dummy = tmp_path / "missing.wav"
    res = analyze_moments(transcript, wav_dummy, heat, game_hint="auto")
    assert len(res["moments"]) >= 2
    assert res["moments"][0]["score"] > 30.0

    hits = search_moments_by_query(transcript, "крипер", duration=90.0)
    assert len(hits) >= 1
    assert "крипер" in hits[0]["text"].lower()


def test_local_mode_blocks_cloud_provider():
    cfg = LLMConfig(mode="local", provider="openai", model="gpt-4o-mini", base_url="https://api.openai.com/v1")
    client = UnifiedLLMClient(cfg)
    ok, msg = client.is_available()
    assert ok is False
    assert "local" in msg.lower()


def test_subtitles_and_sfx(tmp_path: Path):
    tr = {
        "segments": [
            {
                "start": 1.0,
                "end": 3.0,
                "text": "Привет мир",
                "words": [
                    {"word": "Привет", "start": 1.0, "end": 1.8},
                    {"word": "мир", "start": 1.9, "end": 2.8},
                ],
            }
        ]
    }
    ass = generate_word_highlight_ass(tr, 0.0, 5.0, tmp_path / "test.ass")
    txt = ass.read_text(encoding="utf-8-sig")
    assert "Dialogue:" in txt
    assert "Привет" in txt
    pack = ensure_sfx_pack()
    assert pack["whoosh"].exists() and pack["pop"].exists() and pack["impact"].exists()


def test_api_health_and_hardware():
    client = TestClient(app)
    r1 = client.get("/api/health")
    assert r1.status_code == 200 and r1.json()["ok"] is True
    r2 = client.get("/api/hardware")
    assert r2.status_code == 200
    assert "gpu" in r2.json()
