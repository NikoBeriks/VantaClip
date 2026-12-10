"""Animated ASS subtitle generator with word-by-word highlight and Cyrillic support."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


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


def generate_word_highlight_ass(
    transcript: dict[str, Any],
    clip_start: float,
    clip_end: float,
    out_ass: Path,
    width: int = 1080,
    height: int = 1920,
    keep_ranges: list[tuple[float, float]] | None = None,
    highlight_color: str = "&H0000E5FF",  # Gold/Yellow in ASS BGR
    base_color: str = "&H00FFFFFF",
    font_name: str = "Arial",
) -> Path:
    """Create an ASS subtitle file with active-word highlighting for Russian/English speech."""
    margin_v = int(height * 0.16) if height > width else int(height * 0.08)
    font_size = int(height * 0.042) if height > width else int(height * 0.055)

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: VantaWord,{font_name},{font_size},{base_color},{highlight_color},&H00101014,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,4,2,2,48,48,{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    # Collect words inside [clip_start, clip_end]
    words: list[dict[str, Any]] = []
    for seg in transcript.get("segments") or []:
        seg_words = seg.get("words") or []
        if seg_words:
            for w in seg_words:
                ws, we = float(w["start"]), float(w["end"])
                if we >= clip_start and ws <= clip_end:
                    words.append({"word": str(w["word"]).strip(), "start": ws, "end": we})
        else:
            ss, se = float(seg["start"]), float(seg["end"])
            if se >= clip_start and ss <= clip_end:
                tokens = str(seg["text"]).strip().split()
                if tokens:
                    dt = (se - ss) / len(tokens)
                    for i, tok in enumerate(tokens):
                        words.append({"word": tok, "start": ss + i * dt, "end": ss + (i + 1) * dt})

    # Group into chunks of 3-4 words for crisp readability
    lines: list[str] = []
    chunk_size = 4
    ranges = keep_ranges or [(0.0, clip_end - clip_start)]

    for i in range(0, len(words), chunk_size):
        grp = words[i : i + chunk_size]
        if not grp:
            continue
        # For each active word in the group, emit an event highlighting that word
        for active_idx, aw in enumerate(grp):
            t0_rel = max(0.0, aw["start"] - clip_start)
            t1_rel = max(t0_rel + 0.08, aw["end"] - clip_start)
            if keep_ranges:
                m0 = remap_time(t0_rel, ranges)
                m1 = remap_time(t1_rel, ranges)
                if m0 is None or m1 is None or m1 <= m0:
                    continue
                t0_rel, t1_rel = m0, m1

            parts = []
            for j, gw in enumerate(grp):
                clean = gw["word"].replace("{", "").replace("}", "")
                if j == active_idx:
                    parts.append(f"{{\\c{highlight_color}\\fscx108\\fscy108}}{clean}{{\\c{base_color}\\fscx100\\fscy100}}")
                else:
                    parts.append(clean)
            text_line = " ".join(parts)
            lines.append(f"Dialogue: 0,{_fmt_ass_time(t0_rel)},{_fmt_ass_time(t1_rel)},VantaWord,,0,0,0,,{text_line}")

    out_ass.write_text(header + "\n".join(lines) + "\n", encoding="utf-8-sig")
    return out_ass
