"""Telegram Bot API integration for notifications and MP4 clip delivery."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from ..core.secrets import SecretStore, redact_secret


def send_message_to_telegram(text: str, chat_id: str, secrets: SecretStore | None = None) -> dict[str, Any]:
    store = secrets or SecretStore()
    token = store.get_secret("telegram_bot_token", env_fallback="TELEGRAM_BOT_TOKEN")
    if not token or not chat_id:
        return {"ok": False, "error": "Telegram bot token or chat_id not configured"}
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with httpx.Client(timeout=20.0) as client:
            r = client.post(url, json={"chat_id": chat_id, "text": text})
            r.raise_for_status()
            return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": redact_secret(str(exc), token)}


def send_video_to_telegram(video_path: Path, caption: str, chat_id: str, secrets: SecretStore | None = None) -> dict[str, Any]:
    store = secrets or SecretStore()
    token = store.get_secret("telegram_bot_token", env_fallback="TELEGRAM_BOT_TOKEN")
    if not token or not chat_id:
        return {"ok": False, "error": "Telegram bot token or chat_id not configured"}
    if not video_path.exists():
        return {"ok": False, "error": "Video file does not exist"}
    url = f"https://api.telegram.org/bot{token}/sendVideo"
    try:
        with httpx.Client(timeout=120.0) as client:
            with open(video_path, "rb") as f:
                r = client.post(
                    url,
                    data={"chat_id": chat_id, "caption": caption[:1000]},
                    files={"video": (video_path.name, f, "video/mp4")},
                )
            r.raise_for_status()
            return {"ok": True, "file": video_path.name}
    except Exception as exc:
        return {"ok": False, "error": redact_secret(str(exc), token)}
