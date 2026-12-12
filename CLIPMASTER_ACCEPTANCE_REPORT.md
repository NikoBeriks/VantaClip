# VANTA Clips 1.3.0-rc.1 — Отчёт о стабилизации и приёмке ClipMaster

- **Дата обновления:** 12 декабря 2026
- **Ветка:** `dev/clipmaster-1.3.0`
- **Базовый стабильный релиз:** `master` / `v1.2.0` (`610dbb6`) — установленная версия в `C:\Users\Рахим\AppData\Local\VANTA Clips` (`1.2.0.0`) **не изменялась**
- **Окружение:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6 GB VRAM) | 16 GB RAM | Python 3.14.4 | FFmpeg (`h264_nvenc` + `libx264`) | `mcp==2.3.0`, `jsonschema>=4.18,<5`
- **Статус RC.1:** **STABILIZED (ожидает ручного просмотра демо-клипов и решения пользователя об установке поверх 1.2.0)**

---

## 1. Обнаруженные и устранённые регрессии стабилизации RC.1

1. **Критический — Регрессия масштаба и караоке-разбиения субтитров ClipMaster (`vanta_backend/native/editing.py`):**
   - *Симптом:* Даже после повышения `subtitle_scale` до `1.15` в `clipmaster_pipeline.py` три вертикальных клипа 9:16 рендерились с мелким шрифтом `28–31px` (`font_height_ratio=0.0146–0.0161`), снижая Visual QC до `94/100` (`vis=89`) с предупреждением `Субтитры мелковаты для экрана смартфона`.
   - *Причина:* `editing.render_args()` оборачивал целую многословную фразу ClipMaster (например, `"Блин, смотрите на поласы, мне страшно"`) в один токен `words=[{"word": phrase}]`. Движок `subtitles.py` воспринимал всю фразу как одно неразрывное слово и сжимал шрифт с `86px` до `28–31px`.
   - *Исправление:* В `editing.render_args()` добавлено раскрытие многословных фраз на реальные пословные таймкоды из Whisper `transcript` (при точном совпадении нормализованного текста) либо передача `words=[]` для корректного пословного разбиения в `subtitles.py` (без перезаписи вручную отредактированного текста). Добавлен регрессионный тест `test_clipmaster_phrase_captions_expand_to_word_level_subtitles` в `tests/test_clipmaster.py`.
   - *Результат:* Все три вертикальных клипа поднялись с `94/100` (`28–31px`) до **`99/100` (`tech=100`, `vis=98`, `font_size=86px`, `ratio=0.0448`, 0 ошибок и 0 предупреждений)** с настоящей пословной подсветкой активного слова.

2. **Высокий — Устаревшие метаданные `1.2.0`, отсутствие проверки `jsonschema` и deadlock stdout/stderr при инициализации `.venv` (`scripts/VantaLauncher.cs`, `scripts/VantaSetup.cs`):**
   - *Симптом:* Собранные `VANTA-Clips.exe` и `VANTA-Clips-Setup.exe` несли PE-версию `1.2.0.0`, не проверяли `jsonschema` в существующем `.venv` (риск сбоя при обновлении поверх `.venv` от 1.2.0) и могли зависать при создании `.venv` в Portable из-за последовательного чтения `StandardOutput.ReadToEnd()` + `StandardError.ReadToEnd()`.
   - *Исправление:* Обновлены PE-версия и UI-строки до `1.3.0-rc.1` (`1.3.0.0`), добавлена проверка `jsonschema` в `CheckDependencies` / `SetupIsolatedVenv`, переведено чтение stderr в параллельный поток/Task + добавлен `--progress-bar off` для `pip install`. Setup и Portable пересобраны и верифицированы.

---

## 2. Повторный рендер 3 вертикальных клипов: Visual QC 2.1 и Subtitle Sync

Источник: `vanta_data\projects\vod_2953980180_full\source.mp4` (`5572.59с`, `h264_nvenc`, `1080×1920`, `30 fps`, `yuv420p`, `bt709`).

| Клип (`B_130`) | Стиль субтитров | Масштаб / Шрифт | Visual QC (до → после) | Sync Score | Speech Overlap | Onset Error | Cues (слова) | Проблемы / Предупреждения |
|---|---|---|---:|---:|---:|---:|---:|---|
| `B_130_clip1_9x16.mp4` (*Толпа жирных зомби в Майнкрафте*, 38.0с) | `active_word_pill` | `1.15` / **`86px`** (`0.0448`) | `94` → **`99/100`** (`tech=100`, `vis=98`) | **`100/100`** | `100%` | `116.0 ms` | `40` (`0` overlap) | Нет (`[]`) |
| `B_130_clip2_9x16.mp4` (*Приветик из никуда*, 36.0с) | `competitor_clean_bold` | `1.15` / **`86px`** (`0.0448`) | `94` → **`99/100`** (`tech=100`, `vis=98`) | **`100/100`** | `100%` | `270.0 ms` | `31` (`0` overlap) | Нет (`[]`) |
| `B_130_clip3_9x16.mp4` (*Страшный звук алерта*, 32.0с) | `obsidian_gold` | `1.15` / **`86px`** (`0.0448`) | `94` → **`99/100`** (`tech=100`, `vis=98`) | **`97/100`** | `96.6%` | `192.6 ms` | `29` (`0` overlap) | Нет (`[]`) |

Во всех трёх файлах: `clipped=False`, `max_simultaneous_lines=2`, `overlapping_cues=0`, `silent_cue_ratio <= 3.4%`, белых вспышек и чёрных/замерших кадров не обнаружено.

---

## 3. Сравнение качества вертикальных клипов: `1.2.0 (A)` vs `1.3.0-rc.1 (B)`

| Параметр | `A_120_clip1` vs `B_130_clip1` | `A_120_clip2` vs `B_130_clip2` | `A_120_clip3` vs `B_130_clip3` |
|---|---|---|---|
| Разрешение / FPS / Цвет | `1080×1920`, `30 fps`, `yuv420p/bt709` (совпадает) | `1080×1920`, `30 fps`, `yuv420p/bt709` (совпадает) | `1080×1920`, `30 fps`, `yuv420p/bt709` (совпадает) |
| Длительность | `37.8s` vs `38.0s` | `40.3s` vs `36.0s` | `50.0s` vs `32.0s` (более плотная нарезка без затянутого хвоста) |
| Битрейт / Размер | `10249k (46.2 MB)` vs `9683k (43.9 MB)` | `10302k (49.5 MB)` vs `6809k (29.2 MB)` | `10992k (65.5 MB)` vs `10245k (39.1 MB)` |
| Громкость (mean / max) | `-21.1 / -1.4 dB` vs `-21.4 / -1.5 dB` | `-20.7 / -1.5 dB` vs `-21.3 / -1.5 dB` | `-18.9 / -1.4 dB` vs `-27.2 / -2.4 dB` (тихий участок речи, без клиппинга) |
| Visual QC 2.1 | `98/100` vs **`99/100`** | `98/100` vs **`99/100`** | `98/100` vs **`99/100`** |
| Субтитры (визуальная проверка кадров) | 1.2.0 базовый шрифт vs **1.3.0-rc.1 `86px` + фиолетовая плашка активного слова** | 1.2.0 базовый vs **1.3.0-rc.1 `86px` Clean Bold, HUD CS2 сохранен** | 1.2.0 базовый vs **1.3.0-rc.1 `86px` Obsidian Gold, чистая композиция** |

Измеримых регрессий относительно `1.2.0` не осталось.

---

## 4. Проверка содержимого Setup и Portable

- **PE VersionInfo:** `VANTA-Clips-Setup.exe` и `VANTA-Clips.exe` — `ProductVersion=1.3.0-rc.1`, `FileVersion=1.3.0.0`.
- **Идентичность payload:** встроенный ресурс `vanta_payload.zip` внутри `VANTA-Clips-Setup.exe` побайтово совпадает с `VANTA-Clips-Portable-win64.zip` (`SHA-256: 045BFE4ED96D4D9DC429C7542D606D94A58F68A3AA32E420E75542603A84E48A`, `73` файла).
- **Runtime-модули ClipMaster:** присутствуют `vanta_backend/ai/clipmaster.py`, `vanta_backend/ai/clipmaster_pipeline.py`, `vanta_backend/api/clipmaster.py`, `vanta_backend/native/clipmaster.py`, `vanta_backend/native/editing.py` (с фиксом пословных субтитров), а также весь каталог `vanta_backend/vanta-clipmaster/` (`SKILL.md`, `manifest.json`, `module-registry.json`, `schemas/clip-plan.schema.json`, 14 файлов `references/`). Все **17/17 SHA-256 хэшей** в `manifest.json` верифицированы непосредственно внутри ZIP.
- **Зависимости и фронтенд:** `requirements.txt` содержит `mcp==2.3.0`, `jsonschema>=4.18,<5`, `fastapi`, `uvicorn`, `faster-whisper`, `opencv-python`, `mediapipe`, `rapidocr-onnxruntime`, `scenedetect`, `pillow`, `httpx`, `pywebview`. Собранный бандл `frontend/dist/` содержит UI `1.3.0-rc.1` и маршрут `/api/native/clipmaster/auto`.

---

## 5. Изолированный запуск Portable и запуск ClipMaster из обычного UI (без MCP)

Выполнена распаковка `dist/VANTA-Clips-Portable-win64.zip` во временный каталог `%TEMP%\vanta-rc1-portable-iso-*` без задания `VANTA_DATA_DIR` и `VANTA_MCP_CLIENT_TOKEN`:

- **Изолированный запуск `VANTA-Clips.exe --headless --port 19731`:**
  - Автоматически создано локальное `.venv` (с `mcp==2.3.0`, `jsonschema`, `faster-whisper`, `mediapipe` и др.) и локальный каталог `vanta_data/` рядом с EXE (благодаря `portable.flag`). Сервер готов за `159.6с`.
  - `GET /api/health` → `{"ok": true, "app": "VANTA Clips", "version": "1.3.0-rc.1"}`.
  - `GET /_window/{ticket}` (штатный механизм авторизации десктопного браузера без MCP) успешно выдал HTML-интерфейс и сессионную cookie.
  - Установленная версия `1.2.0` (`C:\Users\Рахим\AppData\Local\VANTA Clips`, PE `1.2.0.0`) не затронута.
- **Запуск ClipMaster из обычного UI без MCP (`mcp_enabled=False`):**
  - В интерфейсе `ImportQueue.tsx` (переключатель `✦ ClipMaster 1.3` + кнопка `Запустить ClipMaster`) и `AnalyzerMoments.tsx` (`runClipMasterOnProject`) вызывается `POST /api/native/clipmaster/auto`.
  - Проверка через обычную UI-сессию: `POST /api/native/clipmaster/read` → `HTTP 200`, затем `POST /api/native/clipmaster/auto` на тестовом локальном MP4 → задача `3a8a2c78e607` (`kind=clipmaster_auto`) прошла все стадии (`ingest` → `transcribe` → `local_discovery` → `ranking`) за `23.1с` (`api_calls=0`, `errors=[]`, `status=completed`, `stage=done`, `progress=1.0`, честный `no_candidates` на синтетическом тоне 440 Гц).

---

## 6. Проверка сохранности пользовательской библиотеки и совместимости настроек (на копии данных 1.2.0)

Тест выполнен на WAL-безопасной копии `C:\Users\Рахим\AppData\Local\VANTA Clips\data` в изолированном временном каталоге; рабочие данные 1.2.0 не изменялись.

- **SQLite целостность:** `PRAGMA integrity_check = ok` до и после запуска `1.3.0-rc.1` с `Gateway`.
- **Библиотека:** сохранены все **7/7 проектов** (включая legacy `vod_2953980180_full`) и **8/8 клипов** (точное совпадение ID и названий).
- **Миграция таблиц:** автоматически созданы таблицы `clipmaster_edits` и `clipmaster_runs` без затрагивания существующих таблиц.
- **Настройки, профиль, шаблоны и секреты:** все ключи `settings.json` сохранены (`settings_preserved=True`), `user_templates.json` (`6` шаблонов) и `streamer_profile.json` загружены, DPAPI-хранилища (`secrets.dpapi`, `client_tokens.dpapi`) не изменены (SHA-256 100% совпадает до и после).
- **HTTP API 1.3.0-rc.1:** `/api/health`, `/api/projects`, `/api/settings`, `/api/native/clipmaster/read` вернули `HTTP 200`.

---

## 7. Автоматические тесты

- `python -m pytest -q tests/test_clipmaster.py tests/test_native_mcp.py -k "clipmaster or a02 or a03 or a04 or section6 or a13 or a14 or a15 or separate_client or all_78"`: **16 passed, 6 deselected** (включая новый регрессионный тест пословных субтитров ClipMaster).
- `tsc -p frontend/tsconfig.json --noEmit`: **0 ошибок**.

---

## 8. Абсолютные пути к артефактам 1.3.0-rc.1

- **Вертикальные демонстрационные MP4 (9:16, перерендерены):**
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\B_130_clip1_9x16.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\B_130_clip2_9x16.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\B_130_clip3_9x16.mp4`
- **Дополнительные форматы 1.3.0-rc.1 (16:9, 1:1) и базовые 1.2.0 (A):**
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\B_130_clip1_16x9.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\B_130_clip1_1x1.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\A_120_clip1_9x16.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\A_120_clip2_9x16.mp4`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\demo_clips_1.3.0_rc1\A_120_clip3_9x16.mp4`
- **Установщик Setup и Portable:**
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\VANTA-Clips-Setup.exe`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\VANTA-Clips-Portable-win64.zip`
  - `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips\dist\VANTA-Clips-Portable-win64\VANTA-Clips.exe`

---

## 9. Оставшиеся непроверенные сценарии (честный список ограничений RC.1)

1. **Полная матрица слепой оценки из `acceptance.md` (12+ эпизодов, 4 игры, 6 с вебкамерой / 6 без):** в рамках стабилизации RC.1 сравнение выполнено на 3 реальных вертикальных клипах + 16:9 + 1:1 из одного длинного Twitch VOD (без вебкамеры, Minecraft + CS2). Стримы с живой вебкамерой (`top_cam`, `circle_cam` + MediaPipe liveness в реальном VOD) и ещё 2 игры не прогонялись.
2. **Живой облачный прогон Gemini Free / OpenRouter `:free` под реальной квотой 429/503:** проверено на моках и контрактных тестах (`test_clipmaster.py`); живой многовызовный прогон с реальными API-ключами требует явного разрешения пользователя и действующего ключа.
3. **Интерактивный GUI-прогон установщика `VANTA-Clips-Setup.exe` поверх рабочей установки `1.2.0`:** не выполнялся по прямому ограничению (не устанавливать поверх 1.2.0 без подтверждения пользователя). Совместимость данных проверена на изолированной копии, а содержимое и целостность payload Setup.exe проверены программно.
4. **Двойная живая STDIO-сессия MCP (`Antigravity` + `Codex`) одновременно на `1.3.0-rc.1` с отзывом токена и перезапуском процессов:** базовые контракты и ACL проверены в `tests/test_clipmaster.py` и `tests/test_native_mcp.py`, но живое переключение глобальных MCP-конфигов намеренно не выполнялось до подтверждения установки.
5. **VFR-источники и оценка звука по LUFS/True Peak + ручной просмотр пользователем:** технический `volumedetect` и `sync_score` пройдены; субъективная оценка юмора, сарказма, темпа и звука остаётся за пользователем при просмотре MP4.
