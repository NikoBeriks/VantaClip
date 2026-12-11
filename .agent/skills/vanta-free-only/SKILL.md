---
name: vanta-free-only
description: Strict zero-spend Free Only policy, Gemini Free API guardrails, DPAPI secret handling, and open-source license compliance for VANTA Clips.
---

# VANTA Free Only & Zero-Spend Policy

## Hard Guardrails (`vanta_backend/ai/providers.py`)
- **Zero Paid API Calls**: block all paid models/providers (`gemini-2.5-pro`, `gemini-3.1-pro-preview`, `openai`, `anthropic`, paid `openrouter` routes, paid GIPHY/ElevenLabs APIs) when `free_only=True`.
- **Approved Free LLM**: use the saved DPAPI Google AI Studio key with active free multimodal models (e.g. `gemini-3.5-flash`) or verified `$0.00` `:free` OpenRouter models / local Ollama.
- **Role of Gemini**: Gemini selects from the curated library (layout, attention focus, caption style, official brand banner, timing, visual critique). Gemini NEVER draws logos or invents ad-hoc banner graphics per render.
- **Quota & Cache**: respect `llm_cache.json` and `llm_quota.json`; stop cleanly on HTTP 429 without silently switching to a paid tier.
- **License Discipline**: only integrate MIT / Apache-2.0 / BSD-3-Clause libraries and official permitted brand guidelines. Never run unverified third-party install scripts.
