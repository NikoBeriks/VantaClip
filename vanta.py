"""VANTA Clips Desktop Launcher (Windows 11 WebView2 + FastAPI + System Tray)."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from vanta_backend.api.server import app
from vanta_backend.config import APP_NAME, LOGS_DIR, ensure_dirs


def _ensure_stdio() -> None:
    """Prevent uvicorn/logging crashes when launched via pythonw.exe (where stdout/stderr are None)."""
    ensure_dirs()
    log_path = LOGS_DIR / "desktop_runtime.log"
    if sys.stdout is None:
        sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115


def _find_free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--headless", action="store_true", help="Run API server without opening desktop window")
    parser.add_argument("--port", type=int, default=0, help="Port to bind")
    args = parser.parse_args()

    _ensure_stdio()
    port = args.port or _find_free_port(8765)
    url = f"http://127.0.0.1:{port}"

    if args.headless:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        return

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    srv_thread = threading.Thread(target=server.run, daemon=True, name="vanta-uvicorn")
    srv_thread.start()
    time.sleep(1.0)

    try:
        import webview

        webview.create_window(APP_NAME, url, width=1440, height=900, min_size=(1024, 680))
        webview.start(gui="edgechromium")
    except Exception:
        webbrowser.open(url)
        try:
            while srv_thread.is_alive():
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
