"""VANTA 1.1.1 Professional Social Banners — Official Brand Proportions & Broadcast Typography.

Uses mathematically exact vector geometry for Twitch Glitch (2400x2800 official coordinates),
TikTok Note (official cyan #25F4EE + red #FE2C55 + core silhouette), and Telegram Paper Plane
(official #26A5E4 vector coordinates), rendered at 8x supersampling with LANCZOS downsampling.

Zero cheap AI gradients, zero excessive glow, zero VANTA Obsidian chrome inside video banners.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONT_MAP: dict[str, list[str]] = {
    "Montserrat": ["Montserrat-Bold.ttf", "Montserrat-ExtraBold.ttf", "segoeuib.ttf", "arialbd.ttf"],
    "Segoe UI": ["segoeuib.ttf", "segoeui.ttf"],
    "Arial": ["arialbd.ttf", "arial.ttf"],
    "Arial Black": ["ariblk.ttf", "arialbd.ttf"],
    "Trebuchet MS": ["trebucbd.ttf", "trebuc.ttf"],
    "Verdana": ["verdanab.ttf", "verdana.ttf"],
}

# Curated, broadcast-grade presets for Twitch, TikTok, Telegram (+ secondary YouTube / Instagram)
BANNER_PRESETS: dict[str, dict[str, Any]] = {
    # ===================== TWITCH (Official #9146FF) =====================
    "twitch_purple_white": {
        "id": "twitch_purple_white",
        "platform": "twitch",
        "name": "Twitch Фиолетово-белый (Split)",
        "variant": "split",
        "bg_color": "#9146FF",
        "text_color": "#FFFFFF",
        "icon_bg": "#FFFFFF",
        "icon_color": "#9146FF",
        "border_color": "#FFFFFF",
        "border_width": 0,
        "radius": 4,
        "opacity": 1.0,
        "shadow": True,
    },
    "twitch_purple": {
        "id": "twitch_purple",
        "platform": "twitch",
        "name": "Twitch Фирменный",
        "variant": "solid",
        "bg_color": "#9146FF",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#9146FF",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "twitch_white": {
        "id": "twitch_white",
        "platform": "twitch",
        "name": "Twitch Белый",
        "variant": "solid",
        "bg_color": "#FFFFFF",
        "text_color": "#0E0E10",
        "icon_bg": "none",
        "icon_color": "#9146FF",
        "border_color": "#E5E7EB",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "twitch_black": {
        "id": "twitch_black",
        "platform": "twitch",
        "name": "Twitch Чёрный",
        "variant": "solid",
        "bg_color": "#0E0E10",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#9146FF",
        "border_color": "#26262C",
        "border_width": 0,
        "radius": 8,
        "opacity": 0.96,
        "shadow": True,
    },
    "twitch_black_white": {
        "id": "twitch_black_white",
        "platform": "twitch",
        "name": "Twitch Чёрно-белый (Split)",
        "variant": "split",
        "bg_color": "#0E0E10",
        "text_color": "#FFFFFF",
        "icon_bg": "#FFFFFF",
        "icon_color": "#0E0E10",
        "border_color": "#FFFFFF",
        "border_width": 0,
        "radius": 4,
        "opacity": 1.0,
        "shadow": True,
    },
    "twitch_rounded": {
        "id": "twitch_rounded",
        "platform": "twitch",
        "name": "Twitch Скруглённый",
        "variant": "solid",
        "bg_color": "#9146FF",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#9146FF",
        "border_width": 0,
        "radius": 20,
        "opacity": 1.0,
        "shadow": True,
    },
    "twitch_compact": {
        "id": "twitch_compact",
        "platform": "twitch",
        "name": "Twitch Компактный",
        "variant": "compact",
        "bg_color": "#0E0E10",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#9146FF",
        "border_color": "#0E0E10",
        "border_width": 0,
        "radius": 6,
        "opacity": 0.92,
        "pad_scale": 0.72,
        "shadow": True,
    },
    "twitch_minimal": {
        "id": "twitch_minimal",
        "platform": "twitch",
        "name": "Twitch Минималистичный",
        "variant": "minimal",
        "bg_color": "#0E0E10",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#A970FF",
        "border_color": "#FFFFFF",
        "border_width": 0,
        "radius": 10,
        "opacity": 0.78,
        "pad_scale": 0.82,
        "shadow": False,
    },
    "twitch_capsule": {
        "id": "twitch_capsule",
        "platform": "twitch",
        "name": "Twitch Capsule",
        "variant": "capsule",
        "bg_color": "#9146FF",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#9146FF",
        "border_width": 0,
        "radius": 999,
        "opacity": 1.0,
        "shadow": True,
    },
    # ===================== TIKTOK (Official #000000 / #25F4EE / #FE2C55) =====================
    "tiktok_black": {
        "id": "tiktok_black",
        "platform": "tiktok",
        "name": "TikTok Чёрный",
        "variant": "solid",
        "bg_color": "#000000",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#000000",
        "border_width": 0,
        "radius": 8,
        "opacity": 0.96,
        "shadow": True,
    },
    "tiktok_white": {
        "id": "tiktok_white",
        "platform": "tiktok",
        "name": "TikTok Белый",
        "variant": "solid",
        "bg_color": "#FFFFFF",
        "text_color": "#000000",
        "icon_bg": "none",
        "icon_color": "#000000",
        "border_color": "#E5E7EB",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "tiktok_split": {
        "id": "tiktok_split",
        "platform": "tiktok",
        "name": "TikTok Комбинированный (Split)",
        "variant": "split",
        "bg_color": "#FE2C55",
        "text_color": "#FFFFFF",
        "icon_bg": "#000000",
        "icon_color": "#FFFFFF",
        "border_color": "#000000",
        "border_width": 0,
        "radius": 4,
        "opacity": 1.0,
        "shadow": True,
    },
    "tiktok_rounded": {
        "id": "tiktok_rounded",
        "platform": "tiktok",
        "name": "TikTok Скруглённый",
        "variant": "solid",
        "bg_color": "#0B0B0F",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#0B0B0F",
        "border_width": 0,
        "radius": 20,
        "opacity": 0.96,
        "shadow": True,
    },
    "tiktok_compact": {
        "id": "tiktok_compact",
        "platform": "tiktok",
        "name": "TikTok Компактный",
        "variant": "compact",
        "bg_color": "#000000",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#000000",
        "border_width": 0,
        "radius": 6,
        "opacity": 0.92,
        "pad_scale": 0.72,
        "shadow": True,
    },
    "tiktok_capsule": {
        "id": "tiktok_capsule",
        "platform": "tiktok",
        "name": "TikTok Capsule",
        "variant": "capsule",
        "bg_color": "#000000",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#000000",
        "border_width": 0,
        "radius": 999,
        "opacity": 0.96,
        "shadow": True,
    },
    # ===================== TELEGRAM (Official #26A5E4) =====================
    "telegram_blue": {
        "id": "telegram_blue",
        "platform": "telegram",
        "name": "Telegram Фирменный",
        "variant": "solid",
        "bg_color": "#26A5E4",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#26A5E4",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "telegram_white": {
        "id": "telegram_white",
        "platform": "telegram",
        "name": "Telegram Белый",
        "variant": "solid",
        "bg_color": "#FFFFFF",
        "text_color": "#1A222A",
        "icon_bg": "none",
        "icon_color": "#26A5E4",
        "border_color": "#E5E7EB",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "telegram_black": {
        "id": "telegram_black",
        "platform": "telegram",
        "name": "Telegram Чёрный",
        "variant": "solid",
        "bg_color": "#0F1419",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#26A5E4",
        "border_color": "#0F1419",
        "border_width": 0,
        "radius": 8,
        "opacity": 0.96,
        "shadow": True,
    },
    "telegram_split": {
        "id": "telegram_split",
        "platform": "telegram",
        "name": "Telegram Сине-белый (Split)",
        "variant": "split",
        "bg_color": "#26A5E4",
        "text_color": "#FFFFFF",
        "icon_bg": "#FFFFFF",
        "icon_color": "#26A5E4",
        "border_color": "#FFFFFF",
        "border_width": 0,
        "radius": 4,
        "opacity": 1.0,
        "shadow": True,
    },
    "telegram_compact": {
        "id": "telegram_compact",
        "platform": "telegram",
        "name": "Telegram Компактный",
        "variant": "compact",
        "bg_color": "#26A5E4",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#26A5E4",
        "border_width": 0,
        "radius": 6,
        "opacity": 0.96,
        "pad_scale": 0.72,
        "shadow": True,
    },
    "telegram_capsule": {
        "id": "telegram_capsule",
        "platform": "telegram",
        "name": "Telegram Capsule",
        "variant": "capsule",
        "bg_color": "#26A5E4",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#26A5E4",
        "border_width": 0,
        "radius": 999,
        "opacity": 1.0,
        "shadow": True,
    },
    # ===================== SECONDARY PLATFORMS (YouTube / Instagram) =====================
    "youtube_red_white": {
        "id": "youtube_red_white",
        "platform": "youtube",
        "name": "YouTube Красно-белый (Split)",
        "variant": "split",
        "bg_color": "#FF0033",
        "text_color": "#FFFFFF",
        "icon_bg": "#FFFFFF",
        "icon_color": "#FF0033",
        "border_color": "#FFFFFF",
        "border_width": 0,
        "radius": 4,
        "opacity": 1.0,
        "shadow": True,
    },
    "youtube_red": {
        "id": "youtube_red",
        "platform": "youtube",
        "name": "YouTube Красный",
        "variant": "solid",
        "bg_color": "#FF0033",
        "text_color": "#FFFFFF",
        "icon_bg": "none",
        "icon_color": "#FFFFFF",
        "border_color": "#FF0033",
        "border_width": 0,
        "radius": 8,
        "opacity": 1.0,
        "shadow": True,
    },
    "instagram_clean": {
        "id": "instagram_clean",
        "platform": "instagram",
        "name": "Instagram Белый",
        "variant": "solid",
        "bg_color": "#FFFFFF",
        "text_color": "#111111",
        "icon_bg": "none",
        "icon_color": "#E1306C",
        "border_color": "#E5E7EB",
        "border_width": 0,
        "radius": 10,
        "opacity": 1.0,
        "shadow": True,
    },
}

# Backward-compatible aliases so legacy 1.0/1.1 templates and API calls resolve seamlessly
BANNER_PRESET_ALIASES: dict[str, str] = {
    "twitch_obsidian_premium": "twitch_black",
    "twitch_glass": "twitch_minimal",
    "twitch_transparent": "twitch_minimal",
    "tiktok_dark": "tiktok_black",
    "youtube_dark": "youtube_red_white",
    "telegram_glass": "telegram_blue",
    "instagram_glass": "instagram_clean",
    "generic_obsidian": "twitch_black",
}


def resolve_banner_preset(preset_id: str | None) -> dict[str, Any]:
    key = str(preset_id or "twitch_purple_white").strip().lower()
    key = BANNER_PRESET_ALIASES.get(key, key)
    return BANNER_PRESETS.get(key, BANNER_PRESETS["twitch_purple_white"])


def list_banner_presets(platform: str | None = None) -> list[dict[str, Any]]:
    items = list(BANNER_PRESETS.values())
    if platform and platform != "all":
        items = [x for x in items if x["platform"] == platform]
    return items


def _hex_rgba(hex_color: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        r, g, b = 255, 255, 255
    a = max(0, min(255, int(round(max(0.0, min(1.0, alpha)) * 255))))
    return (r, g, b, a)


def _load_banner_font(family: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts_dir = Path("C:/Windows/Fonts")
    candidates = FONT_MAP.get(family, []) + ["segoeuib.ttf", "arialbd.ttf", "arial.ttf"]
    for fn in candidates:
        fp = fonts_dir / fn
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), max(12, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_tiktok_note_silhouette(
    draw: ImageDraw.ImageDraw,
    ox: float,
    oy: float,
    s: float,
    color: tuple[int, int, int, int],
) -> None:
    """Draw the official TikTok musical note silhouette at offset (ox, oy) inside size s."""
    # Stem
    stem_x0 = ox + s * 0.50
    stem_x1 = ox + s * 0.64
    stem_y0 = oy + s * 0.10
    stem_y1 = oy + s * 0.68
    draw.rectangle([stem_x0, stem_y0, stem_x1, stem_y1], fill=color)

    # Bottom circular ring (outer bowl minus inner hole is approximated cleanly via thick arc)
    # Center of lower note loop: (0.415, 0.665), outer radius 0.225, inner radius 0.095
    cx = ox + s * 0.415
    cy = oy + s * 0.665
    r_out = s * 0.225
    r_in = s * 0.095
    # Build smooth polygon ring from angle 15 deg to 310 deg (classic TikTok J-loop)
    pts_outer = []
    pts_inner = []
    steps = 36
    # Angle 0 = right, 90 = down in screen coords; loop runs from -100 deg (top-left) counter-clockwise around bottom to 0 deg (right stem)
    start_deg = 255.0
    end_deg = 0.0  # wraps through 180 -> 90 -> 0 (going counter-clockwise in math = decreasing angle)
    for i in range(steps + 1):
        deg = start_deg - (255.0 * i / steps)
        rad = math.radians(deg)
        pts_outer.append((cx + math.cos(rad) * r_out, cy + math.sin(rad) * r_out))
    for i in range(steps, -1, -1):
        deg = start_deg - (255.0 * i / steps)
        rad = math.radians(deg)
        pts_inner.append((cx + math.cos(rad) * r_in, cy + math.sin(rad) * r_in))
    draw.polygon(pts_outer + pts_inner, fill=color)

    # Top-right flag curve (quarter-circle sweep from stem top-right outward)
    fcx = ox + s * 0.85
    fcy = oy + s * 0.10
    fr_out = s * 0.35
    fr_in = s * 0.21
    f_out = []
    f_in = []
    for i in range(24 + 1):
        # Angle from 180 deg (left at stem) down to 90 deg (right-bottom tip of flag)
        deg = 180.0 - (90.0 * i / 24.0)
        rad = math.radians(deg)
        f_out.append((fcx + math.cos(rad) * fr_out, fcy + math.sin(rad) * fr_out))
    for i in range(24, -1, -1):
        deg = 180.0 - (90.0 * i / 24.0)
        rad = math.radians(deg)
        f_in.append((fcx + math.cos(rad) * fr_in, fcy + math.sin(rad) * fr_in))
    draw.polygon(f_out + f_in, fill=color)


def _draw_platform_icon(
    platform: str,
    size: int,
    fg_rgba: tuple[int, int, int, int],
    bg_rgba: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    """Render mathematically exact, 8x supersampled official platform brand icons."""
    ss = 8
    s = max(32, size * ss)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if bg_rgba is not None and bg_rgba[3] > 0:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.22), fill=bg_rgba)

    p = platform.lower()

    if p == "twitch":
        # Exact official Twitch Glitch vector geometry (viewBox 0 0 2400 2800)
        pad = s * 0.08
        avail_h = s - 2 * pad
        scale = avail_h / 2800.0
        ox = (s - 2400.0 * scale) / 2.0
        oy = pad

        def pt(x: float, y: float) -> tuple[float, float]:
            return (ox + x * scale, oy + y * scale)

        outer = [
            pt(500, 0),
            pt(0, 500),
            pt(0, 2300),
            pt(600, 2300),
            pt(600, 2800),
            pt(1100, 2300),
            pt(1500, 2300),
            pt(2400, 1400),
            pt(2400, 0),
        ]
        inner = [
            pt(2200, 1300),
            pt(1800, 1700),
            pt(1400, 1700),
            pt(1050, 2050),
            pt(1050, 1700),
            pt(600, 1700),
            pt(600, 200),
            pt(2200, 200),
        ]
        # Draw solid silhouette then knock out exact inner face + re-fill official 2 vertical eyes
        mask = Image.new("L", (s, s), 0)
        md = ImageDraw.Draw(mask)
        md.polygon(outer, fill=255)
        md.polygon(inner, fill=0)
        md.rectangle([pt(1700, 550), pt(1900, 1150)], fill=255)
        md.rectangle([pt(1150, 550), pt(1350, 1150)], fill=255)

        fg_layer = Image.new("RGBA", (s, s), fg_rgba)
        icon_only = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        icon_only.paste(fg_layer, (0, 0), mask)
        img = Image.alpha_composite(img, icon_only)

    elif p == "tiktok":
        # Official 3-layer TikTok musical note: cyan (#25F4EE) offset left-up, red (#FE2C55) offset right-down, crisp core
        shift = s * 0.042
        cyan_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_tiktok_note_silhouette(ImageDraw.Draw(cyan_layer), -shift, -shift, s, (37, 244, 238, 255))

        red_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_tiktok_note_silhouette(ImageDraw.Draw(red_layer), shift, shift, s, (254, 44, 85, 255))

        core_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        _draw_tiktok_note_silhouette(ImageDraw.Draw(core_layer), 0.0, 0.0, s, fg_rgba)

        img = Image.alpha_composite(img, cyan_layer)
        img = Image.alpha_composite(img, red_layer)
        img = Image.alpha_composite(img, core_layer)

    elif p == "telegram":
        # Exact official Telegram paper plane geometry (viewBox 0 0 240 240)
        sc = s / 240.0

        def tpt(x: float, y: float) -> tuple[float, float]:
            return (x * sc, y * sc)

        # Main outer paper plane
        plane_main = [tpt(20, 116), tpt(214, 40), tpt(182, 200), tpt(118, 152), tpt(86, 178), tpt(94, 134)]
        d.polygon(plane_main, fill=fg_rgba)
        # Subtle inner fold shading (official Telegram plane detail)
        fold_col = (
            max(0, fg_rgba[0] - 38),
            max(0, fg_rgba[1] - 32),
            max(0, fg_rgba[2] - 24),
            fg_rgba[3],
        )
        fold_poly = [tpt(86, 178), tpt(94, 134), tpt(178, 72), tpt(112, 146)]
        d.polygon(fold_poly, fill=fold_col)

    elif p == "youtube":
        # Official YouTube rounded play rectangle + centered triangle
        d.rounded_rectangle([s * 0.06, s * 0.18, s * 0.94, s * 0.82], radius=int(s * 0.18), fill=fg_rgba)
        tri_col = (255, 0, 51, 255) if fg_rgba[:3] == (255, 255, 255) else (255, 255, 255, 255)
        d.polygon([(s * 0.41, s * 0.34), (s * 0.41, s * 0.66), (s * 0.67, s * 0.50)], fill=tri_col)

    elif p == "instagram":
        w_st = max(4, int(s * 0.085))
        d.rounded_rectangle([s * 0.12, s * 0.12, s * 0.88, s * 0.88], radius=int(s * 0.24), outline=fg_rgba, width=w_st)
        d.ellipse([s * 0.31, s * 0.31, s * 0.69, s * 0.69], outline=fg_rgba, width=w_st)
        d.ellipse([s * 0.69, s * 0.22, s * 0.78, s * 0.31], fill=fg_rgba)

    else:
        d.ellipse([s * 0.20, s * 0.20, s * 0.80, s * 0.80], fill=fg_rgba)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def render_banner_png(
    banner: dict[str, Any],
    canvas_w: int = 1080,
    canvas_h: int = 1920,
    out_png: Path | None = None,
) -> tuple[Image.Image, int, int]:
    """Render a broadcast-grade Social Banner to crisp RGBA PNG with adaptive width & optical alignment."""
    preset = resolve_banner_preset(banner.get("preset"))
    platform = str(banner.get("platform") or preset["platform"])
    variant = str(preset.get("variant") or "solid")
    nick = str(banner.get("nick") or "").strip()
    custom_text = str(banner.get("custom_text") or "").strip()
    display_text = custom_text or nick
    if not display_text:
        raise ValueError("Banner nick/custom_text cannot be empty (never fabricate missing nicks)")

    scale = max(0.55, min(2.0, float(banner.get("scale", 1.0))))
    pad_scale = float(preset.get("pad_scale", 1.0))
    ref_scale = min(canvas_w / 1080.0, canvas_h / 1920.0) if canvas_h >= canvas_w else canvas_h / 1080.0
    font_size = max(26, int(round(int(banner.get("font_size", 50)) * scale * max(0.75, ref_scale))))
    font_family = str(banner.get("font_family") or "Segoe UI")
    font = _load_banner_font(font_family, font_size)

    bg_color = str(banner.get("bg_color") or preset["bg_color"])
    text_color = str(banner.get("text_color") or preset["text_color"])
    icon_bg = str(banner.get("icon_bg") or preset["icon_bg"])
    icon_color = str(banner.get("icon_color") or preset["icon_color"])
    border_color = str(banner.get("border_color") or preset["border_color"])
    border_w = int(banner.get("border_width", preset.get("border_width", 0)))
    bg_opacity = float(banner.get("bg_opacity", preset.get("opacity", 1.0)))
    global_opacity = max(0.05, min(1.0, float(banner.get("opacity", 1.0))))
    radius = int(banner.get("radius", preset.get("radius", 8)))
    shadow_on = bool(banner.get("shadow", preset.get("shadow", True)))

    # Measure text accurately with reference cap-height for crisp vertical optical centering
    dummy = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    tb = dd.textbbox((0, 0), display_text, font=font)
    tw = max(48, tb[2] - tb[0])
    th = max(int(font_size * 0.72), tb[3] - tb[1])

    pad_x = int(round(font_size * 0.68 * pad_scale))
    pad_y = int(round(font_size * 0.42 * pad_scale))
    icon_sz = int(round(font_size * 1.12))
    gap = int(round(font_size * 0.34))

    if variant == "split":
        # Signature broadcast split-block (matches user Twitch reference: crisp square logo tile + solid nick block)
        box_h = max(int(round(icon_sz * 1.56)), th + pad_y * 2)
        tile_w = box_h  # true square icon tile
        text_pad_x = int(round(font_size * 0.80))
        box_w = tile_w + tw + text_pad_x * 2
    else:
        box_h = max(icon_sz + pad_y * 2, th + pad_y * 2)
        box_w = pad_x + icon_sz + gap + tw + pad_x

    # Ensure banner never exceeds 82% of canvas width on long nicks
    max_allowed_w = int(canvas_w * 0.82)
    if box_w > max_allowed_w:
        shrink = max_allowed_w / max(box_w, 1)
        font_size = max(22, int(font_size * shrink))
        font = _load_banner_font(font_family, font_size)
        tb = dd.textbbox((0, 0), display_text, font=font)
        tw = max(40, tb[2] - tb[0])
        th = max(int(font_size * 0.72), tb[3] - tb[1])
        pad_x = int(round(font_size * 0.65 * pad_scale))
        pad_y = int(round(font_size * 0.40 * pad_scale))
        icon_sz = int(round(font_size * 1.10))
        gap = int(round(font_size * 0.32))
        if variant == "split":
            box_h = max(int(round(icon_sz * 1.54)), th + pad_y * 2)
            tile_w = box_h
            text_pad_x = int(round(font_size * 0.72))
            box_w = tile_w + tw + text_pad_x * 2
        else:
            box_h = max(icon_sz + pad_y * 2, th + pad_y * 2)
            box_w = pad_x + icon_sz + gap + tw + pad_x

    margin = 20 if shadow_on else 6
    img_w = box_w + margin * 2
    img_h = box_h + margin * 2
    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))

    r_eff = min(box_h // 2, max(0, radius))
    rect = [margin, margin, margin + box_w, margin + box_h]

    # Clean, subtle broadcast drop shadow (never muddy neon glow!)
    if shadow_on:
        sh = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.rounded_rectangle([rect[0], rect[1] + 5, rect[2], rect[3] + 5], radius=r_eff, fill=(0, 0, 0, 95))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=8))
        img = Image.alpha_composite(img, sh)

    # Crisp vector background shape
    if variant == "split":
        card = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        cd.rectangle([0, 0, tile_w, box_h], fill=_hex_rgba(icon_bg, 1.0))
        cd.rectangle([tile_w, 0, box_w, box_h], fill=_hex_rgba(bg_color, bg_opacity))
        if r_eff > 0:
            mask = Image.new("L", (box_w, box_h), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, box_w - 1, box_h - 1], radius=r_eff, fill=255)
            card_masked = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
            card_masked.paste(card, (0, 0), mask)
            img.alpha_composite(card_masked, (margin, margin))
        else:
            img.alpha_composite(card, (margin, margin))
    else:
        bg_layer = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bg_layer)
        bd.rounded_rectangle(rect, radius=r_eff, fill=_hex_rgba(bg_color, bg_opacity))
        if border_w > 0:
            bd.rounded_rectangle(rect, radius=r_eff, outline=_hex_rgba(border_color, 0.85), width=border_w)
        img = Image.alpha_composite(img, bg_layer)

    # Official platform icon (or custom logo PNG if supplied)
    custom_logo = str(banner.get("custom_logo_path") or "").strip()
    if custom_logo and Path(custom_logo).exists():
        icon_img = Image.open(custom_logo).convert("RGBA").resize((icon_sz, icon_sz), Image.Resampling.LANCZOS)
    else:
        icon_img = _draw_platform_icon(platform, icon_sz, _hex_rgba(icon_color, 1.0), bg_rgba=None)

    if variant == "split":
        ix = margin + (tile_w - icon_sz) // 2
        iy = margin + (box_h - icon_sz) // 2
        tx = margin + tile_w + (box_w - tile_w - tw) // 2 - tb[0]
    else:
        ix = margin + pad_x
        iy = margin + (box_h - icon_sz) // 2
        tx = ix + icon_sz + gap - tb[0]

    img.alpha_composite(icon_img, (ix, iy))

    # Crisp optically centered nickname
    ty = margin + (box_h - th) // 2 - tb[1]
    td = ImageDraw.Draw(img)
    td.text((tx, ty), display_text, font=font, fill=_hex_rgba(text_color, 1.0))

    if global_opacity < 0.995:
        r, g, b, a = img.split()
        a = a.point(lambda p: int(p * global_opacity))
        img = Image.merge("RGBA", (r, g, b, a))

    if out_png is not None:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_png, "PNG")
    return img, img.width, img.height


def render_banner_thumbnail_bytes(preset_id: str, nick: str = "") -> bytes:
    """Render a crisp PNG thumbnail in memory for the visual Banner Library UI."""
    img, _, _ = render_banner_png(
        {"preset": preset_id, "nick": nick or resolve_banner_preset(preset_id)["platform"], "scale": 0.72},
        canvas_w=1080,
        canvas_h=1920,
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def compute_adaptive_banner_scale(
    banner: dict[str, Any],
    layout_id: str,
    geometry: dict[str, Any] | None,
    canvas_w: int = 1080,
    canvas_h: int = 1920,
) -> tuple[float, float]:
    """VANTA 1.1.2 Adaptive Banner Enlargement (+20% to +28% when readability improves & zero gameplay overlap).

    Returns (effective_scale, effective_y_norm).
    """
    base_scale = max(0.55, min(1.8, float(banner.get("scale", 1.0))))
    orig_y = float(banner.get("y", 0.20))
    if not bool(banner.get("adaptive_scale", True)):
        return base_scale, orig_y

    # Target enlargement in the 20-28% sweet spot depending on available non-gameplay headroom
    if layout_id in ("blur_backdrop", "fit_16_9") and canvas_h > canvas_w:
        target_boost = 1.26
    elif layout_id in ("fullscreen", "circle_cam", "bottom_cam") and canvas_h > canvas_w:
        target_boost = 1.22
    else:
        target_boost = 1.20

    # Try boost levels from target down to 1.0 until guaranteed zero overlap with gameplay & canvas edges
    boxes = (geometry or {}).get("boxes") or {}
    game_box = boxes.get("game") if layout_id in ("blur_backdrop", "fit_16_9") else None
    safe_top_px = int(canvas_h * 0.105) if canvas_h > canvas_w else int(canvas_h * 0.05)

    for boost in (target_boost, 1.22, 1.16, 1.08, 1.0):
        cand_scale = min(1.65, base_scale * boost)
        trial = {**banner, "scale": cand_scale}
        try:
            _, pw, ph = render_banner_png(trial, canvas_w=canvas_w, canvas_h=canvas_h)
        except Exception:
            return base_scale, orig_y

        if pw > int(canvas_w * 0.85):
            continue

        if game_box is not None:
            game_top = int(game_box.get("y", int(canvas_h * 0.34)))
            avail_h = game_top - 18 - safe_top_px
            if ph <= avail_h:
                cy = int(round(orig_y * canvas_h))
                # Ensure banner bottom stays strictly >= 18px above gameplay top and >= safe_top_px
                min_cy = safe_top_px + ph // 2
                max_cy = game_top - 18 - ph // 2
                if min_cy <= max_cy:
                    clamped_cy = max(min_cy, min(max_cy, cy))
                    return round(cand_scale, 3), round(clamped_cy / max(canvas_h, 1), 4)
        else:
            # Non-letterboxed layout: keep banner comfortably in top safe band
            return round(cand_scale, 3), orig_y

    return base_scale, orig_y


def build_rotating_profile_banners(
    profile: dict[str, Any],
    *,
    layout_id: str = "blur_backdrop",
    aspect: str = "9:16",
    clip_dur: float = 30.0,
    y: float | None = None,
    scale: float = 1.0,
    slot_duration_sec: float | None = None,
) -> list[dict[str, Any]]:
    """Build automatic smoothly rotating Social Banners for Twitch, TikTok, and Telegram.

    Uses STRICTLY real handles saved in `streamer_profile.json` — never fabricates missing platforms.
    """
    twitch = str(profile.get("twitch_nick") or "").strip().lstrip("@")
    tiktok = str(profile.get("tiktok_nick") or "").strip().lstrip("@")
    telegram = str(profile.get("telegram_channel") or "").strip().lstrip("@")

    compact_mode = layout_id in ("fullscreen", "circle_cam")
    entries: list[tuple[str, str, str]] = []
    if twitch:
        entries.append(("twitch", "twitch_compact" if compact_mode else "twitch_purple_white", twitch))
    if tiktok:
        entries.append(("tiktok", "tiktok_compact" if compact_mode else "tiktok_split", tiktok))
    if telegram:
        entries.append(("telegram", "telegram_compact" if compact_mode else "telegram_blue", telegram))

    if not entries:
        return []

    if y is not None:
        eff_y = float(y)
    elif aspect == "9:16":
        eff_y = 0.195 if layout_id in ("fit_16_9", "blur_backdrop") else 0.135
    elif aspect == "4:5":
        eff_y = 0.11
    elif aspect == "1:1":
        eff_y = 0.10
    else:
        eff_y = 0.09

    if len(entries) == 1 or clip_dur < 8.0:
        plat, preset, nick = entries[0]
        return [
            {
                "id": f"rot_{plat}_0",
                "platform": plat,
                "preset": preset,
                "nick": nick,
                "x": 0.5 if aspect != "16:9" else 0.16,
                "y": eff_y,
                "scale": scale,
                "adaptive_scale": True,
                "opacity": 0.98,
                "timing_mode": "full",
                "start_sec": 0.0,
                "duration_sec": clip_dur,
                "animation": "ease_out_slide",
                "visible": True,
                "z_index": 20,
            }
        ]

    # Distribute clean non-overlapping rotation slots across the clip with 0.35s smooth transition gaps
    gap = 0.35
    eff_start = 0.25
    eff_end = max(eff_start + 3.0, clip_dur - 0.15)
    total_span = eff_end - eff_start
    if slot_duration_sec is not None:
        slot_d = max(3.5, float(slot_duration_sec))
    else:
        # Aim for 6.0-8.5s per platform so every configured platform appears clearly at least once
        ideal = total_span / max(len(entries), 1)
        slot_d = max(4.5, min(8.5, ideal - gap))

    banners_out: list[dict[str, Any]] = []
    t_cur = eff_start
    idx = 0
    while t_cur + 2.2 < eff_end:
        plat, preset, nick = entries[idx % len(entries)]
        dur_i = min(slot_d, eff_end - t_cur)
        banners_out.append(
            {
                "id": f"rot_{plat}_{idx}",
                "platform": plat,
                "preset": preset,
                "nick": nick,
                "x": 0.5 if aspect != "16:9" else 0.16,
                "y": eff_y,
                "scale": scale,
                "adaptive_scale": True,
                "opacity": 0.98,
                "timing_mode": "custom",
                "start_sec": round(t_cur, 2),
                "duration_sec": round(dur_i, 2),
                "animation": "ease_out_slide" if idx % 2 == 0 else "spring_pop",
                "visible": True,
                "z_index": 20,
            }
        )
        t_cur += dur_i + gap
        idx += 1

    return banners_out
