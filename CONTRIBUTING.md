# Contributing to VantaClip

Thank you for your interest in contributing to VantaClip!

## Development Setup

1. Install **Python 3.11+**, **Node.js 20+**, and **FFmpeg** (`ffmpeg` / `ffprobe` in `PATH`).
2. Set up the Python virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. Build the frontend:
   ```powershell
   cd frontend
   npm ci
   npm run build
   ```
4. Run tests:
   ```powershell
   python -m pytest -q
   ```

## Pull Request Guidelines

- Target `dev/vanta-2.0-integration` for new 2.0 features, or `main` for stable 1.2.x bugfixes.
- Do not commit API keys, `.env` files, personal local paths, or large binary/model artifacts.
- All contributions are licensed under the **Apache License 2.0** (see [LICENSE](LICENSE)).
