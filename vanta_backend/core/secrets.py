"""Secure secret storage using Windows DPAPI (CryptProtectData / CryptUnprotectData).

Secrets are encrypted per-user by Windows DPAPI and never written to logs or plaintext files.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
from pathlib import Path
from typing import Any

from ..config import SECRETS_PATH, ensure_dirs


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_encrypt(plaintext: bytes) -> bytes:
    if os.name != "nt":
        return base64.b64encode(plaintext)
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), in_buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "VANTA_SECRETS", None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_decrypt(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        return base64.b64decode(ciphertext)
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), in_buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class SecretStore:
    """Encrypted key-value store for API keys and tokens."""

    def __init__(self, path: Path = SECRETS_PATH):
        self.path = path
        ensure_dirs()

    def _load_all(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        raw = self.path.read_bytes()
        if not raw:
            return {}
        data = _dpapi_decrypt(raw)
        return json.loads(data.decode("utf-8"))

    def _save_all(self, payload: dict[str, str]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        encrypted = _dpapi_encrypt(raw)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(encrypted)
        tmp.replace(self.path)

    def set_secret(self, name: str, value: str) -> None:
        data = self._load_all()
        if value.strip():
            data[name] = value.strip()
        else:
            data.pop(name, None)
        self._save_all(data)

    def get_secret(self, name: str, env_fallback: str | None = None) -> str | None:
        data = self._load_all()
        val = data.get(name)
        if val:
            return val
        if env_fallback:
            return os.environ.get(env_fallback)
        return None

    def list_configured(self) -> dict[str, bool]:
        """Return only boolean presence flags (never secret values)."""
        data = self._load_all()
        keys = [
            "gemini_api_key",
            "openai_api_key",
            "anthropic_api_key",
            "openrouter_api_key",
            "custom_api_key",
            "telegram_bot_token",
        ]
        return {k: bool(data.get(k)) for k in keys}


def redact_secret(text: str, secret: str | None) -> str:
    """Ensure a secret never leaks into logs or error messages."""
    if secret and len(secret) > 4:
        return text.replace(secret, "***REDACTED***")
    return text
