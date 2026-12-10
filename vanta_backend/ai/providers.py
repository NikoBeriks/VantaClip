"""Unified multi-provider LLM client supporting local, hybrid, and cloud modes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from ..core.secrets import SecretStore, redact_secret

PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "default_model": "qwen2.5:7b", "kind": "local"},
    "lmstudio": {"base_url": "http://127.0.0.1:1234/v1", "default_model": "local-model", "kind": "local"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta", "default_model": "gemini-2.5-flash", "kind": "cloud"},
    "openai": {"base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini", "kind": "cloud"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "default_model": "claude-3-5-sonnet-latest", "kind": "cloud"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "default_model": "google/gemini-2.5-flash", "kind": "cloud"},
    "custom": {"base_url": "http://127.0.0.1:8000/v1", "default_model": "default", "kind": "custom"},
}


@dataclass
class LLMConfig:
    mode: str  # local | hybrid | cloud
    provider: str
    model: str
    base_url: str


class UnifiedLLMClient:
    """Calls local or cloud LLMs with strict mode enforcement and secret redaction."""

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
            return self.secrets.get_secret(s_name, env_fallback=env_name)
        return None

    def is_available(self) -> tuple[bool, str]:
        prov = self.cfg.provider
        kind = PROVIDER_DEFAULTS.get(prov, {}).get("kind", "custom")
        if self.cfg.mode == "local" and kind == "cloud":
            return False, f"Provider '{prov}' is disabled in 'local' mode."
        if kind == "local":
            try:
                url = self.cfg.base_url.rstrip("/").replace("/v1", "")
                r = httpx.get(url, timeout=2.0)
                return (r.status_code < 500, "Local server reachable" if r.status_code < 500 else f"HTTP {r.status_code}")
            except Exception:
                return False, f"Local provider '{prov}' is not running at {self.cfg.base_url}"
        if prov in ("gemini", "openai", "anthropic", "openrouter"):
            if not self._get_api_key():
                return False, f"API key for '{prov}' is not configured."
        return True, "Ready"

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.3,
        max_tokens: int = 1600,
    ) -> dict[str, Any]:
        """Send a chat completion request. Returns {content, tool_calls, provider, model}."""
        ok, reason = self.is_available()
        if not ok:
            raise RuntimeError(reason)

        prov = self.cfg.provider
        api_key = self._get_api_key()
        try:
            if prov == "gemini":
                return self._call_gemini(messages, tools, api_key or "", temperature, max_tokens)
            if prov == "anthropic":
                return self._call_anthropic(messages, tools, api_key or "", temperature, max_tokens)
            # OpenAI-compatible: openai, openrouter, ollama, lmstudio, custom
            return self._call_openai_compat(messages, tools, api_key, temperature, max_tokens)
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
    ) -> dict[str, Any]:
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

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
    ) -> dict[str, Any]:
        contents = []
        system_text = ""
        for m in messages:
            if m["role"] == "system":
                system_text += str(m["content"]) + "\n"
            else:
                role = "model" if m["role"] == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": str(m.get("content", ""))}]})
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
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
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        texts = [p["text"] for p in parts if "text" in p]
        tcalls = []
        for idx, p in enumerate(parts):
            if "functionCall" in p:
                fc = p["functionCall"]
                tcalls.append({"id": f"gem_{idx}", "name": fc.get("name", ""), "arguments": fc.get("args", {})})
        return {"content": "\n".join(texts), "tool_calls": tcalls, "provider": "gemini", "model": self.cfg.model}
