"""Unified multi-provider LLM client with strict Free Only enforcement, live free-model discovery,
response caching, quota tracking, DPAPI secret redaction, and multimodal vision support.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from email.utils import parsedate_to_datetime
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from ..config import CACHE_DIR, ensure_dirs
from ..core.secrets import SecretStore, redact_secret

PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "default_model": "qwen2.5:7b", "kind": "local"},
    "lmstudio": {"base_url": "http://127.0.0.1:1234/v1", "default_model": "local-model", "kind": "local"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta", "default_model": "gemini-3.5-flash", "kind": "cloud_free_tier"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "default_model": "google/gemma-4-31b-it:free", "kind": "cloud_free_tier"},
    "openai": {"base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini", "kind": "cloud_paid"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "default_model": "claude-3-5-sonnet-latest", "kind": "cloud_paid"},
    "custom": {"base_url": "http://127.0.0.1:8000/v1", "default_model": "default", "kind": "custom"},
}

# Verified Google AI Studio Free Tier multimodal models (ordered by live quality for video/Russian comedy).
# A model is ONLY allowed in Free Only mode if it is in this verified set AND returned by live /models.
GEMINI_VERIFIED_FREE_MODELS: list[str] = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]

# Legacy/deprecated Gemini IDs that return 404 for newer keys and should auto-upgrade to active free Flash.
GEMINI_DEPRECATED_FREE_MODELS: set[str] = {
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash-lite-preview-06-17",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-1.5-flash",
    "gemini-1.5-flash-8b",
}

# Preferred OpenRouter free multimodal models (verified against live pricing == "0" at runtime).
OPENROUTER_PREFERRED_FREE_MULTIMODAL: list[str] = [
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "meta/muse-ember-1.1:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "openrouter/free",
]

_CACHE_LOCK = threading.Lock()
_QUOTA_LOCK = threading.Lock()
LLM_CACHE_PATH = CACHE_DIR / "llm_cache.json"
LLM_QUOTA_PATH = CACHE_DIR / "llm_quota.json"


class QuotaExhaustedError(RuntimeError):
    """Raised when a free-tier cloud API returns 429 / RESOURCE_EXHAUSTED or local quota cap is hit."""

    def __init__(self, provider: str, model: str, message: str, retry_after_sec: int = 60):
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.retry_after_sec = retry_after_sec


@dataclass
class LLMConfig:
    mode: str  # local | hybrid | cloud
    provider: str
    model: str
    base_url: str
    free_only: bool = True
    strict_route: bool = False


def _load_json_safe(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json_safe(path: Path, payload: dict[str, Any]) -> None:
    ensure_dirs()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def get_quota_status() -> dict[str, Any]:
    """Return current daily/minute free-tier usage counters and cache stats."""
    with _QUOTA_LOCK:
        q = _load_json_safe(LLM_QUOTA_PATH)
    today = time.strftime("%Y-%m-%d")
    providers_out: dict[str, Any] = {}
    for prov, rec in q.items():
        if not isinstance(rec, dict):
            continue
        is_today = rec.get("date") == today
        now = time.time()
        recent_ts = [t for t in (rec.get("recent_calls") or []) if now - float(t) < 60.0]
        providers_out[prov] = {
            "requests_today": int(rec.get("requests_today", 0)) if is_today else 0,
            "requests_last_min": len(recent_ts),
            "quota_exhausted_until": float(rec.get("exhausted_until", 0.0)),
            "is_exhausted": float(rec.get("exhausted_until", 0.0)) > now,
            "last_model": rec.get("last_model", ""),
        }
    with _CACHE_LOCK:
        cache_data = _load_json_safe(LLM_CACHE_PATH)
    return {
        "date": today,
        "providers": providers_out,
        "cache_entries": len(cache_data),
    }


def _record_quota_call(provider: str, model: str) -> None:
    today = time.strftime("%Y-%m-%d")
    now = time.time()
    with _QUOTA_LOCK:
        q = _load_json_safe(LLM_QUOTA_PATH)
        rec = q.get(provider) if isinstance(q.get(provider), dict) else {}
        if rec.get("date") != today:
            rec = {"date": today, "requests_today": 0, "recent_calls": [], "exhausted_until": 0.0}
        recent = [t for t in (rec.get("recent_calls") or []) if now - float(t) < 60.0]
        recent.append(now)
        rec["requests_today"] = int(rec.get("requests_today", 0)) + 1
        rec["recent_calls"] = recent[-30:]
        rec["last_model"] = model
        q[provider] = rec
        _save_json_safe(LLM_QUOTA_PATH, q)


def _mark_quota_exhausted(provider: str, model: str, retry_after_sec: int = 60) -> None:
    today = time.strftime("%Y-%m-%d")
    now = time.time()
    with _QUOTA_LOCK:
        q = _load_json_safe(LLM_QUOTA_PATH)
        rec = q.get(provider) if isinstance(q.get(provider), dict) else {"date": today, "requests_today": 0, "recent_calls": []}
        rec["exhausted_until"] = now + max(15, retry_after_sec)
        rec["last_model"] = model
        q[provider] = rec
        _save_json_safe(LLM_QUOTA_PATH, q)


def _cache_key(provider: str, model: str, messages: list[dict[str, Any]], images_b64: list[str] | None, temperature: float) -> str:
    h = hashlib.sha256()
    h.update(f"{provider}|{model}|{temperature:.2f}|".encode("utf-8"))
    h.update(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    if images_b64:
        for img in images_b64:
            h.update(hashlib.sha256(img.encode("ascii", errors="ignore")).digest())
    return h.hexdigest()[:32]


def _get_cached_response(key: str) -> dict[str, Any] | None:
    with _CACHE_LOCK:
        data = _load_json_safe(LLM_CACHE_PATH)
        hit = data.get(key)
        if isinstance(hit, dict) and "content" in hit:
            out = dict(hit)
            out["cached"] = True
            return out
    return None


def _put_cached_response(key: str, resp: dict[str, Any]) -> None:
    with _CACHE_LOCK:
        data = _load_json_safe(LLM_CACHE_PATH)
        # Cap cache at 500 entries (FIFO eviction)
        if len(data) >= 500:
            for old_k in list(data.keys())[:100]:
                data.pop(old_k, None)
        data[key] = {
            "content": resp.get("content", ""),
            "tool_calls": resp.get("tool_calls", []),
            "provider": resp.get("provider", ""),
            "model": resp.get("model", ""),
            "saved_at": time.time(),
        }
        _save_json_safe(LLM_CACHE_PATH, data)


def _is_gemini_model_verified_free(model_id: str) -> bool:
    """Strictly verify a Gemini model is on the Google AI Studio free tier (not paid-only or fictional)."""
    m = (model_id or "").strip().lower().replace("models/", "")
    blocked_tokens = ("neon", "ultra", "veo", "imagen", "lyria", "argon", "carbon", "hydrogen", "pro", "tts", "image")
    if not m or any(tok in m for tok in blocked_tokens):
        return False
    return m in {x.lower() for x in GEMINI_VERIFIED_FREE_MODELS}


def _is_openrouter_model_verified_free(model_obj: dict[str, Any]) -> bool:
    """Verify an OpenRouter model has $0.00 prompt AND completion pricing AND :free / openrouter/free ID."""
    mid = str(model_obj.get("id") or "")
    pricing = model_obj.get("pricing") or {}
    p_prompt = str(pricing.get("prompt", "1")).strip()
    p_comp = str(pricing.get("completion", "1")).strip()
    p_req = str(pricing.get("request", "0")).strip()
    try:
        zero_cost = float(p_prompt) == 0.0 and float(p_comp) == 0.0 and float(p_req) == 0.0
    except Exception:
        return False
    if not zero_cost:
        return False
    arch = model_obj.get("architecture") or {}
    out_mods = arch.get("output_modalities") or ["text"]
    if "text" not in out_mods:
        return False
    try:
        return mid.endswith(":free") and all(float(v)==0 for v in pricing.values())
    except (ValueError,TypeError):
        return False


def unbilled_key_verified(key, secrets: SecretStore | None = None):
    # A model listing says nothing about account billing. Require either a session-scoped
    # env fingerprint or an explicit user attestation stored in DPAPI bound to this exact key.
    if not key:
        return False
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    assertion = os.environ.get("VANTA_GEMINI_UNBILLED_KEY_SHA256", "")
    if assertion and assertion.isascii() and hmac.compare_digest(digest, assertion.lower()):
        return True
    if secrets is not None:
        stored = secrets.get_secret("gemini_unbilled_attestation_sha256") or ""
        if stored and stored.isascii() and hmac.compare_digest(digest, stored.lower()):
            return True
    return False


class Availability(tuple):
    """Support (ok, reason) unpacking and boolean checks without truthy failure tuples."""
    def __bool__(self):
        return self[0]


class UnifiedLLMClient:
    """Calls local or verified-free cloud LLMs with strict Free Only enforcement, caching, and quota protection."""

    def __init__(self, cfg: LLMConfig, secrets: SecretStore | None = None):
        self.cfg = cfg
        self.secrets = secrets or SecretStore()

    def _get_api_key(self) -> str | None:
        key_map = {
            "gemini": ("gemini_api_key", "GEMINI_API_KEY"),
            "openai": ("openai_api_key", "OPENAI_API_KEY"),
            "anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY"),
            "openrouter": ("openrouter_api_key", "OPENROUTER_API_KEY"),
            "custom": ("custom_api_key", "CUSTOM_LLM_API_KEY"),
        }
        if self.cfg.provider in key_map:
            s_name, env_name = key_map[self.cfg.provider]
            return self.secrets.get_secret(s_name, env_fallback=None if self.cfg.strict_route else env_name)
        return None

    def is_available(self) -> Availability:
        return Availability(self._availability())

    def _availability(self) -> tuple[bool, str]:
        prov = self.cfg.provider
        kind = PROVIDER_DEFAULTS.get(prov, {}).get("kind", "custom")
        if self.cfg.mode == "local" and kind != "local":
            return False, f"Провайдер '{prov}' отключён в локальном режиме ('local')."
        if prov not in ("ollama","lmstudio","gemini","openrouter") or (
                self.cfg.base_url.rstrip("/") != PROVIDER_DEFAULTS[prov]["base_url"].rstrip("/")):
            return False, "Провайдер или адрес не разрешён в Free Only"
        if prov == "gemini" and not unbilled_key_verified(self._get_api_key(), self.secrets):
            return False, "Для ключа Gemini не подтверждено отключение оплаты"
        if prov == "openrouter" and not self.cfg.model.endswith(":free"):
            return False, "Выберите конкретную бесплатную модель"
        if kind != "local":
            if kind == "cloud_paid":
                return False, f"Провайдер '{prov}' заблокирован в режиме Free Only (нулевой бюджет платных API)."
            if prov == "gemini" and not _is_gemini_model_verified_free(self.cfg.model):
                return (
                    False,
                    f"Модель '{self.cfg.model}' не подтверждена как бесплатная в Google AI Studio Free Tier. "
                    f"Выберите проверенную бесплатную модель (например, gemini-3.5-flash).",
                )
            if prov == "openrouter" and not (self.cfg.model.endswith(":free") or self.cfg.model == "openrouter/free"):
                return (
                    False,
                    f"Модель OpenRouter '{self.cfg.model}' не имеет подтверждённого бесплатного тарифа ($0.00 / :free).",
                )
        if kind == "local":
            try:
                url = self.cfg.base_url.rstrip("/").replace("/v1", "")
                r = httpx.get(url, timeout=2.0)
                return (r.status_code < 500, "Локальный сервер доступен" if r.status_code < 500 else f"HTTP {r.status_code}")
            except Exception:
                return False, f"Локальный провайдер '{prov}' не запущен на {self.cfg.base_url}"
        if prov in ("gemini", "openai", "anthropic", "openrouter"):
            if not self._get_api_key():
                return False, f"API-ключ для '{prov}' не настроен (хранилище DPAPI / env)."
        return True, "Готов"

    def list_models(self, free_only: bool | None = None) -> dict[str, Any]:
        """Discover real available models via official provider APIs without spending paid credits."""
        enforce_free = True
        prov = self.cfg.provider
        if prov not in PROVIDER_DEFAULTS or self.cfg.base_url.rstrip("/") != PROVIDER_DEFAULTS[prov]["base_url"].rstrip("/"):
            return {"ok":False,"live":False,"models":[],"error":"Нестандартный адрес заблокирован"}
        api_key = self._get_api_key()
        curated: dict[str, list[str]] = {
            "ollama": ["qwen2.5:7b", "llama3.1:8b", "mistral:7b", "gemma2:9b"],
            "lmstudio": ["local-model"],
            "gemini": list(GEMINI_VERIFIED_FREE_MODELS[:5]),
            "openrouter": list(OPENROUTER_PREFERRED_FREE_MULTIMODAL),
            "openai": ["gpt-4o-mini", "gpt-4o"],
            "anthropic": ["claude-3-5-sonnet-latest", "claude-3-5-haiku-latest"],
            "custom": [self.cfg.model or "default"],
        }
        try:
            if prov == "ollama":
                base = self.cfg.base_url.rstrip("/").replace("/v1", "")
                with httpx.Client(timeout=4.0) as client:
                    r = client.get(f"{base}/api/tags")
                    if r.status_code == 200:
                        models = [m["name"] for m in (r.json().get("models") or []) if m.get("name")]
                        return {"ok": True, "live": True, "models": models or curated["ollama"], "free_verified": True}
            elif prov == "openrouter":
                # OpenRouter /models is public and includes exact pricing & input_modalities
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                with httpx.Client(timeout=10.0, trust_env=not self.cfg.strict_route) as client:
                    r = client.get(f"{self.cfg.base_url.rstrip('/')}/models", headers=headers)
                    if r.status_code == 200:
                        raw_models = r.json().get("data") or []
                        if enforce_free:
                            free_objs = [m for m in raw_models if _is_openrouter_model_verified_free(m)]
                            # Prioritize multimodal vision/video models first
                            mm = [
                                m["id"]
                                for m in free_objs
                                if any(x in ((m.get("architecture") or {}).get("input_modalities") or []) for x in ("image", "video"))
                            ]
                            txt = [m["id"] for m in free_objs if m["id"] not in mm]
                            ordered = mm + txt
                            best = next((p for p in OPENROUTER_PREFERRED_FREE_MULTIMODAL if p in ordered), ordered[0] if ordered else None)
                            return {
                                "ok": bool(api_key),
                                "live": True,
                                "models": ordered[:40],
                                "context_lengths": {m["id"]: m.get("context_length") for m in free_objs},
                                "multimodal_models": mm[:20],
                                "recommended_free_model": best,
                                "free_verified": True,
                                "error": None if api_key else "API ключ OpenRouter не задан (список бесплатных моделей получен публично)",
                            }
                        models = [m["id"] for m in raw_models if m.get("id")][:40]
                        return {"ok": bool(api_key), "live": True, "models": models}
                    return {"ok": False, "live": False, "models": curated["openrouter"], "error": f"HTTP {r.status_code}"}
            elif prov == "gemini":
                if not api_key:
                    return {
                        "ok": False,
                        "live": False,
                        "models": curated["gemini"],
                        "free_verified": True,
                        "error": "API ключ Google AI Studio (Gemini) не задан",
                        "note": "Добавьте бесплатный ключ Google AI Studio — список доступных моделей загрузится автоматически.",
                    }
                with httpx.Client(timeout=8.0) as client:
                    r = client.get(f"{self.cfg.base_url.rstrip('/')}/models?key={api_key}")
                    if r.status_code == 200:
                        raw_list = r.json().get("models") or []
                        all_gen = [
                            m["name"].replace("models/", "")
                            for m in raw_list
                            if "generateContent" in (m.get("supportedGenerationMethods") or [])
                        ]
                        ctx_map = {
                            m["name"].replace("models/", ""): int(m.get("inputTokenLimit") or 131072)
                            for m in raw_list
                            if m.get("name")
                        }
                        free_models = [m for m in all_gen if _is_gemini_model_verified_free(m)]
                        # Sort by verified preference order; exclude deprecated 2.5/2.0 when active 3.x free models exist
                        active_free = [m for m in free_models if m not in GEMINI_DEPRECATED_FREE_MODELS]
                        if active_free:
                            free_models = active_free
                        pref_rank = {name: i for i, name in enumerate(GEMINI_VERIFIED_FREE_MODELS)}
                        free_models.sort(key=lambda x: pref_rank.get(x, 999))
                        chosen_list = free_models if enforce_free else all_gen[:40]
                        best = free_models[0] if free_models else None
                        neon_note = None
                        if "neon" in (self.cfg.model or "").lower():
                            neon_note = "Gemini Neon используется только для разработки и не применяется как платный API внутри приложения."
                        return {
                            "ok": True,
                            "live": True,
                            "models": chosen_list,
                            "all_available_count": len(all_gen),
                            "context_lengths": {m: ctx_map.get(m, 131072) for m in chosen_list},
                            "multimodal_models": [m for m in free_models if m.startswith("gemini-")],
                            "audio_models": [m for m in free_models if m.startswith("gemini-")],
                            "recommended_free_model": best,
                            "free_verified": True,
                            "note": neon_note,
                        }
                    return {"ok": False, "live": False, "models": curated["gemini"], "error": f"HTTP {r.status_code}"}
            elif prov in ("lmstudio", "custom", "openai"):
                if enforce_free and prov == "openai":
                    return {"ok": False, "live": False, "models": [], "error": "OpenAI отключён в режиме Free Only"}
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                if prov == "openai" and not api_key:
                    return {"ok": False, "live": False, "models": curated[prov], "error": "API ключ не задан"}
                with httpx.Client(timeout=6.0) as client:
                    r = client.get(f"{self.cfg.base_url.rstrip('/')}/models", headers=headers)
                    if r.status_code == 200:
                        models = [m["id"] for m in (r.json().get("data") or []) if m.get("id")][:40]
                        return {"ok": True, "live": True, "models": models or curated[prov]}
                    return {"ok": False, "live": False, "models": curated[prov], "error": f"HTTP {r.status_code}"}
            elif prov == "anthropic":
                if enforce_free:
                    return {"ok": False, "live": False, "models": [], "error": "Anthropic отключён в режиме Free Only"}
                if not api_key:
                    return {"ok": False, "live": False, "models": curated["anthropic"], "error": "API ключ Anthropic не задан"}
                headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
                with httpx.Client(timeout=6.0) as client:
                    r = client.get(f"{self.cfg.base_url.rstrip('/')}/models", headers=headers)
                    if r.status_code == 200:
                        models = [m["id"] for m in (r.json().get("data") or []) if m.get("id")][:30]
                        return {"ok": True, "live": True, "models": models or curated["anthropic"]}
                    return {"ok": False, "live": False, "models": curated["anthropic"], "error": f"HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "live": False, "models": curated.get(prov, []), "error": redact_secret(str(exc), api_key)}
        return {"ok": True, "live": False, "models": curated.get(prov, [])}

    def select_best_free_model(self) -> dict[str, Any]:
        """Query live API and return the best verified free multimodal model (without silent switching)."""
        res = self.list_models(free_only=True)
        return {
            "ok": bool(res.get("ok")),
            "provider": self.cfg.provider,
            "recommended_model": res.get("recommended_free_model") or (res.get("models") or [None])[0],
            "models": res.get("models") or [],
            "multimodal_models": res.get("multimodal_models") or [],
            "error": res.get("error"),
        }

    def test_connection(self) -> dict[str, Any]:
        """Verify provider reachability, key validity, and free-tier compliance without spending credits."""
        ok, reason = self.is_available()
        if not ok:
            return {"ok": False, "provider": self.cfg.provider, "message": reason, "models": []}
        res = self.list_models(free_only=self.cfg.free_only)
        if res.get("ok"):
            rec = res.get("recommended_free_model")
            extra = f" · Рекомендуемая бесплатная: {rec}" if rec else ""
            return {
                "ok": True,
                "provider": self.cfg.provider,
                "message": f"Подключение к {self.cfg.provider} успешно ({len(res.get('models') or [])} доступных моделей{extra})",
                "models": res.get("models") or [],
                "multimodal_models": res.get("multimodal_models") or [],
                "recommended_free_model": rec,
            }
        return {
            "ok": False,
            "provider": self.cfg.provider,
            "message": res.get("error") or "Не удалось подключиться к провайдеру",
            "models": res.get("models") or [],
        }

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.3,
        max_tokens: int = 1600,
        images_b64: list[str] | None = None,
        audio_clips: list[tuple[str, str]] | None = None,
        use_cache: bool = True,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        """Send a chat completion request with Free Only guard, response cache, and quota tracking."""
        ok, reason = self.is_available()
        if not ok:
            raise RuntimeError(reason)

        prov = self.cfg.provider
        api_key = self._get_api_key()

        if prov in ("gemini","openrouter"):
            if prov == "gemini" and not unbilled_key_verified(api_key):
                raise RuntimeError("unverified_billing")
            if not self.cfg.strict_route:
                catalog = self.list_models(free_only=True)
                if not catalog.get("live") or not catalog.get("free_verified") or self.cfg.model not in catalog.get("models",[]):
                    raise RuntimeError("unverified_free")
        # Check response cache first (saves free quota tokens & requests)
        ckey = (
            _cache_key(prov, self.cfg.model, messages, images_b64, temperature)
            if (use_cache and not tools and not audio_clips)
            else None
        )
        if ckey:
            cached = _get_cached_response(ckey)
            if cached is not None:
                return cached

        # Check if provider is currently in quota cooldown
        qstat = get_quota_status()["providers"].get(prov)
        if qstat and qstat.get("is_exhausted"):
            wait_s = max(1, int(qstat["quota_exhausted_until"] - time.time()))
            raise QuotaExhaustedError(
                prov,
                self.cfg.model,
                f"Бесплатная квота {prov}/{self.cfg.model} временно исчерпана. Повторите через {wait_s} с или используйте локальный режим.",
                retry_after_sec=wait_s,
            )

        try:
            if prov == "gemini":
                resp = self._call_gemini(
                    messages,
                    tools,
                    api_key or "",
                    temperature,
                    max_tokens,
                    images_b64=images_b64,
                    audio_clips=audio_clips,
                    json_mode=json_mode,
                )
            elif prov == "anthropic":
                resp = self._call_anthropic(messages, tools, api_key or "", temperature, max_tokens)
            else:
                # OpenAI-compatible: openrouter, ollama, lmstudio, openai, custom
                resp = self._call_openai_compat(
                    messages,
                    tools,
                    api_key,
                    temperature,
                    max_tokens,
                    images_b64=images_b64 if prov in ("openrouter", "ollama", "lmstudio") else None,
                    json_mode=json_mode,
                )
            _record_quota_call(prov, self.cfg.model)
            if ckey and resp.get("content"):
                _put_cached_response(ckey, resp)
            return resp
        except QuotaExhaustedError:
            raise
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                retry_hdr = exc.response.headers.get("Retry-After", "60")
                try:
                    retry_s = int(float(retry_hdr))
                except (ValueError,TypeError,OverflowError):
                    try:
                        retry_s = max(1,int(parsedate_to_datetime(retry_hdr).timestamp()-time.time())+1)
                    except (ValueError,TypeError,OverflowError):
                        retry_s = 60
                _mark_quota_exhausted(prov, self.cfg.model, retry_s)
                raise QuotaExhaustedError(
                    prov,
                    self.cfg.model,
                    f"Исчерпана бесплатная квота {prov}/{self.cfg.model} (HTTP 429). Прогресс сохранён; можно продолжить через {retry_s} с или переключиться на локальный режим.",
                    retry_after_sec=retry_s,
                ) from None
            if self.cfg.strict_route and exc.response.status_code == 503:
                raise
            safe_msg = redact_secret(str(exc), api_key)
            raise RuntimeError(f"LLM call failed ({prov}): {safe_msg}") from None
        except (httpx.TransportError,ValueError) as exc:
            if self.cfg.strict_route:
                raise
            raise RuntimeError(type(exc).__name__) from None
        except Exception as exc:
            safe_msg = redact_secret(str(exc), api_key)
            raise RuntimeError(f"LLM call failed ({prov}): {safe_msg}") from None

    def _call_openai_compat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        api_key: str | None,
        temperature: float,
        max_tokens: int,
        images_b64: list[str] | None = None,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if self.cfg.provider == "openrouter":
            headers["HTTP-Referer"] = "https://vanta-clips.local"
            headers["X-Title"] = "VANTA Clips Personal"

        # Inject multimodal images onto last user message for OpenRouter vision models
        req_messages: list[dict[str, Any]] = []
        for idx_m, m in enumerate(messages):
            if images_b64 and idx_m == len(messages) - 1 and m.get("role") == "user":
                content_parts: list[dict[str, Any]] = [{"type": "text", "text": str(m.get("content", ""))}]
                for b64 in images_b64[:4]:
                    content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
                req_messages.append({"role": "user", "content": content_parts})
            else:
                req_messages.append(m)

        payload: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": req_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if self.cfg.provider == "openrouter":
            payload["provider"] = {"allow_fallbacks": False, "max_price": {"prompt": 0, "completion": 0}}
        if json_mode and not tools:
            payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        with httpx.Client(timeout=75.0, trust_env=not self.cfg.strict_route) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        if (self.cfg.strict_route or self.cfg.provider == "openrouter") and data.get("model") != self.cfg.model:
            raise RuntimeError("model_mismatch")

        choice = data["choices"][0]["message"]
        tcalls = []
        for tc in choice.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args_raw = fn.get("arguments", "{}")
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
            except Exception:
                args = {}
            tcalls.append({"id": tc.get("id", ""), "name": fn.get("name", ""), "arguments": args})
        return {
            "content": choice.get("content") or "",
            **({"usage": data.get("usage")} if self.cfg.strict_route else {}),
            "tool_calls": tcalls,
            "provider": self.cfg.provider,
            "model": self.cfg.model,
        }

    def _call_anthropic(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        api_key: str,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        system_parts = [m["content"] for m in messages if m["role"] == "system"]
        chat_msgs = [m for m in messages if m["role"] != "system"]
        payload: dict[str, Any] = {
            "model": self.cfg.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": chat_msgs,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if tools:
            payload["tools"] = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "input_schema": t["function"].get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(f"{self.cfg.base_url.rstrip('/')}/messages", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        text_out = []
        tcalls = []
        for blk in data.get("content") or []:
            if blk.get("type") == "text":
                text_out.append(blk.get("text", ""))
            elif blk.get("type") == "tool_use":
                tcalls.append({"id": blk.get("id", ""), "name": blk.get("name", ""), "arguments": blk.get("input", {})})
        return {"content": "\n".join(text_out), "tool_calls": tcalls, "provider": "anthropic", "model": self.cfg.model}

    def _call_gemini(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        api_key: str,
        temperature: float,
        max_tokens: int,
        images_b64: list[str] | None = None,
        audio_clips: list[tuple[str, str]] | None = None,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        contents = []
        system_text = ""
        for idx_m, m in enumerate(messages):
            if m["role"] == "system":
                system_text += str(m["content"]) + "\n"
            else:
                role = "model" if m["role"] == "assistant" else "user"
                parts_list: list[dict[str, Any]] = [{"text": str(m.get("content", ""))}]
                if idx_m == len(messages) - 1 and role == "user":
                    if images_b64:
                        for b64 in images_b64[:6]:
                            parts_list.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})
                    if audio_clips:
                        for mime, b64 in audio_clips[:2]:
                            parts_list.append({"inlineData": {"mimeType": mime, "data": b64}})
                contents.append({"role": role, "parts": parts_list})
        gen_cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if json_mode and not tools and not self.cfg.model.startswith("gemma"):
            gen_cfg["responseMimeType"] = "application/json"
        # Optimize thinking budget on Gemini 3.x Flash models so structured JSON/tournament calls stay fast & complete
        if self.cfg.model.startswith("gemini-3") and "flash" in self.cfg.model and not tools:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0 if max_tokens <= 300 else 256}
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if system_text.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_text.strip()}]}
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["function"]["name"],
                            "description": t["function"].get("description", ""),
                            "parameters": t["function"].get("parameters", {"type": "object", "properties": {}}),
                        }
                        for t in tools
                    ]
                }
            ]
        url = f"{self.cfg.base_url.rstrip('/')}/models/{self.cfg.model}:generateContent?key={api_key}"
        last_exc: Exception | None = None
        data: dict[str, Any] = {}
        for attempt in range(1 if self.cfg.strict_route else 3):
            try:
                with httpx.Client(timeout=90.0, trust_env=not self.cfg.strict_route) as client:
                    resp = client.post(url, json=payload)
                    if resp.status_code in (500, 502, 503, 504) and attempt < (0 if self.cfg.strict_route else 2):
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    last_exc = None
                    break
            except (httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ConnectError) as exc:
                last_exc = exc
                if attempt < (0 if self.cfg.strict_route else 2):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        texts = [p["text"] for p in parts if "text" in p and not p.get("thought")]
        tcalls = []
        for idx, p in enumerate(parts):
            if "functionCall" in p:
                fc = p["functionCall"]
                tcalls.append({"id": f"gem_{idx}", "name": fc.get("name", ""), "arguments": fc.get("args", {})})
        um = data.get("usageMetadata") or {}
        usage = {
            k: int(v)
            for k, v in (
                ("prompt_tokens", um.get("promptTokenCount")),
                ("completion_tokens", um.get("candidatesTokenCount")),
                ("total_tokens", um.get("totalTokenCount")),
            )
            if isinstance(v, int)
        }
        return {
            "content": "\n".join(texts),
            "tool_calls": tcalls,
            "provider": "gemini",
            "model": self.cfg.model,
            **({"usage": usage} if usage else {}),
        }
