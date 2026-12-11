# VANTA Clips 1.0 Personal — Отчёт о тестировании и сравнительном бенчмарке (TEST_REPORT.md)

**Дата:** 2026-12-11
**Среда:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6 GB VRAM) | 16 GB RAM | Python 3.14.4 | FFmpeg (`h264_nvenc`, `bt709`)

## 1. Модульные и API-тесты (`python -m pytest tests/test_vanta.py -v`)
Все **12/12 тестов PASSED**:
1. `test_hardware_detection`
2. `test_secrets_dpapi_and_redaction`
3. `test_job_crash_recovery_and_agent_history`
4. `test_analyzer_multilevel_and_antinoise`
5. `test_local_mode_blocks_cloud_and_provider_test`
6. `test_subtitles_presets_censor_and_sfx`
7. `test_telegram_missing_config_graceful`
8. `test_api_endpoints_and_frontend_mount`
9. `test_branding_profile_templates_safe_zones_and_overlays`
10. `test_agent_local_nlu_and_new_api_endpoints`
11. `test_vanta_moment_intelligence_timeline_feedback_and_sparse_chat`
12. `test_free_only_guard_yamnet_comedy_cues_and_quota_api` (строгий `Free Only` guard, проверка запрета `gemini-neon`/`gemini-2.5-pro`/платных OpenAI/Anthropic, проверка реального `$0.00` pricing на OpenRouter, русскоязычные комедийные паттерны, наличие кэшированных весов YAMNet ONNX и MediaPipe BlazeFace, `/api/ai/quota`)

## 2. Аудит 7 открытых GitHub-репозиториев (код, модели, лицензии, совместимость)
| Репозиторий | Лицензия | Вывод и принятое решение |
| :--- | :---: | :--- |
| `iamzimozic/streamclip-ai` | **MIT** | **Интегрированы лучшие алгоритмы**: `repetition_score` (адаптирован под RU+EN), `exclamation_score`, `wordless_laughter_energy` (громкие окна без слов в течение 3 с после речи — ловит смех, который отбрасывает Whisper VAD), структура Setup/Punchline/Reaction и парный турнир (`run_pairwise_tournament`) с устранением позиционного смещения A/B. |
| `kiy0ni/auto-video-editor` | **MIT** | **Интегрирован алгоритм**: 5-минутная скользящая медиана громкости + MAD (`compute_rolling_audio_excitement`), устойчивая к тихим интро и перепадам громкости между играми (Minecraft ↔ CS2). |
| `bendawg2010/Auto-clipper` | **MIT** | **Использованы идеи HUD/HSV**: цветовые индикаторы красного экрана смерти Minecraft и красной рамки киллфида CS2 + фильтрация статичных оверлеев (например, виджета доната `15 000`). |
| `line/lighthouse` & `wjun0830/QD-DETR` | Apache-2.0 / MIT | **Отклонены для продакшена**: жёсткая привязка к `numpy<=1.23.5` (несовместимо с Python 3.14), многогигабайтные веса (`SlowFast` + `PANNs` + `CLIP` + `CG-DETR`), обучены на 150-секундных клипах QVHighlights и требуют тяжёлого извлечения признаков на 1.5-часовом VOD на 6 ГБ VRAM. |
| `MACULINX/TickZero` | MIT | Работает через live CS2 Game State Integration (GSI) во время локальной записи, неприменимо к готовым Twitch VOD. |
| `utkualsir/sharkyclips` | MIT | Оболочка вокруг Whisper + LLM; целевые возможности уже реализованы в VANTA на более высоком уровне. |

## 3. Сравнение акустических детекторов на реальном VOD `2953980180` (1ч 32м 52с)
- **Старый спектральный эвристический детектор** (`spectral_heuristic`, НЕ является нейросетью YAMNet): `2.07 с`, выдал **302 ложных** срабатывания `laughter_burst` на обычной речи/музыке, нашёл лишь 5 взрывов и 1 выстрел.
- **Настоящая обученная нейросеть YAMNet ONNX** (`bragigmbh/yamnet-onnx`, Apache-2.0, 521 класс AudioSet, 16.06 МБ): прошла весь 1.5-часовой стрим за **11.92 с** на CPU (`onnxruntime`), точно обнаружила **40 реальных выстрелов/взрывов** (уверенность `0.70–0.93`) и **6 реальных реакций Gasp/Screaming/Groan** при **0 ложных срабатываний смеха**.
- **MediaPipe Tasks `FaceDetector`** (`blaze_face_short_range.tflite`, Apache-2.0, 230 КБ): исправлена несовместимость с `mediapipe 1.3.0` (где удалён `mp.solutions`); на VOD `2953980180` корректно определено `has_webcam=False` (0 ложных лиц на игровых персонажах из 8 кадров, сохранение игрового HUD в режиме `blur`).

## 4. Сравнительное тестирование движков на VOD `2953980180` + вторичной записи `4f2990cfa5b7`
Полный отчёт: `vanta_data/logs/comparative_benchmark.json`
> Примечание: автоматические оценки не выдаются за доказательство того, что момент смешной — готовые MP4 ниже предназначены для личного визуального сравнения.

| Движок | Время анализа | Акустика | Вебкамера | Кол-во клипов | Топ-1 момент |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `legacy_9factor` | `1.18 с` | отключена | не проверялась | 8 | `2156.8–2194.6s` (score 43.7) |
| `v1_spectral` | `124.44 с` | `spectral_heuristic` | ложно `True` | 8 | `1536.9–1577.0s` (score 78.1) |
| **`v2` (YAMNet ONNX + Comedy + MediaPipe Tasks + HUD OCR)** | `178.99 с` | **`yamnet_onnx`** | **`False` (верно)** | 8 | `4865.9–4915.9s` (score 62.0) |
| `v2` (вторичная запись `4f2990cfa5b7`, 150 с) | `69.55 с` | **`yamnet_onnx`** | **`False` (верно)** | 3 | `Я не знаю такого` |

### Готовые сравнительные MP4 (`vanta_data/exports/comparison_2953980180/`)
| Файл | Формат | Размер | Кодек / Цвет | Время рендера | QC |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `legacy_9factor_top1_9x16.mp4` | 9:16 | `19.13 MB` | `h264_nvenc`, `bt709` | `98.44 s` | **OK** |
| `v1_spectral_top1_9x16.mp4` | 9:16 | `38.52 MB` | `h264_nvenc`, `bt709` | `113.84 s` | **OK** |
| `v2_top1_9x16.mp4` | 9:16 | `28.63 MB` | `h264_nvenc`, `bt709` | `84.83 s` | **OK** |
| `v2_top2_9x16.mp4` | 9:16 | `30.68 MB` | `h264_nvenc`, `bt709` | `106.28 s` | **OK** |
| `v2_top3_16x9.mp4` | 16:9 | `39.98 MB` | `h264_nvenc`, `bt709` | `46.17 s` | **OK** |

## 5. Проверка собранного EXE и нативных дистрибутивов Windows x64
- Фронтенд: `tsc --noEmit && vite build` — **0 ошибок** (`1.34s`).
- Прямой запуск `dist/VANTA-Clips-Portable-win64/VANTA-Clips.exe`: все 7 проверенных эндпоинтов (`/`, `/api/hardware`, `/api/intelligence/status`, `/api/ai/quota`, `/api/profile`, `/api/templates`, `/api/settings`) вернули **HTTP 200**.
- Собранные артефакты (`scripts/build_release.ps1`, ключи и `vanta_data` исключены из сборки и `.gitignore`):
  - `dist/VANTA-Clips-Portable-win64/VANTA-Clips.exe` (`29 184 B`)
  - `dist/VANTA-Clips-Setup.exe` (`284 672 B`, SHA256 `8B9300F95FB791395A542A3A7CF9EC87F18BF960C465F65A8FA4A86A21297DD5`)
  - `dist/VANTA-Clips-Portable-win64.zip` (`245 950 B`, SHA256 `AB3FA12A52DEABC6C3BDA3B4B723FD92DBF4434F699C56872AAC83B11B4571AD`)

## 6. Реальные тесты Gemini Free Multimodal (`gemini-3.5-flash`) + Moment Intelligence V2 (2026-12-12)
- **Выбор лучшей бесплатной мультимодальной модели**: живая проверка Google AI Studio API с сохранённым DPAPI-ключом показала, что `gemini-2.5-flash` возвращает HTTP 404 (устарела для новых пользователей). Лучшая активная бесплатная мультимодальная модель — **`gemini-3.5-flash`** (нативное зрение, JSON-режим, подтвердила распознавание CS2 на карте Mirage по реальному кадру видео).
- **Проверка отсутствия платных запросов (`Free Only`)**: все платные модели и провайдеры (`gemini-2.5-pro`, `gemini-3.1-pro-preview`, `gemini-4-neon`, `gemini-4-argon`, `openai`, `anthropic`, платный `openrouter`) жёстко заблокированы (`all_paid_blocked = True`).
- **Сравнительный прогон на 93-минутном VOD `2953980180`** (`vanta_data/logs/gemini_comparison_report.json`):
  - **Без Gemini (`v2_without_gemini`, `76.21 с`)**: Топ-1 `4865.9–4915.9s` (`50.0 с`, score `62.0`, сырой заголовок из транскрипта).
  - **С Gemini (`v2_with_gemini_free`, `96.8 с`, `gemini-3.5-flash`)**: Топ-1 `4875.0–4912.0s` (`37.0 с`, score `79.2`, обрезано 9 с лишнего вступления, заголовок «Внезапное нападение во время разговора про спать»); Топ-2 «Обвинения в читерстве и фейл в CS2» (`44.2 с`, score `76.6`); Топ-3 «Тактика скрытности: До свидания всем» (`29.0 с`, score `73.8`).
- **Сравнительные MP4-клипы (`h264_nvenc`, 9:16, все 5/5 прошли QC `ok=True`)** сохранены в `vanta_data/exports/comparison_gemini_vs_local/` и скопированы в `%LOCALAPPDATA%\VANTA Clips\data\exports\best_clips_gemini\`.
- **Автотесты**: `python -m pytest tests/test_vanta.py -v` — **13/13 PASSED**.

## 7. Оставшиеся внешние интеграции (опционально)
- **Отправка клипов в реальный Telegram-чат** (требуется `telegram_bot_token` и `telegram_chat_id`).
- **Живой перехват завершения активного эфира Autopilot** (требуется активная онлайн-трансляция).
