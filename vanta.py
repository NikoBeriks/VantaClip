"""VANTA desktop attaches to the same Windows worker as the stdio clients."""
import argparse
import os
import secrets
import socket
import sqlite3
import sys
import threading
import time
import webbrowser

if __name__ == "__main__":
    try:
        import runtime_guard
        _lease = runtime_guard.acquire()
    except (ImportError, OSError, ValueError):
        print("VANTA: runtime incomplete or update active. Use Setup.", file=sys.stderr)
        raise SystemExit(35)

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
            raise SystemExit(23)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((bridge.HOST, args.port))
        except OSError:
            bridge.log("bind", "port_unavailable")
            raise SystemExit(33)
        port = sock.getsockname()[1]
        import psutil
        psutil.Process().create_time()  # check PID access before SQLite recovery
        bridge.log("worker", "loading")
        from vanta_backend.api import server as api
        from vanta_backend.native.gateway import Gateway

        server = uvicorn.Server(uvicorn.Config(api.app, host=bridge.HOST, port=port, log_level="warning",
                                             proxy_headers=False, access_log=False,
                                             timeout_graceful_shutdown=5))
        api.app.state.gateway = Gateway(api, port, server, args.headless)
        try:
            try:
                server.run(sockets=[sock])
            except SystemExit:
                raise SystemExit(getattr(api.app.state.gateway, "startup_error", 34))
            if not getattr(server, "started", True):
                raise SystemExit(getattr(api.app.state.gateway, "startup_error", 34))
        finally:
            # Only the exclusive runtime.lock owner can publish or retire a record.
            try:
                bridge.DESCRIPTOR.unlink(missing_ok=True)
            except OSError:
                bridge.log("shutdown", "descriptor_busy")
            finally:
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
    desktop(args.port)


def leave(sid):
    try:
        bridge.exchange(dict(op="leave", session=sid), timeout=2)
    except bridge.IPC_ERRORS:
        bridge.log("leave", "already_offline")


def desktop(port):
    sid = secrets.token_hex(16)
    stop = threading.Event()
    lost = threading.Event()
    window = None

    def signal(op):
        return bridge.exchange(dict(op=op, session=sid), timeout=4)

    def attach():
        bridge.connect(port, cancelled=stop)
        if stop.is_set():
            return None
        reply = signal("window")
        return f"http://127.0.0.1:{reply['port']}/_window/{reply['ticket']}"

    def keep_alive():
        while not stop.wait(15):
            try:
                if signal("keep").get("attached"):
                    continue
            except bridge.IPC_ERRORS:
                pass
            if stop.wait(1):
                return
            try:
                # A transient network failure should not reload an unsaved editor.
                if signal("keep").get("attached"):
                    continue
            except bridge.IPC_ERRORS:
                pass
            try:
                url = attach()
                if stop.is_set():
                    leave(sid)
                    return
                if window is None:
                    webbrowser.open(url)
                else:
                    window.load_url(url)
            except Exception:
                bridge.log("reconnect", "failed")
                lost.set()
                if window is not None and not stop.is_set():
                    window.destroy()
                return

    pulse = threading.Thread(target=keep_alive, daemon=True)
    try:
        url = attach()
        try:
            import webview
            window = webview.create_window(APP_NAME, url, width=1440, height=900, min_size=(1024, 680))
            pulse.start()
            webview.start(gui="edgechromium")
        except Exception:
            bridge.log("window", "browser_fallback")
            window = None
            if not webbrowser.open(attach()):
                raise OSError("browser")
            if pulse.ident is None:
                pulse.start()
            # Browser tabs have no reliable native close callback.
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "После работы в браузере нажмите ОК для выхода.", APP_NAME, 0)
    finally:
        stop.set()
        if pulse.ident is not None:
            pulse.join(5)
        leave(sid)
    if lost.is_set():
        raise OSError("startup")


if __name__ == "__main__":
    try:
        main()
    except ImportError as exc:
        # Only known package names can enter the diagnostic log.
        name = (exc.name or "").split(".")[0]
        known = {"psutil", "uvicorn", "fastapi", "numpy", "cv2", "av", "httpx", "PIL",
                 "pydantic", "mcp", "jsonschema", "scipy", "faster_whisper", "webview"}
        bridge.log("dependency", name if name in known else "import_failed")
        raise SystemExit(31)
    except sqlite3.Error:
        bridge.log("startup", "sqlite")
        raise SystemExit(32)
    except Exception as exc:
        code = next((k for k, v in bridge.FAILURES.items() if v == str(exc)), 34)
        if str(exc) in ("busy", "different_runtime"):
            code = 37
        bridge.log("startup", code)
        raise SystemExit(code)
