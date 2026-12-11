---
name: vanta-motion-design
description: Broadcast motion design craft, easing physics, animated APNG overlays, and restraint rules for VANTA Motion Studio (`motion_studio.py`, `renderer.py`).
---

# VANTA Motion Design Craft

## Timing & Easing Curves (Never Robotic Linear)
- **Entrances**: 0.35s–0.45s cubic ease-out `1 - pow(1 - p, 3)` + alpha fade.
- **Exits**: ~70% of enter time (0.25s–0.30s) ease-in + alpha fade.
- **Springs**: critically damped (`exp(-dt*5.5)*cos(dt*11.0)`), keeping overshoot under 8%.
- **Continuous motion**: gentle 6px sinusoidal float or 20fps lossless APNG 3D Y-axis coin spin.

## Broadcast Overlay Restraint
- Focus on clean creator assets: `LIVE` pulsing radar dot, `Follow`, `Subscribe`, and `Twitch / TikTok / Telegram` 3D spin / clean pills.
- Preserve custom user imports: `.png`, `.jpg`, `.gif`, `.apng`, `.webp`, `.webm`.
- **Forbidden in Auto Mode**: Never auto-insert random `"АХАХА!"` or `"ЧТО?!"` comic stamps unless explicitly chosen by the user.
- Animations must support the video, never distract from gameplay or obscure captions.
