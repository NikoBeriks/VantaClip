"""WYSIWYG RGBA overlay layer renderer (Pillow) and FFmpeg animation filtergraph builder.

Supports multi-layer text, transparent PNG logos/watermarks, rounded backgrounds, stroke,
shadow, glow, letter spacing, rotation, safe-zone aware positioning, all 13 animations,
and all 5 timing modes with zero mandatory VANTA watermark.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

FONT_FILES: dict[str, list[str]] = {
    "Segoe UI": ["segoeuib.ttf", "segoeui.ttf"],
    "Arial": ["arialbd.ttf", "arial.ttf"],
    "Impact": ["impact.ttf", "arialbd.ttf"],
    "Montserrat": ["Montserrat-Bold.ttf", "segoeuib.ttf", "arialbd.ttf"],
    "Trebuchet MS": ["trebucbd.ttf", "trebuc.ttf"],
    "Verdana": ["verdanab.ttf", "verdana.ttf"],
    "Georgia": ["georgiab.ttf", "georgia.ttf"],
    "Consolas": ["consolab.ttf", "consola.ttf"],
}


def _hex_to_rgba(hex_color: str, alpha_0_1: float = 1.0) -> tuple[int, int, int, int]:
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
    except ValueError:
        r, g, b = 255, 255, 255
    a = max(0, min(255, int(round(max(0.0, min(1.0, alpha_0_1)) * 255))))
    return (r, g, b, a)


def _load_font(font_family: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts_dir = Path("C:/Windows/Fonts")
    candidates = FONT_FILES.get(font_family, []) + ["segoeuib.ttf", "arialbd.ttf", "segoeui.ttf", "arial.ttf"]
    for fn in candidates:
        fp = fonts_dir / fn
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), max(12, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _measure_text_spaced(draw: ImageDraw.ImageDraw, text: str, font: Any, spacing: int) -> tuple[int, int]:
    if not text:
        return (0, 0)
    if spacing == 0:
        bbox = draw.textbbox((0, 0), text, font=font)
        return (max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1]))
    total_w = 0
    max_h = 0
    for idx, ch in enumerate(text):
        bbox = draw.textbbox((0, 0), ch, font=font)
        cw = max(1, bbox[2] - bbox[0])
        ch_h = max(1, bbox[3] - bbox[1])
        total_w += cw + (spacing if idx < len(text) - 1 else 0)
        max_h = max(max_h, ch_h)
    return (total_w, max_h)


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int, spacing: int) -> list[str]:
    lines: list[str] = []
    for para in text.splitlines() or [""]:
        words = para.split(" ")
        cur = ""
        for w in words:
            trial = f"{cur} {w}".strip() if cur else w
            tw, _ = _measure_text_spaced(draw, trial, font, spacing)
            if tw <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines or [text]


def _draw_spaced_line(
    draw: ImageDraw.ImageDraw,
    pos: tuple[int, int],
    text: str,
    font: Any,
    fill: tuple[int, int, int, int],
    spacing: int,
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int, int] | None = None,
) -> None:
    x, y = pos
    if spacing == 0:
        draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
        return
    cursor_x = x
    for ch in text:
        draw.text((cursor_x, y), ch, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
        bbox = draw.textbbox((0, 0), ch, font=font)
        cursor_x += max(1, bbox[2] - bbox[0]) + spacing


def render_text_layer_png(
    layer: dict[str, Any],
    canvas_w: int,
    canvas_h: int,
    out_png: Path,
    text_override: str | None = None,
    shimmer_phase: float | None = None,
) -> tuple[Path, int, int]:
    """Render a single text/badge overlay layer to a transparent RGBA PNG."""
    text = str(text_override if text_override is not None else layer.get("text") or "").strip()
    if not text:
        text = " "
    scale_ref = min(canvas_w / 1080.0, canvas_h / 1920.0) if canvas_h >= canvas_w else (canvas_h / 1080.0)
    font_size = max(14, int(round(int(layer.get("font_size", 36)) * max(0.75, scale_ref))))
    font = _load_font(str(layer.get("font_family", "Segoe UI")), font_size)
    spacing = int(layer.get("letter_spacing", 0))
    max_text_w = max(140, int(canvas_w * min(0.90, max(0.18, float(layer.get("width", 0.45))))))

    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(dummy)
    lines = _wrap_text(ddraw, text, font, max_text_w, spacing)

    line_metrics = [_measure_text_spaced(ddraw, ln, font, spacing) for ln in lines]
    text_block_w = max((w for w, _ in line_metrics), default=40)
    line_h = max((h for _, h in line_metrics), default=font_size) + int(font_size * 0.25)
    text_block_h = line_h * len(lines)

    bg_enabled = bool(layer.get("bg_enabled", True))
    pad_x = int(font_size * 0.55) if bg_enabled else 12
    pad_y = int(font_size * 0.34) if bg_enabled else 10
    glow_en = bool(layer.get("glow_enabled", False)) or layer.get("animation") == "glow"
    shadow_en = bool(layer.get("shadow_enabled", True))
    extra_margin = 24 if (glow_en or shadow_en) else 8

    box_w = text_block_w + pad_x * 2
    box_h = text_block_h + pad_y * 2
    img_w = box_w + extra_margin * 2
    img_h = box_h + extra_margin * 2

    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))

    # Background pill
    if bg_enabled:
        bg_layer = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bg_layer)
        bg_rgba = _hex_to_rgba(str(layer.get("bg_color", "#0D1017")), float(layer.get("bg_opacity", 0.74)))
        radius = max(0, min(box_h // 2, int(layer.get("bg_radius", 14))))
        rect = [extra_margin, extra_margin, extra_margin + box_w, extra_margin + box_h]
        bdraw.rounded_rectangle(rect, radius=radius, fill=bg_rgba, outline=(220, 226, 238, 65), width=1)
        if layer.get("animation") == "platinum_shimmer":
            # Subtle platinum rim accent
            bdraw.rounded_rectangle(rect, radius=radius, outline=(235, 240, 250, 145), width=2)
        img = Image.alpha_composite(img, bg_layer)

    align = str(layer.get("align", "left"))
    stroke_w = max(0, min(10, int(layer.get("stroke_width", 2))))
    stroke_rgba = _hex_to_rgba(str(layer.get("stroke_color", "#080A0E")), 1.0)
    fill_rgba = _hex_to_rgba(str(layer.get("color", "#F4F6FA")), 1.0)

    def _draw_all_lines(target_img: Image.Image, dx: int, dy: int, color_rgba: tuple[int, int, int, int], sw: int) -> None:
        td = ImageDraw.Draw(target_img)
        cy = extra_margin + pad_y + dy
        for ln, (lw, _) in zip(lines, line_metrics):
            if align == "center":
                lx = extra_margin + pad_x + (text_block_w - lw) // 2 + dx
            elif align == "right":
                lx = extra_margin + pad_x + (text_block_w - lw) + dx
            else:
                lx = extra_margin + pad_x + dx
            _draw_spaced_line(td, (lx, cy), ln, font, color_rgba, spacing, stroke_width=sw, stroke_fill=stroke_rgba if sw > 0 else None)
            cy += line_h

    # Outer glow
    if glow_en:
        glow_img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        glow_rgba = _hex_to_rgba(str(layer.get("glow_color", "#C8D2E2")), 0.85)
        _draw_all_lines(glow_img, 0, 0, glow_rgba, max(2, stroke_w))
        glow_img = glow_img.filter(ImageFilter.GaussianBlur(radius=8))
        img = Image.alpha_composite(img, glow_img)

    # Drop shadow
    if shadow_en:
        sh_img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        sh_rgba = _hex_to_rgba(str(layer.get("shadow_color", "#000000")), 0.65)
        _draw_all_lines(sh_img, 3, 4, sh_rgba, 0)
        blur_r = max(1, min(16, int(layer.get("shadow_blur", 6))))
        sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=blur_r // 2 + 1))
        img = Image.alpha_composite(img, sh_img)

    # Foreground crisp text
    fg_img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    _draw_all_lines(fg_img, 0, 0, fill_rgba, stroke_w)

    # Platinum shimmer metallic glint pass
    if layer.get("animation") == "platinum_shimmer" and shimmer_phase is not None:
        glint = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glint)
        band_x = int((shimmer_phase % 1.0) * (img_w + 120)) - 60
        gdraw.polygon(
            [(band_x, 0), (band_x + 48, 0), (band_x + 18, img_h), (band_x - 30, img_h)],
            fill=(255, 255, 255, 130),
        )
        glint = glint.filter(ImageFilter.GaussianBlur(radius=6))
        # Mask glint by foreground alpha
        fg_alpha = fg_img.split()[3]
        glint_masked = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        glint_masked.paste(glint, (0, 0), fg_alpha)
        fg_img = Image.alpha_composite(fg_img, glint_masked)

    img = Image.alpha_composite(img, fg_img)

    # Rotation
    rot = float(layer.get("rotation", 0.0))
    if abs(rot) > 0.2:
        img = img.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)

    # Global opacity
    opacity = max(0.05, min(1.0, float(layer.get("opacity", 1.0))))
    if opacity < 0.995:
        r, g, b, a = img.split()
        a = a.point(lambda p: int(p * opacity))
        img = Image.merge("RGBA", (r, g, b, a))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png, img.width, img.height


def render_image_layer_png(
    layer: dict[str, Any],
    canvas_w: int,
    canvas_h: int,
    out_png: Path,
) -> tuple[Path, int, int] | None:
    """Render a transparent PNG logo/watermark image layer with resize, rotation, and opacity."""
    src_path = Path(str(layer.get("image_path") or ""))
    if not src_path.exists():
        return None
    img = Image.open(src_path).convert("RGBA")
    target_w = max(32, int(canvas_w * min(0.85, max(0.05, float(layer.get("width", 0.16))))))
    ratio = target_w / max(1, img.width)
    target_h = max(32, int(round(img.height * ratio)))
    img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)

    rot = float(layer.get("rotation", 0.0))
    if abs(rot) > 0.2:
        img = img.rotate(-rot, resample=Image.Resampling.BICUBIC, expand=True)

    opacity = max(0.05, min(1.0, float(layer.get("opacity", 1.0))))
    if opacity < 0.995:
        r, g, b, a = img.split()
        a = a.point(lambda p: int(p * opacity))
        img = Image.merge("RGBA", (r, g, b, a))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png, img.width, img.height


def _timing_window(layer: dict[str, Any], clip_dur: float) -> tuple[str, float, float]:
    """Return (ffmpeg_enable_expr, start_t, end_t)."""
    mode = str(layer.get("timing_mode", "full"))
    start_s = max(0.0, float(layer.get("start_sec", 0.0)))
    dur_s = max(0.01 if layer.get("exact_interval") else 0.4, float(layer.get("duration_sec", 4.0)))
    period_s = max(dur_s + 0.5, float(layer.get("period_sec", 10.0)))

    if mode == "start_only":
        e = min(clip_dur, start_s + dur_s)
        return (f"between(t,{start_s:.2f},{e:.2f})", start_s, e)
    if mode == "end_only":
        s = max(0.0, clip_dur - dur_s)
        return (f"between(t,{s:.2f},{clip_dur:.2f})", s, clip_dur)
    if mode == "custom":
        e = min(clip_dur, start_s + dur_s)
        return (f"between(t,{start_s:.2f},{e:.2f})", start_s, e)
    if mode == "periodic":
        return (f"lt(mod(t,{period_s:.2f}),{dur_s:.2f})", 0.0, clip_dur)
    return (f"between(t,0,{clip_dur:.2f})", 0.0, clip_dur)


def build_overlay_ffmpeg_plan(
    overlays: list[dict[str, Any]],
    canvas_w: int,
    canvas_h: int,
    clip_dur: float,
    work_dir: Path,
    first_input_idx: int,
    in_video_label: str,
) -> tuple[list[str], list[str], str]:
    """Prepare PNG assets and FFmpeg filtergraph segments for all branding/text/logo layers.

    Returns (extra_ffmpeg_input_args, filtergraph_chains, final_video_label).
    """
    if not overlays:
        return [], [], in_video_label

    ordered = sorted(
        [o for o in overlays if o.get("visible", True)],
        key=lambda o: int(o.get("z_index", 10)),
    )
    if not ordered:
        return [], [], in_video_label

    input_args: list[str] = []
    chains: list[str] = []
    cur_label = in_video_label
    inp_idx = first_input_idx
    ov_counter = first_input_idx

    for idx, layer in enumerate(ordered, first_input_idx):
        kind = str(layer.get("kind", "text"))
        anim = str(layer.get("animation", "fade_in"))
        enable_expr, t_start, t_end = _timing_window(layer, clip_dur)
        px = int(round(float(layer.get("x", 0.08)) * canvas_w))
        py = int(round(float(layer.get("y", 0.13)) * canvas_h))

        # Special multi-frame animations: typewriter & dynamic_switch & platinum_shimmer
        if kind == "text" and anim == "typewriter":
            full_txt = str(layer.get("text") or "").strip()
            steps = min(8, max(2, len(full_txt)))
            type_dur = min(1.6, max(0.5, (t_end - t_start) * 0.4))
            step_dt = type_dur / steps
            for s_i in range(steps):
                cut = max(1, int(math.ceil((s_i + 1) * len(full_txt) / steps)))
                png_p, pw, ph = render_text_layer_png(layer, canvas_w, canvas_h, work_dir / f"ov_{idx}_tw_{s_i}.png", text_override=full_txt[:cut])
                st = t_start + s_i * step_dt
                en = (t_start + (s_i + 1) * step_dt) if s_i < steps - 1 else t_end
                input_args.extend(["-loop", "1", "-t", f"{clip_dur:.2f}", "-i", str(png_p)])
                cx = max(0, min(canvas_w - pw, px))
                cy = max(0, min(canvas_h - ph, py))
                next_label = f"vov{ov_counter}"
                chains.append(f"[{cur_label}][{inp_idx}:v]overlay=x={cx}:y={cy}:enable='between(t,{st:.2f},{en:.2f})':shortest=1[{next_label}]")
                cur_label = next_label
                inp_idx += 1
                ov_counter += 1
            continue

        if kind == "text" and anim == "dynamic_switch" and len(layer.get("alt_texts") or []) >= 2:
            texts = [str(t).strip() for t in layer["alt_texts"] if str(t).strip()]
            period = max(2.0, float(layer.get("period_sec", 4.5)))
            total_cycle = period * len(texts)
            for t_i, txt in enumerate(texts):
                png_p, pw, ph = render_text_layer_png(layer, canvas_w, canvas_h, work_dir / f"ov_{idx}_sw_{t_i}.png", text_override=txt)
                input_args.extend(["-loop", "1", "-t", f"{clip_dur:.2f}", "-i", str(png_p)])
                cx = max(0, min(canvas_w - pw, px))
                cy = max(0, min(canvas_h - ph, py))
                slot_s = t_i * period
                slot_e = (t_i + 1) * period
                en_sw = f"between(mod(t,{total_cycle:.2f}),{slot_s:.2f},{slot_e:.2f})*{enable_expr}"
                next_label = f"vov{ov_counter}"
                chains.append(f"[{cur_label}][{inp_idx}:v]overlay=x={cx}:y={cy}:enable='{en_sw}':shortest=1[{next_label}]")
                cur_label = next_label
                inp_idx += 1
                ov_counter += 1
            continue

        # Render single PNG (text or image)
        if kind == "image":
            res_img = render_image_layer_png(layer, canvas_w, canvas_h, work_dir / f"ov_{idx}_img.png")
            if res_img is None:
                continue
            png_p, pw, ph = res_img
        else:
            shimmer_ph = 0.45 if anim == "platinum_shimmer" else None
            png_p, pw, ph = render_text_layer_png(layer, canvas_w, canvas_h, work_dir / f"ov_{idx}_txt.png", shimmer_phase=shimmer_ph)

        cx = max(0, min(canvas_w - pw, px))
        cy = max(0, min(canvas_h - ph, py))
        input_args.extend(["-loop", "1", "-t", f"{clip_dur:.2f}", "-i", str(png_p)])

        ov_in = f"{inp_idx}:v"
        prep_label = f"ovp{ov_counter}"
        prep_filters = ["format=rgba"]

        fade_d = min(0.45, max(0.15, (t_end - t_start) * 0.25))
        fade_out_d = min(0.45, max(0.15, float(layer.get("fade_out_sec", 0.35))))
        if anim in ("fade_in", "glow", "platinum_shimmer"):
            prep_filters.append(f"fade=t=in:st={t_start:.2f}:d={fade_d:.2f}:alpha=1")
        if anim == "fade_out":
            fo_st = max(t_start, t_end - fade_out_d)
            prep_filters.append(f"fade=t=out:st={fo_st:.2f}:d={fade_out_d:.2f}:alpha=1")
        elif anim in ("fade_in", "slide_right", "slide_left", "slide_up", "slide_down", "bounce", "scale"):
            fo_st = max(t_start + fade_d, t_end - fade_out_d)
            if fo_st < t_end and layer.get("timing_mode", "full") != "full":
                prep_filters.append(f"fade=t=out:st={fo_st:.2f}:d={fade_out_d:.2f}:alpha=1")

        chains.append(f"[{ov_in}]{','.join(prep_filters)}[{prep_label}]")

        # Motion expressions for x / y
        dt_expr = f"max(0,t-{t_start:.2f})"
        x_expr = str(cx)
        y_expr = str(cy)
        if anim == "slide_right":
            x_expr = f"if(lt({dt_expr},0.45),{canvas_w}+({cx}-{canvas_w})*({dt_expr}/0.45),{cx})"
        elif anim == "slide_left":
            x_expr = f"if(lt({dt_expr},0.45),-{pw}+({cx}+{pw})*({dt_expr}/0.45),{cx})"
        elif anim == "slide_up":
            y_expr = f"if(lt({dt_expr},0.45),{canvas_h}+({cy}-{canvas_h})*({dt_expr}/0.45),{cy})"
        elif anim == "slide_down":
            y_expr = f"if(lt({dt_expr},0.45),-{ph}+({cy}+{ph})*({dt_expr}/0.45),{cy})"
        elif anim == "bounce":
            y_expr = f"{cy}-abs(sin({dt_expr}*5.0))*14*exp(-{dt_expr}*1.4)"
        elif anim in ("pulse", "scale"):
            y_expr = f"{cy}+sin(t*3.2)*5"

        next_label = f"vov{ov_counter}"
        chains.append(
            f"[{cur_label}][{prep_label}]overlay=x='{x_expr}':y='{y_expr}':enable='{enable_expr}':shortest=1[{next_label}]"
        )
        cur_label = next_label
        inp_idx += 1
        ov_counter += 1

    return input_args, chains, cur_label
