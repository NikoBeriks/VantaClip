"""Windows-only offline cases for Antigravity. No media or external services."""
import json
import os

import pytest

from vanta_backend.core import clipmaster_errors
from vanta_backend.ingest import stream


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file sharing semantics")


def test_locked_completed_proxy_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(clipmaster_errors, "LOGS_DIR", tmp_path)
    instance = object.__new__(stream.Stream)
    instance.root = tmp_path / "stream14"
    instance.pending_proxy = None
    folder = instance.root / "chunk_0123456789abcdef"
    folder.mkdir(parents=True)
    proxy = folder / "proxy.mp4"
    proxy.write_bytes(b"fixture")
    for name in ("result.json", "transcript.json", "unrelated.txt"):
        (folder / name).write_bytes(b"{}")
    for name in ("0.ts", "a_init_0.mp4.part", "input.m3u8", "audio_16k.wav", "frames.raw"):
        (folder / name).touch()
    with proxy.open("rb"):
        stream.cleanup(folder, instance._defer_proxy)
        assert instance.pending_proxy == proxy
        entry = json.loads((tmp_path / "clipmaster.log").read_text(encoding="utf-8"))
        assert entry["stage"] == "proxy_deferred"
        assert entry["exceptions"][0]["winerror"] in (32, 33)
        assert entry["exceptions"][0]["traceback"]
        with pytest.raises(PermissionError):
            stream.cleanup(folder)  # cache miss must never overwrite a locked proxy
    stream.cleanup(folder)
    assert {p.name for p in folder.iterdir()} == {"result.json", "transcript.json", "unrelated.txt"}


@pytest.mark.parametrize("winerror,attempts", [(5, 1), (32, 5), (33, 5)])
def test_retry_only_sharing_conflicts(tmp_path, monkeypatch, winerror, attempts):
    path = tmp_path / "proxy.mp4"
    calls = []

    def blocked(self, **kwargs):
        calls.append(self)
        raise OSError(13, "private text", str(self), winerror)

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "unlink", blocked)
        patch.setattr(stream.time, "sleep", lambda delay: None)
        with pytest.raises(PermissionError):
            stream._unlink_temp(path)
    assert calls == [path] * attempts
