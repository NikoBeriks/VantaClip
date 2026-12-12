"""RC.3 regressions. Use isolated fixtures only, never the installed profile."""
import os
from types import SimpleNamespace
import pytest
from vanta_backend.native import bridge


def test_worker_exited_while_old_owner_was_leaving(monkeypatch, tmp_path):
    starts = []
    monkeypatch.setattr(bridge, "DATA_DIR", tmp_path)
    monkeypatch.setattr(bridge, "DESCRIPTOR", tmp_path / "runtime.dpapi")
    monkeypatch.setattr(bridge, "_spawn", lambda port, headless: starts.append(port) or
                        SimpleNamespace(poll=lambda: 23))
    def probe(*args, **kwargs):
        if len(starts) < 2:
            raise ConnectionRefusedError()
        return {"port": 4242}
    monkeypatch.setattr(bridge, "exchange", probe)
    assert bridge.connect() == 4242
    assert len(starts) == 2


def test_no_spawn_or_cleanup_while_locked(monkeypatch, tmp_path):
    monkeypatch.setattr(bridge, "DATA_DIR", tmp_path)
    descriptor = tmp_path / "runtime.dpapi"
    descriptor.write_bytes(b"old")
    monkeypatch.setattr(bridge, "DESCRIPTOR", descriptor)
    monkeypatch.setattr(bridge, "_spawn", lambda *args: pytest.fail("duplicate"))
    monkeypatch.setattr(bridge, "_available", lambda path: False)
    with pytest.raises(OSError):
        bridge.connect(timeout=.1)
    assert descriptor.read_bytes() == b"old"


@pytest.mark.parametrize("field,bad", [("pid", 0), ("version", "rc.2"), ("ready", False),
                                      ("identity", "other"), ("port", 123)])
def test_wrong_signed_peer(field, bad):
    peer = bridge.status(456)
    bridge.validate(peer, os.getpid(), 456)
    with pytest.raises(OSError):
        bridge.validate({**peer, field: bad}, os.getpid(), 456)


def test_close_after_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(bridge, "DATA_DIR", tmp_path)
    import vanta
    def refused(*args, **kwargs):
        raise ConnectionRefusedError()
    monkeypatch.setattr(bridge, "exchange", refused)
    vanta.leave("test")



def test_recycled_pid_never_gets_ticket(monkeypatch, tmp_path):
    import json
    import psutil
    record = [bridge.runtime_id(), 4242, "00" * 32, os.getpid(), psutil.Process().create_time() - 10]
    path = tmp_path / "runtime.dpapi"
    path.write_bytes(bridge._dpapi_encrypt(json.dumps(record).encode()))
    monkeypatch.setattr(bridge, "DESCRIPTOR", path)
    with pytest.raises(OSError, match="stale_pid"):
        bridge.peer()
    assert path.exists()


def test_preserve_old_record_while_foreign_owner_is_live(monkeypatch, tmp_path):
    import json
    path = tmp_path / "runtime.dpapi"
    saved = bridge._dpapi_encrypt(json.dumps(["old", 4242, "00" * 32]).encode())
    path.write_bytes(saved)
    monkeypatch.setattr(bridge, "DESCRIPTOR", path)
    with pytest.raises(OSError, match="different_runtime"):
        bridge.peer()
    assert path.read_bytes() == saved


def test_partial_runtime_rejected_before_backend_import(tmp_path, monkeypatch):
    import runtime_guard
    monkeypatch.setattr(runtime_guard, "ROOT", tmp_path)
    (tmp_path / "runtime.sha256").write_text(runtime_guard.VERSION + "\n", encoding="utf8")
    with pytest.raises(OSError, match="runtime"):
        runtime_guard.acquire()
    (tmp_path / ".updating").mkdir()
    with pytest.raises(OSError, match="installation"):
        runtime_guard.acquire()
