"""VANTA AI Director 2.0 — Individual Clip Directing & Unified Composition Model.

Produces a structured editing and visual composition plan for every clip so that
preview and final FFmpeg export share a single source of truth (CompositionSpec).

Supports 3 modes:
  - auto     : AI Director picks optimal layout, Smart Captions, Social Banner (from profile),
               moderate Motion Studio sticker (only if it improves the clip), zoom, and audio polish.
  - template : Applies a saved template with profile placeholders resolved.
  - manual   : Preserves user overrides while keeping every parameter editable.
"""

from __future__ import annotations

import copy
from typing import Any

# Valid layout IDs matching VANTA Layout Studio (9 professional layouts)
VALID_LAYOUTS = (
    "fullscreen",
    "fit_16_9",
    "blur_backdrop",
    "circle_cam",
    "top_cam",
    "bottom_cam",
    "fixed_split",
    "dual_cam",
    "freeform",
)

WEBCAM_LAYOUTS = ("circle_cam", "top_cam", "bottom_cam", "fixed_split", "dual_cam")

# Legacy layout alias mapping for backward compatibility with 1.0 templates/requests
LEGACY_LAYOUT_MAP: dict[str, str] = {
    "split": "top_cam",
    "blur": "blur_backdrop",
    "face_track": "fullscreen",
    "full": "fullscreen",
}

VALID_ASPECTS = ("9:16", "16:9", "1:1", "4:5")

VALID_SUBTITLE_STYLES = (
    "active_word_pill",
    "pill_viral_yellow",
    "pill_neon_mint",
    "viral_white_yellow",
    "competitor_clean_bold",
    "obsidian_gold",
    "twitch_purple_pop",
    "neon_mint",
    "fire_punch",
    "cyber_ice",
    "obsidian_minimal",
    "karaoke_gold",
    "box_highlight",
    "cine_subtitle",
    "meme_impact",
)


def normalize_layout_id(
    layout: str | None,
    has_webcam: bool = False,
    game_hint: str = "auto",
    framing_plan: dict[str, Any] | None = None,
) -> str:
    """Resolve legacy layout names and guarantee no fake webcam layout when webcam is absent."""
    raw = str(layout or "auto").strip().lower()
    if raw in LEGACY_LAYOUT_MAP:
        raw = LEGACY_LAYOUT_MAP[raw]
    fp = framing_plan or {}
    if raw == "auto" or raw not in VALID_LAYOUTS:
        if has_webcam:
            return str(fp.get("recommended_layout") or "top_cam")
        rec = str(fp.get("recommended_layout") or "")
        if rec in VALID_LAYOUTS and rec not in WEBCAM_LAYOUTS:
            return rec
        return "blur_backdrop" if game_hint in ("minecraft", "cs2", "valorant") else "fit_16_9"
    # Never create a fake webcam region when the stream has no real webcam
    if not has_webcam and raw in WEBCAM_LAYOUTS:
        rec = str(fp.get("recommended_layout") or "")
        if rec in VALID_LAYOUTS and rec not in WEBCAM_LAYOUTS:
            return rec
        return "blur_backdrop" if game_hint in ("minecraft", "cs2", "valorant") else "fit_16_9"
    return raw


def _pick_profile_banner(profile: dict[str, Any], style_hint: str = "twitch_purple_white") -> dict[str, Any] | None:
    """Build a tasteful Social Banner spec from streamer profile (never hardcoded for other profiles)."""
    twitch = str(profile.get("twitch_nick") or "").strip()
    tiktok = str(profile.get("tiktok_nick") or "").strip()
    youtube = str(profile.get("youtube_channel") or "").strip()
    telegram = str(profile.get("telegram_channel") or "").strip()

    if twitch:
        nick = twitch.lstrip("@")
        return {
            "id": "auto_banner_twitch",
            "platform": "twitch",
            "preset": style_hint if style_hint.startswith("twitch_") else "twitch_purple_white",
            "nick": nick,
            "custom_text": "",
            "x": 0.5,  # centered horizontally by default in top studio area
            "y": 0.21,  # sits cleanly above centered 16:9 gameplay (which starts at y=0.342)
            "scale": 1.0,
            "opacity": 0.98,
            "timing_mode": "full",
            "start_sec": 0.0,
            "duration_sec": 999.0,
            "animation": "fade_in",
            "visible": True,
            "z_index": 20,
        }
    if tiktok:
        return {
            "id": "auto_banner_tiktok",
            "platform": "tiktok",
            "preset": "tiktok_capsule",
            "nick": tiktok.lstrip("@"),
            "custom_text": "",
            "x": 0.5,
            "y": 0.21,
            "scale": 1.0,
            "opacity": 0.98,
            "timing_mode": "full",
            "start_sec": 0.0,
            "duration_sec": 999.0,
            "animation": "fade_in",
            "visible": True,
            "z_index": 20,
        }
    if youtube:
        return {
            "id": "auto_banner_youtube",
            "platform": "youtube",
            "preset": "youtube_red_white",
            "nick": youtube.lstrip("@"),
            "custom_text": "",
            "x": 0.5,
            "y": 0.21,
            "scale": 1.0,
            "opacity": 0.98,
            "timing_mode": "full",
            "start_sec": 0.0,
            "duration_sec": 999.0,
            "animation": "fade_in",
            "visible": True,
            "z_index": 20,
        }
    if telegram:
        return {
            "id": "auto_banner_telegram",
            "platform": "telegram",
            "preset": "telegram_capsule",
            "nick": telegram.lstrip("@"),
            "custom_text": "",
            "x": 0.5,
            "y": 0.21,
            "scale": 1.0,
            "opacity": 0.98,
            "timing_mode": "full",
            "start_sec": 0.0,
            "duration_sec": 999.0,
            "animation": "fade_in",
            "visible": True,
            "z_index": 20,
        }
    return None


def _adjust_banner_y_for_layout(banner: dict[str, Any], layout_id: str, aspect: str) -> dict[str, Any]:
    """Place banner cleanly where it never collides with HUD, webcam, or safe zones."""
    b = copy.deepcopy(banner)
    if aspect == "9:16":
        if layout_id in ("fit_16_9", "blur_backdrop"):
            # Gameplay occupies y = 0.342 .. 0.658; top studio zone is 0.12 .. 0.31
            b["x"] = 0.5
            b["y"] = 0.225
        elif layout_id in ("top_cam", "fixed_split", "dual_cam"):
            # Place centered right on the split seam cleanly
            b["x"] = 0.5
            b["y"] = 0.135
        else:
            # fullscreen / circle_cam / bottom_cam: clean top-center inside safe zone
            b["x"] = 0.5
            b["y"] = 0.135
    elif aspect == "4:5":
        b["x"] = 0.5
        b["y"] = 0.11
    elif aspect == "1:1":
        b["x"] = 0.5
        b["y"] = 0.10
    else:  # 16:9
        b["x"] = 0.16
        b["y"] = 0.09
    return b


def build_director_plan(
    moment: dict[str, Any],
    profile: dict[str, Any] | None = None,
    has_webcam: bool = False,
    mode: str = "auto",  # auto | template | manual
    template: dict[str, Any] | None = None,
    aspect: str | None = None,
    manual_overrides: dict[str, Any] | None = None,
    framing_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a complete, structured AI Director 2.1 plan and Unified CompositionSpec.

    Gemini / AI Director chooses from the curated library of professional layouts, captions,
    official brand banners, and tasteful animations — never drawing logos or spamming meme stickers.
    """
    prof = profile or {}
    fp = framing_plan or {}
    bd = moment.get("score_breakdown") or {}
    game = str(moment.get("game") or "auto").lower()
    category = str(moment.get("moment_category") or "dialogue").lower()
    llm_dir = moment.get("llm_director_plan") or {}

    target_aspect = aspect or str(prof.get("export_format") or "9:16")
    if target_aspect not in VALID_ASPECTS:
        target_aspect = "9:16"
    safe_zone = str(prof.get("safe_zone_platform") or "tiktok")

    # 1. Adaptive Smart Framing layout selection (scene-aware, never one-size-fits-all!)
    llm_layout = llm_dir.get("layout_id")
    if llm_layout:
        layout_id = normalize_layout_id(llm_layout, has_webcam=has_webcam, game_hint=game, framing_plan=fp)
    elif fp.get("recommended_layout"):
        layout_id = normalize_layout_id(fp["recommended_layout"], has_webcam=has_webcam, game_hint=game, framing_plan=fp)
    elif has_webcam:
        layout_id = "top_cam" if category in ("humor", "dialogue", "sarcasm", "startle") else "circle_cam"
    elif game in ("cs2", "valorant") and category in ("game_highlight", "startle"):
        layout_id = "fullscreen"
    else:
        layout_id = "blur_backdrop"

    game_zoom = float(fp.get("recommended_zoom") or 1.0)
    if layout_id not in ("blur_backdrop", "fit_16_9"):
        game_zoom = 1.0

    # 2. Choose Smart Captions style (competitor-grade active-word rounded pill & zero horizontal jump)
    llm_sub = str(llm_dir.get("subtitle_style") or "").strip().lower()
    if llm_sub in VALID_SUBTITLE_STYLES:
        subtitle_preset = llm_sub
    elif category in ("humor", "sarcasm", "dialogue"):
        subtitle_preset = "active_word_pill"
    elif category in ("startle", "fail"):
        subtitle_preset = "pill_viral_yellow"
    elif category == "game_highlight":
        subtitle_preset = "pill_neon_mint"
    else:
        subtitle_preset = "active_word_pill"

    # 3. Choose curated professional Social Banner(s) from real streamer profile (supports Twitch/TikTok/Telegram rotation!)
    llm_banner_style = str(llm_dir.get("banner_style") or "").strip().lower()
    if not llm_banner_style:
        if layout_id in ("fit_16_9", "blur_backdrop"):
            llm_banner_style = "twitch_purple_white"
        elif layout_id == "fullscreen":
            llm_banner_style = "twitch_compact"
        else:
            llm_banner_style = "twitch_purple"

    clip_dur_est = max(5.0, float(moment.get("end", 30.0)) - float(moment.get("start", 0.0)))
    rotate_banners = bool(prof.get("rotate_banners", True)) and clip_dur_est >= 12.0
    banners: list[dict[str, Any]] = []
    if prof.get("auto_apply_profile", True):
        if rotate_banners:
            from ..video.banners import build_rotating_profile_banners

            banners = build_rotating_profile_banners(
                prof, layout_id=layout_id, aspect=target_aspect, clip_dur=clip_dur_est
            )
        if not banners:
            b_spec = _pick_profile_banner(prof, style_hint=llm_banner_style)
            if b_spec:
                b_spec["animation"] = "ease_out_slide"
                b_spec["adaptive_scale"] = True
                banners.append(_adjust_banner_y_for_layout(b_spec, layout_id, target_aspect))

    # 4. Motion Studio overlays: ONLY when explicitly directed by LLM for a verified moment —
    # NEVER auto-inject random "АХАХА!" / "ЧТО?!" meme stamps!
    stickers: list[dict[str, Any]] = []
    llm_sticker = str(llm_dir.get("sticker_id") or "").strip().lower()
    if llm_sticker and llm_sticker not in ("none", "reaction_haha", "reaction_omg"):
        stickers.append(
            {
                "id": f"dir_stk_{llm_sticker}",
                "sticker_id": llm_sticker,
                "effect": str(llm_dir.get("sticker_effect") or "fade"),
                "x": 0.82,
                "y": 0.21 if layout_id in ("fit_16_9", "blur_backdrop") else 0.14,
                "scale": 0.80,
                "opacity": 0.96,
                "delay": 0.5,
                "duration": 3.5,
                "loop": True,
                "z_index": 25,
                "visible": True,
            }
        )

    # 5. Dynamic zoom, transitions, SFX, pause trimming (NO white flashes! NO destructive silence stripping!)
    zoom_mode = str(llm_dir.get("zoom_mode") or "none")
    if zoom_mode not in ("none", "subtle_punch", "payoff_punch"):
        zoom_mode = "none"
    add_zoom = zoom_mode != "none" and layout_id == "fullscreen"

    transition = str(llm_dir.get("transition") or "none").lower()
    if transition not in ("none", "fade"):
        transition = "none"

    sfx_style = str(llm_dir.get("sfx_style") or "none").lower()
    if sfx_style not in ("none", "whoosh", "pop", "impact", "riser", "ding"):
        sfx_style = "none"

    trim_boring_pauses = bool(llm_dir.get("trim_boring_pauses", False))

    hook_text = str(llm_dir.get("hook_text") or moment.get("setup_summary") or "").strip()[:70]
    plan_reason = str(llm_dir.get("director_notes") or "").strip()
    if not plan_reason:
        plan_reason = (
            f"AI Director 2.1: адаптивное кадрирование «{layout_id}» (zoom={game_zoom:.2f}x, {fp.get('reason', 'scene_fit')}), "
            f"субтитры «{subtitle_preset}», фирменный баннер без лишнего шума."
        )

    plan: dict[str, Any] = {
        "director_version": "2.1",
        "mode": mode,
        "composition_mode": "auto" if mode == "auto" else mode,
        "aspect": target_aspect,
        "layout": layout_id,
        "layout_id": layout_id,
        "game_zoom": round(game_zoom, 2),
        "framing_plan": fp,
        "split_ratio": 0.35,
        "custom_regions": None,
        "subtitle_preset": subtitle_preset,
        "subtitle_scale": 1.0,
        "subtitle_position": "auto",
        "add_subtitles": True,
        "banners": banners,
        "stickers": stickers,
        "overlays": [],
        "zoom_mode": zoom_mode,
        "add_zoom": add_zoom,
        "transition": transition,
        "sfx_style": sfx_style,
        "add_sfx": sfx_style != "none",
        "remove_silence": trim_boring_pauses,
        "silence_min_dur": 2.2,
        "silence_noise_db": -48.0,
        "normalize_audio": bool(prof.get("normalize_audio", True)),
        "denoise_audio": bool(prof.get("denoise_audio", False)),
        "safe_zone_platform": safe_zone,
        "hook_text": hook_text,
        "preserve_context": True,
        "story_arc": {
            "setup": str(moment.get("setup_summary") or ""),
            "punchline": str(moment.get("punchline_summary") or ""),
            "category": category,
            "standalone_score": float(bd.get("completeness", 70.0)),
        },
        "plan_reason": plan_reason,
    }

    # Apply template mode if requested
    if mode == "template" and template:
        tpl_layout = normalize_layout_id(template.get("layout"), has_webcam=has_webcam, game_hint=game)
        plan["layout"] = tpl_layout
        plan["layout_id"] = tpl_layout
        if template.get("aspect") in VALID_ASPECTS:
            plan["aspect"] = template["aspect"]
        if template.get("subtitle_preset") in VALID_SUBTITLE_STYLES:
            plan["subtitle_preset"] = template["subtitle_preset"]
        if template.get("subtitle_scale"):
            plan["subtitle_scale"] = float(template["subtitle_scale"])
        if template.get("banners"):
            plan["banners"] = copy.deepcopy(template["banners"])
        if template.get("stickers"):
            plan["stickers"] = copy.deepcopy(template["stickers"])
        if template.get("overlays"):
            plan["overlays"] = copy.deepcopy(template["overlays"])
        # Never inherit old 1.0 white flash from legacy templates
        tpl_tr = str(template.get("transition") or "none").lower()
        plan["transition"] = "fade" if tpl_tr == "fade" else "none"
        plan["plan_reason"] = f"Применён шаблон «{template.get('name', 'Custom')}» с автоподстановкой профиля."

    # Apply manual overrides cleanly (every AI Director choice stays editable)
    if manual_overrides:
        for k, v in manual_overrides.items():
            if v is not None:
                if k in ("layout", "layout_id"):
                    norm = normalize_layout_id(str(v), has_webcam=has_webcam, game_hint=game)
                    plan["layout"] = norm
                    plan["layout_id"] = norm
                else:
                    plan[k] = v

    return plan
