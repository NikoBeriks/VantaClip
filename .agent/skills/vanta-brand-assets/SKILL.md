---
name: vanta-brand-assets
description: Official brand asset geometry, color compliance, and curated Social Banner design rules for Twitch, TikTok, and Telegram (`banners.py`).
---

# VANTA Brand Assets & Social Banners

## Official Brand Compliance
- Never hand-sketch approximate logos or invent AI gradients/glows inside video banners.
- Use mathematically exact vector geometry rendered at 8x supersampling with LANCZOS downsampling:
  - **Twitch Glitch**: official `2400x2800` coordinates, brand purple `#9146FF`, `#FFFFFF`, `#0E0E10`.
  - **TikTok Note**: official 3-layer offset (`#25F4EE` cyan, `#FE2C55` red-pink, `#FFFFFF`/`#000000` core).
  - **Telegram Paper Plane**: official `240x240` vector fold geometry, brand blue `#26A5E4`.

## Design & Profile Rules
- Separate VANTA Obsidian app UI styling from in-video social banners.
- Primary collections: **Twitch** (Split Purple/White, Solid Brand, White, Black, Split Black/White, Rounded, Compact, Minimal, Capsule), **TikTok**, **Telegram**.
- Always populate handles strictly from `vanta_data/streamer_profile.json` (`twitch_nick`, `tiktok_nick`, `telegram_channel`).
- Reject empty nicks (`ValueError`); never fabricate handles for unconfigured platforms.
- Adaptive width capped at 82% of canvas width with optical vertical text centering.
