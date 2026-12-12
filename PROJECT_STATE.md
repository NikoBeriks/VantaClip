# VANTA Clips 1.4.0-dev · исходники для независимой приёмки

12 декабря 2026 года. Ветка `dev/vanta-1.4.0-performance` от `ac73ec1`. Разработка без запусков приложения, тестирования, замеров, рендера, сборки и установки. Состояние **NOT RUN**. Подготовлены [передача Antigravity](ANTIGRAVITY_HANDOFF.md), [архитектура](PERFORMANCE_ARCHITECTURE.md), [план приёмки](ACCEPTANCE_MATRIX_1.4.0.md) и [миграция с откатом](MIGRATION_1.4.0.md). Установленная версия по заданию — 1.3.0-rc.1. Ниже сохранено историческое состояние.

# VANTA Clips 1.3.0-rc.1 · ClipMaster (Стабилизация RC.1 завершена)

12 декабря 2026. Ветка `dev/clipmaster-1.3.0` поверх `610dbb6` (`v1.2.0`). Установленная версия `1.2.0` (`C:\Users\Рахим\AppData\Local\VANTA Clips`) сохранена без изменений. Устранена регрессия масштаба и пословного разбиения субтитров ClipMaster (`editing.render_args` -> `font_size=86px`, Visual QC `99/100`, Sync `97–100/100` на всех трёх вертикальных клипах), исправлены метаданные PE (`1.3.0.0`/`1.3.0-rc.1`), проверка `jsonschema` и pipe-deadlock `.venv` в `VantaLauncher.cs`/`VantaSetup.cs`, пересобраны и верифицированы Setup и Portable, подтверждена сохранность библиотеки `1.2.0` (`7` проектов, `8` клипов) на копии данных. См. [отчёт о приёмке и стабилизации RC.1](CLIPMASTER_ACCEPTANCE_REPORT.md) и [карту возможностей](CLIPMASTER_HANDOFF.md). Установка поверх `1.2.0` ожидает подтверждения пользователя.

# VANTA Clips 1.2.0 — Native MCP (Релиз установлен и принят)

**12 декабря 2026. Релиз VANTA Clips 1.2.0 завершён, установлен и проверен.**
- **Ветки и тег:** `qa/vanta-1.2-acceptance` (`0747f6a`) слита в `feature/vanta-1.2-native-mcp` и `master`; создан релизный тег `v1.2.0`. Предыдущая стабильная контрольная точка `v1.1.2` (`e637a55`) сохранена в истории Git.
- **Установленное приложение:** `C:\Users\Рахим\AppData\Local\VANTA Clips` (`VANTA-Clips.exe` PE `1.2.0.0`, реестр `1.2.0`, изолированное `.venv` с `mcp==2.3.0`, глобальный Python не изменялся — `mcp==1.30.0`).
- **Резервная копия 1.1.2:** `C:\Users\Рахим\AppData\Local\VANTA_Clips_Backup_20261212_150833` (49 файлов, SHA-256 `manifest.json`, `SQLite integrity_check=ok`, откат через `scripts/backup_and_rollback.ps1 -Action Rollback`).
- **Сохранность данных:** сохранены все 7 проектов (включая legacy `vod_2953980180_full`), 8 клипов, кэш, профиль стримера, шаблоны, настройки и `secrets.dpapi` (подтверждено по SHA-256 и `PRAGMA integrity_check=ok`).
- **MCP-конфигурации и раздельные права:** `~/.gemini/config/mcp_config.json` (Antigravity — 78 инструментов) и `~/.codex/config.toml` (Codex — 37 Read-инструментов) переключены на постоянную установку с раздельными DPAPI-токенами (`VANTA_MCP_CLIENT_TOKEN`), без ссылок на QA-worktree/Temp. Проверены запуск `VANTA-Clips.exe`, CUDA (`1`), NVENC (`h264_nvenc`/`hevc_nvenc`), раздельные права и живое STDIO-подключение к установленной 1.2.0.
- **Доказательства приёмки:** [MCP_ACCEPTANCE_REPORT.md](MCP_ACCEPTANCE_REPORT.md), 3 готовых клипа в QA-worktree (`qa_clips/`) и сам QA-worktree сохранены до отдельного подтверждения пользователя. Дизайн MONO, Design Lab и ClipMaster не изменялись.

## Архив состояния 1.0 Personal

**Последнее обновление:** 2026-12-11 (Релиз 1.0 Personal завершён и принят)
**Формат продукта:** Полноценное нативное десктопное приложение Windows для личного повседневного использования стримером — автоматическое превращение записей Twitch в готовые вертикальные клипы для TikTok, YouTube Shorts и Reels.
**Целевая ОС / Железо:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6 GB VRAM) | 16 GB RAM

## Итоги разработки VANTA Clips 1.0 Personal (Final Intelligence & Automation)
- **10-этапный мультимодальный движок VANTA Moment Intelligence v2 (`vanta_backend/ai/moment_intelligence.py`, `analyzer.py`)**:
  1. Распознавание речи (кэшированный CUDA Faster Whisper `medium`, RU) + **Silero VAD ONNX** + **5-минутная скользящая медиана громкости + MAD** (из `auto-video-editor`, MIT).
  2. Настоящая обученная нейросеть **YAMNet ONNX** (`bragigmbh/yamnet-onnx`, Apache-2.0, 521 класс AudioSet: смех, крик/вздох, взрыв, выстрелы, аплодисменты) с честным резервом `spectral_heuristic` (никогда не выдаётся за YAMNet).
  3. Комедийные паттерны из `streamclip-ai` (MIT), адаптированные под RU+EN: `repetition_score`, `exclamation_score`, `wordless_laughter_energy` (громкие окна без слов сразу после речи).
  4. Детекция наличия вебкамеры на уровне стрима через **MediaPipe Tasks `FaceDetector`** (`blaze_face_short_range.tflite`, Apache-2.0) — корректная работа стримов без вебкамеры (0 ложных лиц, автоматический режим `blur` с сохранением HUD).
  5. Улучшенный **RapidOCR (PP-OCRv4)** по 3 зонам HUD (CS2 killfeed / Minecraft чат-смерти / центр) с фильтрацией статичных виджетов стримера + OpenCV HSV-индикаторы (красный экран смерти Minecraft, красная рамка киллфида CS2) + **PySceneDetect**.
  6. Контекст ДО (`-15 с`) и ПОСЛЕ (`+10 с`) события для понимания завязки и развязки шутки.
  7. Строгий режим **Free Only** (`providers.py`): нулевой бюджет платных API, реальное получение моделей Google AI Studio и OpenRouter (проверка `pricing == 0` + `:free`), кэширование ответов (`llm_cache.json`), учёт квот (`llm_quota.json`, `/api/ai/quota`), кнопка автоподбора лучшей бесплатной модели (`/api/ai/select-best-free`), остановка без незаметного переключения при исчерпании квоты (HTTP 429).
  8. Парный турнир финалистов (`run_pairwise_tournament`, A/B-чередование против смещения позиции) + персонализация по оценкам 👍/👎.
  9. Дедупликация по времени/тексту, выравнивание границ по VAD + сценам + предложениям, `auto_count` и индивидуальный `edit_plan`.
  10. Пост-рендер контроль качества (`verify_clip_quality`) и безопасное добавление фоновой музыки только при явном подтверждении прав (`music_rights_confirmed=True`).
- **Встроенный ИИ-монтажёр (`vanta_backend/ai/agent.py`, `providers.py`)**:
  - Выполняет реальные операции по текстовым командам: поиск смешных моментов / крипера / разговоров с тиммейтами, «сделай клип динамичнее», «добавь мой ник Twitch», «сделай субтитры крупнее», «убери начало клипа», «добавь смешное приближение», «убери лишние звуковые эффекты», «сделай другой вариант монтажа».
  - Реальное получение списка моделей для Google AI Studio (Gemini), OpenAI, Anthropic, OpenRouter, Ollama, LM Studio и Custom API. Без имитации недоступных моделей (включая честное уведомление при отсутствии Gemini Neon в официальном API). Полностью локальный режим и защита от траты платных кредитов без согласия.
- **VANTA Branding Studio, Профиль стримера и Шаблоны (`vanta_backend/core/branding.py`, `vanta_backend/video/overlays.py`)**:
  - Персональный профиль стримера (`twitch_nick`, `twitch_url`, `tiktok_nick`, `youtube_channel`, `telegram_channel`, загрузка PNG-логотипа, цвета, шрифт, стиль, безопасная зона, формат экспорта) с сохранением между запусками и автоподстановкой `{twitch}` без повторного ввода.
  - Интерактивный WYSIWYG визуальный редактор слоёв поверх видео: перетаскивание мышью, привязка к центру и краям, шрифты, цвета, прозрачность, обводка, тень, свечение, скруглённый фон, межбуквенный интервал, выравнивание, поворот, порядок слоёв, дублирование, удаление, PNG с прозрачностью, **0 обязательных водяных знаков VANTA**.
  - 13 анимаций текста (`fade_in`, `fade_out`, `slide_right/left/up/down`, `scale`, `pulse`, `typewriter`, `bounce`, `glow`, `platinum_shimmer`, `dynamic_switch`) и 5 режимов показа (`full`, `start_only`, `end_only`, `custom`, `periodic`).
  - Безопасные зоны TikTok, YouTube Shorts и Instagram Reels с предупреждением и 1-клик автоперемещением в безопасную область.
  - Полный CRUD пользовательских шаблонов (`VANTA Obsidian`, `Minecraft Funny Moments`, `CS2 Highlights`, `TikTok Default`, `Twitch Branding`, `Minimal` + пользовательские).
- **Улучшенный видеопайплайн (`vanta_backend/video/renderer.py`, `subtitles.py`)**:
  - Нормализация громкости (`loudnorm -14 LUFS`), подавление фонового шума (`afftdn`), регулировка громкости, вырезание ненужных фрагментов (`cut_ranges`), масштабирование субтитров (`subtitle_scale`), сохранение HUD Minecraft/CS2 без вебкамеры, ускоренный быстрый поиск `-ss` перед `-i`.
- **Autopilot и диагностика (`vanta_backend/services/monitor.py`, `api/server.py`)**:
  - Пауза/возобновление Autopilot, пауза/отмена/возобновление задач в очереди, история `processed_streams` (исключает повторную обработку завершённых стримов), диагностика зависимостей и безопасная очистка только временных файлов/кэша.
- **Финальный интерфейс VANTA Obsidian (`frontend/`)**:
  - Все 9 разделов на русском языке: Главная, ИИ-монтажёр, Трансляции, Мои клипы, Редактор, Оформление, Шаблоны, Автоматизация, Настройки.
- **Нативное десктопное приложение Windows (`dist/`)**:
  - `dist/VANTA-Clips-Portable-win64/VANTA-Clips.exe` (нативный GUI-лаунчер с собственной иконкой без консольного окна).
  - `dist/VANTA-Clips-Setup.exe` (графический установщик Windows с ярлыками на Рабочем столе и в меню Пуск, деинсталлятором и сохранением пользовательских данных при обновлении).
  - `dist/VANTA-Clips-Portable-win64.zip` (портативная версия с SHA256).
