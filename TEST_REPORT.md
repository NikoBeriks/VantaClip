# VANTA Clips — Отчёт о тестировании (TEST_REPORT.md)

**Дата:** 2026-12-11
**Среда:** Windows 11 x64 | NVIDIA GeForce GTX 1660 SUPER (6 GB VRAM) | 16 GB RAM | Python 3.14.4 | FFmpeg 9.0.2 (`h264_nvenc`)

## 1. Модульные и интеграционные тесты (`pytest`)
Команда: `python -m pytest -v` (7 тестов в `tests/test_vanta.py`):
- `test_hardware_detection` — **PASSED** (определение CPU, RAM, CUDA, NVENC, выбор `medium`/`int8_float16`)
- `test_secrets_dpapi_and_redaction` — **PASSED** (шифрование ключей Windows DPAPI `CryptProtectData`, маскирование секретов в логах)
- `test_job_crash_recovery` — **PASSED** (перевод зависших задач `running` в `interrupted` при рестарте с сохранением `checkpoint`)
- `test_analyzer_russian_mc_and_cs2` — **PASSED** (анализ русской речи, юмора, эмоций, чата, Minecraft/CS2 и поиск по запросу)
- `test_local_mode_blocks_cloud_provider` — **PASSED** (блокировка облачных провайдеров в режиме `local`)
- `test_subtitles_and_sfx` — **PASSED** (генерация ASS с пословной подсветкой и процедурный WAV SFX-пак)
- `test_api_health_and_hardware` — **PASSED** (FastAPI `GET /api/health` и `GET /api/hardware`)

## 2. Реальный сквозной тест на записи Twitch (`https://www.twitch.tv/videos/2953980180`)
Скрипт: `tests/e2e_twitch_test.py` (сегмент `0–150s`, охватывающий главы Minecraft и Counter-Strike, общее время: `115.61s`):

- **Загрузка и чат (`ingest_source`):**
  - Заголовок: `'строю дом своим прислугам в одиночке. версия 26.3'`
  - Длительность сегмента: `150.066s`, автоопределение главы: `cs2`, чат Twitch GQL: `1461` байт.
- **Распознавание русской речи (`transcribe_audio_chunked`):**
  - Движок: `faster-whisper` (`model=small`, `device=cuda`, `int8_float16`), 24 сегмента с пословными таймкодами.
  - Пример распознавания: `SEG 7.0-13.4: Плохой микро либо вос-чейнджер, а ну да, я мальчика на самом деле, ты угадала уг`
- **Анализ моментов (`analyze_moments`):**
  - Найдено 3 топ-момента, лучший: `score=50.4`, `47.16–81.95s` (`['Живой диалог / хук', 'Minecraft событие', 'Всплеск чата']`).
- **Рендеринг MP4 (`render_clip` + `probe_media`):**
  - **9:16**: `encoder=h264_nvenc`, `face_found=True`, `1080x1920`, `30.0 fps`, `h264`, `aac`, `color_space=bt709`, `duration=15.167s` (удаление пауз + ASS-субтитры + SFX).
  - **16:9**: `encoder=h264_nvenc`, `face_found=True`, `1920x1080`, `30.0 fps`, `h264`, `aac`, `color_space=bt709`, `duration=15.167s`.
  - **1:1**: `encoder=h264_nvenc`, `face_found=True`, `1080x1080`, `30.0 fps`, `h264`, `aac`, `color_space=bt709`, `duration=15.167s`.
  - **Обложка (`generate_clip_thumbnail`):** создана (`213241` байт).
- **ИИ-агент (`VantaAgent.run`):**
  - Режим `local_deterministic`: автономно смонтировал и проверил клип в 9:16 (`Проверка A/V: OK`).
- **Потребление RAM и VRAM:**
  - До теста: `ram_avail=3.45 GB`, `vram_free=3879 MB`
  - После теста: `ram_avail=3.10 GB`, `vram_free=3991 MB` (память GPU корректно освобождена).

## 3. Найденные и исправленные ошибки в ходе тестирования
1. **`cublas64_12.dll` не находилась при запуске CUDA Whisper** — установлены `nvidia-cublas-cu12` и `nvidia-cudnn-cu12`, добавлена регистрация DLL-каталогов `register_cuda_dlls()` в `hardware.py` и автоматический fallback на CPU `int8` в `transcriber.py`.
2. **OpenCV `CascadeClassifier` не открывал путь с кириллическим именем пользователя (`Рахим`)** — добавлено преобразование путей через `GetShortPathNameW` (`_ascii_safe_path`) в `face_tracker.py`.
3. **FFmpeg `-22` (Invalid argument) в `crop` и `ass` фильтрах** — заменена несуществующая в FFmpeg функция `clamp(...)` на `clip(...)`, путь к `captions.ass` переведён на относительный в `cwd=work_dir`, а `colorspace` заменён на `setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709`.
