"""VANTA 1.1.1 Professional Motion Studio — Broadcast Animated Overlays & Real Easing Physics.

Generates crisp, lossless multi-frame animated RGBA APNG overlays (LIVE, Follow, Subscribe,
Twitch / TikTok / Telegram 3D-spin & clean micro-badges) using official brand vector icons,
supports custom PNG/JPG/GIF/APNG/WebP/WebM-alpha user imports, and compiles all 12 motion
effects into FFmpeg expressions with cubic ease-out, ease-in-out, and damped spring physics.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from .banners import _draw_platform_icon, _load_banner_font

STICKER_CATEGORIES: list[dict[str, str]] = [
    {"id": "twitch", "label": "Twitch"},
    {"id": "tiktok", "label": "TikTok"},
    {"id": "telegram", "label": "Telegram"},
    {"id": "youtube", "label": "YouTube"},
    {"id": "live", "label": "LIVE"},
    {"id": "follow", "label": "Follow"},
    {"id": "subscribe", "label": "Subscribe"},
    {"id": "reactions", "label": "Реакции"},
    {"id": "gaming", "label": "Игровые"},
    {"id": "emoji", "label": "Эмодзи"},
    {"id": "meme", "label": "Мемные"},
    {"id": "custom", "label": "Мои стикеры"},
]

MOTION_EFFECTS: list[dict[str, str]] = [
    {"id": "fade", "label": "Fade (Плавное)"},
    {"id": "slide", "label": "Slide Ease-Out (Выезд)"},
    {"id": "pop", "label": "Pop Ease-Out (Появление)"},
    {"id": "bounce", "label": "Spring Bounce (Пружина)"},
    {"id": "pulse", "label": "Pulse (Мягкое дыхание)"},
    {"id": "glow", "label": "Float (Плавное движение)"},
    {"id": "rotate", "label": "3D Spin / Tilt (Вращение)"},
    {"id": "scale", "label": "Scale Settle (Масштаб)"},
    {"id": "typewriter", "label": "Reveal (Появление)"},
    {"id": "neon", "label": "Broadcast Pulse (Эфир)"},
    {"id": "shake", "label": "Impact Shake (Акцент)"},
    {"id": "elastic", "label": "Elastic Spring (Эластик)"},
]

STICKER_CATALOG: list[dict[str, Any]] = [
    # Twitch
    {"id": "twitch_spin", "category": "twitch", "name": "Twitch 3D Spin", "kind": "platform_3d_spin", "platform": "twitch", "color": "#9146FF", "default_effect": "fade"},
    {"id": "twitch_pulse", "category": "twitch", "name": "Twitch Float Badge", "kind": "platform_clean", "platform": "twitch", "color": "#9146FF", "default_effect": "pulse"},
    {"id": "twitch_badge", "category": "twitch", "name": "Twitch Broadcast Pill", "kind": "social_pill", "platform": "twitch", "text": "TWITCH", "color": "#9146FF", "text_color": "#FFFFFF", "default_effect": "slide"},
    # TikTok
    {"id": "tiktok_spin", "category": "tiktok", "name": "TikTok 3D Spin", "kind": "platform_3d_spin", "platform": "tiktok", "color": "#000000", "default_effect": "fade"},
    {"id": "tiktok_badge", "category": "tiktok", "name": "TikTok Follow Pill", "kind": "social_pill", "platform": "tiktok", "text": "TIKTOK", "color": "#000000", "text_color": "#FFFFFF", "default_effect": "slide"},
    # Telegram
    {"id": "telegram_spin", "category": "telegram", "name": "Telegram 3D Spin", "kind": "platform_3d_spin", "platform": "telegram", "color": "#26A5E4", "default_effect": "fade"},
    {"id": "telegram_badge", "category": "telegram", "name": "Telegram Channel Pill", "kind": "social_pill", "platform": "telegram", "text": "TELEGRAM", "color": "#26A5E4", "text_color": "#FFFFFF", "default_effect": "slide"},
    # YouTube
    {"id": "youtube_play", "category": "youtube", "name": "YouTube Clean Badge", "kind": "platform_clean", "platform": "youtube", "color": "#FF0033", "default_effect": "pop"},
    {"id": "youtube_bell", "category": "youtube", "name": "Subscribe Pill", "kind": "action_pill", "icon": "bell", "text": "SUBSCRIBE", "color": "#FF0033", "text_color": "#FFFFFF", "default_effect": "slide"},
    # LIVE
    {"id": "live_pulse", "category": "live", "name": "LIVE Broadcast Dot", "kind": "live_dot", "text": "LIVE", "color": "#E91916", "default_effect": "fade"},
    {"id": "on_air_neon", "category": "live", "name": "ON AIR Clean", "kind": "live_dot", "text": "ON AIR", "color": "#111318", "accent": "#E91916", "default_effect": "fade"},
    # Follow
    {"id": "follow_heart", "category": "follow", "name": "Follow Heart", "kind": "action_pill", "icon": "heart", "text": "FOLLOW", "color": "#9146FF", "text_color": "#FFFFFF", "default_effect": "slide"},
    {"id": "follow_minimal", "category": "follow", "name": "Follow Minimal", "kind": "action_pill", "icon": "plus", "text": "FOLLOW", "color": "#0E0E10", "text_color": "#FFFFFF", "default_effect": "fade"},
    # Subscribe
    {"id": "sub_gold", "category": "subscribe", "name": "Subscribe Star", "kind": "action_pill", "icon": "star", "text": "ПОДПИШИСЬ", "color": "#0E0E10", "accent": "#FFD23F", "text_color": "#FFFFFF", "default_effect": "slide"},
    # Reactions / Gaming / Emoji / Meme (manual-only optional badges, never auto-spammed)
    {"id": "reaction_gg", "category": "reactions", "name": "GG WP Clean", "kind": "action_pill", "icon": "star", "text": "GG WP", "color": "#0E0E10", "accent": "#4DFFB8", "text_color": "#FFFFFF", "default_effect": "pop"},
    {"id": "gaming_clutch", "category": "gaming", "name": "CLUTCH Badge", "kind": "action_pill", "icon": "star", "text": "CLUTCH", "color": "#0E0E10", "accent": "#4CE8FF", "text_color": "#FFFFFF", "default_effect": "slide"},
    {"id": "reaction_haha", "category": "reactions", "name": "HAHA! (Manual)", "kind": "action_pill", "icon": "none", "text": "HAHA", "color": "#111318", "accent": "#FFE600", "text_color": "#FFE600", "default_effect": "bounce"},
    {"id": "reaction_omg", "category": "reactions", "name": "OMG! (Manual)", "kind": "action_pill", "icon": "none", "text": "OMG", "color": "#111318", "accent": "#FF4D4D", "text_color": "#FFFFFF", "default_effect": "pop"},
    {"id": "gaming_creeper", "category": "gaming", "name": "BOOM! (Manual)", "kind": "action_pill", "icon": "none", "text": "BOOM", "color": "#111318", "accent": "#38D948", "text_color": "#38D948", "default_effect": "pop"},
    {"id": "emoji_fire", "category": "emoji", "name": "Огонь", "kind": "flame", "color": "#141010", "accent": "#FF6B2B", "text_color": "#FFFFFF", "default_effect": "fade"},
    {"id": "meme_wasted", "category": "meme", "name": "WASTED Clean", "kind": "action_pill", "icon": "none", "text": "WASTED", "color": "#110A0C", "accent": "#FF3B30", "text_color": "#FF3B30", "default_effect": "fade"},
]

STICKER_BY_ID: dict[str, dict[str, Any]] = {s["id"]: s for s in STICKER_CATALOG}
SUPPORTED_IMPORT_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".apng", ".webp", ".webm"}


def _hex_rgba(hex_color: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, max(0, min(255, int(round(alpha * 255)))))


def _draw_micro_icon(kind: str, size: int, color: tuple[int, int, int, int]) -> Image.Image:
    ss = 4
    s = max(16, size * ss)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = s / 2.0, s / 2.0
    if kind == "heart":
        r = s * 0.22
        d.ellipse([cx - r * 1.85, cy - r * 1.15, cx + r * 0.15, cy + r * 0.85], fill=color)
        d.ellipse([cx - r * 0.15, cy - r * 1.15, cx + r * 1.85, cy + r * 0.85], fill=color)
        d.polygon([(cx - r * 1.72, cy + r * 0.18), (cx + r * 1.72, cy + r * 0.18), (cx, cy + r * 2.05)], fill=color)
    elif kind == "bell":
        d.pieslice([s * 0.22, s * 0.14, s * 0.78, s * 0.74], start=180, end=360, fill=color)
        d.rectangle([s * 0.22, s * 0.42, s * 0.78, s * 0.70], fill=color)
        d.rounded_rectangle([s * 0.14, s * 0.66, s * 0.86, s * 0.78], radius=int(s * 0.06), fill=color)
        d.ellipse([s * 0.41, s * 0.76, s * 0.59, s * 0.92], fill=color)
    elif kind == "star":
        pts = []
        for i in range(10):
            rad = math.radians(-90 + i * 36)
            rr = s * (0.42 if i % 2 == 0 else 0.18)
            pts.append((cx + math.cos(rad) * rr, cy + math.sin(rad) * rr))
        d.polygon(pts, fill=color)
    elif kind == "plus":
        t = s * 0.12
        d.rounded_rectangle([cx - t, s * 0.16, cx + t, s * 0.84], radius=int(t), fill=color)
        d.rounded_rectangle([s * 0.16, cy - t, s * 0.84, cy + t], radius=int(t), fill=color)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def _render_sticker_frame(spec: dict[str, Any], size: int = 220, phase: float = 0.0) -> Image.Image:
    """Render a broadcast-grade RGBA frame of a built-in animated overlay at phase in [0, 1)."""
    kind = spec.get("kind", "action_pill")
    color = str(spec.get("color") or "#9146FF")
    accent = str(spec.get("accent") or "#FFFFFF")
    text_color = str(spec.get("text_color") or "#FFFFFF")
    text = str(spec.get("text") or "LIVE")

    # Wide pill overlays get a 2.2:1 canvas so text is never cramped
    is_wide = kind in ("live_dot", "social_pill", "action_pill")
    w = int(round(size * 2.15)) if is_wide else size
    h = int(round(size * 0.68)) if is_wide else size
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2

    if kind == "flame":
        # Same vector silhouette for the preview and the encoded PNG.
        def flame(points, fill):
            d.polygon([(round(x*w), round(y*h)) for x, y in points], fill)
        flame([(.38,.02),(.61,.19),(.72,.38),(.76,.27),(.87,.48),(.9,.65),
               (.84,.82),(.7,.94),(.5,.99),(.3,.94),(.16,.82),(.1,.65),
               (.13,.48),(.25,.32),(.26,.51),(.38,.37),(.44,.19)], "#FF5522")
        flame([(.53,.32),(.67,.54),(.67,.65),(.75,.56),(.78,.74),
               (.7,.88),(.5,.98),(.3,.88),(.23,.72),(.32,.54),(.39,.66)], "#FFB522")
        flame([(.51,.61),(.63,.8),(.59,.91),(.5,.96),(.4,.91),(.37,.8)], "#FFF5BA")
        return img

    if kind in ("platform_3d_spin", "platform_clean"):
        # Clean circular/squircle brand coin with smooth 3D Y-axis rotation (zero cheesy neon blobs!)
        coin_d = int(size * 0.66)
        coin = Image.new("RGBA", (coin_d, coin_d), (0, 0, 0, 0))
        cd = ImageDraw.Draw(coin)
        cd.rounded_rectangle([0, 0, coin_d - 1, coin_d - 1], radius=int(coin_d * 0.24), fill=_hex_rgba(color, 1.0))
        icon_sz = int(coin_d * 0.62)
        icon = _draw_platform_icon(str(spec.get("platform") or "twitch"), icon_sz, fg_rgba=(255, 255, 255, 255))
        coin.alpha_composite(icon, ((coin_d - icon_sz) // 2, (coin_d - icon_sz) // 2))

        if kind == "platform_3d_spin":
            # Smooth 3D Y-axis horizontal foreshortening
            scale_x = max(0.16, abs(math.cos(phase * 2.0 * math.pi)))
            sw = max(8, int(round(coin_d * scale_x)))
            coin_rot = coin.resize((sw, coin_d), Image.Resampling.LANCZOS)
            # Subtle vertical float
            float_y = int(round(math.sin(phase * 2.0 * math.pi) * (size * 0.03)))
            # Soft shadow
            sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).ellipse(
                [cx - sw // 2, cy + coin_d // 2 - 4, cx + sw // 2, cy + coin_d // 2 + 12],
                fill=(0, 0, 0, 75),
            )
            sh = sh.filter(ImageFilter.GaussianBlur(radius=6))
            img = Image.alpha_composite(img, sh)
            img.alpha_composite(coin_rot, (cx - sw // 2, cy - coin_d // 2 + float_y))
        else:
            float_y = int(round(math.sin(phase * 2.0 * math.pi) * (size * 0.035)))
            img.alpha_composite(coin, (cx - coin_d // 2, cy - coin_d // 2 + float_y))
        return img

    if kind == "live_dot":
        # Broadcast LIVE indicator with smooth pulsing radar ring
        bh = int(h * 0.72)
        bw = int(w * 0.78)
        bx0, by0 = (w - bw) // 2, (h - bh) // 2
        # Soft drop shadow
        sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([bx0, by0 + 4, bx0 + bw, by0 + bh + 4], radius=int(bh * 0.28), fill=(0, 0, 0, 90))
        img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(radius=5)))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=int(bh * 0.28), fill=_hex_rgba(color, 0.96))

        dot_col = _hex_rgba(accent, 1.0) if color.lower() == "#111318" else (255, 255, 255, 255)
        dot_x = bx0 + int(bh * 0.56)
        base_r = max(4, int(bh * 0.18))
        # Expanding translucent pulse ring
        ring_p = (phase % 1.0)
        ring_r = int(base_r * (1.0 + ring_p * 1.45))
        ring_alpha = int(round((1.0 - ring_p) * 160))
        if ring_alpha > 8:
            d.ellipse([dot_x - ring_r, cy - ring_r, dot_x + ring_r, cy + ring_r], outline=(*dot_col[:3], ring_alpha), width=2)
        d.ellipse([dot_x - base_r, cy - base_r, dot_x + base_r, cy + base_r], fill=dot_col)

        font = _load_banner_font("Segoe UI", max(16, int(bh * 0.52)))
        tb = d.textbbox((0, 0), text, font=font)
        tx = dot_x + int(bh * 0.44)
        ty = cy - (tb[3] - tb[1]) // 2 - tb[1]
        d.text((tx, ty), text, font=font, fill=(255, 255, 255, 255))
        return img

    # Clean broadcast social_pill or action_pill
    bh = int(h * 0.72)
    bw = int(w * 0.88)
    bx0, by0 = (w - bw) // 2, (h - bh) // 2
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([bx0, by0 + 4, bx0 + bw, by0 + bh + 4], radius=bh // 2, fill=(0, 0, 0, 95))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(radius=6)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=bh // 2, fill=_hex_rgba(color, 0.96))

    font = _load_banner_font("Segoe UI", max(16, int(bh * 0.44)))
    tb = d.textbbox((0, 0), text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    ico_sz = int(bh * 0.54)
    has_ico = kind == "social_pill" or str(spec.get("icon") or "none") != "none"
    gap = int(bh * 0.22) if has_ico else 0
    total_content = (ico_sz if has_ico else 0) + gap + tw
    start_x = cx - total_content // 2

    if kind == "social_pill":
        ico = _draw_platform_icon(str(spec.get("platform") or "twitch"), ico_sz, fg_rgba=(255, 255, 255, 255))
        img.alpha_composite(ico, (start_x, cy - ico_sz // 2))
        tx = start_x + ico_sz + gap - tb[0]
    elif has_ico:
        ico = _draw_micro_icon(str(spec.get("icon")), ico_sz, _hex_rgba(accent, 1.0))
        img.alpha_composite(ico, (start_x, cy - ico_sz // 2))
        tx = start_x + ico_sz + gap - tb[0]
    else:
        tx = start_x - tb[0]

    ty = cy - th // 2 - tb[1]
    ImageDraw.Draw(img).text((tx, ty), text, font=font, fill=_hex_rgba(text_color, 1.0))
    return img


def render_sticker_animated_webp_bytes(sticker_id: str, size: int = 160, frames: int = 18) -> bytes:
    """Render a smooth animated WebP preview in memory for the Motion Studio UI."""
    spec = STICKER_BY_ID.get(sticker_id, STICKER_CATALOG[0])
    imgs = [_render_sticker_frame(spec, size=size, phase=i / frames) for i in range(frames)]
    buf = io.BytesIO()
    imgs[0].save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=imgs[1:],
        duration=55,
        loop=0,
        lossless=False,
        quality=90,
    )
    return buf.getvalue()


def render_sticker_asset(sticker: dict[str, Any], out_base: Path, size: int = 200) -> tuple[Path, int, int, bool]:
    """Render a built-in animated overlay to lossless 20fps APNG (or pass through custom user file)."""
    custom_path = str(sticker.get("asset_path") or "").strip()
    scale = max(0.35, min(2.2, float(sticker.get("scale", 1.0))))
    target_sz = max(64, int(round(size * scale)))

    if custom_path and Path(custom_path).exists():
        ext = Path(custom_path).suffix.lower()
        if ext in (".gif", ".apng", ".webp", ".webm"):
            if ext != ".webm":
                with Image.open(custom_path) as source:
                    ratio = target_sz / max(source.size)
                    return Path(custom_path), max(1,round(source.width*ratio)), max(1,round(source.height*ratio)), True
            return Path(custom_path), target_sz, target_sz, True
        img = Image.open(custom_path).convert("RGBA")
        ratio = target_sz / max(1, max(img.width, img.height))
        img = img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.Resampling.LANCZOS)
        out_png = out_base.with_suffix(".png")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_png, "PNG")
        return out_png, img.width, img.height, False

    spec = STICKER_BY_ID.get(str(sticker.get("sticker_id") or ""), STICKER_CATALOG[0])
    opacity = max(0.05, min(1.0, float(sticker.get("opacity", 1.0))))
    n_frames = 20 if spec.get("kind") in ("platform_3d_spin", "live_dot") else 1
    frames: list[Image.Image] = []
    for i in range(n_frames):
        frm = _render_sticker_frame(spec, size=target_sz, phase=i / max(n_frames, 1))
        if opacity < 0.995:
            r, g, b, a = frm.split()
            a = a.point(lambda p: int(p * opacity))
            frm = Image.merge("RGBA", (r, g, b, a))
        frames.append(frm)

    out_base.parent.mkdir(parents=True, exist_ok=True)
    if n_frames > 1:
        out_apng = out_base.with_suffix(".apng")
        frames[0].save(
            out_apng,
            format="PNG",
            save_all=True,
            append_images=frames[1:],
            duration=55,
            loop=0,
            disposal=2,
        )
        return out_apng, frames[0].width, frames[0].height, True

    out_png = out_base.with_suffix(".png")
    frames[0].save(out_png, "PNG")
    return out_png, frames[0].width, frames[0].height, False


def render_sticker_static_png(sticker: dict[str, Any], out_png: Path, size: int = 220) -> tuple[Path, int, int]:
    """Backward-compatible wrapper returning (path, w, h)."""
    p, w, h, _ = render_sticker_asset(sticker, out_png, size=size)
    return p, w, h


def build_stickers_ffmpeg_plan(
    stickers: list[dict[str, Any]],
    canvas_w: int,
    canvas_h: int,
    clip_dur: float,
    work_dir: Path,
    first_input_idx: int,
    in_video_label: str,
) -> tuple[list[str], list[str], str, int]:
    """Compile Motion Studio overlays into FFmpeg input args & filtergraph with real easing curves."""
    if not stickers:
        return [], [], in_video_label, first_input_idx

    ordered = sorted([s for s in stickers if s.get("visible", True)], key=lambda s: int(s.get("z_index", 25)))
    if not ordered:
        return [], [], in_video_label, first_input_idx

    input_args: list[str] = []
    chains: list[str] = []
    cur = in_video_label
    inp_idx = first_input_idx

    for i, st in enumerate(ordered, first_input_idx):
        effect = str(st.get("effect") or "fade").lower()
        delay = max(0.0, float(st.get("delay", 0.0)))
        dur = max(0.01 if st.get("exact_interval") else 0.6, float(st.get("duration", clip_dur)))
        loop = bool(st.get("loop", True))
        t_end = clip_dur if loop and dur >= clip_dur else min(clip_dur, delay + dur)

        asset_p, pw, ph, is_anim = render_sticker_asset(
            st, work_dir / f"stk_{i}", size=int(min(canvas_w, canvas_h) * 0.16)
        )
        ext = asset_p.suffix.lower()

        if is_anim:
            if ext == ".gif":
                input_args.extend(["-ignore_loop", "0" if loop else "1", "-i", str(asset_p)])
            else:
                input_args.extend(["-stream_loop", "-1" if loop else "0", "-i", str(asset_p)])
        else:
            input_args.extend(["-loop", "1", "-t", f"{clip_dur:.2f}", "-i", str(asset_p)])

        cx = max(16, min(canvas_w - pw - 16, int(round(float(st.get("x", 0.80)) * canvas_w - pw / 2))))
        cy = max(16, min(canvas_h - ph - 16, int(round(float(st.get("y", 0.18)) * canvas_h - ph / 2))))

        prep = f"stkp{i}"
        prep_filters = ["format=rgba"]
        if st.get("asset_path"):
            if is_anim:
                prep_filters.append(f"scale={pw}:{ph if ext != '.webm' else -2}:flags=lanczos")
            prep_filters.append(f"colorchannelmixer=aa={float(st.get('opacity',1)):.4f}")

        # Smooth entrance (0.38s) and faster exit (0.26s = ~70% of enter per Motion Design Craft!)
        enter_d = min(0.38, max(0.15, (t_end - delay) * 0.22))
        exit_d = min(0.26, max(0.12, enter_d * 0.70))
        prep_filters.append(f"fade=t=in:st={delay:.2f}:d={enter_d:.2f}:alpha=1")
        if t_end < clip_dur - 0.10:
            prep_filters.append(f"fade=t=out:st={max(delay + enter_d, t_end - exit_d):.2f}:d={exit_d:.2f}:alpha=1")
        if effect == "rotate" and not is_anim:
            prep_filters.append("rotate=0.14*sin(t*2.8):c=none:ow=iw:oh=ih")
        chains.append(f"[{inp_idx}:v]{','.join(prep_filters)}[{prep}]")

        # Real cubic ease-out: 1 - (1 - p)^3 and damped spring physics (no robotic linear!)
        dt = f"max(0,t-{delay:.2f})"
        p_in = f"min(1,{dt}/{enter_d:.2f})"
        ease_out = f"(1-pow(1-{p_in},3))"

        x_expr, y_expr = str(cx), str(cy)
        if effect == "slide":
            # Smooth cubic ease-out slide in from right edge (90px offset)
            x_expr = f"{cx}+90*(1-{ease_out})"
        elif effect == "bounce":
            # Critically-damped spring settle (< 8% overshoot)
            y_expr = f"{cy}-22*exp(-{dt}*5.5)*cos({dt}*11.0)"
        elif effect == "elastic":
            y_expr = f"{cy}-26*exp(-{dt}*4.5)*sin({dt}*9.5)"
        elif effect in ("pulse", "glow", "neon"):
            # Gentle sinusoidal float (6px amplitude)
            y_expr = f"{cy}+sin(t*2.6)*6"
        elif effect == "shake":
            x_expr = f"{cx}+sin(t*26.0)*6*exp(-{dt}*3.2)"
            y_expr = f"{cy}+cos(t*22.0)*4*exp(-{dt}*3.2)"
        elif effect in ("pop", "scale", "typewriter"):
            # Smooth cubic ease-out upward settle (18px)
            y_expr = f"{cy}+18*(1-{ease_out})"

        nxt = f"vstk{i}"
        chains.append(
            f"[{cur}][{prep}]overlay=x='{x_expr}':y='{y_expr}':enable='between(t,{delay:.2f},{t_end:.2f})':shortest=1[{nxt}]"
        )
        cur = nxt
        inp_idx += 1

    return input_args, chains, cur, inp_idx
