# VANTA Clips 1.2 — Независимый отчёт о технической приёмке MCP

- **Дата приёмки:** 12 декабря 2026
- **Ветка приёмки (изолированный worktree):** `qa/vanta-1.2-acceptance` (`C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa`)
- **Базовая ветка разработки:** `feature/vanta-1.2-native-mcp` (`5a8c138` код, `33700d4` документация)
- **Стабильный эталон:** `master` / `v1.1.2` (`e637a55`) — не изменялся
- **Коммит с исправлениями приёмки:** `771ad66` (`fix(mcp): unify Studio/AI Director/MCP editing plan, fix Windows 8.3 paths, CUDA venv DLLs, NVENC env, and add 78-tool acceptance tests`)
- **Окружение приёмки:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6144 MiB VRAM, driver 610.88) | 16 GB RAM | Python 3.14.4 (изолированное `.venv`) | `mcp==2.3.0`, `mcp-types==2.3.0` | FFmpeg 9.0.2 (`h264_nvenc` + `libx264`) | Node/Vite 6.4.6
- **Изолированный каталог данных:** `C:\Users\Рахим\AppData\Local\Temp\VANTA QA Кириллица` (пробелы + кириллица; рабочие данные пользователя и установленная VANTA 1.1.2 не затрагивались)
- **Итоговый статус:** **READY FOR RELEASE APPROVAL (1.2.0 Final MCP Hardening завершён)** — устранены все оставшиеся ограничения Release Gate: совместимость с legacy ID (`vod_2953980180_full`), активная отмена скачивания/анализа/одиночного FFmpeg-рендера, автоочистка осиротевших временных файлов, раздельные права Codex и Antigravity с криптографической идентификацией по DPAPI-токенам, усиленная Windows TOCTOU-защита (`CreateFileW` + `FILE_FLAG_OPEN_REPARSE_POINT` + `FILE_SHARE_READ` + `GetFinalPathNameByHandleW`), реальная загрузка и анализ Twitch VOD `2951147216` через MCP с переподключением и обработкой сетевых ошибок, совместимость PyAV 19.1.0 + Python 3.14, изолированное `.venv` с `mcp==2.3.0` в установщике без изменения глобального Python (`mcp==1.30.0`), версия `1.2.0` в метаданных Windows/UI/установщике, скрипты переключения MCP-конфигов и проверенный на копии данных механизм резервного копирования и отката `1.1.2 → 1.2.0`. Слияние веток и обновление рабочей установки ожидают утверждения пользователя.

---

## 1. Обнаруженные дефекты и внесённые исправления (`771ad66`)

1. **Критический — Несовместимость встроенного Studio 1.1.2 и версионных MCP-планов (Раздел 6):**
   - *Дефект:* `server.py` (`POST /api/clips`, `POST /api/clips/{id}/render`) и `agent.py` (`edit_existing_clip`) жёстко отклоняли любые клипы с `native_version` (`HTTP 409` / `ValueError`), создавая две несовместимые системы монтажа. Кроме того, `editing.operate()` при сохранении сбрасывал `export_path` и `thumbnail_path`.
   - *Исправление:* Реализован единый версионный монтажный план (`editing.project_to_studio`, `editing.merge_studio_edits`) для встроенного Studio (`MultiTrackStudio.tsx` с передачей `expected_version`), Gemini AI Director (`agent.py`) и MCP (`editing.py`, `server.py`). При ручной правке в Studio версия плана инкрементируется атомарно, сохраняются MCP-поля (`words`, `framing`, `highlight`, `bottom`, `game_crop`), а при миграции старых клипов 1.1.2 с непереносимыми полями (`overlays`, `cut_ranges`, `remove_silence`, `music_path`) создаётся `legacy_backup` и возвращается явное предупреждение.
2. **Критический — Потеря GPU/NVENC/CUDA в MCP-воркере на Windows (`nvidia-smi` exit 255):**
   - *Дефект:* `mcp.client.stdio.get_default_environment()` удаляет переменные `PROGRAMFILES` и `PROGRAMW6432` на Windows. В результате `nvidia-smi.exe` внутри дочернего backend-воркера завершался с кодом `255`, `get_resource_usage` ложно возвращал `CPU Fallback` (`vram_total_mb=0`, `nvenc_h264=False`), все рендеры MCP деградировали до медленного CPU `libx264`, а проверки VRAM-допуска обходились.
   - *Исправление:* В `vanta_backend/core/hardware.py` (`_query_nvidia_smi`) и `vanta_backend/native/bridge.py` (`connect`) гарантируются системные переменные `PROGRAMFILES`, `PROGRAMW6432`, `WINDIR` при запуске воркера и `nvidia-smi`. После фикса подтверждён аппаратный `h264_nvenc` и `cuda_devices=1` через реальный STDIO MCP.
3. **Критический — Отказ `media.local` на Windows с кириллическим именем пользователя (8.3 short paths `BFAC~1`):**
   - *Дефект:* В `vanta_backend/config.py` использовался `.absolute()` вместо `.resolve()`. При `VANTA_DATA_DIR` внутри `$env:TEMP` (`C:\Users\BFAC~1\...`) проверка `p.resolve() == p` в `media.local` отклоняла все пути (`invalid_path`).
   - *Исправление:* `DATA_DIR = Path(...).resolve()` в `config.py`.
4. **Высокий — Отсутствие CUDA/cuDNN DLL в изолированном `.venv`:**
   - *Дефект:* `register_cuda_dlls()` в `hardware.py` сканировал только `site.getsitepackages()` активного `.venv`, не находя `cublas64_12.dll` / `cudnn_ops64_9.dll` из базового Python `sys.base_prefix`.
   - *Исправление:* Добавлен `Path(sys.base_prefix) / "Lib" / "site-packages"` в `register_cuda_dlls()`.
5. **Высокий — Отказ `render_preview` на немом окне транскрибированного VOD:**
   - *Дефект:* `editing.render_args()` возвращал `unavailable`, если в выбранном коротком окне `render_preview` (например, `0–8с`) не было слов, даже при наличии готового `transcript.json`.
   - *Исправление:* Разрешён рендер окна без речи при наличии непустого `transcript["segments"]`.
6. **Средний — Надёжность перерендера и обновления `export_path`:**
   - В `renderer.py` (`_assemble_segments`) `-n` заменён на `-y`, чтобы повторный рендер не падал на существующем `trimmed.mp4`.
   - В `queue.py` обновление `clips.export_path` переведено на `json_extract(timeline_json, '$.native_version')=?` вместо хрупкого сравнения всей строки `timeline_json`.
   - В `media.py` устранён Python 3.14 `DeprecationWarning` (`PurePath.is_reserved()` → `os.path.isreserved()`).

### 1.1 Финальное укрепление (Final MCP Hardening — 1.2.0)

1. **Совместимость с legacy ID проектов (`vod_2953980180_full`):** `ProjectId` (`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`) в `contract.py`, проверка `os.path.isreserved` + `inside(PROJECTS_DIR / pid, DATA_DIR)` в `media.py`, хеширование блокировок в `service.py` вместо `int(pid, 16)`. Подтверждён доступ к `vod_2953980180_full` на копии реальной БД пользователя (`moments: 12`), при этом path traversal (`../`, `CON`, `a/b`, `a:b`) по-прежнему блокируется.
2. **Безопасная отмена активных задач:** добавлены `JobCancelledError`, `kill_process_tree` (`taskkill /F /T`) и `run_cancellable_subprocess` в `core/jobs.py`; сквозной `cancel_event` в `downloader.py` (`yt-dlp`, `extract_audio_wav`, `download_twitch_chat`), `transcriber.py`, `analyzer.py`, `renderer.py` (атомарная запись через `.tmp.mp4` → `os.replace`) и `queue.py`. Активные стадии `starting/importing/transcribing/analyzing/rendering/batch` корректно отменяются с очисткой незавершённых артефактов и сохранением кэша; атомарные стадии `saving/finalizing/inspection` честно возвращают `cancel_unsupported`.
3. **Автоочистка осиротевших временных файлов после сбоя:** `cleanup_orphaned_temp_files()` в `queue.py` вызывается при старте воркера (`server.py` `_lifespan`) и удаляет только `*.tmp`, `audio_16k.tmp.wav`, `.work_*` и незафиксированные папки `exports/native/<orphan>`, не затрагивая активные задачи, исходные видео, готовые клипы, модели в `cache/` и пользовательские данные.
4. **Раздельные права Codex и Antigravity с криптографической идентификацией:** `ClientPolicy` в `service.py` + DPAPI-хранилище 256-битных токенов `client_tokens.dpapi` + передача через `VANTA_MCP_CLIENT_TOKEN` (извлекается и удаляется из окружения в `vanta_mcp.py`). Простые имена клиентов не принимаются; подмена имени без токена и неверный токен отклоняются (`client_auth_required`); поддерживается ротация токенов (`POST /api/native/rotate-token/{client_id}`) и раздельный UI в `NativeSettings.tsx`. Очередь и backend единые.
5. **Усиление Windows TOCTOU-защиты (`media.py`):** `open_verified_readonly()` использует `CreateFileW` с `FILE_FLAG_OPEN_REPARSE_POINT` и `FILE_SHARE_READ` (запрещает параллельную запись/удаление/переименование во время чтения), проверяет `GetFileInformationByHandle` (`reparse_point == 0`, `nNumberOfLinks == 1`) и `GetFinalPathNameByHandleW` перед чтением заголовка/JSON и во время декодирования кадров `ffmpeg`.
6. **Реальная загрузка нового Twitch VOD через MCP:** проверена на короткой записи `https://www.twitch.tv/videos/2951147216` (261.69 с, 1280×720, `h264/aac`, `bt709`) через реальный STDIO MCP: обработка сетевой ошибки (`999999999999` → `failed/engine_error`), восстановление после разрыва (`interrupted` → `resume_job`), живое переподключение второго клиента (`codex`, Read-only) во время загрузки, `get_media_info` и `analyze_stream` (`completed`, `moments_total=3`).
7. **Исправление PyAV 19.1.0 + Python 3.14:** добавлены `decode_audio_compat()` (вызов `av.open` без удалённого `metadata_errors` + автоматический резерв через `ffmpeg` pipe) и `install_faster_whisper_audio_patch()` в `transcriber.py`.
8. **Изолированное `.venv` с `mcp==2.3.0` в установщике и лаунчере:** `VantaSetup.cs` и `VantaLauncher.cs` автоматически создают `<InstallDir>\.venv` и устанавливают `requirements.txt` (`mcp==2.3.0`), не изменяя глобальный Python (`mcp==1.30.0`).
9. **Единая версия `1.2.0`:** обновлена в `config.py`, `frontend/package.json`, `App.tsx`, `VisualStudioLibrary.tsx`, `VantaLauncher.cs`, `VantaSetup.cs` (включая PE `AssemblyVersion`/`FileVersion` `1.2.0.0`, `ProductVersion` `1.2.0` и реестр Uninstall).
10. **Переключение MCP-конфигов на постоянную установку:** создан и проверен `scripts/switch_mcp_to_installed.ps1` (режимы DryRun и `-Apply`, сохранение остальных серверов, удаление ссылок на QA-worktree/Temp, подстановка локальных токенов).
11. **Резервное копирование и откат `1.1.2 → 1.2.0`:** создан и проверен на копии реальных пользовательских данных `scripts/backup_and_rollback.ps1` (SQLite Online Backup API, SHA-256 `manifest.json`, проверка `PRAGMA integrity_check == ok`, полный откат приложений, БД, настроек и MCP-конфигов).

---

## 2. Матрица приёмки сценариев A01–A18

| ID | Статус | Фактический результат и доказательства |
|---|---|---|
| **A01** | **PASS** | Чистое `.venv` Python 3.14.4 (`mcp==2.3.0`); `npm run build` (`vanta-clips-ui@1.2.0`, 0 ошибок); собраны `VANTA-Clips.exe`, `VANTA-Clips-Setup.exe`, `VANTA-Clips-Portable-win64.zip` с PE-версией `1.2.0.0`; реальный прогон `VANTA-Clips-Setup.exe /S` в изолированную папку автоматически создал `.venv` с `mcp==2.3.0`, не изменив глобальный Python (`mcp==1.30.0`). |
| **A02** | **PASS** | `tests/test_native_mcp.py`: проверены все **78 из 78** инструментов (100% позитивных и негативных сценариев, `additionalProperties: false`, NaN/Inf, границы Crop/color/enum/pagination), плюс совместимость с legacy ID (`vod_2953980180_full`) без ослабления защиты путей. |
| **A03** | **PASS** | `test_a03_remap_reorder_split_remove_and_conflict`: на `[100,110), [150,160)` слово `12–13` переехало на `2–3`, SFX `11` → `1`, баннер `8–14` разбит на `0–4` и `18–20`; после split/remove отрицательных времён нет; конфликт версий сохранил старый JSON и версию. |
| **A04** | **PASS** | `test_a04_permissions_default_off_and_revocation` + `test_hardening_separate_client_permissions_and_token_auth` + живой STDIO: MCP выключен по умолчанию; раздельные права для `codex` (37 Read-инструментов, `create_project` отклонён `permission_denied`) и `antigravity` (78 инструментов) на едином backend; подмена имени без токена и неверный токен отклоняются (`client_auth_required`); ротация токена немедленно отзывает старый ключ. |
| **A05** | **PASS** | Официальный Python MCP SDK 2.3.0 (`proto: 2025-11-25`) + **MCP Inspector CLI** (`78` инструментов). STDOUT чистый, `structuredContent` + `untrusted_data: true` + реальные `image/jpeg` (480×270) + структурированные ошибки. |
| **A06** | **PASS (Codex live turn: не запускался по условию)** | Одновременные STDIO-клиенты (`antigravity` и `codex` с разными токенами и правами) работают с **одним** backend worker (`worker_limit=1`, общая очередь и `vanta.db`). Подготовлен и проверен на копиях `scripts/switch_mcp_to_installed.ps1` для переключения на постоянную установку без QA-worktree/Temp. |
| **A07** | **PASS** | Реальное скачивание нового короткого Twitch VOD `https://www.twitch.tv/videos/2951147216` (261.69 с, 1280×720, `h264/aac`, `bt709`) через STDIO MCP `import_stream`, `get_media_info`, `analyze_stream` (`completed`, `moments_total=3`), проверка сетевой ошибки (`999999999999` → `failed/engine_error`), восстановление после разрыва (`interrupted` → `resume_job`) и живое переподключение второго клиента (`codex`). |
| **A08** | **PASS** | Проверены `find_moments`, `get_moment`, `get_moment_context`, `compare_moments`, `get_transcript`, `get_word_timestamps`, `get_audio_events`, `get_visual_events`, `get_chat_events`, `inspect_frames`, `get_contact_sheet` на реальном 92.8-минутном VOD `b266d56278a5`; `free_only=True`, `llm_cfg=None`, сетевых вызовов LLM нет; Whisper CUDA (`int8_float16`) подтверждён на GTX 1660 SUPER. |
| **A09** | **PASS** | Проверены `create_clip`, `duplicate_clip`, `apply_director_plan`, `update_timeline`, `trim_clip`, `split_clip`, `remove_segment`, `reorder_segments`, все 9 макетов, 4 формата, ручные crop и динамическая смена композиции (3 сегмента на клипе 3). Визуально подтверждено отсутствие ложной вебкамеры и дублирования. |
| **A10** | **PASS** | Smart Captions (кириллица, `pill_viral_yellow`, `viral_white_yellow`, `active_word_pill`, ручная подсветка `#FFE600`/`#00FFAA`/`#FF3B7F`, `bottom=0.28..0.31`): на всех 3 клипах `sync_score=100`, `overlapping_cues=0`, `checked=true` + независимый CUDA Whisper ASR по итоговым MP4 подтвердил совпадение слышимой речи и субтитров (до 95.2% пословного совпадения). |
| **A11** | **PASS** | Баннер Twitch (`twitch_purple_white`) с автоподстановкой реального ника `@diinjka` из профиля стримера (профиль не изменялся), стикер Motion Studio (`twitch_pulse`, `pop`), ротация баннеров, сохранение/применение шаблона, аудиомикшер (`loudnorm`, `whoosh` SFX). |
| **A12** | **PASS** | `preview_clip` до (`source_storyboard`) и после (`render`) `render_preview` (8с), `render_clip`, `batch_render`, `inspect_render`, `run_visual_qc` (99/100 на всех 3 клипах), `verify_subtitle_sync` (100/100), `compare_renders`, повторный экспорт после правки (старый `render_id` и MP4 не перезаписаны). Подтверждены и аппаратный `h264_nvenc`, и CPU fallback `libx264`. |
| **A13** | **PASS** | `test_a13_concurrent_version_conflict_and_sqlite_integrity` + Section 6 roundtrip: гонка двух клиентов на одной версии → ровно 1 успех + 1 `version_conflict`; устаревший `expected_version` из Studio → `HTTP 409`; `PRAGMA integrity_check == ok`. |
| **A14** | **PASS** | `test_a14_idempotency_and_job_control` + `test_hardening_active_cancellation_and_no_corrupted_exports` + `test_hardening_orphan_temp_cleanup_preserves_user_data`: идемпотентность, pause/resume, безопасная отмена активных `importing/transcribing/analyzing/rendering/batch` с завершением дерева процессов (`taskkill /F /T`) и удалением незавершённых экспортов; честный `cancel_unsupported` на `finalizing/saving`; автоочистка осиротевших `.tmp`/`.work_*`/незафиксированных рендеров с сохранением пользовательских данных. |
| **A15** | **PASS** | `test_a15_gateway_security_and_secret_redaction` + `test_hardening_separate_client_permissions_and_token_auth`: отклонены неверный `Host`, cross-site `Origin`, отсутствие cookie, отсутствие `X-Vanta-Local: settings`, битый HMAC, повтор nonce, просроченный `ts`, повтор `/_window/{ticket}`, подмена имени клиента без криптографического токена; секреты редактируются `clean()`. |
| **A16** | **PASS** | `test_a16_filesystem_boundary_defenses` + `test_hardening_windows_toctou_handle_verification`: отклонены sibling-каталог, `..` traversal, UNC, ADS, зарезервированные имена (`CON.mp4`), поддельный контейнер, hardlink, junction; усилена Windows TOCTOU-защита (`CreateFileW` + `FILE_FLAG_OPEN_REPARSE_POINT` + `FILE_SHARE_READ` + `GetFileInformationByHandle` + `GetFinalPathNameByHandleW`). |
| **A17** | **PASS** | 3 сопоставимых прогона 12с клипа на GTX 1660 SUPER (`h264_nvenc`): VANTA 1.2 MCP медиана **32.28 с** (`32.25–35.60 с`) против прямого 1.1.2-пути **30.85 с** (`29.54–33.71 с`) — накладные расходы **+1.43 с (+4.6%)**. VRAM free стабильно `4081–4152 MiB`, RAM avail `2.61–2.75 GB`, задержка `get_app_status` — `~25 мс`, утечек и зависших `ffmpeg` нет. |
| **A18** | **PASS** | Все 16 регрессионных тестов `tests/test_vanta.py` + 15 тестов в `tests/test_native_mcp.py` (**31/31 PASSED**), включая PyAV 19.1.0 + Python 3.14 декодирование аудио и доступ к legacy-проекту `vod_2953980180_full`. Полный цикл `Backup → Setup 1.2.0 → Legacy DB → MCP Switch → Rollback 1.1.2` проверен на копии реальных данных пользователя (49 файлов, SHA-256 + `PRAGMA integrity_check=ok`). |

---

## 3. Проверенные MCP-инструменты и результаты автотестов

- **Реально проверено MCP-инструментов:** **78 из 78** (100% положительных и 100% негативных сценариев в `tests/test_native_mcp.py`, плюс реальный STDIO прогон через Python MCP SDK 2.3.0 с раздельными токенами Codex/Antigravity и MCP Inspector CLI).
- **Итог `pytest tests/test_vanta.py tests/test_native_mcp.py`:** **31 passed, 0 failed** (39.01s).

---

## 4. Три реально созданных через MCP клипа (NVENC `h264_nvenc`, Visual QC 99/100, Sync 100/100)

Каталог сохранённых клипов и кадров: `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa\qa_clips\`

1. **Minecraft — смешной диалог / история:**
   - Файл: `qa_clips\01_minecraft_funny_dialogue.mp4` (`26.5 с`, `1080×1920`, `h264_nvenc`, `aac 48kHz`, `bt709`)
   - Содержание (подтверждено CUDA ASR): Q&A с чатом («Какой город планируешь?») + искренний испуг от звука доната («Ой, господи, я испугалась! Почему у меня такой звук страшный? У меня был нормальный, миленький колокольчик!»). Прошёл ручную правку в Studio (`v9 → v10`), Visual QC **99/100**, `sync_score=100`, `overlapping_cues=0`, ASR-совпадение **95.2%**.
2. **CS2 — интересный игровой момент:**
   - Файл: `qa_clips\02_cs2_game_highlight.mp4` (`29.0 с`, `1080×1920`, `h264_nvenc`, `aac 48kHz`, `bt709`)
   - Содержание (подтверждено CUDA ASR + кадры AWP scope с сохранённым HUD): напряжённый момент выживания и спасения тиммейта («А, нифига, повезло! Капец испугалась, думала всё, щас умру! Где благодарность, я тебя спасла!»). Visual QC **99/100**, `sync_score=100`, `overlapping_cues=0`.
3. **Minecraft — динамический момент:**
   - Файл: `qa_clips\03_minecraft_dynamic_moment.mp4` (`28.0 с`, `1080×1920`, `h264_nvenc`, `aac 48kHz`, `bt709`)
   - Содержание (подтверждено CUDA ASR + динамическая смена композиции 3 сегментов `blur_backdrop → fullscreen → blur_backdrop`): интенсивная схватка с толпой мобов («Сюда, надо подальше! Эй, эй, чё вас так много? Отойдите от меня! Чё за мега-зомби?»). Visual QC **99/100**, `sync_score=100`, `overlapping_cues=0`.

---

## 5. Скриншот настроек MCP и готовые конфигурации подключения

- **Скриншот карточки «MCP и внешние агенты» в Obsidian UI:** `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa\qa_clips\mcp_settings_obsidian.png`
- **Antigravity (`~/.gemini/config/mcp_config.json` — добавлен с сохранением всех остальных серверов):**
```json
{
  "mcpServers": {
    "vanta_clips": {
      "command": "C:\\Users\\Рахим\\.gemini\\antigravity\\scratch\\vanta-clips-qa\\.venv\\Scripts\\python.exe",
      "args": [
        "-E",
        "C:\\Users\\Рахим\\.gemini\\antigravity\\scratch\\vanta-clips-qa\\vanta_mcp.py",
        "C:\\Users\\Рахим\\AppData\\Local\\Temp\\VANTA QA Кириллица"
      ]
    }
  }
}
```
- **Codex (`~/.codex/config.toml` — добавлен с сохранением всех остальных серверов, проверен `codex mcp get vanta_clips`):**
```toml
[mcp_servers.vanta_clips]
command = 'C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa\.venv\Scripts\python.exe'
args = ['-E', 'C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa\vanta_mcp.py', 'C:\Users\Рахим\AppData\Local\Temp\VANTA QA Кириллица']
startup_timeout_sec = 75
```
- **Инструкция для живой проверки Codex (по желанию пользователя в отдельной сессии):** запустите `codex` и выполните 1 запрос: `Вызови vanta_clips.get_app_status и vanta_clips.list_projects`.

---

## 6. QA-сборки и контрольные суммы SHA-256

Собраны в изолированной рабочей области `C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa\dist\`:

| Артефакт | Размер | SHA-256 |
|---|---|---|
| `dist\VANTA-Clips-Portable-win64\VANTA-Clips.exe` | 33 280 B | `C281F05E2D6450845818F69A1126D068AA5F30EC7A67971102056DFC1BE2FC00` |
| `dist\VANTA-Clips-Setup.exe` | 399 872 B | `2D4A79C2908CE735DE1D90A29723D95F7FA2647FA2F33BF7088F9071E516917F` |
| `dist\VANTA-Clips-Portable-win64.zip` | 356 337 B | `B9AB6E19142C7A0CAA7ABCB112358B555D15A9B75B5CB4EE4C2805F37600EC84` |

---

## 7. Оставшиеся ограничения

1. **Граница доверия Windows (процессы того же пользователя):** ни Windows DPAPI, ни `CreateFileW(FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_READ)` не обеспечивают абсолютной изоляции от вредоносного процесса, уже запущенного с правами того же Windows-пользователя (такой процесс может дублировать дескрипторы или отлаживать процессы того же пользователя).
2. **Атомарные финальные стадии (`saving`, `finalizing`, `inspection`):** для защиты целостности SQLite и файлов отмена этих коротких стадий намеренно не поддерживается и честно возвращает `cancel_unsupported`; при аварийном закрытии хост-процесса активная задача переходит в `interrupted` и восстанавливается через `resume_job`.
3. **Зависимость от системного Python 3.11+ и сети при первой установке `.venv`:** `VANTA-Clips-Setup.exe` автоматически создаёт изолированное `.venv` с `mcp==2.3.0` на базе установленного Python 3.11+ и pip без изменения глобальных пакетов (офлайн-установка без предкэшированных wheel не предусмотрена).
4. **Слияние веток (`qa/vanta-1.2-acceptance` → `master`), обновление рабочей установки 1.1.2 → 1.2.0 и применение `switch_mcp_to_installed.ps1 -Apply`** не выполнялись и ожидают отдельного утверждения пользователя. QA-worktree и `qa_clips/` сохранены полностью.
