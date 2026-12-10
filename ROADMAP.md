# VANTA Clips — Дорожная карта (ROADMAP.md)

## Этап 1. Среда и исследование (Завершено)
- [x] Установка и проверка Craft Anything v0.7.0 + интеграция с Antigravity MCP
- [x] Исследование 8 конкурентов (Clean Room) → `FEATURE_MATRIX.md`
- [x] Аудит 6 открытых репозиториев (лицензии, архитектура, переиспользование)

## Этап 2. Ядро и бэкенд (Завершено)
- [x] Инициализация структуры `vanta_backend/` и `frontend/`
- [x] Безопасное хранилище ключей (Windows DPAPI) и персистентная БД задач (SQLite + checkpoint recovery)
- [x] Менеджер железа (CUDA / GTX 1660 SUPER 6 GB VRAM / RAM governor)
- [x] Загрузчик Twitch / YouTube / Kick + Twitch Chat GQL + локальный импорт
- [x] Чанковый транскрибатор `faster-whisper` (RU, word-level timestamps, кэш чанков)
- [x] Мультимодальный анализатор моментов + CS2 / Minecraft детекторы + текстовый поиск
- [x] Видеопроцессор FFmpeg NVENC: кадрирование (9:16, 16:9, 1:1), Face Tracking, ASS-субтитры с подсветкой слов, удаление пауз, зумы/переходы/SFX, генерация обложек/метаданных
- [x] Автономный ИИ-агент (Local / Hybrid / Cloud + 7 провайдеров) с tool-calling
- [x] Мониторинг стримов и Telegram Bot API интеграция

## Этап 3. Десктопный UI (React + Vite + PyWebView) (Завершено)
- [x] Сборка тёмного студийного интерфейса (Import & Queue, Analyzer & Moments, Multi-Track Studio, AI Agent, Live Monitor & Telegram, Settings)
- [x] Интерактивный многодорожечный таймлайн с тепловой картой, Undo/Redo, предпросмотром видео и субтитров
- [x] Нативная обёртка Windows 11 (`vanta.py` — PyWebView Edge WebView2)

## Этап 4. Тестирование и аудит (Завершено)
- [x] Модульные и интеграционные тесты (`pytest` — 7/7 passed)
- [x] Реальный E2E тест на Twitch VOD `https://www.twitch.tv/videos/2953980180`
- [x] Замеры RAM, VRAM, цветовых каналов, A/V sync, качества субтитров и кадрирования → `TEST_REPORT.md`
