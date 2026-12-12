# VANTA Clips 1.4.0 RC.2 — Отчёт о причинах дефектов, исправлениях и приёмке

- **Дата:** 13 декабря 2026
- **Ветка:** `dev/vanta-1.4.0-performance` (базовый коммит `f017d73`)
- **Изоляция:** Установленная версия в `C:\Users\Рахим\AppData\Local\VANTA Clips` и все пользовательские данные не изменялись (обновление установленной версии выполняется только после отдельного подтверждения пользователя). Реальные облачные запросы Gemini API не выполнялись.

---

## 1. Первопричины критических дефектов (P0) и их устранение

### P0 #1 — Smart Streaming на реальном Twitch VOD `2956811688`
- **Воспроизведённая ошибка:** остановка на 1% через ~5 с с сообщением `«Вариант HLS не поддерживается. Используйте полную загрузку при наличии доступа»`.
- **Точная первопричина:**
  1. Twitch VOD `https://www.twitch.tv/videos/2956811688` («Я ТОП 1 ДПСНИК РОССИЯ ОНЛАЙН», длительность `10303.05 с`, `1031` сегмент, включая `72` muted-сегмента `*-muted.mp4`) отдаёт **HLS v6 с фрагментированным MP4 (fMP4 / CMAF)** и тегом `#EXT-X-MAP:URI="init-0.mp4"`.
  2. Парсер `vanta_backend/ingest/stream.py` жёстко отклонял любой плейлист с `#EXT-X-MAP:`.
  3. Rust Stream Worker (`hybrid/src/main.rs`) и Python-загрузчик сохраняли сегменты строго как `{i}.ts`, локальный `input.m3u8` строился только как `#EXT-X-VERSION:3` без `#EXT-X-MAP`, а FFmpeg вызывался с `-bsf:a aac_adtstoasc` (применимым только к MPEG-TS, но не к fMP4).
- **Исправления (`vanta_backend/ingest/stream.py`, `hybrid/src/main.rs`, `frontend/src/components/ImportQueue.tsx`):**
  - Добавлена полноценная поддержка `#EXT-X-MAP` и fMP4-сегментов (включая смену init-сегментов на `#EXT-X-DISCONTINUITY` и muted-сегменты `*-muted.mp4`) с сохранением строгой проверки домена `checked()` (только HTTPS 443, `.ttvnw.net`/`.twitch.tv`/`.cloudfront.net`/`.twitchcdn.net`).
  - Добавлена поддержка раздельных видео- и аудиодорожек HLS (`video_only` + `audio_only`) в `discover()`, `connect()` и `materialize()`.
  - Расширен протокол `vanta-stream-worker.exe` (обратно-совместимое поле `names` со строгой валидацией `^[a-zA-Z0-9_]+\.(ts|mp4|m4s)$`) и резервный Python-загрузчик `download_python`.
  - Локальный `input.m3u8` формируется в `#EXT-X-VERSION:6` с `#EXT-X-MAP:URI="init_0.mp4"`, `-bsf:a aac_adtstoasc` применяется только для MPEG-TS.
  - Для действительно неподдерживаемых вариантов (`EXT-X-KEY` / DRM, `EXT-X-BYTERANGE`, `EXT-X-GAP`, `EXT-X-PART`, `EXT-X-SKIP`) возвращается конкретная причина, а в `ImportQueue.tsx` добавлена кнопка **«Скачать полностью (Full Download)»** в один клик.
- **Проверка на реальном VOD `2956811688`:**
  - `Stream.connect()`: **5.09 с**, длительность `10303.05 с`, `1031` сегмент (`86` окон по 120 с), полный VOD не скачивается.
  - Rust Worker (`360p` fMP4): **4.12 с**, `640×360` 30fps `h264/aac`, длительность `20.032 с`.
  - Python fallback (`17.mp4 → 18-muted.mp4 → 19-muted.mp4`): **3.96 с**, длительность `30.005 с`.
  - Rust Worker (`1080p60` через `selected()`): **8.88 с**, `1920×1080` 60fps `h264/aac`, длительность `30.037 с`.
  - Очистка кэша после `materialize()`: `0` остаточных файлов.

### P0 #2 — Неработающий визуальный редактор и предпросмотр
- **Точная первопричина:**
  1. `MultiTrackStudio.tsx` вообще не передавал `state.banners`, `state.stickers`, `state.subtitle_preset`, `state.layout` и `state.split_ratio` в `OverlayCanvas.tsx` — поэтому баннер попадал в список активных элементов, но не отображался на видео, а смена стиля субтитров и макета никак не меняла предпросмотр.
  2. `OverlayCanvas.tsx` рисовал жёстко заданную белую подпись вместо реальных стилей из каталога (`preview_css`) и загружал уже отрендеренный MP4 (с вшитым старым оформлением) вместо чистого исходного фрагмента.
  3. На бэкенде (`vanta_backend/native/editing.py`, `vanta_backend/api/server.py`) `merge_studio_edits()` и ветка `native_version` в `render_clip_ep()` отбрасывали `overlays`, `custom_subtitles`, `cut_ranges`, `remove_silence`, а `guard()` в `renderer.py` требовал `2.5 GiB` свободной RAM даже для лёгкого NVENC-рендера одиночного клипа.
  4. Превью видео не было закреплено (`sticky`), отсутствовали отдельная кнопка сохранения плана, индикатор несохранённых изменений, единая панель слоёв и кнопка сброса; в релизной сборке отображалась строка `VANTA Visual Studio 1.4.0-dev`.
- **Исправления (`OverlayCanvas.tsx`, `MultiTrackStudio.tsx`, `VisualStudioLibrary.tsx`, `BrandingStudio.tsx`, `playback.py`, `editing.py`, `server.py`, `renderer.py`):**
  - Реализован полноценный WYSIWYG-предпросмотр в реальном времени поверх чистого исходного фрагмента (`/api/native/project/{pid}/source` с HTTP Range и проверкой `media.inside`): все 9 макетов, 12+ стилей субтитров (с реальными словами транскрипта), 24 баннера (точные Pillow PNG), стикеры Motion Studio, произвольный текст, PNG-логотипы, перетаскивание мышью, привязка к центру и безопасным зонам, масштабирование, прозрачность, порядок слоёв и временные границы.
  - Реализовано переключение **«Живой предпросмотр» / «Готовый MP4»** и понятное уведомление, если исходник удалён после завершения проекта.
  - Закреплена колонка предпросмотра (`position: sticky`), добавлены панель слоёв, инспектор выбранного баннера/стикера/слоя, отмена/повтор, сброс оформления, отдельная кнопка **«💾 Сохранить»**, индикатор несохранённых изменений и кнопка **«▶ Применить и отрендерить MP4»**.
  - Исправлена версия в UI: `VANTA Visual Studio 1.4.0-rc.2` и `1.4.0-rc.2 · Obsidian` (0 упоминаний `1.4.0-dev`).

---

## 2. Автоматический Twitch-баннер, ClipMaster и совместимость старых проектов

- **Автоматический Twitch-баннер (`clipmaster_pipeline.py`, `api/clipmaster.py`, `config.py`, `ImportQueue.tsx`, `SettingsHardware.tsx`):**
  - Включён по умолчанию (`enable_brand=True`, настройка `auto_twitch_banner=True` «Автоматически добавлять Twitch-баннер в новые нарезки»).
  - Берёт сохранённый ник из профиля стримера (`diinjka`), добавляет явный редактируемый слой баннера (без дубликатов, `rotate_banners=False`) с безопасным позиционированием для `9:16`, `16:9` и `1:1` и плавной анимацией `ease_out_slide`.
  - Улучшено автооформление ClipMaster: подбор стиля субтитров, масштаба, переходов, динамического зума и сдержанных стикеров по категории момента без визуального перегруза.
- **Безопасный импорт 7 старых проектов (`vanta_backend/core/library.py`, `vanta_backend/api/library.py`, `Projects.tsx`):**
  - Добавлены `scan_legacy_external` (`GET /api/native/library/legacy`) и `import_legacy_external` (`POST /api/native/library/legacy/import`) с копированием в основную библиотеку, проверкой SHA-256 до и после копирования и транзакционным обновлением SQLite (`BEGIN IMMEDIATE ... COMMIT`) без ослабления `media.inside()` и без удаления оригиналов.
  - Проверка на изолированной копии `AppData\Local\VANTA Clips\data\vanta.db` подтвердила обнаружение всех **7** старых проектов из `vanta_data` (`missing=0`).

---

## 3. Результаты тестирования и реальной проверки UI

- **Автотесты (`pytest`):**
  - `tests/test_rc2_fixes.py`: **4/4 PASSED** (fMP4 `EXT-X-MAP`, specific HLS errors, local fMP4 playlist, SHA-256 legacy import).
  - `tests/test_clipmaster.py`, `tests/test_performance_140.py`, `tests/test_native_mcp.py`: **34/34 PASSED**.
  - `frontend`: `tsc --noEmit && vite build` — **0 ошибок**.
  - `hybrid` (Rust): `cargo build --release` — **0 предупреждений**.
- **Реальный UI-тест редактора + видеозапись (`1920×1080`, Playwright Chromium на живом worker 1.4.0-rc.2):**
  - Пройдены все 8 шагов: смена стиля субтитров (`Active Pill Yellow`) → добавление Twitch-баннера (`diinjka`) → перетаскивание мышью → добавление стикера (`Twitch 3D Spin`) → смена макета → сохранение → повторное открытие (все элементы сохранились) → финальный рендер NVENC `h264_nvenc`.
  - Визуально подтверждено точное совпадение живого предпросмотра (`08_reopened_persisted.png`) и кадра экспортированного MP4 (`10_exported_mp4_frame_2_5s.png`).
  - Видеозапись работы редактора: `dist\1.4.0-rc.2\editor_demo_rc2.mp4` (`5,247,532` Б, SHA-256 `D8BBEFA5382B063EA9A8EC21C8FB753247C2692C0D1223476A94A9DC8F2A5472`).

- **3 демонстрационных клипа в разных форматах с авто-баннером Twitch (`@diinjka`) в `dist\demo_clips_1.4.0_rc2\`:**

| Клип | Формат | Макет | Субтитры | Twitch-баннер | Кодировщик | Размер | Visual QC 2.1 |
|---|---|---|---|---|---|---:|---:|
| `VANTA_140_rc2_clip1_9x16.mp4` | `9:16` | `blur_backdrop` | `active_word_pill` | `twitch_purple_white (@diinjka)` | `h264_nvenc` | `19.46 MB` | **`98/100` (OK)** |
| `VANTA_140_rc2_clip2_16x9.mp4` | `16:9` | `fit_16_9` | `viral_white_yellow` | `twitch_black_white (@diinjka)` | `h264_nvenc` | `23.19 MB` | **`99/100` (OK)** |
| `VANTA_140_rc2_clip3_1x1.mp4` | `1:1` | `fit_16_9` | `pill_viral_yellow` | `twitch_purple_white (@diinjka)` | `h264_nvenc` | `10.28 MB` | **`99/100` (OK)** |

---

## 4. Артефакты сборки 1.4.0 RC.2 и SHA-256

- **Windows Setup:** `dist\1.4.0-rc.2\VANTA-Clips-Setup.exe` (`2,054,656` Б)
  - SHA-256: `5F60F5034898EC5F8880A9C2CDD0E261C3CBD36AFBCA265E5B6BF27BADCDF3E4`
- **Portable ZIP (включая `bin\vanta-stream-worker.exe`):** `dist\1.4.0-rc.2\VANTA-Clips-Portable-win64.zip` (`2,010,606` Б)
  - SHA-256: `720583B555D2701F2A7728BDE032BA10101E688210417852E43233540FF08DC1`
- **Видео работы редактора:** `dist\1.4.0-rc.2\editor_demo_rc2.mp4` (`5,247,532` Б)
  - SHA-256: `D8BBEFA5382B063EA9A8EC21C8FB753247C2692C0D1223476A94A9DC8F2A5472`
