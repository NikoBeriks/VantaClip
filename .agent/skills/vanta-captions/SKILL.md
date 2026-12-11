---
name: vanta-captions
description: Word-level synchronized Russian/English Smart Captions, zero-jump ASS typography, safe-zone placement, and audio-sync verification (`subtitles.py`).
---

# VANTA Smart Captions Standards

## Synchronization Rules
- Always use Faster Whisper word-level timestamps (`start`, `end`) mapped accurately through `keep_ranges` / `cut_ranges`.
- Never add artificial tail lag (`+0.12s`); bridge only micro-gaps (`<= 0.16s`) within the same block and end cleanly before real pauses.
- Enforce strict non-overlapping monotonicity (`prev_end <= cur_start`).
- Verify rendered MP4 sync using `verify_audio_subtitle_sync(mp4_path, ass_path)` (target `sync_score >= 85`, `overlapping_cues == 0`).

## Zero-Jump Typography
- **Never** animate `\fscx`/`\fscy` on an individual active word inside a multi-word line (causes horizontal text jumping).
- Use crisp active-word color (`\c`) + subtle edge emphasis (`\be1`) while keeping glyph horizontal advance constant (`\fscx100\fscy100`).
- Block entrance may use a fast 60ms uniform scale settle (`\fscx96\fscy96\t(0,60,\fscx100\fscy100)`).
- Smartphone sizing: ~3.9% of vertical height (~75px on 1080x1920), adaptive auto-shrink for long Cyrillic words, max 2 lines, thick black outline (`Outline=5..7`), soft shadow.
- Safe placement: strictly inside TikTok/Shorts/Reels safe zones and never overlapping banners or game hotbar.
