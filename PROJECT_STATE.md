# VANTA Clips — Состояние проекта (PROJECT_STATE.md)

**Последнее обновление:** 2026-12-11
**Текущий этап:** Проектирование и разработка MVP -> Production-Ready Desktop App
**Целевая ОС / Железо:** Windows 11 x64 | NVIDIA GTX 1660 SUPER (6 GB VRAM) | 16 GB RAM

## 1. Выполнено
- [x] **Craft Anything v0.7.0**: скачан официальный `craft-anything-0.7.0-windows-x64-portable.zip` (и `.msi`), проверена SHA256 (`f42ee5bd9b52049579d666de43592305c8a1978a7155a8ea653c0d745f038bf8`), установлен в `C:\Users\Рахим\AppData\Local\Programs\Craft Anything\craft-anything-0.7.0-windows-x64-portable`.
- [x] **Интеграция с Antigravity MCP**: создана резервная копия `mcp_config.json.backup_20261211_vanta`, обновлён `C:\Users\Рахим\.gemini\config\mcp_config.json`, `craft-anything-cli doctor` подтвердил `registration:antigravity: ok` и `mcp:self-test: ok`.
- [x] **Исследование конкурентов (Clean Room)**: изучены 8 платформ (`opus.pro`, `streamgen.cc`, `chatclipthat.com`, `eklipse.gg`, `streamladder.com`, `kyroclip.com`, `clipfarm.tv`, `capcut.com`), составлена `FEATURE_MATRIX.md`.
- [x] **Аудит открытых репозиториев**:
  - `sharkyclips` (MIT) — выбран как совместимый ориентир по архитектуре (Python FastAPI + React/Vite + WebView2 + chunked `faster-whisper` + NVENC).
  - `LocalClip` (AGPL-3.0) — отклонён из-за несовместимой лицензии AGPL-3.0 и тяжёлой зависимости от Docker/Postgres.
  - `TwitchDownloader` (MIT) — эталонная реализация Twitch GQL/chat.
  - `yt-dlp` (Unlicense), `faster-whisper` (MIT), `FFmpeg` (GPLv3 CLI subprocess) — подтверждены и доступны в системе.

## 2. Архитектура VANTA Clips
- **Desktop Shell:** Python `pywebview` (Microsoft Edge WebView2) + системный трей (`pystray`) + единый локальный HTTP/WebSocket сервер (`FastAPI` + `uvicorn` на `127.0.0.1`).
- **Frontend:** React 19 + TypeScript + Vite (собранный в `frontend/dist` и раздаваемый FastAPI), тёмная студийная тема:
  - Вкладка **Import & Queue** (Twitch / YouTube / Kick / локальные файлы, пакетная очередь, восстановление задач из SQLite/JSON state).
  - Вкладка **Analyzer & Moments** (тепловая карта, поиск по запросу, специализированный анализ Minecraft & CS2, VANTA Score 0–100, предпросмотр).
  - Вкладка **Multi-Track Studio** (многодорожечный таймлайн: Video, Facecam/Overlay, Audio, Captions, SFX/Zoom; Undo/Redo; кадрирование 9:16 / 16:9 / 1:1; Split/Full/Blur шаблоны; удаление пауз; экспорт NVENC).
  - Вкладка **AI Agent** (чат-интерфейс + автономный цикл `Analyze → Plan → Edit → Verify → Fix`, управление всеми инструментами приложения).
  - Вкладка **Live Monitor & Telegram** (отслеживание стримов Twitch/Kick/YouTube, авто-клипинг, отправка в Telegram).
  - Вкладка **Settings & Hardware** (провайдеры ИИ: Local Ollama / LM Studio / Gemini / OpenAI / Anthropic / OpenRouter / Custom OpenAI-compatible; безопасное хранение ключей через Windows Credential Manager / DPAPI; мониторинг RAM/VRAM).
- **Backend (`vanta_backend/`):**
  - `core/hardware.py`: детектор GTX 1660 SUPER (6 GB VRAM), последовательная загрузка моделей (сначала Whisper CUDA `int8_float16`, выгрузка, затем FaceTrack/Vision или LLM), контроль RAM/VRAM.
  - `core/jobs.py`: персистентная очередь задач (SQLite `vanta.db`) с чекпоинтами каждого этапа для восстановления после сбоев.
  - `core/secrets.py`: шифрование API-ключей через Windows DPAPI (`CryptProtectData` через `ctypes`, без сохранения в открытом виде в коде/логах).
  - `ingest/downloader.py`: `yt-dlp` (Twitch/YouTube/Kick + локальный импорт) + Twitch GQL чат-загрузчик (JSON с таймкодами и эмоциями).
  - `ai/transcriber.py`: 10-минутные чанки `faster-whisper` (CUDA `int8_float16`, `language="ru"`, `word_timestamps=True`, `vad_filter=True`) + кэширование каждого чанка.
  - `ai/analyzer.py`: мультисигнальный анализ (смысл, юмор, диалоги, эмоции, чат, семантический/текстовый поиск, детектор контекста **Minecraft** и **CS2**, оценка завершённости ситуации и VANTA Score 0–100).
  - `ai/agent.py`: автономный ИИ-агент (режимы: `local`, `hybrid`, `cloud`; провайдеры: Ollama, LM Studio, Gemini, OpenAI, Anthropic, OpenRouter, Custom) с tool-calling ко всем подсистемам.
  - `video/face_tracker.py`: OpenCV YuNet / Haar Face Tracking + плавное сглаживание камеры (EMA).
  - `video/subtitles.py`: генератор ASS-субтитров с пословной подсветкой (karaoke/active-word highlight), безопасными зонами (safe zones) и поддержкой кириллицы.
  - `video/renderer.py`: FFmpeg NVENC (`h264_nvenc` / `hevc_nvenc`) с точным сохранением цветового пространства (`bt709`, `yuv420p` без искажения каналов), авто-зумами, удалением пауз, SFX и экспортом 9:16, 16:9, 1:1.
  - `services/monitor.py` & `services/telegram_bot.py`: фоновый мониторинг стримов и отправка уведомлений/готовых MP4 в Telegram.

## 3. Известные риски и ограничения
- При одновременной работе Whisper (`large-v3-turbo` / `medium`) и локального LLM в 6 GB VRAM модели должны загружаться **строго последовательно** с `gc.collect()` и очисткой CUDA-кэша между этапами.
- Тестовый Twitch VOD `https://www.twitch.tv/videos/2953980180` может быть длинным — обработка должна идти чанками без загрузки всего видео в RAM.
