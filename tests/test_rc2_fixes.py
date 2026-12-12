"""Regression tests for VANTA Clips 1.4.0-rc.2 fixes."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from vanta_backend.ingest import stream as st
from vanta_backend.core import library as lib
from vanta_backend.core.jobs import JobStore, _connect


def test_parse_fmp4_ext_x_map_and_discontinuity():
    m3u8 = "\n".join([
        "#EXTM3U",
        "#EXT-X-VERSION:6",
        "#EXT-X-TARGETDURATION:10",
        "#EXT-X-MEDIA-SEQUENCE:0",
        '#EXT-X-MAP:URI="init-0.mp4"',
        "#EXTINF:10.000,",
        "0.mp4",
        "#EXTINF:10.000,",
        "18-muted.mp4",
        "#EXT-X-DISCONTINUITY",
        '#EXT-X-MAP:URI="init-1.mp4"',
        "#EXTINF:10.000,",
        "19.mp4",
        "#EXT-X-ENDLIST",
    ])
    base = "https://d2vi6trrdongqn.cloudfront.net/abc/360p30/index-muted.m3u8"
    segs = st.parse(m3u8, base)
    assert len(segs) == 3
    assert segs[0].map_url == "https://d2vi6trrdongqn.cloudfront.net/abc/360p30/init-0.mp4"
    assert segs[1].url.endswith("/18-muted.mp4")
    assert segs[1].epoch == 0
    assert segs[2].epoch == 1
    assert segs[2].map_url == "https://d2vi6trrdongqn.cloudfront.net/abc/360p30/init-1.mp4"
    assert segs[-1].end == Decimal("30.000")


def test_parse_rejects_encrypted_and_byterange_with_specific_reason():
    base = "https://d2vi6trrdongqn.cloudfront.net/abc/360p30/index.m3u8"
    enc = "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128\n#EXTINF:10,\n0.ts\n#EXT-X-ENDLIST\n"
    with pytest.raises(st.StreamError) as exc1:
        st.parse(enc, base)
    assert "EXT-X-KEY" in str(exc1.value)

    br = '#EXTM3U\n#EXT-X-MAP:URI="init.mp4",BYTERANGE="512@0"\n#EXTINF:10,\n0.mp4\n#EXT-X-ENDLIST\n'
    with pytest.raises(st.StreamError) as exc2:
        st.parse(br, base)
    assert "BYTERANGE" in str(exc2.value)


def test_build_local_playlist_fmp4_includes_init_map():
    segs = [
        st.Segment(Decimal("0"), Decimal("10"), 0, "https://d2vi6trrdongqn.cloudfront.net/0.mp4", "https://d2vi6trrdongqn.cloudfront.net/init-0.mp4"),
        st.Segment(Decimal("10"), Decimal("20"), 0, "https://d2vi6trrdongqn.cloudfront.net/1.mp4", "https://d2vi6trrdongqn.cloudfront.net/init-0.mp4"),
    ]
    text, urls, names, is_fmp4 = st.Stream._build_local_playlist(segs, "mp4")
    assert is_fmp4 is True
    assert "#EXT-X-VERSION:6" in text
    assert '#EXT-X-MAP:URI="init_0.mp4"' in text
    assert names == ["init_0.mp4", "0.mp4", "1.mp4"]
    assert len(urls) == 3


def test_legacy_external_import_sha256_and_originals_preserved(tmp_path: Path, monkeypatch):
    # Create an isolated external dev directory and an isolated new DATA_DIR
    ext_dir = tmp_path / "old_vanta_data"
    new_dir = tmp_path / "new_library"
    (ext_dir / "projects" / "p1").mkdir(parents=True)
    (ext_dir / "exports" / "p1").mkdir(parents=True)
    new_dir.mkdir(parents=True)

    src_vid = ext_dir / "projects" / "p1" / "source.mp4"
    src_vid.write_bytes(b"fake_source_video_bytes_1234567890")
    src_exp = ext_dir / "exports" / "p1" / "c1_9x16.mp4"
    src_exp.write_bytes(b"fake_export_mp4_bytes_abcdef")
    src_ass = ext_dir / "exports" / "p1" / "c1_9x16.ass"
    src_ass.write_text("[Script Info]\nTitle: Test\n", encoding="utf-8")

    orig_vid_sha = hashlib.sha256(src_vid.read_bytes()).hexdigest()
    orig_exp_sha = hashlib.sha256(src_exp.read_bytes()).hexdigest()

    import vanta_backend.config as cfg
    monkeypatch.setattr(cfg, "DATA_DIR", new_dir)
    monkeypatch.setattr(cfg, "PROJECTS_DIR", new_dir / "projects")
    monkeypatch.setattr(cfg, "EXPORTS_DIR", new_dir / "exports")

    store = JobStore(new_dir / "vanta.db")
    with _connect(store.db_path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS file_operations(id TEXT PRIMARY KEY, phase TEXT, manifest TEXT, created REAL)")
        db.commit()

    proj = store.create_project(title="Legacy Project", source_url="https://www.twitch.tv/videos/123")
    store.update_project(proj["id"], video_path=str(src_vid))
    clip = store.save_clip(project_id=proj["id"], title="Legacy Clip", start_time=0.0, end_time=10.0, export_path=str(src_exp))

    scan = lib.scan_legacy_external(store)
    assert scan["count"] == 1

    res = lib.import_legacy_external(store)
    assert res["ok"] is True
    assert res["imported_projects"] == 1
    assert res["verified_sha256"] == 2

    # Verify DB paths now live inside new_dir and SHA-256 matches
    p_after = store.get_project(proj["id"])
    c_after = store.get_clip(clip["id"])
    new_vid = Path(p_after["video_path"])
    new_exp = Path(c_after["export_path"])
    assert new_vid.resolve().is_relative_to(new_dir.resolve())
    assert new_exp.resolve().is_relative_to(new_dir.resolve())
    assert hashlib.sha256(new_vid.read_bytes()).hexdigest() == orig_vid_sha
    assert hashlib.sha256(new_exp.read_bytes()).hexdigest() == orig_exp_sha
    assert new_exp.with_suffix(".ass").is_file()

    # Verify originals were NOT deleted or modified
    assert src_vid.is_file() and hashlib.sha256(src_vid.read_bytes()).hexdigest() == orig_vid_sha
    assert src_exp.is_file() and hashlib.sha256(src_exp.read_bytes()).hexdigest() == orig_exp_sha

    # Second scan must show 0 external projects
    assert lib.scan_legacy_external(store)["count"] == 0
