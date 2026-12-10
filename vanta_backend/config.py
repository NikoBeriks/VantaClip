"""Configuration and workspace paths for VANTA Clips."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "VANTA Clips"
APP_VERSION = "0.1.0"

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VANTA_DATA_DIR", BASE_DIR / "vanta_data"))
PROJECTS_DIR = DATA_DIR / "projects"
CACHE_DIR = DATA_DIR / "cache"
SFX_DIR = DATA_DIR / "sfx"
EXPORTS_DIR = DATA_DIR / "exports"
LOGS_DIR = DATA_DIR / "logs"
DB_PATH = DATA_DIR / "vanta.db"
SECRETS_PATH = DATA_DIR / "secrets.dpapi"
SETTINGS_PATH = DATA_DIR / "settings.json"


def ensure_dirs() -> None:
    """Create required application data directories."""
    for d in (DATA_DIR, PROJECTS_DIR, CACHE_DIR, SFX_DIR, EXPORTS_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)


DEFAULT_SETTINGS: dict = {
    "ai_mode": "hybrid",  # local | hybrid | cloud
    "ai_provider": "ollama",  # gemini | openai | anthropic | openrouter | ollama | lmstudio | custom
    "ai_model": "qwen2.5:7b",
    "ai_base_url": "http://127.0.0.1:11434/v1",
    "whisper_model": "medium",  # auto | large-v3-turbo | medium | small | base
    "whisper_language": "ru",
    "use_cuda": True,
    "use_nvenc": True,
    "default_aspect": "9:16",
    "silence_threshold_db": -38.0,
    "min_silence_duration": 0.45,
    "telegram_chat_id": "",
    "telegram_auto_send": False,
    "monitor_interval_sec": 120,
}
