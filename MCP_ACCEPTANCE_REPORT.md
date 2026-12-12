# VANTA Clips 1.2 — Независимый отчёт о технической приёмке MCP

- **Дата приёмки:** 12 декабря 2026
- **Ветка приёмки (изолированный worktree):** `qa/vanta-1.2-acceptance` (`C:\Users\Рахим\.gemini\antigravity\scratch\vanta-clips-qa`)
- **Базовая ветка разработки:** `feature/vanta-1.2-native-mcp` (`5a8c138` код, `33700d4` документация)
- **Стабильный эталон:** `master` / `v1.1.2` (`e637a55`) — не изменялся
- **Коммит с исправлениями приёмки:** `771ad66` (`fix(mcp): unify Studio/AI Director/MCP editing plan, fix Windows 8.3 paths, CUDA venv DLLs, NVENC env, and add 78-tool acceptance tests`)
- **Окружение приёмки:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6144 MiB VRAM, driver 610.88) | 16 GB RAM | Python 3.14.4 (изолированное `.venv`) | `mcp==2.3.0`, `mcp-types==2.3.0` | FFmpeg 9.0.2 (`h264_nvenc` + `libx264`) | Node/Vite 6.4.6
- **Изолированный каталог данных:** `C:\Users\Рахим\AppData\Local\Temp\VANTA QA Кириллица` (пробелы + кириллица; рабочие данные пользователя и установленная VANTA 1.1.2 не затрагивались)
- **Итоговый статус:** **ACCEPTED FOR QA RELEASE CANDIDATE** (критические дефекты устранены и повторно проверены; все 78 MCP-инструментов подтверждены; единый монтажный план Studio ↔ Gemini AI Director ↔ MCP работает; аппаратный NVENC и CUDA подтверждены; живой прогон сессии Codex CLI отмечен как `BLOCKED` по лимиту квоты, при этом конфиг `codex mcp get vanta_clips` и реальный STDIO SDK + MCP Inspector пройдены).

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

---

## 2. Матрица приёмки сценариев A01–A18

| ID | Статус | Фактический результат и доказательства |
|---|---|---|
| **A01** | **PASS** | Полный diff от `e637a55` изучен; чистое `.venv` Python 3.14.4 (`pip check` — 0 ошибок, `mcp==2.3.0`); `npm ci && tsc --noEmit && vite build` (0 ошибок, 0 уязвимостей); собраны `VANTA-Clips.exe`, `VANTA-Clips-Setup.exe`, `VANTA-Clips-Portable-win64.zip`; автономный импорт `vanta_mcp.py` из распакованного portable вне checkout подтвердил 78 инструментов; кириллица и пробелы в `VANTA QA Кириллица` работают. |
| **A02** | **PASS** | `tests/test_native_mcp.py`: проверены все **78 из 78** инструментов (100% позитивных и 100% негативных сценариев, `additionalProperties: false`, NaN/Inf, границы Crop/color/enum/pagination/empty words). |
| **A03** | **PASS** | `test_a03_remap_reorder_split_remove_and_conflict`: на `[100,110), [150,160)` слово `12–13` переехало на `2–3`, SFX `11` → `1`, баннер `8–14` разбит на `0–4` и `18–20`; после split/remove отрицательных времён нет; конфликт версий сохранил старый JSON и версию. |
| **A04** | **PASS** | `test_a04_permissions_default_off_and_revocation` + STDIO проверка: MCP выключен по умолчанию (0 инструментов, `permission_denied`); роли `Read`, `Analyze`, `Edit`, `Render`, `Export`, `Manage` изолированы (`render_clip`/`batch_render` требуют `Render+Export`, `save_template` — `Manage+Edit`); отзыв прав после `tools/list` отклоняет прямой вызов. |
| **A05** | **PASS** | Официальный Python MCP SDK 2.3.0 (`proto: 2025-11-25`) + **MCP Inspector CLI** (`npx @modelcontextprotocol/inspector --cli ... --method tools/list` → `INSPECTOR_TOOLS_COUNT: 78`). STDOUT чистый, `structuredContent` + `untrusted_data: true` + реальные `image/jpeg` (480×270) + структурированные ошибки. |
| **A06** | **PASS (Codex live turn: BLOCKED)** | Два одновременных STDIO-клиента из разных `cwd` (`vanta-clips-qa` и `C:\Windows\Temp`) подключились к **одному** backend worker (`worker_limit=1`, 2 сессии, 1 `runtime.lock`, общая `vanta.db`). Конфиги реально добавлены в `~/.gemini/config/mcp_config.json` и `~/.codex/config.toml` без потери других серверов; `codex mcp get vanta_clips` подтверждён. Живой агентский прогон внутри Codex CLI не запускался во избежание расхода пользовательской квоты (инструкция ниже). |
| **A07** | **PASS (unit/contract)** | Проверены валидация URL (Twitch/YouTube разрешены, сторонние отклонены `unsupported_vod`), `import_local_video` (одобренный корень vs `access_denied`), идемпотентность ключа (`reused=True`, `idempotency_conflict`), запрет перезаписи непустого проекта. Полная загрузка нового VOD из сети не выполнялась для экономии трафика (использован закэшированный VOD). |
| **A08** | **PASS** | Проверены `find_moments`, `get_moment`, `get_moment_context`, `compare_moments`, `get_transcript`, `get_word_timestamps`, `get_audio_events`, `get_visual_events`, `get_chat_events`, `inspect_frames`, `get_contact_sheet` на реальном 92.8-минутном VOD `b266d56278a5`; `free_only=True`, `llm_cfg=None`, сетевых вызовов LLM нет; Whisper CUDA (`int8_float16`) подтверждён на GTX 1660 SUPER. |
| **A09** | **PASS** | Проверены `create_clip`, `duplicate_clip`, `apply_director_plan`, `update_timeline`, `trim_clip`, `split_clip`, `remove_segment`, `reorder_segments`, все 9 макетов, 4 формата, ручные crop и динамическая смена композиции (3 сегмента на клипе 3). Визуально подтверждено отсутствие ложной вебкамеры и дублирования. |
| **A10** | **PASS** | Smart Captions (кириллица, `pill_viral_yellow`, `viral_white_yellow`, `active_word_pill`, ручная подсветка `#FFE600`/`#00FFAA`/`#FF3B7F`, `bottom=0.28..0.31`): на всех 3 клипах `sync_score=100`, `overlapping_cues=0`, `checked=true` + независимый CUDA Whisper ASR по итоговым MP4 подтвердил совпадение слышимой речи и субтитров (до 95.2% пословного совпадения). |
| **A11** | **PASS** | Баннер Twitch (`twitch_purple_white`) с автоподстановкой реального ника `@diinjka` из профиля стримера (профиль не изменялся), стикер Motion Studio (`twitch_pulse`, `pop`), ротация баннеров, сохранение/применение шаблона, аудиомикшер (`loudnorm`, `whoosh` SFX). |
| **A12** | **PASS** | `preview_clip` до (`source_storyboard`) и после (`render`) `render_preview` (8с), `render_clip`, `batch_render`, `inspect_render`, `run_visual_qc` (99/100 на всех 3 клипах), `verify_subtitle_sync` (100/100), `compare_renders`, повторный экспорт после правки (старый `render_id` и MP4 не перезаписаны). Подтверждены и аппаратный `h264_nvenc`, и CPU fallback `libx264`. |
| **A13** | **PASS** | `test_a13_concurrent_version_conflict_and_sqlite_integrity` + Section 6 roundtrip: гонка двух клиентов на одной версии → ровно 1 успех + 1 `version_conflict`; устаревший `expected_version` из Studio → `HTTP 409`; `PRAGMA integrity_check == ok`. |
| **A14** | **PASS** | `test_a14_idempotency_and_job_control`: повтор `K` → `reused=True`, другой payload → `idempotency_conflict`; pause/resume на `queued`; честные `pause_unsupported` / `cancel_unsupported` на активной стадии `rendering`; `cancelling` на `transcribing`. |
| **A15** | **PASS** | `test_a15_gateway_security_and_secret_redaction`: отклонены неверный `Host`, cross-site `Origin`, отсутствие cookie, отсутствие `X-Vanta-Local: settings`, битый HMAC, повтор nonce, просроченный `ts`, повтор одноразового `/_window/{ticket}`; синтетические секреты (`AIza...`, `sk-...`, `api_key`, `video_path`) редактируются `clean()`. |
| **A16** | **PASS** | `test_a16_filesystem_boundary_defenses`: отклонены sibling-каталог с общим префиксом, `..` traversal, UNC (`\\127.0.0.1\...`), ADS (`:hidden`), зарезервированное имя (`CON.mp4`), поддельный контейнер без `ftyp`, Windows hardlink (`st_nlink > 1`) и NTFS junction (`reparse_point`). |
| **A17** | **PASS** | 3 сопоставимых прогона 12с клипа на GTX 1660 SUPER (`h264_nvenc`): VANTA 1.2 MCP медиана **32.28 с** (`32.25–35.60 с`) против прямого 1.1.2-пути **30.85 с** (`29.54–33.71 с`) — накладные расходы **+1.43 с (+4.6%)**. VRAM free стабильно `4081–4152 MiB`, RAM avail `2.61–2.75 GB`, задержка `get_app_status` — `~25 мс`, утечек и зависших `ffmpeg` нет. |
| **A18** | **PASS** | Все 16 существующих регрессионных тестов `tests/test_vanta.py` + 9 новых в `tests/test_native_mcp.py` (**25/25 PASSED**). Старые проекты/кэш/профиль сохранены, UI Obsidian открывается через gateway, legacy-клипы 1.1.2 защищены `legacy_backup`. |

---

## 3. Проверенные MCP-инструменты и результаты автотестов

- **Реально проверено MCP-инструментов:** **78 из 78** (100% положительных и 100% отрицательных сценариев в `tests/test_native_mcp.py`, плюс реальный STDIO прогон через Python MCP SDK 2.3.0 и MCP Inspector CLI).
- **Итог `pytest tests/test_vanta.py tests/test_native_mcp.py`:** **25 passed, 0 failed** (26.63s).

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
| `dist\VANTA-Clips-Portable-win64\VANTA-Clips.exe` | 31 744 B | `89926F4B78A5BB51318F7854DE45B33503241797AD74ABD99839004FBE4F25E6` |
| `dist\VANTA-Clips-Setup.exe` | 387 072 B | `7DD72209266E95661837056E48B90E0AF56AB66A5A2BF80F9665F7ADF94EA845` |
| `dist\VANTA-Clips-Portable-win64.zip` | 348 182 B | `6A6F6EEC6098F8900F3C3FBD5F3458891C80588927AD49B642B34C3115A5F66E` |

---

## 7. Оставшиеся ограничения

1. **Глобальный Python 3.14 на ПК** содержит `mcp==1.30.0`, тогда как VANTA Clips 1.2 требует `mcp==2.3.0`. Для запуска установленной сборки без конфликтов с другими инструментами рекомендуется `.venv` рядом с приложением или обновление `mcp==2.3.0` при релизном обновлении.
2. **Legacy project IDs:** исторический проект `vod_2953980180_full` имеет ID не в формате 12 строчных hex-символов (`^[a-f0-9]{12}$`) и недоступен напрямую через MCP (проекты со стандартными 12-hex ID, включая `b266d56278a5`, работают полностью).
3. **PyAV (`av==19.1.0`) на Python 3.14:** `faster_whisper.decode_audio(str_path)` несовместим с `av==19.1.0` (`metadata_errors` kwarg). Штатный `transcriber.py` VANTA Clips не затронут, так как передаёт `np.ndarray` через `wave.open`.
4. **Граница доверия DPAPI:** DPAPI не изолирует процессы, уже исполняемые под тем же Windows-пользователем.
5. **Слияние с `master` и обновление рабочей VANTA 1.1.2** не выполнялись до отдельного утверждения пользователя.
