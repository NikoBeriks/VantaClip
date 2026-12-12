"""Per-user Windows rendezvous. No FastAPI, AI or media imports in clients."""
import contextlib
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from uuid import uuid4

from ..config import BASE_DIR, DATA_DIR, APP_VERSION
from ..core.secrets import _dpapi_encrypt, _dpapi_decrypt

DESCRIPTOR = DATA_DIR / "runtime.dpapi"
HOST = "127.0.0.1"
LIMIT = 512 * 1024


def atomic(path, data):
    tmp = path.with_name(uuid4().hex + ".tmp")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def pack(data, key):
    body = _dpapi_encrypt(json.dumps(data, ensure_ascii=False, allow_nan=False).encode())
    return hmac.digest(key, body, "sha256") + body


def unpack(raw, key):
    if not hmac.compare_digest(raw[:32], hmac.digest(key, raw[32:], "sha256")):
        raise ValueError("Invalid IPC signature")
    return json.loads(_dpapi_decrypt(raw[32:]))


def runtime_id():
    return hashlib.sha256((str(BASE_DIR).casefold() + APP_VERSION).encode()).hexdigest()


def status(port):
    return dict(identity=runtime_id(), version=APP_VERSION, pid=os.getpid(), port=port, ready=True)


def validate(result, pid, port):
    if not isinstance(result, dict) or result.get("ready") is not True or result != dict(status(port), pid=pid):
        raise OSError("peer_mismatch")


def publish(port, key):
    import psutil
    record = [runtime_id(), port, key.hex(), os.getpid(), psutil.Process().create_time()]
    atomic(DESCRIPTOR, _dpapi_encrypt(json.dumps(record).encode()))
    log("published", port)


def peer():
    import psutil
    record = json.loads(_dpapi_decrypt(DESCRIPTOR.read_bytes()))
    if not isinstance(record, list) or len(record) != 5 or record[0] != runtime_id():
        raise OSError("different_runtime")
    _, port, secret, pid, created = record
    if (type(port) is not int or not 1 <= port <= 65535 or type(pid) is not int or pid <= 0
            or not isinstance(secret, str) or len(secret) != 64):
        raise ValueError("invalid_record")
    try:
        process = psutil.Process(pid)
        if process.create_time() != created or not process.is_running():
            raise OSError("stale_pid")
    except (psutil.Error, OverflowError) as exc:
        raise OSError("stale_pid") from exc
    return port, bytes.fromhex(secret), pid


def exchange(message, timeout=30):
    port, key, pid = peer()
    nonce = secrets.token_hex(16)
    raw = pack(dict(message, nonce=nonce, ts=time.time()), key)
    if len(raw) > LIMIT:
        return {"error": {"code": "payload_too_large"}}
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("POST", "/_native", raw, {"Content-Type": "application/octet-stream"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("IPC refused")
        reply = unpack(response.read(5 * 1024 * 1024), key)
        if reply["nonce"] != nonce:
            raise OSError("IPC mismatch")
        result = reply["result"]
        if message["op"] == "ping":
            validate(result, pid, port)
        if message["op"] == "window":
            result["port"] = port  # bind ticket to the authenticated connection
        return result
    finally:
        conn.close()


IPC_ERRORS = (OSError, ValueError, http.client.HTTPException)
FAILURES = {31: "dependencies", 32: "database", 33: "bind", 34: "startup",
            35: "installation", 36: "runtime", 37: "busy"}


def log(stage, reason):
    # Only internal codes, no exception strings, paths, command lines or IPC content.
    try:
        with (DATA_DIR / "logs" / "native.log").open("a", encoding="utf8") as f:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), APP_VERSION, os.getpid(), stage, reason, file=f)
    except OSError:
        pass


@contextlib.contextmanager
def _claim(path):
    import msvcrt
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
        else:
            yield True  # closing the handle releases the byte lock


def _available(path):
    with _claim(path) as acquired:
        return acquired


def _spawn(port, headless):
    exe = Path(sys.executable).with_name("python.exe")
    if not exe.is_file():
        raise OSError("dependencies")
    args = [str(exe), "-E", str(BASE_DIR / "vanta.py"), "--worker", "--port", str(port)]
    if headless:
        args.append("--headless")
    env = os.environ.copy()
    env.pop("VANTA_MCP_CLIENT_TOKEN", None)
    env["VANTA_DATA_DIR"] = str(DATA_DIR)
    drive = env.get("SYSTEMDRIVE", "C:")
    env.setdefault("PROGRAMFILES", drive + "\\Program Files")
    env.setdefault("PROGRAMW6432", drive + "\\Program Files")
    env.setdefault("WINDIR", env.get("SYSTEMROOT", drive + "\\Windows"))
    return subprocess.Popen(args, cwd=BASE_DIR, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def connect(port=0, headless=False, timeout=55, cancelled=None):
    if os.name != "nt":
        raise OSError("Windows DPAPI required")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    process = None
    attempts = 0
    reason = "startup"
    with contextlib.ExitStack() as stack:
        leader = False
        while time.monotonic() < deadline:
            if cancelled and cancelled.is_set():
                raise OSError("closing")
            try:
                return exchange({"op": "ping"}, timeout=2)["port"]
            except IPC_ERRORS as exc:
                if str(exc) == "different_runtime" and reason != "different_runtime":
                    reason = "different_runtime"
                    log("discovery", reason)
            if not leader:
                leader = stack.enter_context(_claim(DATA_DIR / "startup.lock"))
                if not leader:
                    stack.close()
            if leader and (process is None or process.poll() is not None):
                if process is not None:
                    code = process.poll()
                    log("worker_exit", code)
                    if code in FAILURES:
                        raise OSError(FAILURES[code])
                    process = None
                if _available(DATA_DIR / "runtime.lock"):
                    if attempts >= 3:
                        break
                    attempts += 1
                    log("spawn", attempts)
                    process = _spawn(port, headless)
                    reason = "startup"
                elif reason != "different_runtime":
                    reason = "busy"
            time.sleep(.35)
    log("connect_timeout", reason)
    raise OSError(reason)


def configs(tokens: dict[str, str] | None = None):
    venv_py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
    exe = venv_py if venv_py.is_file() else Path(sys.executable).with_name("python.exe")
    is_installed = (
        (BASE_DIR / "VANTA-Clips.exe").exists()
        and not (BASE_DIR / "portable.flag").exists()
        and not (BASE_DIR / "vanta_data").exists()
    )
    args = ["-E", str(BASE_DIR / "vanta_mcp.py")]
    if not is_installed:
        args.append(str(DATA_DIR.resolve()))
    encode = lambda x: json.dumps(x, ensure_ascii=False)
    codex_token = (tokens or {}).get("codex", "")
    agy_token = (tokens or {}).get("antigravity", "")
    codex_lines = [
        "[mcp_servers.vanta_clips]",
        f"command = {encode(str(exe))}",
        f"args = {encode(args)}",
        "startup_timeout_sec = 75",
    ]
    if codex_token:
        codex_lines.append(f"env = {{ VANTA_MCP_CLIENT_TOKEN = {encode(codex_token)} }}")
    agy_entry: dict[str, object] = {"command": str(exe), "args": args}
    if agy_token:
        agy_entry["env"] = {"VANTA_MCP_CLIENT_TOKEN": agy_token}
    return {
        "codex": "\n".join(codex_lines),
        "antigravity": json.dumps({"mcpServers": {"vanta_clips": agy_entry}},
                                  ensure_ascii=False, indent=2),
    }

