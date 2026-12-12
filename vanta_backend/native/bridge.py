"""Per-user Windows rendezvous. No FastAPI, AI or media imports in clients."""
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


def publish(port, key):
    atomic(DESCRIPTOR, _dpapi_encrypt(json.dumps([runtime_id(), port, key.hex()]).encode()))


def exchange(message, timeout=30):
    identity, port, secret = json.loads(_dpapi_decrypt(DESCRIPTOR.read_bytes()))
    if identity != runtime_id():
        raise OSError("Different application")
    key = bytes.fromhex(secret)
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
        return reply["result"]
    finally:
        conn.close()


def connect(port=0, headless=False):
    if os.name != "nt":
        raise OSError("Windows DPAPI required")
    process = None
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        try:
            return exchange({"op": "ping"}, timeout=2)["port"]
        except (OSError, ValueError, http.client.HTTPException):
            if process is None:
                flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                args = [sys.executable, "-E", str(BASE_DIR / "vanta.py"), "--worker", "--port", str(port)]
                if headless:
                    args.append("--headless")
                env = os.environ.copy()
                sys_drive = env.get("SYSTEMDRIVE", "C:")
                env.setdefault("PROGRAMFILES", f"{sys_drive}\\Program Files")
                env.setdefault("PROGRAMW6432", f"{sys_drive}\\Program Files")
                env.setdefault("WINDIR", env.get("SYSTEMROOT", f"{sys_drive}\\Windows"))
                process = subprocess.Popen(args, cwd=BASE_DIR, env=env, creationflags=flags,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(.25)
    raise OSError("Backend unavailable")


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

