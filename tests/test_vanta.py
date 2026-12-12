"""Comprehensive unit & integration tests for VANTA Clips Stage 2."""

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
from vanta_backend.services.telegram_bot import send_message_to_telegram
from vanta_backend.video.sfx import ensure_sfx_pack
from vanta_backend.video.subtitles import SUBTITLE_PRESETS, generate_word_highlight_ass


def test_hardware_detection():
    st = get_system_status()
    assert st.ram_total_gb > 0
    assert st.gpu.temperature_c >= 0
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


def test_job_crash_recovery_and_agent_history(tmp_path: Path):
    js = JobStore(tmp_path / "test.db")
    proj = js.create_project("Test Stream", "https://twitch.tv/videos/123", "twitch")
    job = js.create_job("pipeline", "https://twitch.tv/videos/123", project_id=proj["id"])
    js.update_job(job["id"], status="running", stage="transcribing", checkpoint={"ingested": True})
    rec = js.mark_interrupted_on_startup()
    assert len(rec) == 1
    assert rec[0]["status"] == "interrupted"
    assert rec[0]["checkpoint"]["ingested"] is True

    js.add_agent_message(proj["id"], "user", "Смонтируй клип")
    js.add_agent_message(proj["id"], "assistant", "Готово", [{"tool": "create_and_render_clip"}])
    hist = js.list_agent_messages(proj["id"])
    assert len(hist) == 2
    assert hist[1]["trace"][0]["tool"] == "create_and_render_clip"


def test_analyzer_multilevel_and_antinoise(tmp_path: Path):
    chat_file = tmp_path / "chat.json"
    chat_file.write_text(
        json.dumps([
            {"offset_sec": 12.0, "user": "u1", "text": "АХАХАХ КРИПЕР ВЗОРВАЛ ДОМ", "emotes": 2},
            {"offset_sec": 14.0, "user": "u2", "text": "KEKW ОРУ", "emotes": 2},
            {"offset_sec": 92.0, "user": "u3", "text": "CLUTCH 1v4 AWP ЛЕГЕНДА!", "emotes": 2},
        ]),
        encoding="utf-8",
    )
    heat = analyze_chat_heatmap(chat_file, 140.0)
    assert len(heat) > 0
    assert any(b["laughs"] > 0 for b in heat)

    transcript = {
        "duration": 140.0,
        "segments": [
            # High-value humor + sarcasm + MC event
            {"start": 4.0, "end": 12.0, "text": "Смотри, я строю идеальный дом для прислуг в майнкрафт, ну конечно, ничего же не случится!"},
            {"start": 12.0, "end": 24.0, "text": "Ахахах офигеть крипер сзади взорвал всё! Спасибо игра, очень неожиданно, вот это прикол!"},
            # Monotonous MC building (should score much lower)
            {"start": 45.0, "end": 58.0, "text": "Ставлю блок сюда, копаю землю, рублю дерево, крафчу верстак, ставлю сундук и факел на стену."},
            {"start": 58.0, "end": 70.0, "text": "Ставлю блок, кирка, лопата, ступеньки, крыша, забор, печка, сундук."},
            # High-value CS2 clutch + emotion
            {"start": 85.0, "end": 97.0, "text": "Подожди, это клатч 1v4 с авик! Не может быть, прострел через стену, хэдшот!"},
            {"start": 97.0, "end": 108.0, "text": "Жесть, ниндзя дефьюз! Вы видели это? Легенда, просто невероятно!"},
            # Routine CS2 callout (should score lower)
            {"start": 118.0, "end": 132.0, "text": "Иду мид, кидаю смок, флешку, дал инфу, дефолт, закуп, эко раунд, минус один."},
        ],
    }
    wav_dummy = tmp_path / "missing.wav"
    res = analyze_moments(transcript, wav_dummy, heat, game_hint="auto", top_k=5)
    assert len(res["moments"]) >= 2
    top = res["moments"][0]
    assert top["score"] > 45.0
    assert "score_breakdown" in top
    assert "explanation" in top and len(top["explanation"]) > 10
    # Top moment must be one of the genuine highlights, not monotonous building
    assert "верстак" not in top["text"].lower()

    # Stemming & synonym search
    hits_stem = search_moments_by_query(transcript, "крипера", duration=140.0)
    assert len(hits_stem) >= 1
    hits_syn = search_moments_by_query(transcript, "сарказм", duration=140.0)
    assert len(hits_syn) >= 1


def test_local_mode_blocks_cloud_and_provider_test():
    cfg = LLMConfig(mode="local", provider="openai", model="gpt-4o-mini", base_url="https://api.openai.com/v1")
    client = UnifiedLLMClient(cfg)
    ok, msg = client.is_available()
    assert ok is False
    assert "local" in msg.lower()
    t_res = client.test_connection()
    assert t_res["ok"] is False


def test_subtitles_presets_censor_and_sfx(tmp_path: Path):
    tr = {
        "segments": [
            {
                "start": 1.0,
                "end": 3.5,
                "text": "Привет блять мир",
                "words": [
                    {"word": "Привет", "start": 1.0, "end": 1.8},
                    {"word": "блять", "start": 1.9, "end": 2.6},
                    {"word": "мир", "start": 2.7, "end": 3.5},
                ],
            }
        ]
    }
    for preset in SUBTITLE_PRESETS:
        ass = generate_word_highlight_ass(tr, 0.0, 5.0, tmp_path / f"{preset}.ass", preset=preset, censor_profanity=True)
        txt = ass.read_text(encoding="utf-8-sig")
        assert "Dialogue:" in txt
        assert "б***" in txt.lower()
        assert "блять" not in txt.lower()

    pack = ensure_sfx_pack()
    for key in ("whoosh", "pop", "impact", "riser", "ding"):
        assert pack[key].exists() and pack[key].stat().st_size > 100


def test_telegram_missing_config_graceful(tmp_path: Path):
    store = SecretStore(tmp_path / "empty.dpapi")
    res = send_message_to_telegram("hello", "", secrets=store)
    assert res["ok"] is False


def test_api_endpoints_and_frontend_mount():
    client = TestClient(app)
    r1 = client.get("/api/health")
    assert r1.status_code == 200 and r1.json()["ok"] is True
    r2 = client.get("/api/hardware")
    assert r2.status_code == 200 and "gpu" in r2.json()
    r3 = client.get("/api/presets")
    assert r3.status_code == 200
    assert "obsidian_minimal" in r3.json()["subtitle_presets"]
    assert "vanta_obsidian" in r3.json()["style_templates"]
    r4 = client.get("/")
    assert r4.status_code == 200
    assert "html" in r4.text.lower()


def test_branding_profile_templates_safe_zones_and_overlays(tmp_path: Path) -> None:
    from vanta_backend.core.branding import (
        check_safe_zone,
        clamp_layer_to_safe_zone,
        compose_smart_overlays,
        delete_template,
        duplicate_template,
        list_templates,
        make_overlay_layer,
        resolve_overlay_placeholders,
        save_template,
    )
    from vanta_backend.video.overlays import render_text_layer_png

    # 1. Safe zone violation & auto-fix
    bad_layer = make_overlay_layer(role="twitch", text="Twitch: @diinjka", x=0.01, y=0.90)
    chk = check_safe_zone(bad_layer, "tiktok")
    assert not chk["safe"]
    assert len(chk["issues"]) >= 1
    fixed = clamp_layer_to_safe_zone(bad_layer, "tiktok")
    assert check_safe_zone(fixed, "tiktok")["safe"]

    # 2. Placeholder resolution with Streamer Profile
    prof = {"twitch_nick": "diinjka", "tiktok_nick": "@diinjka_tt", "youtube_channel": "", "telegram_channel": "@diinjka_tg", "preferred_font": "Segoe UI"}
    ov = [make_overlay_layer(role="twitch", text="Twitch: {twitch}")]
    resolved = resolve_overlay_placeholders(ov, prof)
    assert len(resolved) == 1
    assert resolved[0]["text"] == "Twitch: @diinjka"

    # 3. Smart AI composition
    smart = compose_smart_overlays(prof, mode="dynamic", platform="tiktok", has_webcam=False, game="minecraft", clip_title="Крипер сзади!")
    assert len(smart) >= 1
    assert all(check_safe_zone(l, "tiktok")["safe"] for l in smart)

    # 4. Pillow RGBA overlay PNG render
    out_png = tmp_path / "badge.png"
    p, w, h = render_text_layer_png(resolved[0], 1080, 1920, out_png, shimmer_phase=0.4)
    assert p.exists() and w > 40 and h > 20

    # 5. Custom Templates CRUD
    created = save_template({"name": "Pytest Custom Template", "aspect": "9:16", "layout": "blur", "overlays": ov})
    assert any(t["id"] == created["id"] for t in list_templates())
    dup = duplicate_template(created["id"])
    assert dup is not None and dup["id"] != created["id"]
    assert delete_template(created["id"]) is True
    assert delete_template(dup["id"]) is True


def test_agent_local_nlu_and_new_api_endpoints() -> None:
    from fastapi.testclient import TestClient
    from vanta_backend.ai.agent import VantaAgent
    from vanta_backend.ai.providers import LLMConfig
    from vanta_backend.api.server import app
    from vanta_backend.core.jobs import JobStore

    agent = VantaAgent(JobStore(), LLMConfig("local", "ollama", "qwen2.5:7b", "http://127.0.0.1:11434/v1"), {})
    p1 = agent._parse_local_params("Добавь мой ник Twitch, сделай субтитры крупнее и убери начало клипа на 4 сек")
    assert p1.get("add_twitch_nick") is True
    assert p1.get("subtitle_scale", 1.0) > 1.2
    assert p1.get("trim_start_delta") == 4.0

    p2 = agent._parse_local_params("Убери лишние звуковые эффекты и сделай другой вариант монтажа")
    assert p2.get("sfx_style") == "none"
    assert p2.get("alternative_variant") is True

    client = TestClient(app)
    assert client.get("/api/profile").status_code == 200
    assert client.get("/api/templates").status_code == 200
    assert client.get("/api/branding/meta").status_code == 200
    assert client.get("/api/diagnostics").status_code == 200
    assert client.get("/api/storage/stats").status_code == 200
    assert client.get("/api/autopilot/status").status_code == 200
    assert client.get("/api/clips").status_code == 200


def test_vanta_moment_intelligence_timeline_feedback_and_sparse_chat(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from vanta_backend.ai.moment_intelligence import (
        COMPONENT_LICENSES,
        TimelineEvent,
        UnifiedTimeline,
        compute_preference_delta,
        deduplicate_moments,
    )
    from vanta_backend.api.server import app
    from vanta_backend.core.jobs import JobStore

    # 1. Unified multimodal timeline query & counts
    tl = UnifiedTimeline(120.0)
    tl.add(TimelineEvent(10.0, 14.0, "vad", "speech_active", 0.9))
    tl.add(TimelineEvent(11.0, 12.0, "audio_event", "laughter_burst", 0.85))
    tl.add(TimelineEvent(12.0, 13.0, "ocr", "clutch_ace", 0.95))
    assert len(tl.query(9.0, 15.0)) == 3
    assert tl.summary_counts()["ocr"] == 1
    assert len(COMPONENT_LICENSES) >= 8

    # 2. Duplicate elimination (time + text similarity)
    dups = [
        {"start": 10.0, "end": 30.0, "score": 90.0, "text": "ахахах крипер взорвал весь дом ребята"},
        {"start": 12.0, "end": 32.0, "score": 88.0, "text": "крипер взорвал дом"},
        {"start": 80.0, "end": 100.0, "score": 82.0, "text": "ахахах крипер взорвал весь дом ребята"},
        {"start": 140.0, "end": 165.0, "score": 79.0, "text": "клатч один в три на миду идеальный выстрел"},
    ]
    cleaned = deduplicate_moments(dups, max_count=10)
    assert len(cleaned) == 2

    # 3. Like / Dislike preference persistence & ranking delta
    store = JobStore(tmp_path / "pref.db")
    store.save_clip_feedback("c_like", 1, "p1", {"humor": 0.9, "ocr": 0.1})
    store.save_clip_feedback("c_dislike", -1, "p1", {"humor": 0.1, "ocr": 0.9})
    weights = store.get_preference_weights()
    assert weights["humor"] > 0
    assert weights["ocr"] < 0
    d_funny = compute_preference_delta({"score_breakdown": {"humor_sarcasm": 90}, "modality_scores": {"ocr": 0}}, weights)
    d_ocr = compute_preference_delta({"score_breakdown": {"humor_sarcasm": 0}, "modality_scores": {"ocr": 90}}, weights)
    assert d_funny > d_ocr

    # 4. API endpoints for feedback & intelligence status
    client = TestClient(app)
    r_st = client.get("/api/intelligence/status")
    assert r_st.status_code == 200
    assert r_st.json()["engine"] == "VANTA Moment Intelligence"
    assert r_st.json()["free_only"] is True
    r_fb = client.post("/api/clips/test_clip_fb/feedback", json={"rating": 1, "features": {"humor": 0.8}})
    assert r_fb.status_code == 200 and r_fb.json()["ok"] is True


def test_free_only_guard_yamnet_comedy_cues_and_quota_api():
    """Verify strict Free Only guard, Russian/English comedy cues, YAMNet/MediaPipe presence, and quota API."""
    import numpy as np
    from fastapi.testclient import TestClient

    from vanta_backend.ai.moment_intelligence import (
        YAMNET_ONNX_PATH,
        BLAZEFACE_TFLITE_PATH,
        compute_exclamation_score,
        compute_repetition_score,
        compute_wordless_laughter_energy,
    )
    from vanta_backend.ai.providers import LLMConfig, UnifiedLLMClient, _is_gemini_model_verified_free, _is_openrouter_model_verified_free
    from vanta_backend.api.server import app

    # 1. Strict Free Only verification
    assert _is_gemini_model_verified_free("gemini-2.5-flash") is True
    assert _is_gemini_model_verified_free("gemini-neon") is False
    assert _is_gemini_model_verified_free("gemini-2.5-pro") is False
    assert _is_openrouter_model_verified_free({"id": "google/gemma-4-31b-it:free", "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"output_modalities": ["text"]}}) is True
    assert _is_openrouter_model_verified_free({"id": "openai/gpt-4o", "pricing": {"prompt": "0.005", "completion": "0.015"}}) is False
    assert _is_openrouter_model_verified_free({"id": "fake/paid-named:free", "pricing": {"prompt": "0.001", "completion": "0.001"}}) is False

    # OpenAI & Anthropic must be hard-blocked in Free Only mode
    ok_oai, msg_oai = UnifiedLLMClient(LLMConfig("cloud", "openai", "gpt-4o-mini", "https://api.openai.com/v1", free_only=True)).is_available()
    assert ok_oai is False and "Free Only" in msg_oai
    ok_gem_paid, _ = UnifiedLLMClient(LLMConfig("cloud", "gemini", "gemini-2.5-pro", "https://generativelanguage.googleapis.com/v1beta", free_only=True)).is_available()
    assert ok_gem_paid is False

    # 2. Russian + English comedy cues (adapted from streamclip-ai, MIT)
    assert compute_repetition_score("Нет нет нет, стоп стоп! Что это, что это?") > 0.6
    assert compute_repetition_score("Обычное спокойное предложение без повторов.") == 0.0
    assert compute_exclamation_score([{"text": "ЧТО?!"}, {"text": "Серьёзно?!"}, {"text": "Беги!"}]) == 1.0

    # Wordless laughter right after speech (loud at t=3..4s right after segment ending at 2.5s)
    rms = np.array([0.1, 0.2, 0.2, 0.8, 0.75, 0.1], dtype=np.float32)
    segs = [{"start": 0.5, "end": 2.5, "text": "Смотри сейчас упадёт"}]
    assert compute_wordless_laughter_energy(rms, segs, 0.0, 6.0) >= 0.9

    # 3. Cached real neural models exist
    assert YAMNET_ONNX_PATH.exists() and YAMNET_ONNX_PATH.stat().st_size > 1_000_000
    assert BLAZEFACE_TFLITE_PATH.exists() and BLAZEFACE_TFLITE_PATH.stat().st_size > 100_000

    # 4. Quota API endpoint
    client = TestClient(app)
    r_q = client.get("/api/ai/quota")
    assert r_q.status_code == 200
    assert "cache_entries" in r_q.json()


def test_free_gemini_default_and_auto_upgrade():
    from vanta_backend.ai.providers import LLMConfig, PROVIDER_DEFAULTS, UnifiedLLMClient
    from vanta_backend.api.server import _build_llm_cfg
    from vanta_backend.config import DEFAULT_SETTINGS

    # Free intelligent mode is default
    assert DEFAULT_SETTINGS["free_only"] is True
    assert DEFAULT_SETTINGS["ai_mode"] == "hybrid"
    assert DEFAULT_SETTINGS["ai_provider"] == "gemini"
    assert DEFAULT_SETTINGS["ai_model"] == "gemini-3.5-flash"
    assert PROVIDER_DEFAULTS["gemini"]["default_model"] == "gemini-3.5-flash"

    # 1.4.0 enforces no silent model switching: explicit gemini-2.5-flash is preserved
    preserved = _build_llm_cfg({"ai_mode": "hybrid", "free_only": True, "ai_provider": "gemini", "ai_model": "gemini-2.5-flash"})
    assert preserved.model == "gemini-2.5-flash"

    # Paid models are strictly blocked in Free Only mode
    for paid_model in ("gemini-3.1-pro-preview", "gemini-2.5-pro", "gemini-4-neon", "gemini-4-argon"):
        ok, _ = UnifiedLLMClient(LLMConfig("hybrid", "gemini", paid_model, "https://example.invalid", free_only=True)).is_available()
        assert not ok, f"Paid model {paid_model} must be blocked"


def test_vanta_1_1_studio_layouts_captions_banners_motion_director(tmp_path: Path):
    """Verify VANTA Clips 1.1: 9 Layouts x 4 Formats, 12 Smart Captions (zero clipping), 24 Banners, Motion Studio, AI Director 2.0, and Studio API."""
    from fastapi.testclient import TestClient
    from vanta_backend.ai.director import build_director_plan, normalize_layout_id
    from vanta_backend.api.server import app
    from vanta_backend.video.banners import BANNER_PRESETS, render_banner_png, render_banner_thumbnail_bytes
    from vanta_backend.video.layouts import EXPORT_FORMATS, LAYOUT_CATALOG, compute_layout_geometry
    from vanta_backend.video.motion_studio import MOTION_EFFECTS, STICKER_CATALOG, STICKER_CATEGORIES, render_sticker_animated_webp_bytes
    from vanta_backend.video.subtitles import SUBTITLE_PRESETS, generate_word_highlight_ass, measure_subtitle_bounds

    # 1. 9 Layouts + 4 Export Formats + exact 1080x608 geometry for fit_16_9 inside 9:16
    assert len(LAYOUT_CATALOG) == 9
    assert set(EXPORT_FORMATS.keys()) == {"9:16", "16:9", "1:1", "4:5"}
    geom_fit = compute_layout_geometry("fit_16_9", aspect="9:16", src_w=1920, src_h=1080)
    assert geom_fit["canvas_w"] == 1080 and geom_fit["canvas_h"] == 1920
    assert geom_fit["boxes"]["game"]["w"] == 1080 and geom_fit["boxes"]["game"]["h"] == 608

    # Never create fake webcam layout when has_webcam=False
    assert normalize_layout_id("top_cam", has_webcam=False, game_hint="minecraft") == "blur_backdrop"
    assert normalize_layout_id("circle_cam", has_webcam=True, game_hint="minecraft") == "circle_cam"

    # 2. Smart Captions: >= 12 styles, max 2 lines, zero horizontal clipping even for long Russian words
    assert len(SUBTITLE_PRESETS) >= 12
    long_tr = {
        "segments": [
            {
                "start": 0.5,
                "end": 4.5,
                "text": "Сколько планируешь заканчивать сегодняшнюю трансляцию ребята",
                "words": [
                    {"word": "Сколько", "start": 0.5, "end": 1.1},
                    {"word": "планируешь", "start": 1.1, "end": 1.8},
                    {"word": "заканчивать", "start": 1.8, "end": 2.6},
                    {"word": "сегодняшнюю", "start": 2.6, "end": 3.4},
                    {"word": "трансляцию", "start": 3.4, "end": 4.0},
                    {"word": "ребята", "start": 4.0, "end": 4.5},
                ],
            }
        ]
    }
    bounds = measure_subtitle_bounds(long_tr, 0.0, 5.0, width=1080, height=1920, preset="viral_white_yellow", layout_id="blur_backdrop")
    assert bounds["clipped"] is False
    assert bounds["max_simultaneous_lines"] <= 2
    ass_out = generate_word_highlight_ass(long_tr, 0.0, 5.0, tmp_path / "smart.ass", preset="viral_white_yellow", layout_id="blur_backdrop")
    ass_txt = ass_out.read_text(encoding="utf-8-sig")
    assert "WrapStyle: 0" in ass_txt

    # 3. Social Banners: curated professional Twitch + TikTok + Telegram presets, real PNG render
    twitch_banners = [k for k, v in BANNER_PRESETS.items() if v["platform"] == "twitch"]
    assert len(twitch_banners) >= 9
    img, bw, bh = render_banner_png({"preset": "twitch_purple_white", "nick": "diinjka"}, out_png=tmp_path / "b.png")
    assert (tmp_path / "b.png").exists() and bw > 120 and bh > 40
    thumb = render_banner_thumbnail_bytes("twitch_obsidian_premium", nick="diinjka")
    assert thumb.startswith(b"\x89PNG")

    # 4. Motion Studio: >= 11 categories, 12 effects, animated WebP preview
    assert len(STICKER_CATEGORIES) >= 11
    assert len(MOTION_EFFECTS) == 12
    assert len(STICKER_CATALOG) >= 20
    webp = render_sticker_animated_webp_bytes("twitch_spin")
    assert webp[:4] == b"RIFF" and b"WEBP" in webp[:16]

    # 5. AI Director 2.0: no white flash, respects profile, never hardcoded nick when profile empty
    plan_with_prof = build_director_plan({"game": "minecraft", "moment_category": "humor", "score": 82}, profile={"twitch_nick": "@diinjka", "auto_apply_profile": True}, has_webcam=False)
    assert plan_with_prof["transition"] != "flash"
    assert plan_with_prof["layout_id"] in ("blur_backdrop", "fit_16_9")
    assert plan_with_prof["banners"][0]["nick"] == "diinjka"
    plan_empty = build_director_plan({"game": "cs2", "moment_category": "fail", "score": 80}, profile={"twitch_nick": "", "auto_apply_profile": True}, has_webcam=False)
    assert plan_empty["banners"] == []

    # 6. Studio 1.1 API endpoints
    client = TestClient(app)
    r_cat = client.get("/api/studio/catalog")
    assert r_cat.status_code == 200
    body = r_cat.json()
    assert len(body["layouts"]) == 9
    assert len(body["subtitle_styles"]) >= 12
    assert len(body["banner_presets"]) >= 20
    assert client.get("/api/studio/banners/preview/twitch_purple_white").status_code == 200
    assert client.get("/api/studio/stickers/preview/twitch_spin").status_code == 200
    assert client.post("/api/studio/director/plan", json={"mode": "auto", "has_webcam": False, "game": "minecraft"}).status_code == 200


def test_vanta_1_1_1_visual_quality_framing_sync_qc21(tmp_path: Path):
    """Verify VANTA Clips 1.1.1: Adaptive Smart Framing, zero-jump captions, official brand banners, no auto-meme spam, and Visual QC 2.1."""
    from vanta_backend.ai.director import build_director_plan
    from vanta_backend.video.banners import render_banner_png
    from vanta_backend.video.layouts import compute_layout_geometry
    from vanta_backend.video.motion_studio import render_sticker_asset
    from vanta_backend.video.subtitles import generate_word_highlight_ass

    # 1. Adaptive zoom geometry preserves aspect ratio (zero stretch) and expands viewport height
    g_full = compute_layout_geometry("blur_backdrop", aspect="9:16", src_w=1920, src_h=1080, game_zoom=1.0)
    g_zoom = compute_layout_geometry("blur_backdrop", aspect="9:16", src_w=1920, src_h=1080, game_zoom=1.32)
    assert g_full["boxes"]["game"]["h"] == 608
    assert g_zoom["boxes"]["game"]["h"] > 750 and g_zoom["boxes"]["game"]["fit"] == "cover"

    # 2. Never fabricate fake webcam ROI when no real webcam exists
    g_cam = compute_layout_geometry("top_cam", aspect="9:16", face_info={"is_real_webcam": False})
    assert g_cam["has_verified_cam1"] is False

    # 3. Smart Captions zero-jump on multi-word lines (no per-word fscx110 jump!)
    tr = {
        "segments": [
            {
                "start": 0.2,
                "end": 1.8,
                "text": "Вот это момент",
                "words": [
                    {"word": "Вот", "start": 0.2, "end": 0.6},
                    {"word": "это", "start": 0.6, "end": 1.0},
                    {"word": "момент", "start": 1.0, "end": 1.8},
                ],
            }
        ]
    }
    ass_p = generate_word_highlight_ass(tr, 0.0, 2.5, tmp_path / "zero_jump.ass", preset="viral_white_yellow")
    txt = ass_p.read_text(encoding="utf-8-sig")
    assert "\\fscx110" not in txt
    assert "\\be1" in txt

    # 4. Official brand banners for Twitch, TikTok, Telegram + empty nick rejection
    for preset_id, nick in [("twitch_purple_white", "diinjka"), ("tiktok_black", "diinjka"), ("telegram_blue", "diinjka_live")]:
        _, w, h = render_banner_png({"preset": preset_id, "nick": nick}, out_png=tmp_path / f"{preset_id}.png")
        assert w > 140 and h > 44
    try:
        render_banner_png({"preset": "twitch_purple_white", "nick": ""})
        assert False, "Empty nick must be rejected"
    except ValueError:
        pass

    # 5. Motion Studio builds lossless animated APNG for LIVE & 3D spin
    apng_p, aw, ah, is_anim = render_sticker_asset({"sticker_id": "live_pulse"}, tmp_path / "live_test")
    assert is_anim is True and apng_p.suffix == ".apng" and apng_p.exists() and aw > 64

    # 6. AI Director 2.1 never auto-spams random "АХАХА!" / "ЧТО?!" stickers
    plan = build_director_plan(
        {"game": "minecraft", "moment_category": "humor", "score": 90.0},
        profile={"twitch_nick": "@diinjka", "auto_apply_profile": True},
        has_webcam=False,
    )
    assert plan["stickers"] == []


def test_vanta_1_1_2_final_visual_polish(tmp_path):
    """Verify VANTA Clips 1.1.2 features: active-word rounded pill ASS, webcam dedup crop,
    adaptive banner enlargement, rotating real-profile banners, and temporal QC overlap."""
    from vanta_backend.video.banners import build_rotating_profile_banners, compute_adaptive_banner_scale
    from vanta_backend.video.layouts import compute_layout_geometry
    from vanta_backend.video.subtitles import SUBTITLE_PRESETS, generate_word_highlight_ass
    from vanta_backend.video.visual_qc import _times_overlap

    # 1. Active-word rounded pill subtitle presets emit non-negative \p1 pill on Layer 0 + text on Layer 1
    for pill_id in ("active_word_pill", "pill_viral_yellow", "pill_neon_mint"):
        assert pill_id in SUBTITLE_PRESETS and SUBTITLE_PRESETS[pill_id].get("pill_highlight") is True
    tr = {
        "segments": [
            {
                "start": 0.0,
                "end": 2.0,
                "text": "Вот это победа",
                "words": [
                    {"word": "Вот", "start": 0.1, "end": 0.5},
                    {"word": "это", "start": 0.5, "end": 0.9},
                    {"word": "победа", "start": 0.9, "end": 1.8},
                ],
            }
        ]
    }
    ass_p = generate_word_highlight_ass(tr, 0.0, 2.2, tmp_path / "pill.ass", preset="active_word_pill")
    ass_txt = ass_p.read_text(encoding="utf-8-sig")
    assert "Dialogue: 0," in ass_txt and "\\p1" in ass_txt
    assert "Dialogue: 1," in ass_txt and "\\an5\\pos(" in ass_txt

    # 2. Webcam deduplication cleanly excludes cam1/cam2 from game source crop (no opaque boxes!)
    geom_top = compute_layout_geometry(
        "top_cam",
        aspect="9:16",
        cam1_crop={"x": 0.01, "y": 0.65, "w": 0.28, "h": 0.30},
    )
    assert geom_top["cam_deduplicated"] is True
    g_crop = geom_top["boxes"]["game"]["src_crop"]
    assert g_crop is not None and g_crop["x"] >= 0.29

    geom_dual = compute_layout_geometry(
        "dual_cam",
        aspect="9:16",
        cam1_crop={"x": 0.01, "y": 0.02, "w": 0.27, "h": 0.27},
        cam2_crop={"x": 0.72, "y": 0.02, "w": 0.27, "h": 0.27},
    )
    assert geom_dual["cam_deduplicated"] is True
    assert geom_dual["boxes"]["game"]["src_crop"]["y"] >= 0.29

    # 3. Adaptive banner enlargement (+20-26% when safe, zero overlap with gameplay)
    geom_blur = compute_layout_geometry("blur_backdrop", aspect="9:16", game_zoom=1.0)
    eff_s, eff_y = compute_adaptive_banner_scale(
        {"platform": "twitch", "preset": "twitch_purple_white", "nick": "diinjka", "y": 0.20, "scale": 1.0},
        "blur_backdrop",
        geom_blur,
        1080,
        1920,
    )
    assert 1.20 <= eff_s <= 1.30
    assert eff_y < 0.32

    # 4. Rotating profile banners strictly use ONLY real saved handles (never fabricate missing platforms)
    rot_full = build_rotating_profile_banners(
        {"twitch_nick": "@diinjka", "tiktok_nick": "@diinjka", "telegram_channel": "@diinjka_live"},
        layout_id="blur_backdrop",
        aspect="9:16",
        clip_dur=28.0,
    )
    assert [b["platform"] for b in rot_full[:3]] == ["twitch", "tiktok", "telegram"]
    assert _times_overlap({"t0": rot_full[0]["start_sec"], "t1": rot_full[0]["start_sec"] + rot_full[0]["duration_sec"]},
                          {"t0": rot_full[1]["start_sec"], "t1": rot_full[1]["start_sec"] + rot_full[1]["duration_sec"]}) is False

    rot_partial = build_rotating_profile_banners(
        {"twitch_nick": "@only_twitch", "tiktok_nick": "", "telegram_channel": ""},
        layout_id="blur_backdrop",
        aspect="9:16",
        clip_dur=28.0,
    )
    assert len(rot_partial) == 1 and rot_partial[0]["platform"] == "twitch" and rot_partial[0]["nick"] == "only_twitch"


