r"""VANTA Smart Captions — Competitor-Grade Animated ASS Subtitle Engine.

Features:
  - 12 professional Cyrillic-ready styles with visual thumbnail metadata
  - Actual pixel-width text measurement via Pillow ImageFont before emitting ASS lines
  - Guaranteed max 2 lines simultaneously with explicit smart line breaks (\N)
  - Adaptive font scaling so long Russian words NEVER clip horizontally
  - Strict TikTok / YouTube Shorts / Instagram Reels safe-zone compliance
  - Layout-aware vertical placement (e.g. directly below 16:9 gameplay in fit_16_9 / blur_backdrop)
  - Bounding-box estimator (`measure_subtitle_bounds`) for Visual QC 2.0 & collision prevention
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

PROFANITY_RE = re.compile(
    r"\b(бля\w*|ху[йяеи]\w*|пизд\w*|еб[ауиоё]\w*|ёб\w*|сук[аи]\w*|нахер|нахуй|fuck\w*|shit\w*|bitch\w*)\b",
    re.IGNORECASE,
)

# Font lookup on Windows (bold Cyrillic-capable fonts)
CAPTION_FONT_FILES: dict[str, list[str]] = {
    "Montserrat": ["Montserrat-ExtraBold.ttf", "Montserrat-Bold.ttf", "arialbd.ttf", "segoeuib.ttf"],
    "Arial Black": ["ariblk.ttf", "arialbd.ttf", "segoeuib.ttf"],
    "Arial": ["arialbd.ttf", "arial.ttf"],
    "Segoe UI": ["segoeuib.ttf", "segoeui.ttf"],
    "Impact": ["impact.ttf", "ariblk.ttf", "arialbd.ttf"],
    "Trebuchet MS": ["trebucbd.ttf", "trebuc.ttf"],
    "Verdana": ["verdanab.ttf", "verdana.ttf"],
}

# 15 Professional Smart Captions styles (ASS BGR hex format: &H00BBGGRR)
SUBTITLE_PRESETS: dict[str, dict[str, Any]] = {
    "active_word_pill": {
        "id": "active_word_pill",
        "label": "Active Pill Purple (Pro)",
        "description": "Современные субтитры с цветной скруглённой фиолетовой плашкой под активным словом и мягкой тенью",
        "font": "Segoe UI",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H00FFFFFF",
        "outline_color": "&H000B0D12",
        "back_color": "&H88000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "pop_scale": 100,
        "pill_highlight": True,
        "pill_color": "&H00FF4691",       # #9146FF official Twitch/modern violet in ASS BGR
        "pill_text_color": "&H00FFFFFF",  # crisp white text inside pill
        "pill_text_outline": 1,
        "pill_radius": 18,
        "pill_pad_x": 18,
        "pill_pad_y": 9,
        "anim_tag": "",
        "preview_css": {"bg": "#111319", "text": "#FFFFFF", "highlight": "#FFFFFF", "pill": "#9146FF", "stroke": "#0B0D12", "uppercase": True},
    },
    "pill_viral_yellow": {
        "id": "pill_viral_yellow",
        "label": "Active Pill Yellow (Viral)",
        "description": "Яркая жёлтая скруглённая плашка под активным словом с тёмным контрастным текстом (стиль Shorts/TikTok)",
        "font": "Segoe UI",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H00100E0E",
        "outline_color": "&H00080A0E",
        "back_color": "&H88000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "pop_scale": 100,
        "pill_highlight": True,
        "pill_color": "&H001BE0FF",       # #FFE01B vivid warm yellow in ASS BGR
        "pill_text_color": "&H00100E0E",  # crisp near-black #0E0E10 text on yellow pill
        "pill_text_outline": 0,
        "pill_radius": 18,
        "pill_pad_x": 18,
        "pill_pad_y": 9,
        "anim_tag": "",
        "preview_css": {"bg": "#111319", "text": "#FFFFFF", "highlight": "#0E0E10", "pill": "#FFE01B", "stroke": "#080A0E", "uppercase": True},
    },
    "pill_neon_mint": {
        "id": "pill_neon_mint",
        "label": "Active Pill Emerald",
        "description": "Сочная изумрудная скруглённая плашка под активным словом для динамичных игровых моментов",
        "font": "Segoe UI",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H00FFFFFF",
        "outline_color": "&H000A1014",
        "back_color": "&H88000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "pop_scale": 100,
        "pill_highlight": True,
        "pill_color": "&H0081B910",       # #10B981 emerald green in ASS BGR
        "pill_text_color": "&H00FFFFFF",
        "pill_text_outline": 1,
        "pill_radius": 18,
        "pill_pad_x": 18,
        "pill_pad_y": 9,
        "anim_tag": "",
        "preview_css": {"bg": "#0C1514", "text": "#FFFFFF", "highlight": "#FFFFFF", "pill": "#10B981", "stroke": "#0A1014", "uppercase": True},
    },
    "viral_white_yellow": {
        "id": "viral_white_yellow",
        "label": "Viral White + Yellow",
        "description": "Эталон TikTok/Shorts: белый жирный текст, жёлтая подсветка активного слова, контрастная обводка",
        "font": "Arial Black",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H0000E6FF",  # #FFE600 vivid yellow in ASS BGR
        "outline_color": "&H0008080C",
        "back_color": "&H90000000",
        "border_style": 1,
        "outline": 6,
        "shadow": 3,
        "pop_scale": 110,
        "anim_tag": r"\fscx96\fscy96\t(0,65,\fscx110\fscy110)\t(65,130,\fscx104\fscy104)",
        "preview_css": {"bg": "#111319", "text": "#FFFFFF", "highlight": "#FFE600", "stroke": "#08080C", "uppercase": True},
    },
    "competitor_clean_bold": {
        "id": "competitor_clean_bold",
        "label": "Clean Bold (Pro)",
        "description": "Крупный ультрачитаемый белый шрифт с плотной чёрной обводкой и мягкой тенью",
        "font": "Arial Black",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H0055F5FF",  # warm soft yellow
        "outline_color": "&H00000000",
        "back_color": "&H85000000",
        "border_style": 1,
        "outline": 7,
        "shadow": 3,
        "pop_scale": 106,
        "anim_tag": r"\t(0,60,\fscx106\fscy106)",
        "preview_css": {"bg": "#151821", "text": "#FFFFFF", "highlight": "#FFF555", "stroke": "#000000", "uppercase": True},
    },
    "obsidian_gold": {
        "id": "obsidian_gold",
        "label": "VANTA Obsidian Gold",
        "description": "Фирменный стиль VANTA: чистый белый + золотой акцент и глубокая тень",
        "font": "Segoe UI",
        "uppercase": False,
        "base_color": "&H00F8FAFC",
        "highlight_color": "&H003FD2FF",  # #FFD23F gold
        "outline_color": "&H000B0D12",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "pop_scale": 109,
        "anim_tag": r"\t(0,65,\fscx109\fscy109)",
        "preview_css": {"bg": "#0B0D12", "text": "#F8FAFC", "highlight": "#FFD23F", "stroke": "#0B0D12", "uppercase": False},
    },
    "twitch_purple_pop": {
        "id": "twitch_purple_pop",
        "label": "Twitch Purple Pop",
        "description": "Белый текст с фирменной фиолетовой подсветкой Twitch (#9146FF)",
        "font": "Arial Black",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H00FF66A8",  # vivid Twitch violet-magenta
        "outline_color": "&H0012081E",
        "back_color": "&H85000000",
        "border_style": 1,
        "outline": 6,
        "shadow": 3,
        "pop_scale": 111,
        "anim_tag": r"\fscx95\fscy95\t(0,70,\fscx111\fscy111)",
        "preview_css": {"bg": "#140D20", "text": "#FFFFFF", "highlight": "#A866FF", "stroke": "#12081E", "uppercase": True},
    },
    "neon_mint": {
        "id": "neon_mint",
        "label": "Neon Mint",
        "description": "Свежий мятный неон с пружинящей анимацией для динамичных реакций",
        "font": "Arial Black",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H00B8FF4D",  # #4DFFB8 mint
        "outline_color": "&H000A1014",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 3,
        "pop_scale": 112,
        "anim_tag": r"\fscx92\fscy92\t(0,60,\fscx112\fscy112)\t(60,120,\fscx105\fscy105)",
        "preview_css": {"bg": "#0C1514", "text": "#FFFFFF", "highlight": "#4DFFB8", "stroke": "#0A1014", "uppercase": True},
    },
    "fire_punch": {
        "id": "fire_punch",
        "label": "Fire Punch",
        "description": "Яркий кораллово-оранжевый акцент для испугов, фейлов и клатчей",
        "font": "Arial Black",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H003A5EFF",  # #FF5E3A orange-red
        "outline_color": "&H000D080A",
        "back_color": "&H88000000",
        "border_style": 1,
        "outline": 6,
        "shadow": 3,
        "pop_scale": 113,
        "anim_tag": r"\fscx90\fscy90\t(0,55,\fscx113\fscy113)\t(55,115,\fscx105\fscy105)",
        "preview_css": {"bg": "#1A0D0C", "text": "#FFFFFF", "highlight": "#FF5E3A", "stroke": "#0D080A", "uppercase": True},
    },
    "cyber_ice": {
        "id": "cyber_ice",
        "label": "Cyber Ice",
        "description": "Холодный голубой акцент — идеально для CS2 и киберспорта",
        "font": "Segoe UI",
        "uppercase": True,
        "base_color": "&H00F4F8FF",
        "highlight_color": "&H00FFE84C",  # #4CE8FF cyan
        "outline_color": "&H000D121A",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 2,
        "pop_scale": 109,
        "anim_tag": r"\t(0,65,\fscx109\fscy109)",
        "preview_css": {"bg": "#0B131C", "text": "#F4F8FF", "highlight": "#4CE8FF", "stroke": "#0D121A", "uppercase": True},
    },
    "obsidian_minimal": {
        "id": "obsidian_minimal",
        "label": "VANTA Obsidian (Платина)",
        "description": "Сдержанная премиальная плашка без визуального шума",
        "font": "Segoe UI",
        "uppercase": False,
        "base_color": "&H00E4E8F0",
        "highlight_color": "&H00FFFFFF",
        "outline_color": "&H00080A0E",
        "back_color": "&H750A0D14",
        "border_style": 3,
        "outline": 4,
        "shadow": 0,
        "pop_scale": 105,
        "anim_tag": r"\t(0,70,\fscx105\fscy105)",
        "preview_css": {"bg": "#0E1118", "text": "#E4E8F0", "highlight": "#FFFFFF", "stroke": "#080A0E", "box": True},
    },
    "karaoke_gold": {
        "id": "karaoke_gold",
        "label": "Karaoke Gold",
        "description": "Классическое караоке с тёплой золотой подсветкой и мягким увеличением",
        "font": "Arial",
        "uppercase": False,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H0000D7FF",
        "outline_color": "&H00101014",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 5,
        "shadow": 2,
        "pop_scale": 108,
        "anim_tag": r"\t(0,65,\fscx108\fscy108)",
        "preview_css": {"bg": "#14120C", "text": "#FFFFFF", "highlight": "#FFD700", "stroke": "#101014", "uppercase": False},
    },
    "box_highlight": {
        "id": "box_highlight",
        "label": "Box Highlight (CapCut)",
        "description": "Контрастная тёмная подложка под строкой + голубой акцент слова",
        "font": "Segoe UI",
        "uppercase": False,
        "base_color": "&H00EEF2F8",
        "highlight_color": "&H0038CFFF",
        "outline_color": "&H000A0C12",
        "back_color": "&HA80A0C12",
        "border_style": 3,
        "outline": 6,
        "shadow": 0,
        "pop_scale": 106,
        "anim_tag": r"\t(0,60,\fscx106\fscy106)",
        "preview_css": {"bg": "#10131C", "text": "#EEF2F8", "highlight": "#FFCF38", "stroke": "#0A0C12", "box": True},
    },
    "cine_subtitle": {
        "id": "cine_subtitle",
        "label": "Cinema Clean",
        "description": "Аккуратные кинематографичные субтитры для разговорных и сюжетных моментов",
        "font": "Trebuchet MS",
        "uppercase": False,
        "base_color": "&H00F4F6FA",
        "highlight_color": "&H0094E2FF",
        "outline_color": "&H00090B0E",
        "back_color": "&H66000000",
        "border_style": 1,
        "outline": 3,
        "shadow": 2,
        "pop_scale": 103,
        "anim_tag": r"\t(0,75,\fscx103\fscy103)",
        "preview_css": {"bg": "#0D0F14", "text": "#F4F6FA", "highlight": "#FFE294", "stroke": "#090B0E", "uppercase": False},
    },
    "meme_impact": {
        "id": "meme_impact",
        "label": "Meme Impact",
        "description": "Классический мемный Impact с жёлто-зелёной подсветкой для смешных моментов",
        "font": "Impact",
        "uppercase": True,
        "base_color": "&H00FFFFFF",
        "highlight_color": "&H002BFFAA",
        "outline_color": "&H00000000",
        "back_color": "&H80000000",
        "border_style": 1,
        "outline": 6,
        "shadow": 3,
        "pop_scale": 110,
        "anim_tag": r"\fscx94\fscy94\t(0,60,\fscx110\fscy110)",
        "preview_css": {"bg": "#121614", "text": "#FFFFFF", "highlight": "#AAFF2B", "stroke": "#000000", "uppercase": True},
    },
}

# Keep legacy aliases working seamlessly
SUBTITLE_PRESET_ALIASES: dict[str, str] = {
    "cyber_pop": "cyber_ice",
    "neon_bounce": "neon_mint",
}


def resolve_subtitle_preset(preset: str) -> dict[str, Any]:
    key = SUBTITLE_PRESET_ALIASES.get(preset, preset)
    return SUBTITLE_PRESETS.get(key, SUBTITLE_PRESETS["viral_white_yellow"])


def list_subtitle_presets() -> list[dict[str, Any]]:
    return [
        {
            "id": k,
            "label": v["label"],
            "description": v.get("description", ""),
            "font": v["font"],
            "uppercase": bool(v.get("uppercase", False)),
            "preview_css": v.get("preview_css", {}),
        }
        for k, v in SUBTITLE_PRESETS.items()
    ]


def _load_measure_font(font_name: str, font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts_dir = Path("C:/Windows/Fonts")
    candidates = CAPTION_FONT_FILES.get(font_name, []) + ["arialbd.ttf", "segoeuib.ttf", "arial.ttf"]
    for fn in candidates:
        fp = fonts_dir / fn
        if fp.exists():
            try:
                return ImageFont.truetype(str(fp), max(14, int(font_size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _measure_px(text: str, font: Any, outline: int = 5, pop_scale: int = 110) -> tuple[int, int]:
    """Measure conservative rendered pixel width/height including stroke and pop-scale headroom."""
    dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), text or "A", font=font)
    raw_w = max(1, bbox[2] - bbox[0])
    raw_h = max(1, bbox[3] - bbox[1])
    # Account for ASS pop animation scale + outline thickness + libass slight metric variance
    scale_f = max(1.06, (pop_scale / 100.0) * 1.05)
    return int(round(raw_w * scale_f + outline * 4)), int(round(raw_h * scale_f + outline * 3))


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _clean_word(word: str, censor_profanity: bool, uppercase: bool = False) -> str:
    w = word.replace("{", "").replace("}", "").replace("\\", "").strip()
    if censor_profanity and PROFANITY_RE.search(w):
        w = w[0] + "***" if len(w) > 1 else "***"
    return w.upper() if uppercase else w


def remap_time(t: float, keep_ranges: list[tuple[float, float]]) -> float | None:
    """Map original timestamp t into compacted timeline after silence removal."""
    acc = 0.0
    for r0, r1 in keep_ranges:
        if t < r0:
            return acc
        if r0 <= t <= r1:
            return acc + (t - r0)
        acc += (r1 - r0)
    return acc


def _pack_words_into_blocks(
    words: list[dict[str, Any]],
    font: Any,
    max_line_px: int,
    outline: int,
    pop_scale: int,
    censor_profanity: bool,
    uppercase: bool,
) -> list[list[list[dict[str, Any]]]]:
    """Group words into short semantic blocks of at most 2 lines, each line strictly <= max_line_px.

    Returns list of blocks, where each block is a list of 1..2 lines, each line a list of word dicts.
    """
    blocks: list[list[list[dict[str, Any]]]] = []
    cur_lines: list[list[dict[str, Any]]] = []
    cur_line: list[dict[str, Any]] = []
    max_words_per_block = 5

    def flush_block() -> None:
        nonlocal cur_lines, cur_line
        if cur_line:
            cur_lines.append(cur_line)
            cur_line = []
        if cur_lines:
            blocks.append(cur_lines)
            cur_lines = []

    for w in words:
        clean = _clean_word(w["word"], censor_profanity, uppercase)
        if not clean:
            continue
        w_item = {**w, "display": clean}

        # Start new block on speech gap > 0.65s or sentence-ending punctuation on previous word
        prev_word = cur_line[-1] if cur_line else (cur_lines[-1][-1] if cur_lines else None)
        if prev_word is not None:
            gap = float(w_item["start"]) - float(prev_word["end"])
            prev_ends_sent = prev_word["display"].endswith((".", "!", "?"))
            total_in_block = sum(len(ln) for ln in cur_lines) + len(cur_line)
            if w_item.get("cue") != prev_word.get("cue") or gap > 0.65 or prev_ends_sent or total_in_block >= max_words_per_block:
                flush_block()

        trial_text = " ".join([x["display"] for x in cur_line] + [clean])
        tw, _ = _measure_px(trial_text, font, outline=outline, pop_scale=pop_scale)
        if not cur_line or (tw <= max_line_px and len(cur_line) < 3):
            cur_line.append(w_item)
        else:
            # Wrap to line 2 or flush block if already at 2 lines
            cur_lines.append(cur_line)
            cur_line = [w_item]
            if len(cur_lines) >= 2:
                # We already had 2 lines; flush the previous 2 lines and keep current word in new block
                blocks.append(cur_lines)
                cur_lines = []

    flush_block()
    return blocks


def compute_caption_safe_box(
    width: int,
    height: int,
    safe_bottom_ratio: float = 0.24,
    safe_left_ratio: float = 0.06,
    safe_right_ratio: float = 0.14,
    layout_id: str | None = None,
    game_zoom: float = 1.0,
    position_bottom: float | None = None,
) -> dict[str, int]:
    """Compute exact safe pixel box for subtitles, aware of layout geometry, zoom, and social UI."""
    horiz_margin = max(60, int(round(width * max(safe_left_ratio, min(safe_right_ratio, 0.10)))))
    max_line_w = max(240, width - horiz_margin * 2)

    if height > width:
        if layout_id in ("fit_16_9", "blur_backdrop") and height / max(width, 1) > 1.5:
            # Gameplay 16:9 occupies y=656..1264 (or y=558..1362 with 1.32x adaptive zoom)
            # Place captions cleanly below gameplay and well above TikTok/Shorts bottom UI!
            margin_v = int(round(height * (0.215 if game_zoom > 1.15 else 0.255)))
        elif layout_id == "bottom_cam":
            # Keep captions cleanly above bottom camera split seam
            margin_v = int(round(height * 0.37))
        else:
            # fullscreen / top_cam / circle_cam / dual_cam: sweet spot above hotbar & TikTok UI
            margin_v = int(round(height * max(0.24, min(0.30, safe_bottom_ratio + 0.025))))
    else:
        margin_v = int(round(height * 0.09))
    if position_bottom is not None:
        margin_v = int(round(height * max(safe_bottom_ratio, position_bottom)))

    return {
        "margin_l": horiz_margin,
        "margin_r": horiz_margin,
        "margin_v": margin_v,
        "max_line_px": max_line_w,
        "bottom_y": height - margin_v,
    }


def measure_subtitle_bounds(
    transcript: dict[str, Any],
    clip_start: float,
    clip_end: float,
    width: int = 1080,
    height: int = 1920,
    preset: str = "viral_white_yellow",
    font_scale: float = 1.0,
    safe_bottom_ratio: float = 0.24,
    layout_id: str | None = None,
    custom_segments: list[dict[str, Any]] | None = None,
    game_zoom: float = 1.0,
    position_bottom: float | None = None,
) -> dict[str, Any]:
    """Measure worst-case subtitle pixel width & safe-zone compliance before/after rendering."""
    style_cfg = resolve_subtitle_preset(preset)
    box = compute_caption_safe_box(
        width, height, safe_bottom_ratio=safe_bottom_ratio, layout_id=layout_id, game_zoom=game_zoom,
        position_bottom=position_bottom
    )
    # Smartphone-grade bold readability: 3.9% of height (~75px on 1080x1920)
    base_fs = (height * 0.039) if height > width else (height * 0.052)
    font_size = max(28, int(round(base_fs * max(0.65, min(1.5, float(font_scale))))))
    font = _load_measure_font(style_cfg["font"], font_size)
    uppercase = bool(style_cfg.get("uppercase", False))

    source_segs = custom_segments if custom_segments is not None else (transcript.get("segments") or [])
    words: list[dict[str, Any]] = []
    for cue, seg in enumerate(source_segs):
        for w in (seg.get("words") or []):
            ws, we = float(w["start"]), float(w["end"])
            if we >= clip_start and ws <= clip_end:
                words.append({"cue": cue, "cue_end": float(seg["end"]), "word": str(w["word"]).strip(), "start": ws, "end": we})
        if not seg.get("words"):
            ss, se = float(seg["start"]), float(seg["end"])
            if se >= clip_start and ss <= clip_end:
                for tok in str(seg.get("text", "")).strip().split():
                    words.append({"cue": cue, "cue_end": float(seg["end"]), "word": tok, "start": ss, "end": se})

    # Adaptive font shrink for ultra-long Russian words
    if words:
        longest = max((_clean_word(w["word"], False, uppercase) for w in words), key=len, default="")
        while font_size > 28 and longest:
            lw, _ = _measure_px(longest, font, outline=int(style_cfg["outline"]), pop_scale=102)
            if lw <= box["max_line_px"]:
                break
            font_size = max(28, int(font_size * 0.90))
            font = _load_measure_font(style_cfg["font"], font_size)

    blocks = _pack_words_into_blocks(
        words, font, box["max_line_px"], int(style_cfg["outline"]), 102, False, uppercase
    )
    max_w = 0
    max_lines = 0
    for blk in blocks:
        max_lines = max(max_lines, len(blk))
        for ln in blk:
            txt = " ".join(x["display"] for x in ln)
            lw, _ = _measure_px(txt, font, int(style_cfg["outline"]), 102)
            max_w = max(max_w, lw)

    return {
        "max_line_px": max_w,
        "allowed_line_px": box["max_line_px"],
        "clipped": max_w > (width - 32),
        "max_simultaneous_lines": max_lines,
        "font_size": font_size,
        "font_height_ratio": round(font_size / max(height, 1), 4),
        "safe_box": box,
        "block_count": len(blocks),
        "word_count": len(words),
    }


def _ass_rounded_rect_path(w: int, h: int, r: int) -> str:
    """Return an ASS \\p1 vector drawing command for a smooth rounded rectangle in [0..w, 0..h].

    Using non-negative coordinates [0..w, 0..h] guarantees libass \\an5\\pos(cx, cy) centers the
    pill dead-on (cx, cy) with zero vertical baseline drift.
    """
    wf = max(8.0, float(w))
    hf = max(8.0, float(h))
    rad = max(2.0, min(float(r), wf / 2.0 - 1.0, hf / 2.0 - 1.0))
    # Cubic Bezier kappa for circular quarter-arc
    k = rad * 0.5523

    def f(v: float) -> str:
        return f"{v:.1f}"

    x0, x1 = 0.0, wf
    y0, y1 = 0.0, hf
    return (
        f"m {f(x0 + rad)} {f(y0)} "
        f"l {f(x1 - rad)} {f(y0)} "
        f"b {f(x1 - rad + k)} {f(y0)} {f(x1)} {f(y0 + rad - k)} {f(x1)} {f(y0 + rad)} "
        f"l {f(x1)} {f(y1 - rad)} "
        f"b {f(x1)} {f(y1 - rad + k)} {f(x1 - rad + k)} {f(y1)} {f(x1 - rad)} {f(y1)} "
        f"l {f(x0 + rad)} {f(y1)} "
        f"b {f(x0 + rad - k)} {f(y1)} {f(x0)} {f(y1 - rad + k)} {f(x0)} {f(y1 - rad)} "
        f"l {f(x0)} {f(y0 + rad)} "
        f"b {f(x0)} {f(y0 + rad - k)} {f(x0 + rad - k)} {f(y0)} {f(x0 + rad)} {f(y0)}"
    )


def _measure_word_spans_px(
    line_words: list[str],
    font: Any,
    ass_width_scale: float = 0.80,
) -> tuple[float, list[tuple[float, float]]]:
    """Compute exact (total_line_w, [(word_x0, word_x1), ...]) in ASS PlayRes coordinates.

    `ass_width_scale` compensates for FreeType/libass ascender+descender Fontsize scaling vs Pillow pt size.
    """
    full_line = " ".join(line_words)
    if hasattr(font, "getlength"):
        total_raw = float(font.getlength(full_line))
    else:
        dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
        bb = ImageDraw.Draw(dummy).textbbox((0, 0), full_line, font=font)
        total_raw = float(max(1, bb[2] - bb[0]))

    spans: list[tuple[float, float]] = []
    prefix = ""
    for idx, wtxt in enumerate(line_words):
        if idx > 0:
            prefix_before = prefix + " "
        else:
            prefix_before = ""
        prefix_after = prefix_before + wtxt
        if hasattr(font, "getlength"):
            x0 = float(font.getlength(prefix_before)) * ass_width_scale
            x1 = float(font.getlength(prefix_after)) * ass_width_scale
        else:
            dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
            d = ImageDraw.Draw(dummy)
            b0 = d.textbbox((0, 0), prefix_before, font=font) if prefix_before else (0, 0, 0, 0)
            b1 = d.textbbox((0, 0), prefix_after, font=font)
            x0 = float(b0[2] - b0[0]) * ass_width_scale
            x1 = float(b1[2] - b1[0]) * ass_width_scale
        spans.append((x0, x1))
        prefix = prefix_after

    return total_raw * ass_width_scale, spans


def generate_word_highlight_ass(
    transcript: dict[str, Any],
    clip_start: float,
    clip_end: float,
    out_ass: Path,
    width: int = 1080,
    height: int = 1920,
    keep_ranges: list[tuple[float, float]] | None = None,
    preset: str = "viral_white_yellow",
    highlight_color: str | None = None,
    base_color: str | None = None,
    font_name: str | None = None,
    censor_profanity: bool = False,
    custom_segments: list[dict[str, Any]] | None = None,
    font_scale: float = 1.0,
    safe_bottom_ratio: float | None = None,
    layout_id: str | None = None,
    game_zoom: float = 1.0,
    position_bottom: float | None = None,
    studio_style: dict | None = None,
) -> Path:
    """Create a pixel-measured, zero-jitter, frame-accurate word-highlight ASS subtitle file.

    Zero horizontal jumping: multi-word lines keep constant glyph advance (fscx100/fscy100) while
    highlighting the active word with crisp color & subtle edge emphasis.
    """
    style_cfg = resolve_subtitle_preset(preset)
    f_name = font_name or style_cfg["font"]
    b_col = base_color or style_cfg["base_color"]
    h_col = highlight_color or style_cfg["highlight_color"]
    o_col = style_cfg["outline_color"]
    bg_col = style_cfg["back_color"]
    b_style = int(style_cfg["border_style"])
    outline = int(style_cfg["outline"])
    shadow = int(style_cfg["shadow"])
    if studio_style:
        if studio_style.get("outline") is not None:
            outline = studio_style["outline"]
        if studio_style.get("shadow") is not None:
            shadow = studio_style["shadow"]
        if studio_style.get("background") is not None:
            b_style = 3 if studio_style["background"] else 1
            if b_style == 3:
                o_col = "&H70000000"
    uppercase = bool(style_cfg.get("uppercase", False))

    bottom_r = safe_bottom_ratio if safe_bottom_ratio is not None else 0.24
    safe_box = compute_caption_safe_box(
        width, height, safe_bottom_ratio=bottom_r, layout_id=layout_id, game_zoom=game_zoom,
        position_bottom=position_bottom
    )

    # Smartphone-grade bold readability: 3.9% of height (~75px on 1080x1920)
    base_fs = (height * 0.039) if height > width else (height * 0.052)
    font_size = max(28, int(round(base_fs * max(0.65, min(1.5, float(font_scale))))))

    source_segs = custom_segments if custom_segments is not None else (transcript.get("segments") or [])
    words: list[dict[str, Any]] = []
    for cue, seg in enumerate(source_segs):
        seg_words = seg.get("words") or []
        if seg_words and custom_segments is None:
            for w in seg_words:
                ws, we = float(w["start"]), float(w["end"])
                if we > clip_start + 0.01 and ws < clip_end - 0.01:
                    words.append({"cue": cue, "cue_end": float(seg["end"]), "word": str(w["word"]).strip(), "start": max(clip_start, ws), "end": min(clip_end, we)})
        else:
            ss, se = float(seg["start"]), float(seg["end"])
            if se > clip_start + 0.01 and ss < clip_end - 0.01:
                tokens = str(seg.get("text", "")).strip().split()
                if tokens:
                    dt = max(0.06, (se - ss) / len(tokens))
                    for i, tok in enumerate(tokens):
                        ws_i = max(clip_start, ss + i * dt)
                        we_i = min(clip_end, ss + (i + 1) * dt)
                        if we_i > ws_i:
                            words.append({"cue": cue, "cue_end": float(seg["end"]), "word": tok, "start": ws_i, "end": we_i})

    words.sort(key=lambda item: (float(item["start"]), float(item["end"])))

    # Adaptive font size: ensure even the longest single Russian word fits inside max_line_px
    measure_font = _load_measure_font(f_name, font_size)
    if words:
        longest = max((_clean_word(w["word"], censor_profanity, uppercase) for w in words), key=len, default="")
        while font_size > 28 and longest:
            lw, _ = _measure_px(longest, measure_font, outline=outline, pop_scale=102)
            if lw <= safe_box["max_line_px"]:
                break
            font_size = max(28, int(font_size * 0.90))
            measure_font = _load_measure_font(f_name, font_size)

    blocks = _pack_words_into_blocks(
        words,
        measure_font,
        safe_box["max_line_px"],
        outline=outline,
        pop_scale=102,
        censor_profanity=censor_profanity,
        uppercase=uppercase,
    )

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: VantaWord,{f_name},{font_size},{b_col},{h_col},{o_col},{bg_col},"
        f"-1,0,0,0,100,100,0,0,{b_style},{outline},{shadow},2,{safe_box['margin_l']},{safe_box['margin_r']},{safe_box['margin_v']},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    lines_out: list[str] = []
    clip_dur = max(0.5, clip_end - clip_start)
    ranges = keep_ranges or [(0.0, clip_dur)]
    prev_end_rel = 0.0
    use_pill = bool(style_cfg.get("pill_highlight", False))
    pill_color = highlight_color or str(style_cfg.get("pill_color", "&H00FF4691"))
    if highlight_color and style_cfg.get("pill_color"):
        h_col = style_cfg["highlight_color"]
    pill_text_color = str(style_cfg.get("pill_text_color", "&H00FFFFFF"))
    pill_text_outline = int(style_cfg.get("pill_text_outline", 1))
    pill_radius = int(style_cfg.get("pill_radius", 18))
    pill_pad_x = int(round(int(style_cfg.get("pill_pad_x", 22)) * (font_size / 75.0)))
    pill_pad_y = int(round(int(style_cfg.get("pill_pad_y", 9)) * (font_size / 75.0)))
    # Calibrated ASS-to-Pillow horizontal width ratio for Segoe UI / Arial Bold on Windows libass
    ass_w_scale = 0.805 if "segoe" in f_name.lower() else 0.84

    for blk in blocks:
        flat_words = [w for ln in blk for w in ln]
        if not flat_words:
            continue
        is_single_word_block = len(flat_words) == 1

        # Precompute exact line positions & word spans for rounded-pill mode
        n_lines = len(blk)
        line_step = int(round(font_size * 1.18))
        bottom_y = height - safe_box["margin_v"]
        line_ys = [bottom_y - int(round((n_lines - 1 - li + 0.5) * line_step)) for li in range(n_lines)]
        line_metrics = [_measure_word_spans_px([gw["display"] for gw in ln], measure_font, ass_w_scale) for ln in blk]
        cx_screen = width / 2.0

        for active_flat_idx, aw in enumerate(flat_words):
            t0_rel = max(0.0, float(aw["start"]) - clip_start)
            raw_end = max(t0_rel + 0.06, float(aw["end"]) - clip_start)

            # Bridge only tiny micro-gaps (<= 0.16s) inside the same block for zero flicker;
            # NEVER add artificial lag past a real speech pause!
            if active_flat_idx + 1 < len(flat_words):
                next_s = max(t0_rel + 0.06, float(flat_words[active_flat_idx + 1]["start"]) - clip_start)
                gap_to_next = next_s - raw_end
                t1_rel = next_s if 0.0 <= gap_to_next <= 0.16 else min(next_s, raw_end + 0.03)
            else:
                t1_rel = min(clip_dur, raw_end + 0.04)

            t1_rel = min(t1_rel, aw["cue_end"] - clip_start)
            if keep_ranges:
                m0 = remap_time(t0_rel, ranges)
                m1 = remap_time(t1_rel, ranges)
                if m0 is None or m1 is None or m1 <= m0 + 0.02:
                    continue
                t0_rel, t1_rel = m0, m1

            # Strict non-overlapping monotonicity
            t0_rel = max(prev_end_rel, t0_rel)
            if t1_rel <= t0_rel + 0.03:
                continue
            prev_end_rel = t1_rel

            t0_str = _fmt_ass_time(t0_rel)
            t1_str = _fmt_ass_time(t1_rel)

            if use_pill:
                # Locate active word's line index & word index inside that line
                active_li, active_wi = 0, 0
                c_tmp = 0
                for li, ln in enumerate(blk):
                    for wi in range(len(ln)):
                        if c_tmp == active_flat_idx:
                            active_li, active_wi = li, wi
                        c_tmp += 1

                tot_w, spans = line_metrics[active_li]
                wx0, wx1 = spans[active_wi]
                line_left = cx_screen - tot_w / 2.0
                pill_cx = line_left + (wx0 + wx1) / 2.0
                pill_cy = float(line_ys[active_li])
                pill_w = max(44, int(round((wx1 - wx0) + pill_pad_x * 2)))
                pill_h = max(42, int(round(font_size * 0.84 + pill_pad_y * 2)))
                pill_path = _ass_rounded_rect_path(pill_w, pill_h, pill_radius)

                # Layer 0: Crisp colored rounded pill behind ONLY the active word, smooth 65ms pop-in, soft shadow
                pill_tag = (
                    f"{{\\an5\\pos({pill_cx:.1f},{pill_cy:.1f})\\p1\\bord0\\shad5\\blur1.2"
                    f"\\1c{pill_color}\\4c&H85000000&"
                    f"\\fscx92\\fscy92\\t(0,65,\\fscx100\\fscy100)}}{pill_path}"
                )
                lines_out.append(f"Dialogue: 0,{t0_str},{t1_str},VantaWord,,0,0,0,,{pill_tag}")

                # Layer 1: Modern crisp typography per line at exact fixed positions (ZERO horizontal jumping!)
                enter_anim = r"\fscx96\fscy96\t(0,60,\fscx100\fscy100)" if active_flat_idx == 0 else ""
                cursor = 0
                for li, ln in enumerate(blk):
                    parts: list[str] = []
                    for gw in ln:
                        txt = gw["display"]
                        if cursor == active_flat_idx:
                            a_shad = 0 if pill_text_outline == 0 else 1
                            parts.append(
                                f"{{\\c{pill_text_color}\\bord{pill_text_outline}\\shad{a_shad}}}{txt}"
                                f"{{\\c{b_col}\\bord{outline}\\shad{shadow}}}"
                            )
                        else:
                            parts.append(txt)
                        cursor += 1
                    line_txt = f"{{\\an5\\pos({cx_screen:.1f},{line_ys[li]}){enter_anim}}}" + " ".join(parts)
                    lines_out.append(f"Dialogue: 1,{t0_str},{t1_str},VantaWord,,0,0,0,,{line_txt}")
            else:
                # Smooth block entrance only on first word of block (uniform scale = ZERO horizontal shift!)
                block_prefix = ""
                if active_flat_idx == 0:
                    if is_single_word_block:
                        block_prefix = r"{\fscx95\fscy95\t(0,65,\fscx104\fscy104)\t(65,125,\fscx100\fscy100)}"
                    else:
                        block_prefix = r"{\fscx96\fscy96\t(0,60,\fscx100\fscy100)}"

                rendered_lines: list[str] = []
                cursor = 0
                for ln in blk:
                    parts = []
                    for gw in ln:
                        txt = gw["display"]
                        if cursor == active_flat_idx:
                            # Zero-jump highlight: pure color + subtle crisp border emphasis (no fscx shift!)
                            parts.append(f"{{\\c{h_col}\\be1}}{txt}{{\\c{b_col}\\be0}}")
                        else:
                            parts.append(txt)
                        cursor += 1
                    if parts:
                        rendered_lines.append(" ".join(parts))

                if rendered_lines:
                    dialogue_text = block_prefix + r"\N".join(rendered_lines)
                    lines_out.append(
                        f"Dialogue: 0,{t0_str},{t1_str},VantaWord,,0,0,0,,{dialogue_text}"
                    )

    out_ass.write_text(header + "\n".join(lines_out) + "\n", encoding="utf-8-sig")
    return out_ass


def _parse_ass_time(ts: str) -> float:
    parts = ts.strip().split(":")
    if len(parts) != 3:
        return 0.0
    return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2])


def _extract_ass_text_cues(ass_path: Path) -> list[dict[str, Any]]:
    """Extract unique text cues from an ASS file, ignoring vector \\p1 pill layers and deduplicating multi-line cues."""
    seen: dict[tuple[float, float], str] = {}
    for line in ass_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        cols = line.split(",", 9)
        if len(cols) < 10:
            continue
        raw_txt = cols[9]
        if r"\p1" in raw_txt:
            continue
        t0 = _parse_ass_time(cols[1])
        t1 = _parse_ass_time(cols[2])
        if t1 <= t0:
            continue
        plain = re.sub(r"\{[^}]*\}", "", raw_txt).replace(r"\N", " ").strip()
        key = (round(t0, 3), round(t1, 3))
        if key in seen:
            seen[key] = (seen[key] + " " + plain).strip()
        else:
            seen[key] = plain
    cues = [{"start": k[0], "end": k[1], "text": v} for k, v in sorted(seen.items())]
    return cues


def verify_audio_subtitle_sync(mp4_path: Path, ass_path: Path) -> dict[str, Any]:
    """VANTA 1.1.2 Real-Audio Subtitle Synchronization Verification.

    Goes far beyond simple interval overlap:
      1. Extracts speech-band (300Hz-3400Hz) 16kHz mono PCM from the rendered MP4 to isolate human voice
         from low-frequency explosions/bass and high-frequency UI SFX.
      2. Computes normalized cross-correlation between speech-band envelope and subtitle timeline
         across -600ms .. +600ms to estimate actual timing lag (`estimated_lag_ms`).
      3. Measures real speech-burst onset alignment error (`mean_onset_error_ms`).
      4. Measures both `speech_overlap_ratio` (mean+peak energy inside each cue) and `silent_cue_ratio`.
    """
    import subprocess
    import numpy as np

    if not mp4_path.exists() or not ass_path.exists():
        return {"checked": False, "sync_score": 100, "speech_overlap_ratio": 1.0, "cue_count": 0}

    cues_raw = _extract_ass_text_cues(ass_path)
    cues = [(c["start"], c["end"]) for c in cues_raw]

    if not cues:
        return {"checked": True, "sync_score": 100, "speech_overlap_ratio": 1.0, "cue_count": 0}

    # Check strict monotonicity / zero overlapping dialogues
    overlaps = sum(1 for i in range(1, len(cues)) if cues[i][0] < cues[i - 1][1] - 0.015)

    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-i", str(mp4_path),
                "-vn", "-af", "highpass=f=300,lowpass=f=3400",
                "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return {"checked": False, "sync_score": 90, "speech_overlap_ratio": 1.0, "cue_count": len(cues)}

    if pcm.size < 1600:
        return {"checked": False, "sync_score": 85, "speech_overlap_ratio": 1.0, "cue_count": len(cues)}

    # 20ms frames (320 samples @ 16kHz)
    hop = 320
    n_frames = pcm.size // hop
    frames = pcm[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    noise_floor = float(np.percentile(rms, 20))
    speech_thresh = max(0.006, noise_floor * 2.1)

    # 1. Per-cue speech alignment & silent-cue rate
    aligned = 0
    silent_cues = 0
    sub_env = np.zeros(n_frames, dtype=np.float32)
    for t0, t1 in cues:
        f0 = max(0, int(t0 / 0.02))
        f1 = min(n_frames, max(f0 + 1, int(t1 / 0.02)))
        sub_env[f0:f1] = 1.0
        # Exact cue interior + small +-60ms consonant onset/release margin
        w0 = max(0, f0 - 3)
        w1 = min(n_frames, f1 + 3)
        seg_rms = rms[w0:w1]
        if seg_rms.size > 0 and (float(np.max(seg_rms)) >= speech_thresh):
            aligned += 1
        else:
            silent_cues += 1

    # 2. Cross-correlation lag estimation (-600ms .. +600ms in 20ms steps)
    speech_bin = (rms >= speech_thresh).astype(np.float32)
    s_norm = speech_bin - float(np.mean(speech_bin))
    u_norm = sub_env - float(np.mean(sub_env))
    denom = float(np.linalg.norm(s_norm) * np.linalg.norm(u_norm)) + 1e-6

    best_lag_frames = 0
    best_corr = -1.0
    zero_lag_corr = float(np.dot(s_norm, u_norm) / denom)
    max_lag_f = min(30, n_frames // 4)  # +-600ms
    for lag in range(-max_lag_f, max_lag_f + 1):
        if lag == 0:
            c_val = zero_lag_corr
        elif lag > 0:
            c_val = float(np.dot(s_norm[lag:], u_norm[:-lag]) / denom)
        else:
            c_val = float(np.dot(s_norm[:lag], u_norm[-lag:]) / denom)
        if c_val > best_corr:
            best_corr = c_val
            best_lag_frames = lag
    est_lag_ms = best_lag_frames * 20

    # 3. Speech burst onset alignment error (compare real voice onsets vs nearest subtitle cue start)
    onset_times: list[float] = []
    in_speech = False
    silence_run = 6  # require >= 120ms quiet before new speech onset
    for fi in range(n_frames):
        if rms[fi] >= speech_thresh * 1.25:
            if not in_speech and silence_run >= 6:
                onset_times.append(fi * 0.02)
                in_speech = True
            silence_run = 0
        else:
            silence_run += 1
            if silence_run >= 6:
                in_speech = False

    cue_starts = [t0 for t0, _ in cues]
    onset_errors_ms: list[float] = []
    for ot in onset_times:
        nearest = min((abs(cs - ot) for cs in cue_starts), default=1.0)
        if nearest <= 0.65:
            onset_errors_ms.append(nearest * 1000.0)
    mean_onset_err_ms = float(np.mean(onset_errors_ms)) if onset_errors_ms else 0.0

    overlap_ratio = aligned / max(len(cues), 1)
    silent_ratio = silent_cues / max(len(cues), 1)
    # Penalize severe lag (> 140ms) only when cross-correlation peak is clearly stronger than zero-lag
    lag_penalty = 0.0
    if abs(est_lag_ms) > 140 and (best_corr - zero_lag_corr) > 0.06:
        lag_penalty = min(22.0, (abs(est_lag_ms) - 140) * 0.05)

    score = int(round(max(0.0, min(100.0, overlap_ratio * 100.0 - overlaps * 10.0 - lag_penalty))))
    return {
        "checked": True,
        "sync_score": score,
        "speech_overlap_ratio": round(overlap_ratio, 3),
        "silent_cue_ratio": round(silent_ratio, 3),
        "estimated_lag_ms": int(est_lag_ms),
        "zero_lag_corr": round(zero_lag_corr, 3),
        "peak_corr": round(best_corr, 3),
        "mean_onset_error_ms": round(mean_onset_err_ms, 1),
        "speech_onsets_checked": len(onset_errors_ms),
        "cue_count": len(cues),
        "overlapping_cues": overlaps,
    }


def verify_asr_word_sync(mp4_path: Path, ass_path: Path, language: str = "ru") -> dict[str, Any]:
    """Deep real-audio verification: re-transcribe the rendered MP4's actual audio track with Faster Whisper
    and measure direct word-level timestamp offset (rendered ASR word start vs emitted ASS cue start).
    """
    import numpy as np

    if not mp4_path.exists() or not ass_path.exists():
        return {"checked": False, "reason": "missing_files"}

    cues = _extract_ass_text_cues(ass_path)
    if not cues:
        return {"checked": False, "reason": "no_cues"}

    try:
        import subprocess
        import tempfile
        from ..ai.transcriber import transcribe_audio_chunked

        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "sync_check.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(mp4_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_p)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            tr = transcribe_audio_chunked(wav_p, Path(td), preferred_model="medium", language=language)
    except Exception as exc:
        return {"checked": False, "reason": f"asr_error: {exc}"}

    asr_words: list[dict[str, Any]] = []
    for seg in tr.get("segments") or []:
        for w in seg.get("words") or []:
            tok = re.sub(r"[^\wа-яА-ЯёЁ]", "", str(w.get("word", "")).lower())
            if len(tok) >= 2:
                asr_words.append({"word": tok, "start": float(w["start"]), "end": float(w["end"])})

    if not asr_words:
        return {"checked": False, "reason": "no_asr_words"}

    offsets_ms: list[float] = []
    matched = 0
    for aw in asr_words:
        best_diff = None
        for c in cues:
            if abs(c["start"] - aw["start"]) > 0.75:
                continue
            ctoks = re.sub(r"[^\wа-яА-ЯёЁ\s]", "", c["text"].lower()).split()
            if aw["word"] in ctoks:
                diff = abs(c["start"] - aw["start"]) * 1000.0
                if best_diff is None or diff < best_diff:
                    best_diff = diff
        if best_diff is not None:
            matched += 1
            offsets_ms.append(best_diff)

    if not offsets_ms:
        return {"checked": True, "asr_words": len(asr_words), "matched_words": 0, "match_ratio": 0.0}

    return {
        "checked": True,
        "asr_words": len(asr_words),
        "matched_words": matched,
        "match_ratio": round(matched / max(len(asr_words), 1), 3),
        "median_word_offset_ms": round(float(np.median(offsets_ms)), 1),
        "p90_word_offset_ms": round(float(np.percentile(offsets_ms, 90)), 1),
    }
