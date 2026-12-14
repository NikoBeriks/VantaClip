# VantaClip

An automated Twitch VOD & local video clipping studio with Russian/multilingual speech recognition, moment intelligence, multi-format rendering (`9:16`, `16:9`, `1:1`), and a native **Model Context Protocol (MCP)** server.

Built with **Python (FastAPI, faster-whisper, PyAV/FFmpeg, yt-dlp, OpenCV, MediaPipe)** and **React 19 + TypeScript + Vite**.

---

## Key Features

- **Twitch VOD & Local Video Ingestion:**
  - Automated Twitch VOD downloading (`yt-dlp`) and chat ingestion.
  - Local video file import with proxy generation and media validation.
- **Russian & Multilingual Speech Recognition:**
  - Powered by `faster-whisper` with word-level timestamps and subtitle synchronization.
- **Moment Intelligence & Highlight Selection:**
  - Combines audio energy / laughter / acoustic cues, Russian & English comedy/reaction cues, chat activity spikes, scene detection (`scenedetect`), OCR (`rapidocr-onnxruntime`), and face detection (`mediapipe`).
  - Automatic ranking and selection of top highlight segments with optional AI Director / LLM-assisted planning (supports strict **Free Only** mode for verified free-tier models).
- **Multi-Format Clip Rendering (`9:16`, `16:9`, `1:1`):**
  - Creates vertical (`9:16` for Shorts/Reels/TikTok), horizontal (`16:9`), and square (`1:1`) clips.
  - Dynamic framing, game + webcam split layouts, animated pill/word-level captions, rotating banners, and branding templates.
  - **FFmpeg & GPU Acceleration:** Uses FFmpeg with hardware-accelerated **NVIDIA NVENC** encoding and **CUDA** acceleration for `faster-whisper` when an NVIDIA GPU is available, with automatic CPU fallback.
- **Native MCP Server (`vanta_mcp.py`):**
  - Exposes project, timeline, caption, overlay, layout, and rendering workflows to MCP-compatible AI assistants with per-client token authentication and filesystem boundary defenses.

---

## Architecture

```text
VantaClip/
├── vanta.py               # Main desktop/API application launcher
├── vanta_mcp.py           # Native MCP server entry point
├── runtime_guard.py       # Runtime & environment guards
├── vanta_backend/
│   ├── ai/                # Moment intelligence, AI agent, LLM providers, ClipMaster pipeline
│   ├── api/               # FastAPI HTTP/WebSocket server & studio endpoints
│   ├── core/              # Secrets handling, project state, storage, utilities
│   ├── ingest/            # Twitch VOD download, chat ingestion, media probing
│   ├── native/            # Native MCP gateway, auth, and security boundaries
│   ├── services/          # Background job runner and orchestration
│   └── video/             # FFmpeg/NVENC rendering, dynamic framing, captions, overlays
├── frontend/              # React 19 + TypeScript + Vite Studio UI
├── tests/                 # Pytest unit, API, rendering, and MCP security test suites
└── scripts/               # Utility and showcase scripts
```

---

## System Requirements

- **OS:** Windows 10/11 x64 (primary target; backend is Python-based).
- **Python:** 3.11+ (tested on Python 3.12–3.14).
- **Node.js:** 20+ (for building the React/Vite Studio frontend).
- **FFmpeg:** `ffmpeg` and `ffprobe` installed and available in `PATH` (or placed in `bin/`).
- **GPU (Optional, Recommended):** NVIDIA GPU with CUDA + NVENC support for faster Whisper transcription and hardware video encoding.

---

## Installation & Setup

### 1. Backend (Python)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Frontend (React + Vite)

```powershell
cd frontend
npm ci
npm run build
cd ..
```

### 3. Run VantaClip

```powershell
# Launch the VantaClip Studio application
python vanta.py

# Or launch the Native MCP server
python vanta_mcp.py
```

---

## Testing

```powershell
# Run the Python test suite
python -m pytest -q

# Build & type-check the frontend
cd frontend
npm run build
```

> **Note:** Certain neural-model tests (e.g., YAMNet ONNX audio event detection) require the cached ONNX model in the local `vanta_data` cache directory, which is excluded from Git due to file size.

---

## Branches & Releases

- **`main`:** Stable release branch (`v1.2.0` — Native MCP, verified Studio & rendering pipeline).
- **`dev/vanta-2.0-integration`:** Active development branch for VantaClip 2.0 (Moment Intelligence 2.0, Studio 2.0 multi-track architecture).

See [CHANGELOG.md](CHANGELOG.md) and [ROADMAP.md](ROADMAP.md) for version history and planned milestones.

---

## License

Licensed under the **Apache License, Version 2.0**. See [LICENSE](LICENSE) for details.
