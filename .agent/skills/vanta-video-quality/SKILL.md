---
name: vanta-video-quality
description: Master visual quality standards, composition hierarchy, competitor benchmarks, and acceptance criteria for VANTA Clips exports (9:16, 16:9, 1:1, 4:5).
---

# VANTA Video Quality Standards

## Core Principle
A clip must be immediately understandable on a smartphone screen with sound on or off. Technical validity (valid MP4 container) is NEVER sufficient for approval.

## Mandatory Visual Standards
- **Exact Proportions**: Never stretch gameplay or camera sources. Always enforce even dimensions (`1080x1920`, `1920x1080`, `1080x1080`, `1080x1350`), `yuv420p`, `bt709`, `+faststart`.
- **No Fake Webcams**: Never place grass, walls, logos, or static anime PNGs into camera regions. Exclude camera layouts automatically when no live human face is confirmed.
- **Zero AI-Slop Aesthetics**: No cheap gradients, no neon glow blobs, no VANTA Obsidian app chrome inside video banners, no random `"АХАХА!"` / `"ЧТО?!"` stamps.
- **No White Flashes**: Only clean straight cuts (`none`) or subtle dark fades (`fade`).
- **Story Preservation**: Never let silence stripping shred a narrative clip below 72% of its planned duration.

## Verification Checklist
1. Inspect extracted frames AND multi-frame motion sequences (never rely only on 1 static frame).
2. Verify smartphone readability of captions and banners.
3. Confirm Visual QC 2.1 separates `technical_checks` and `visual_quality` with `ok=True`.
