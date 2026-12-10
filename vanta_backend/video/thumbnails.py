"""Thumbnail, title, and description generator for clips."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def generate_clip_thumbnail(
    video_path: Path,
    timestamp_sec: float,
    title: str,
    out_jpg: Path,
) -> Path:
    """Extract frame at timestamp_sec and render a high-contrast thumbnail with hook text."""
    tmp_frame = out_jpg.with_suffix(".raw.jpg")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{max(0.0, timestamp_sec):.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(tmp_frame),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
        check=True,
    )

    img = Image.open(tmp_frame).convert("RGB")
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Dark bottom gradient bar for readable hook text
    bar_h = int(h * 0.28)
    draw.rectangle([(0, h - bar_h), (w, h)], fill=(10, 12, 18, 200))

    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", max(26, int(h * 0.055)))
    except Exception:
        font = ImageFont.load_default()

    clean_title = (title or "VANTA CLIP").strip()[:56]
    draw.text((int(w * 0.05), h - bar_h + int(bar_h * 0.25)), clean_title, font=font, fill=(255, 220, 40, 255))

    merged = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    merged.save(out_jpg, quality=92)
    tmp_frame.unlink(missing_ok=True)
    return out_jpg


def generate_clip_metadata(title: str, text: str, game: str = "auto") -> dict[str, Any]:
    """Generate clean Russian title, description, and hashtags."""
    hook = title.strip()[:72] or "Лучший момент со стрима"
    tags = ["#shorts", "#twitch", "#clips"]
    if game == "cs2":
        tags.extend(["#cs2", "#counterstrike", "#clutch"])
    elif game == "minecraft":
        tags.extend(["#minecraft", "#майнкрафт"])
    desc = f"{hook}\n\n{(text or '').strip()[:220]}\n\n{' '.join(tags)}"
    return {"title": hook, "description": desc, "tags": tags}
