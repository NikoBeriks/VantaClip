"""VANTA desktop attaches to the same Windows worker as the stdio clients."""
import argparse
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser

from vanta_backend.config import APP_NAME, BASE_DIR, DATA_DIR, LOGS_DIR, ensure_dirs
from vanta_backend.native import bridge


def worker(args):
    import msvcrt
    import uvicorn

    ensure_dirs()
    # Lock before importing server.py (JobStore, recovery and model imports).
    with (DATA_DIR / "runtime.lock").open("a+b") as lock, socket.socket() as sock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((bridge.HOST, args.port))
        port = sock.getsockname()[1]
        from vanta_backend.api import server as api
        from vanta_backend.native.gateway import Gateway

        server = uvicorn.Server(uvicorn.Config(api.app, host=bridge.HOST, port=port, log_level="warning",
                                             proxy_headers=False, access_log=False,
                                             timeout_graceful_shutdown=5))
        api.app.state.gateway = Gateway(api, port, server, args.headless)
        try:
            server.run(sockets=[sock])
        finally:
            bridge.DESCRIPTOR.unlink(missing_ok=True)
            api._EXECUTOR.shutdown(wait=True)


def main():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if "VANTA_DATA_DIR" in os.environ:
        os.environ["VANTA_DATA_DIR"] = str(DATA_DIR.resolve())
    os.chdir(BASE_DIR)
    ensure_dirs()
    gui_mode = sys.stdout is None or sys.stderr is None
    if gui_mode:
        sys.stdout = sys.stderr = open(LOGS_DIR / "desktop_runtime.log", "a", encoding="utf-8", buffering=1)
    if args.worker or args.headless:
        worker(args)
        return

    try:
        port = bridge.connect(args.port)
    except OSError as exc:
        if gui_mode and os.name == "nt":
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"Не удалось подключиться к фоновому серверу {APP_NAME}:\n{exc}\n\nПроверьте лог: {LOGS_DIR / 'desktop_runtime.log'}",
                    APP_NAME,
                    0x10,
                )
            except Exception:
                pass
        raise
    sid = secrets.token_hex(16)

    def signal(op):
        return bridge.exchange(dict(op=op, session=sid))

    ticket = signal("window")["ticket"]
    url = f"http://127.0.0.1:{port}/_window/{ticket}"
    stop = threading.Event()

    def keep_alive():
        while not stop.wait(15):
            try:
                signal("keep")
            except Exception:
                return

    threading.Thread(target=keep_alive, daemon=True).start()
    try:
        try:
            import webview
            webview.create_window(APP_NAME, url, width=1440, height=900, min_size=(1024, 680))
            webview.start(gui="edgechromium")
        except Exception:
            ticket = signal("window")["ticket"]
            webbrowser.open(f"http://127.0.0.1:{port}/_window/{ticket}")
            while True:
                time.sleep(10)
                signal("keep")
    finally:
        stop.set()
        try:
            signal("leave")
        except Exception:
            pass


if __name__ == "__main__":
    main()

