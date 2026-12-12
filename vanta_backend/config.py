"""Configuration and workspace paths for VANTA Clips."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "VANTA Clips"
APP_VERSION = "1.4.0-rc.3-dev"

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VANTA_DATA_DIR", BASE_DIR / "vanta_data_dev_140")).resolve()
PROJECTS_DIR = DATA_DIR / "projects"
CACHE_DIR = DATA_DIR / "cache"
SFX_DIR = DATA_DIR / "sfx"
EXPORTS_DIR = DATA_DIR / "exports"
LOGS_DIR = DATA_DIR / "logs"
ASSETS_DIR = DATA_DIR / "assets"
DB_PATH = DATA_DIR / "vanta.db"
SECRETS_PATH = DATA_DIR / "secrets.dpapi"
SETTINGS_PATH = DATA_DIR / "settings.json"
PROFILE_PATH = DATA_DIR / "streamer_profile.json"
TEMPLATES_PATH = DATA_DIR / "user_templates.json"


def ensure_dirs() -> None:
    """Create required application data directories."""
    for d in (DATA_DIR, PROJECTS_DIR, CACHE_DIR, SFX_DIR, EXPORTS_DIR, LOGS_DIR, ASSETS_DIR):
        d.mkdir(parents=True, exist_ok=True)


DEFAULT_SETTINGS: dict = {
    "performance_mode": "balanced",
    "stream_cache_mb": 768,
    "whisper_cpu_fallback": True,
    "gpu_decode": False,
    "ai_mode": "hybrid",  # local | hybrid | cloud
    "free_only": True,  # strict Free Only mode: local models + verified free Gemini multimodal API
    "ai_provider": "gemini",  # gemini | openai | anthropic | openrouter | ollama | lmstudio | custom
    "ai_model": "gemini-3.5-flash",
    "ai_base_url": "https://generativelanguage.googleapis.com/v1beta",
    "whisper_model": "medium",  # auto | large-v3-turbo | medium | small | base
    "whisper_language": "ru",
    "use_cuda": True,
    "use_nvenc": True,
    "default_aspect": "9:16",
    "auto_twitch_banner": True,
    "silence_threshold_db": -38.0,
    "min_silence_duration": 0.45,
    "telegram_chat_id": "",
    "telegram_auto_send": False,
    "monitor_interval_sec": 120,
}
