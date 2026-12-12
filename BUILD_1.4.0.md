# Изолированная сборка для Antigravity

Инструкция для будущей независимой приёмки на Windows 11 x64. Команды не выполнялись автором изменений. Использовать отдельный каталог исходников на нужном коммите и новое окружение. Рабочие установку, данные и глобальные настройки MCP не изменять.

## Зависимости

| Слой | Состав |
|---|---|
| Python | Рекомендуется x64 CPython 3.14 с Tk, venv и поддержкой Windows DPAPI, как в окружении RC.1. Точный список входных требований в requirements.txt. FastAPI, uvicorn, python-multipart, Pydantic, SQLite из стандартной библиотеки, psutil, requests, httpx, jsonschema, pywebview, pystray и mcp==2.3.0. |
| Анализ и видео | faster-whisper ≥ 1.2.1, транзитивный CTranslate2, явно указанный av ≥ 14, yt-dlp, OpenCV, NumPy, SciPy, Pillow, SceneDetect, RapidOCR ONNX Runtime, MediaPipe. Проверить локальный доступ к Medium, YAMNet и BlazeFace. Для CUDA нужны совместимые с разрешённым CTranslate2 драйвер, cuBLAS и cuDNN. |
| Внешние программы | ffmpeg, ffprobe и yt-dlp должны разрешаться в PATH самого процесса. Нужны H.264, AAC, libass, libx264, HLS и поддержка NVENC целевой карты. Для дополнительного режима нужны CUDA hwaccel, scale_cuda, hwdownload. Не требуется AV1 encode. |
| Интерфейс | Node.js LTS, npm, React 19, React DOM, TypeScript, Vite и React plugin. Использовать frontend/package-lock.json. WebView2 Runtime и компоненты декодирования Windows. |
| Опциональный Rust | Стабильный x86_64-pc-windows-msvc, MSVC Build Tools и Windows SDK. hybrid/Cargo.toml задаёт serde, serde_json и reqwest 0.12 с blocking и rustls-tls. Cargo.lock отсутствует, граф зависимостей не разрешался и не аудирован. |
| Упаковка | PowerShell 7, .NET Framework 4.x x64 csc.exe, WinForms, System.Drawing, System.IO.Compression. Скрипт упаковки вызывает генератор иконки. Работать в чистой копии. |

## Последовательность для QA

Из корня отдельной копии в новой сессии PowerShell. Заменить диск или каталог на свободный локальный путь. Не использовать путь рабочей библиотеки. Команды ниже предназначены только для исполнителя приёмки.

```powershell
$env:VANTA_DATA_DIR = Join-Path $env:TEMP ("vanta-140-qa-" + [guid]::NewGuid().ToString("N"))
py -3.14 -m venv .venv
$env:PATH = (Resolve-Path .venv\Scripts).Path + ";" + $env:PATH
.\.venv\Scripts\python.exe -E -m pip install -r requirements.txt
Push-Location frontend
npm ci
npm run build
Pop-Location
```

Остановиться при первой ошибке. Проверить, что frontend/dist создан именно из выбранной ревизии. Python-зависимости заданы диапазонами. Зафиксировать итоговый pip freeze, версию FFmpeg с конфигурацией, версию yt-dlp, драйвер, версию WebView2 и хеш модели в отчёте. Первая подготовка окружения оплачивается временем отдельно от запуска UI.

Для сборки экспериментальной ветви передачи сначала сформировать Cargo.lock в QA-копии, проверить источники, версии, лицензии и транзитивные зависимости. Только после проверки использовать этот lock для воспроизводимой сборки.

```powershell
cargo generate-lockfile --manifest-path hybrid/Cargo.toml
# После независимого аудита Cargo.lock
cargo build --manifest-path hybrid/Cargo.toml --release --locked
New-Item -ItemType Directory -Force -Path bin
Copy-Item -LiteralPath hybrid\target\release\vanta-stream-worker.exe -Destination bin
$env:VANTA_RUST_WORKER = "1"
```

Для варианта Python оставить флаг незаданным или равным 0. Убедиться, что брокер перезапущен с правильным окружением. Отсутствие бинарника при флаге даёт Python, поэтому приложить доказательство реально наблюдаемого дочернего процесса.

## Независимая проверка и упаковка

Для автономных сценариев использовать только пустой временный VANTA_DATA_DIR, без ключей и пользовательских файлов. Отдельно от живой модели и MCP. Команды будущего исполнителя приведены для воспроизведения.

```powershell
.\.venv\Scripts\python.exe -E -m pytest -q tests/test_performance_140.py tests/test_clipmaster.py tests/test_native_mcp.py
.\.venv\Scripts\python.exe -E vanta.py
```

Проверить также старые тесты, интерфейс и все строки [матрицы](ACCEPTANCE_MATRIX_1.4.0.md). Для миграции открыть новую тестовую копию согласно [инструкции](MIGRATION_1.4.0.md), не прогонять на ней изменяющие фикстуры. Запуск серверного модуля без Gateway не эквивалентен desktop.

Упаковка только для Antigravity на отдельном этапе. Скрипт `pwsh -File scripts/build_release.ps1` создаёт Portable, ZIP и Setup вместе. Параметр `-WithRustWorker` дополнительно включает готовый бинарник. Выход — dist/1.4.0-dev. Повтор в существующий каталог запрещён скриптом, взять чистую копию. Сверить PE, версии API и UI, manifest Skill, SHA-256, состав ZIP и отсутствие секретов. Не запускать Setup поверх установленной версии. Подписанные бинарники и проверенная сборка в рамках разработки не создавались.
