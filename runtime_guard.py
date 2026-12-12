"""Cross-process lease shared by desktop, stdio and broker for their entire lifetime."""
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parent
VERSION = "1.4.0-rc.3-dev"


def acquire():
    if not (ROOT / "VANTA-Clips.exe").exists() and not (ROOT / "runtime.sha256").exists() and not (ROOT / ".updating").exists():
        return None  # source checkout
    lease = (ROOT / ".runtime-use").open("a+b")
    if (ROOT / ".updating").exists():
        raise OSError("installation")
    lines = (ROOT / "runtime.sha256").read_text("utf-8-sig").splitlines()
    if not lines or lines[0] != VERSION:
        raise OSError("runtime")
    required = {"vanta.py", "vanta_mcp.py", "runtime_guard.py", "vanta_backend/config.py",
                "vanta_backend/native/bridge.py", "frontend/dist/index.html"}
    for line in lines[1:]:
        digest, name = line.split("  ", 1)
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != digest.lower():
            raise OSError("runtime")
        required.discard(name)
    if required:
        raise OSError("runtime")
    return lease


def check_dependencies():
    """Exit codes 100+ identify a verified requirements line without printing pip output."""
    import importlib.metadata as metadata
    import sys
    from pip._vendor.packaging.requirements import Requirement

    isolated = (ROOT / ".venv") in Path(sys.executable).parents
    if sys.version_info < (3, 11) or (isolated and sys.prefix == sys.base_prefix):
        return 31
    lines = (ROOT / "requirements.txt").read_text("utf8").splitlines()
    for i, line in enumerate(x for x in lines if x.strip() and not x.startswith("#")):
        req = Requirement(line)
        try:
            if metadata.version(req.name) not in req.specifier:
                return 100 + i
        except metadata.PackageNotFoundError:
            return 100 + i
    import fastapi, uvicorn, jsonschema, mcp_types, psutil, webview
    from mcp.server import Server
    return 0


if __name__ == "__main__":
    raise SystemExit(check_dependencies())
