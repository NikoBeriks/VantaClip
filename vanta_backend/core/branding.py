"""Streamer Profile, VANTA Branding Studio overlays, Safe Zones, and persistent Custom Templates."""

from __future__ import annotations

import copy
import json
import threading
import time
import uuid
from typing import Any

from ..config import PROFILE_PATH, TEMPLATES_PATH, ensure_dirs

_LOCK = threading.Lock()

# Vertical video safe zones (normalized 0..1 margins kept clear of social UI buttons/captions)
SAFE_ZONES: dict[str, dict[str, Any]] = {
    "tiktok": {
        "label": "TikTok (9:16)",
        "top": 0.11,
        "bottom": 0.24,
        "left": 0.06,
        "right": 0.17,
        "description": "Учитывает правую панель кнопок, описание и нижний бар TikTok",
    },
    "shorts": {
        "label": "YouTube Shorts (9:16)",
        "top": 0.10,
        "bottom": 0.22,
        "left": 0.06,
        "right": 0.16,
        "description": "Учитывает кнопки лайк/коммент справа и название канала снизу",
    },
    "reels": {
        "label": "Instagram Reels (9:16)",
        "top": 0.12,
        "bottom": 0.23,
        "left": 0.06,
        "right": 0.16,
        "description": "Учитывает верхнюю шапку Reels и нижний блок подписи",
    },
    "none": {
        "label": "Без ограничений",
        "top": 0.03,
        "bottom": 0.03,
        "left": 0.03,
        "right": 0.03,
        "description": "Минимальный технический отступ от краёв кадра",
    },
}

OVERLAY_ANIMATIONS: dict[str, str] = {
    "none": "Без анимации",
    "fade_in": "Плавное появление",
    "fade_out": "Плавное исчезновение",
    "slide_right": "Выезд справа",
    "slide_left": "Выезд слева",
    "slide_up": "Выезд снизу",
    "slide_down": "Выезд сверху",
    "scale": "Масштабирование",
    "pulse": "Пульсация",
    "typewriter": "Печатание текста",
    "bounce": "Подпрыгивание",
    "glow": "Свечение",
    "platinum_shimmer": "Платиновый перелив",
    "dynamic_switch": "Динамическая смена надписей",
}

TIMING_MODES: dict[str, str] = {
    "full": "В течение всего клипа",
    "start_only": "Только в начале",
    "end_only": "Только в конце",
    "custom": "В определённый момент",
    "periodic": "Периодическое появление",
}

COMPOSITION_MODES: dict[str, str] = {
    "auto": "Автоматический",
    "minimal": "Минималистичный",
    "gaming": "Игровой",
    "meme": "Мемный",
    "dynamic": "Динамичный",
    "cinematic": "Кинематографический",
}

AVAILABLE_FONTS: list[str] = [
    "Segoe UI",
    "Arial",
    "Impact",
    "Montserrat",
    "Trebuchet MS",
    "Verdana",
    "Georgia",
    "Consolas",
]

DEFAULT_PROFILE: dict[str, Any] = {
    "twitch_nick": "",
    "twitch_url": "",
    "tiktok_nick": "",
    "youtube_channel": "",
    "telegram_channel": "",
    "logo_path": "",
    "primary_color": "#E6E9F0",
    "accent_color": "#9146FF",
    "preferred_font": "Segoe UI",
    "subtitle_preset": "obsidian_minimal",
    "edit_style": "auto",
    "preferred_overlay_position": "top_left",  # top_left | top_center | top_right | bottom_left | bottom_center
    "target_clip_min_sec": 18,
    "target_clip_max_sec": 50,
    "export_format": "9:16",
    "safe_zone_platform": "tiktok",
    "default_template_id": "vanta_obsidian",
    "auto_apply_profile": True,
    "auto_clip_count": True,
    "normalize_audio": True,
    "denoise_audio": False,
}


def make_overlay_layer(
    *,
    kind: str = "text",  # text | image
    role: str = "custom",  # twitch | tiktok | youtube | telegram | title | cta | link | logo | watermark | emoji | custom
    text: str = "",
    alt_texts: list[str] | None = None,
    image_path: str = "",
    x: float = 0.08,
    y: float = 0.13,
    width: float = 0.42,
    font_family: str = "Segoe UI",
    font_size: int = 38,
    color: str = "#F4F6FA",
    opacity: float = 0.96,
    stroke_color: str = "#090B10",
    stroke_width: int = 2,
    shadow_enabled: bool = True,
    shadow_color: str = "#000000",
    shadow_blur: int = 8,
    glow_enabled: bool = False,
    glow_color: str = "#C8D0DC",
    bg_enabled: bool = True,
    bg_color: str = "#0E1118",
    bg_opacity: float = 0.72,
    bg_radius: int = 16,
    letter_spacing: int = 0,
    align: str = "left",  # left | center | right
    rotation: float = 0.0,
    z_index: int = 10,
    animation: str = "fade_in",
    timing_mode: str = "full",
    start_sec: float = 0.0,
    duration_sec: float = 4.0,
    fade_out_sec: float = 0.4,
    period_sec: float = 10.0,
    visible: bool = True,
    layer_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": layer_id or f"lyr_{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "role": role,
        "text": text,
        "alt_texts": alt_texts or [],
        "image_path": image_path,
        "x": round(float(x), 4),
        "y": round(float(y), 4),
        "width": round(float(width), 4),
        "font_family": font_family,
        "font_size": int(font_size),
        "color": color,
        "opacity": round(float(opacity), 3),
        "stroke_color": stroke_color,
        "stroke_width": int(stroke_width),
        "shadow_enabled": bool(shadow_enabled),
        "shadow_color": shadow_color,
        "shadow_blur": int(shadow_blur),
        "glow_enabled": bool(glow_enabled),
        "glow_color": glow_color,
        "bg_enabled": bool(bg_enabled),
        "bg_color": bg_color,
        "bg_opacity": round(float(bg_opacity), 3),
        "bg_radius": int(bg_radius),
        "letter_spacing": int(letter_spacing),
        "align": align,
        "rotation": round(float(rotation), 1),
        "z_index": int(z_index),
        "animation": animation,
        "timing_mode": timing_mode,
        "start_sec": round(float(start_sec), 2),
        "duration_sec": round(float(duration_sec), 2),
        "fade_out_sec": round(float(fade_out_sec), 2),
        "period_sec": round(float(period_sec), 2),
        "visible": bool(visible),
    }


def _build_default_templates() -> list[dict[str, Any]]:
    now = time.time()
    return [
        {
            "id": "vanta_obsidian",
            "name": "VANTA Obsidian",
            "description": "Фирменный минималистичный стиль с платиновыми акцентами и аккуратным ником Twitch",
            "builtin": True,
            "aspect": "9:16",
            "layout": "split",
            "subtitle_preset": "obsidian_minimal",
            "subtitle_scale": 1.0,
            "transition": "fade",
            "sfx_style": "whoosh",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "auto",
            "safe_zone_platform": "tiktok",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_obs_twitch",
                    role="twitch",
                    text="Twitch: {twitch}",
                    x=0.07,
                    y=0.125,
                    font_size=34,
                    color="#F2F5FA",
                    bg_enabled=True,
                    bg_color="#0D1017",
                    bg_opacity=0.76,
                    bg_radius=14,
                    animation="platinum_shimmer",
                    timing_mode="full",
                ),
            ],
            "updated_at": now,
        },
        {
            "id": "minecraft_funny",
            "name": "Minecraft Funny Moments",
            "description": "Яркий монтаж для смешных моментов Minecraft с динамичным зумом, золотыми субтитрами и сохранением хотбара",
            "builtin": True,
            "aspect": "9:16",
            "layout": "blur",
            "subtitle_preset": "karaoke_gold",
            "subtitle_scale": 1.08,
            "transition": "flash",
            "sfx_style": "pop",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "meme",
            "safe_zone_platform": "tiktok",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_mc_twitch",
                    role="twitch",
                    text="Twitch: {twitch}",
                    x=0.07,
                    y=0.125,
                    font_size=36,
                    color="#FFF4C2",
                    bg_enabled=True,
                    bg_color="#12141C",
                    bg_opacity=0.78,
                    bg_radius=16,
                    animation="bounce",
                    timing_mode="full",
                ),
                make_overlay_layer(
                    layer_id="tpl_mc_cta",
                    role="cta",
                    text="Подпишись на стримы!",
                    x=0.07,
                    y=0.70,
                    font_size=32,
                    color="#FFFFFF",
                    bg_enabled=True,
                    bg_color="#1D1135",
                    bg_opacity=0.80,
                    bg_radius=14,
                    animation="slide_up",
                    timing_mode="end_only",
                    duration_sec=3.5,
                ),
            ],
            "updated_at": now,
        },
        {
            "id": "cs2_highlights",
            "name": "CS2 Highlights",
            "description": "Агрессивный игровой стиль для клатчей и хайлайтов CS2 с резкими переходами и акцентом на центр экрана",
            "builtin": True,
            "aspect": "9:16",
            "layout": "split",
            "subtitle_preset": "neon_bounce",
            "subtitle_scale": 1.05,
            "transition": "flash",
            "sfx_style": "impact",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "gaming",
            "safe_zone_platform": "shorts",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_cs2_twitch",
                    role="twitch",
                    text="Twitch: {twitch}",
                    x=0.07,
                    y=0.115,
                    font_size=35,
                    color="#E8F0FF",
                    glow_enabled=True,
                    glow_color="#55FF88",
                    bg_enabled=True,
                    bg_color="#090C12",
                    bg_opacity=0.78,
                    bg_radius=12,
                    animation="slide_left",
                    timing_mode="full",
                ),
            ],
            "updated_at": now,
        },
        {
            "id": "tiktok_default",
            "name": "TikTok Default",
            "description": "Сбалансированный вертикальный шаблон под безопасные зоны TikTok с крупными субтитрами",
            "builtin": True,
            "aspect": "9:16",
            "layout": "face_track",
            "subtitle_preset": "box_highlight",
            "subtitle_scale": 1.05,
            "transition": "fade",
            "sfx_style": "whoosh",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "dynamic",
            "safe_zone_platform": "tiktok",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_tt_twitch",
                    role="twitch",
                    text="Twitch: {twitch}",
                    x=0.07,
                    y=0.125,
                    font_size=34,
                    color="#FFFFFF",
                    bg_enabled=True,
                    bg_color="#0C0F14",
                    bg_opacity=0.72,
                    bg_radius=14,
                    animation="fade_in",
                    timing_mode="full",
                ),
            ],
            "updated_at": now,
        },
        {
            "id": "twitch_branding",
            "name": "Twitch Branding",
            "description": "Персональный брендированный стиль с динамической сменой соцсетей и призывом к подписке",
            "builtin": True,
            "aspect": "9:16",
            "layout": "split",
            "subtitle_preset": "obsidian_minimal",
            "subtitle_scale": 1.0,
            "transition": "fade",
            "sfx_style": "whoosh",
            "add_zoom": True,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "auto",
            "safe_zone_platform": "reels",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_tw_badge",
                    role="twitch",
                    text="Twitch: {twitch}",
                    alt_texts=["Twitch: {twitch}", "Смотри стримы на Twitch", "Telegram: {telegram}"],
                    x=0.07,
                    y=0.13,
                    font_size=35,
                    color="#F5F7FC",
                    bg_enabled=True,
                    bg_color="#18102B",
                    bg_opacity=0.82,
                    bg_radius=16,
                    animation="dynamic_switch",
                    timing_mode="full",
                    period_sec=5.0,
                ),
                make_overlay_layer(
                    layer_id="tpl_tw_cta",
                    role="cta",
                    text="Подпишись, чтобы не пропустить новые стримы",
                    x=0.07,
                    y=0.71,
                    font_size=28,
                    color="#E5E9F0",
                    bg_enabled=True,
                    bg_color="#0A0C12",
                    bg_opacity=0.74,
                    bg_radius=12,
                    animation="fade_in",
                    timing_mode="end_only",
                    duration_sec=4.0,
                ),
            ],
            "updated_at": now,
        },
        {
            "id": "minimal",
            "name": "Minimal",
            "description": "Чистое видео без лишних эффектов — только аккуратные субтитры и тонкая подпись канала",
            "builtin": True,
            "aspect": "9:16",
            "layout": "face_track",
            "subtitle_preset": "obsidian_minimal",
            "subtitle_scale": 0.95,
            "transition": "fade",
            "sfx_style": "none",
            "add_zoom": False,
            "remove_silence": True,
            "normalize_audio": True,
            "denoise_audio": False,
            "composition_mode": "minimal",
            "safe_zone_platform": "tiktok",
            "overlays": [
                make_overlay_layer(
                    layer_id="tpl_min_twitch",
                    role="twitch",
                    text="{twitch}",
                    x=0.07,
                    y=0.125,
                    font_size=30,
                    color="#E6E9F0",
                    opacity=0.82,
                    bg_enabled=False,
                    animation="fade_in",
                    timing_mode="full",
                ),
            ],
            "updated_at": now,
        },
    ]


def load_profile() -> dict[str, Any]:
    ensure_dirs()
    with _LOCK:
        prof = dict(DEFAULT_PROFILE)
        if PROFILE_PATH.exists():
            try:
                prof.update(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        return prof


def save_profile(patch: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    with _LOCK:
        prof = dict(DEFAULT_PROFILE)
        if PROFILE_PATH.exists():
            try:
                prof.update(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        for k, v in patch.items():
            if v is not None:
                prof[k] = v
        PROFILE_PATH.write_text(json.dumps(prof, ensure_ascii=False, indent=2), encoding="utf-8")
        return prof


def _load_templates_unlocked() -> list[dict[str, Any]]:
    ensure_dirs()
    if not TEMPLATES_PATH.exists():
        defaults = _build_default_templates()
        TEMPLATES_PATH.write_text(json.dumps(defaults, ensure_ascii=False, indent=2), encoding="utf-8")
        return defaults
    try:
        data = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            return data
    except Exception:
        pass
    defaults = _build_default_templates()
    TEMPLATES_PATH.write_text(json.dumps(defaults, ensure_ascii=False, indent=2), encoding="utf-8")
    return defaults


def list_templates() -> list[dict[str, Any]]:
    with _LOCK:
        return copy.deepcopy(_load_templates_unlocked())


def get_template(template_id: str) -> dict[str, Any] | None:
    with _LOCK:
        for t in _load_templates_unlocked():
            if t.get("id") == template_id:
                return copy.deepcopy(t)
    return None


def save_template(tpl: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        items = _load_templates_unlocked()
        tid = str(tpl.get("id") or f"tpl_{uuid.uuid4().hex[:8]}")
        clean = copy.deepcopy(tpl)
        clean["id"] = tid
        clean["updated_at"] = time.time()
        clean.setdefault("name", "Мой шаблон")
        clean.setdefault("description", "")
        clean.setdefault("builtin", False)
        clean.setdefault("aspect", "9:16")
        clean.setdefault("layout", "split")
        clean.setdefault("subtitle_preset", "obsidian_minimal")
        clean.setdefault("subtitle_scale", 1.0)
        clean.setdefault("transition", "fade")
        clean.setdefault("sfx_style", "whoosh")
        clean.setdefault("add_zoom", True)
        clean.setdefault("remove_silence", True)
        clean.setdefault("normalize_audio", True)
        clean.setdefault("denoise_audio", False)
        clean.setdefault("composition_mode", "auto")
        clean.setdefault("safe_zone_platform", "tiktok")
        clean.setdefault("overlays", [])

        replaced = False
        for idx, existing in enumerate(items):
            if existing.get("id") == tid:
                items[idx] = clean
                replaced = True
                break
        if not replaced:
            items.insert(0, clean)
        tmp = TEMPLATES_PATH.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(TEMPLATES_PATH)
        return copy.deepcopy(clean)


def duplicate_template(template_id: str, new_name: str | None = None) -> dict[str, Any] | None:
    orig = get_template(template_id)
    if not orig:
        return None
    dup = copy.deepcopy(orig)
    dup["id"] = f"tpl_{uuid.uuid4().hex[:8]}"
    dup["builtin"] = False
    dup["name"] = new_name or f"{orig.get('name', 'Шаблон')} (копия)"
    return save_template(dup)


def delete_template(template_id: str) -> bool:
    with _LOCK:
        items = _load_templates_unlocked()
        new_items = [t for t in items if t.get("id") != template_id]
        if len(new_items) == len(items):
            return False
        TEMPLATES_PATH.write_text(json.dumps(new_items, ensure_ascii=False, indent=2), encoding="utf-8")
        return True


def resolve_overlay_placeholders(
    overlays: list[dict[str, Any]],
    profile: dict[str, Any] | None = None,
    clip_title: str = "",
) -> list[dict[str, Any]]:
    """Substitute {twitch}, {tiktok}, {youtube}, {telegram}, {clip_title} with saved Streamer Profile values."""
    prof = profile or load_profile()
    twitch = str(prof.get("twitch_nick") or "").strip()
    if twitch and not twitch.startswith("@"):
        twitch_fmt = f"@{twitch}"
    else:
        twitch_fmt = twitch
    tiktok = str(prof.get("tiktok_nick") or "").strip()
    youtube = str(prof.get("youtube_channel") or "").strip()
    telegram = str(prof.get("telegram_channel") or "").strip()

    def _sub(s: str) -> str:
        out = s
        out = out.replace("{twitch}", twitch_fmt)
        out = out.replace("{tiktok}", tiktok)
        out = out.replace("{youtube}", youtube)
        out = out.replace("{telegram}", telegram)
        out = out.replace("{clip_title}", clip_title)
        return out.strip()

    resolved: list[dict[str, Any]] = []
    for raw in overlays:
        lyr = copy.deepcopy(raw)
        if not lyr.get("visible", True):
            continue
        if lyr.get("kind", "text") == "text":
            orig_txt = str(lyr.get("text") or "")
            new_txt = _sub(orig_txt)
            # Drop placeholder-only layer when the streamer hasn't filled that social field yet
            if "{twitch}" in orig_txt and not twitch_fmt:
                continue
            if "{tiktok}" in orig_txt and not tiktok:
                continue
            if "{youtube}" in orig_txt and not youtube:
                continue
            if "{telegram}" in orig_txt and not telegram:
                continue
            if not new_txt:
                continue
            lyr["text"] = new_txt
            if lyr.get("alt_texts"):
                cleaned_alts = []
                for alt in lyr["alt_texts"]:
                    a_sub = _sub(str(alt))
                    if "{telegram}" in str(alt) and not telegram:
                        continue
                    if "{twitch}" in str(alt) and not twitch_fmt:
                        continue
                    if a_sub:
                        cleaned_alts.append(a_sub)
                lyr["alt_texts"] = cleaned_alts
        else:
            if not lyr.get("image_path") and prof.get("logo_path"):
                lyr["image_path"] = prof["logo_path"]
            if not lyr.get("image_path"):
                continue
        resolved.append(lyr)
    return resolved


def check_safe_zone(layer: dict[str, Any], platform: str = "tiktok") -> dict[str, Any]:
    """Check whether an overlay layer sits inside the social platform's safe area."""
    sz = SAFE_ZONES.get(platform, SAFE_ZONES["tiktok"])
    x = float(layer.get("x", 0.08))
    y = float(layer.get("y", 0.14))
    w = float(layer.get("width", 0.35))
    est_h = 0.065 if layer.get("kind", "text") == "text" else min(0.18, w * 0.6)

    issues: list[str] = []
    if x < sz["left"] - 0.005:
        issues.append("Слишком близко к левому краю")
    if x + min(w, 0.55) > (1.0 - sz["right"]) + 0.02:
        issues.append("Перекрывает правую панель кнопок соцсети")
    if y < sz["top"] - 0.005:
        issues.append("Слишком высоко (верхняя системная зона)")
    if y + est_h > (1.0 - sz["bottom"]) + 0.01:
        issues.append("Перекрывает нижнюю зону описания и субтитров")

    return {"safe": len(issues) == 0, "issues": issues, "bounds": sz}


def clamp_layer_to_safe_zone(layer: dict[str, Any], platform: str = "tiktok") -> dict[str, Any]:
    """Automatically move an overlay layer cleanly inside the platform's safe area."""
    sz = SAFE_ZONES.get(platform, SAFE_ZONES["tiktok"])
    out = copy.deepcopy(layer)
    w = min(float(out.get("width", 0.35)), max(0.20, 1.0 - sz["left"] - sz["right"]))
    est_h = 0.07 if out.get("kind", "text") == "text" else min(0.16, w * 0.6)
    min_x = sz["left"] + 0.01
    max_x = max(min_x, 1.0 - sz["right"] - min(w, 0.45) - 0.01)
    min_y = sz["top"] + 0.01
    max_y = max(min_y, 1.0 - sz["bottom"] - est_h - 0.01)

    out["x"] = round(min(max(float(out.get("x", min_x)), min_x), max_x), 4)
    out["y"] = round(min(max(float(out.get("y", min_y)), min_y), max_y), 4)
    return out


def compose_smart_overlays(
    profile: dict[str, Any] | None = None,
    mode: str = "auto",
    platform: str = "tiktok",
    has_webcam: bool = False,
    game: str = "auto",
    clip_title: str = "",
) -> list[dict[str, Any]]:
    """AI smart composition: build non-overlapping branding overlays respecting safe zones, webcam & HUD."""
    prof = profile or load_profile()
    sz = SAFE_ZONES.get(platform, SAFE_ZONES["tiktok"])
    twitch = str(prof.get("twitch_nick") or "").strip()
    if twitch and not twitch.startswith("@"):
        twitch = f"@{twitch}"
    font = str(prof.get("preferred_font") or "Segoe UI")
    primary = str(prof.get("primary_color") or "#F2F5FA")
    accent = str(prof.get("accent_color") or "#9146FF")
    logo_path = str(prof.get("logo_path") or "").strip()

    eff_mode = mode
    if eff_mode == "auto":
        if game == "cs2":
            eff_mode = "gaming"
        elif game == "minecraft":
            eff_mode = "dynamic"
        else:
            eff_mode = "minimal"

    # Choose top y cleanly below safe top margin; if webcam occupies top split (34%), place badge right at seam or top-left safe corner
    pos = str(prof.get("preferred_overlay_position") or "top_left")
    base_x = sz["left"] + 0.015 if "left" in pos else (0.30 if "center" in pos else max(0.08, 1.0 - sz["right"] - 0.42))
    base_y = sz["top"] + 0.015 if "top" in pos else max(0.55, 1.0 - sz["bottom"] - 0.14)
    if has_webcam and "top" in pos:
        # Keep top badge compact in top-left safe zone so it doesn't cover face center
        base_x = sz["left"] + 0.015
        base_y = sz["top"] + 0.012

    layers: list[dict[str, Any]] = []

    if twitch:
        anim = {
            "minimal": "fade_in",
            "gaming": "slide_left",
            "meme": "bounce",
            "dynamic": "platinum_shimmer",
            "cinematic": "fade_in",
        }.get(eff_mode, "fade_in")
        bg_en = eff_mode != "minimal"
        layers.append(
            clamp_layer_to_safe_zone(
                make_overlay_layer(
                    role="twitch",
                    text=f"Twitch: {twitch}",
                    x=base_x,
                    y=base_y,
                    width=0.40,
                    font_family=font,
                    font_size=32 if eff_mode == "minimal" else 35,
                    color=primary,
                    bg_enabled=bg_en,
                    bg_color="#0D1017",
                    bg_opacity=0.76,
                    bg_radius=14,
                    glow_enabled=(eff_mode in ("gaming", "dynamic")),
                    glow_color=accent,
                    animation=anim,
                    timing_mode="full",
                    z_index=20,
                ),
                platform,
            )
        )

    if logo_path:
        layers.append(
            clamp_layer_to_safe_zone(
                make_overlay_layer(
                    kind="image",
                    role="logo",
                    image_path=logo_path,
                    x=max(sz["left"] + 0.015, 1.0 - sz["right"] - 0.14),
                    y=sz["top"] + 0.015,
                    width=0.12,
                    opacity=0.92,
                    bg_enabled=False,
                    animation="fade_in",
                    timing_mode="full",
                    z_index=25,
                ),
                platform,
            )
        )

    if eff_mode in ("meme", "dynamic") and clip_title:
        short_title = clip_title.strip()[:38]
        layers.append(
            clamp_layer_to_safe_zone(
                make_overlay_layer(
                    role="title",
                    text=short_title,
                    x=sz["left"] + 0.02,
                    y=sz["top"] + 0.085,
                    width=0.68,
                    font_family=font,
                    font_size=40 if eff_mode == "meme" else 36,
                    color="#FFFFFF",
                    bg_enabled=True,
                    bg_color="#11131A",
                    bg_opacity=0.78,
                    bg_radius=14,
                    animation="scale" if eff_mode == "meme" else "slide_down",
                    timing_mode="start_only",
                    start_sec=0.2,
                    duration_sec=3.2,
                    z_index=22,
                ),
                platform,
            )
        )

    return layers
