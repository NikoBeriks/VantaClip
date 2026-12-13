"""Windows-only 1.4 source scenarios. Use a disposable VANTA_DATA_DIR before collection."""
from decimal import Decimal
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from test_native_mcp import _setup_isolated_service
from vanta_backend.api import playback
from vanta_backend.core import jobs, library, resources
from vanta_backend.ingest import stream
from vanta_backend.native.gateway import Gateway


@pytest.fixture
def lab(tmp_path,monkeypatch):
    svc,store,api,root = _setup_isolated_service(tmp_path,monkeypatch)
    for mod in (library,playback,resources):
        for name,value in dict(DATA_DIR=root,PROJECTS_DIR=root/"projects",EXPORTS_DIR=root/"exports",
                               STAGE=root/".reclaim",PROFILE_PATH=root/"streamer_profile.json",
                               TEMPLATES_PATH=root/"user_templates.json",SETTINGS_PATH=root/"settings.json").items():
            if hasattr(mod,name):
                monkeypatch.setattr(mod,name,value)
    gate = Gateway(api,15811,None)
    gate.service = svc
    monkeypatch.setattr(api.app.state,"gateway",gate,raising=False)
    host = "http://127.0.0.1:15811"
    client = TestClient(api.app,base_url=host,headers={"origin":host})
    pid = store.create_project("Архив","https://www.twitch.tv/videos/123",platform="twitch")["id"]
    folder = root/"projects"/pid
    folder.mkdir()
    source = folder/"source.mp4"
    source.write_bytes(b"source")
    store.update_project(pid,video_path=str(source))
    export = root/"exports"/pid/"пример # 1.mp4"
    export.parent.mkdir()
    export.write_bytes(b"0123456789")
    clip = store.save_clip(pid,"Тест",0,1,export_path=str(export))
    return SimpleNamespace(store=store,client=client,pid=pid,source=source,export=export,gate=gate,
                           url="/api/native/media/"+clip["id"]+"/video",root=root)


def test_authenticated_partial_content_and_head(lab):
    c = lab.client
    assert c.get(lab.url).status_code==403
    c.cookies.set("vanta_15811",lab.gate.cookie)
    assert c.get(lab.url,headers={"sec-fetch-site":"cross-site"}).status_code==403
    assert c.get(lab.url,headers={"origin":"null"}).status_code==403
    assert c.get(lab.url,headers={"host":"localhost:15811"}).status_code==403
    head = c.head(lab.url)
    assert not head.content and head.headers["content-length"]=="10"
    assert head.headers["content-type"]=="video/mp4"
    assert c.get(lab.url).content==b"0123456789"
    for header,want in (("0-1",b"01"),("5-",b"56789"),("-2",b"89"),("8-200",b"89")):
        r = c.get(lab.url,headers={"Range":"bytes="+header})
        assert r.status_code==206 and r.content==want and int(r.headers["Content-Length"])==len(want)
        assert r.headers["content-range"].endswith("/10")
    bad = c.get(lab.url,headers={"Range":"bytes=10-"})
    assert bad.status_code==416 and bad.headers["content-range"]=="bytes */10"
    assert c.get(lab.url,headers={"Range":"bytes=2-","If-Range":'"old"'}).status_code==200


def plan(lab,action):
    with jobs._connect(lab.store.db_path) as db:
        return library.plan(db,[lab.pid],action)


def test_purge_revalidation_and_active_guard(lab):
    token = plan(lab,"delete")["token"]
    lab.export.write_bytes(b"updated")
    with pytest.raises(ValueError):
        library.apply(lab.store,[lab.pid],"delete",token)
    assert lab.source.exists()
    active = lab.store.create_job("clipmaster_auto","local",project_id=lab.pid)
    for state in library.ACTIVE:
        lab.store.update_job(active["id"],status=state)
        with pytest.raises(ValueError):
            plan(lab,"delete")


def test_protect_shared_source_and_unknown_files(lab):
    other = lab.store.create_project("Импорт",str(lab.source))
    lab.store.update_project(other["id"],video_path=str(lab.source))
    custom = lab.source.with_name("custom.mp4")
    custom.write_bytes(b"unique")
    preview = plan(lab,"delete")
    assert preview["bytes"]==10
    library.apply(lab.store,[lab.pid],"delete",preview["token"])
    assert lab.source.exists() and custom.exists() and not lab.export.exists()
    assert lab.store.get_project(other["id"]) and not lab.store.get_project(lab.pid)


def test_archive_keeps_subtitles_and_requires_integrity(lab,monkeypatch):
    work = lab.export.parent/".work_render"
    work.mkdir()
    ass = work/"captions.ass"
    ass.write_bytes(b"captions")
    trimmed = work/"trimmed.mp4"
    trimmed.write_bytes(b"temporary")
    preview = plan(lab,"finish")
    monkeypatch.setattr(resources,"guard",lambda:None)
    monkeypatch.setattr(library.media,"probe_media",lambda _:dict(duration=1,vcodec="h264",acodec="aac"))
    monkeypatch.setattr(library.subprocess,"run",lambda *a,**k:SimpleNamespace(returncode=1,stderr=b"corrupt"))
    with pytest.raises(ValueError):
        library.apply(lab.store,[lab.pid],"finish",preview["token"])
    assert lab.source.exists() and trimmed.exists()
    monkeypatch.setattr(library.subprocess,"run",lambda *a,**k:SimpleNamespace(returncode=0,stderr=b""))
    # This fixture has ten arbitrary bytes for source.mp4. Isolate the archive
    # transaction from encoding, and verify a failed capture preserves the source.
    from vanta_backend.core import fragments
    def fail_capture(*args):
        raise RuntimeError("fragment_failed")
    monkeypatch.setattr(fragments,"capture",fail_capture)
    with pytest.raises(RuntimeError, match="fragment_failed"):
        library.apply(lab.store,[lab.pid],"finish",preview["token"])
    assert lab.source.exists() and trimmed.exists()
    calls = []
    monkeypatch.setattr(fragments,"capture",lambda clip,src: calls.append(clip["id"]))
    library.apply(lab.store,[lab.pid],"finish",preview["token"])
    assert calls
    assert lab.export.exists() and ass.exists() and not trimmed.exists() and not lab.source.exists()
    assert plan(lab,"clean")["projects"][0]["archived"]


@pytest.mark.parametrize("phase",["prepared","committed"])
def test_restart_is_idempotent(lab,phase):
    manifest = plan(lab,"delete")
    op = uuid4().hex
    (library.STAGE/op).mkdir(parents=True)
    with jobs._connect(lab.store.db_path) as db:
        db.execute("INSERT INTO file_operations VALUES(?,?,?,0)",(op,phase,json.dumps(manifest)))
        db.commit()
        for src,tmp,_ in library.entries(op,manifest):
            src.rename(tmp)
            if phase=="prepared":
                break
        library.recover(db)
        library.recover(db)
        assert lab.source.exists()==(phase=="prepared")
        assert lab.export.exists()==(phase=="prepared")


def test_hls_timebase_and_discontinuity():
    base = "https://example.ttvnw.net/vod/playlist.m3u8?temporary=A"
    playlist = "#EXTM3U\n#EXTINF:2.037,\na.ts\n#EXT-X-DISCONTINUITY\n#EXTINF:3.74,\nb.ts\n#EXT-X-ENDLIST"
    rows = stream.parse(playlist,base)
    assert rows[-1].end == Decimal("5.777")
    assert len(list(stream.windows(rows)))==2
    assert stream.descriptor(rows)==stream.descriptor(stream.parse(playlist.replace("a.ts","a.ts?token=B"),base))
    for variant in (playlist.replace("#EXT-X-ENDLIST",""),playlist.replace("a.ts","file:///local.ts"),
                    playlist.replace("a.ts","https://example.org/a.ts"),playlist.replace("a.ts","#EXT-X-KEY:METHOD=AES-128\na.ts")):
        with pytest.raises(stream.StreamError):
            stream.parse(variant,base)


def test_words_and_events_shift_once():
    item = dict(start=1,end=2,words=[dict(start=1.125,end=1.86)],timeline_events=[dict(start=.75,end=1.25)])
    stream.shift(item,10.2)
    assert item["start"]==11.2 and item["words"][0]["start"]==11.325
    assert item["timeline_events"][0]["end"]==11.45


def test_resource_floor_and_cancel(monkeypatch):
    monkeypatch.setattr(resources.shutil,"disk_usage",lambda _:SimpleNamespace(free=2**31))
    monkeypatch.setattr(resources.psutil,"virtual_memory",lambda:SimpleNamespace(available=2**30))
    for mode in resources.MODES:
        monkeypatch.setattr(resources._local,"mode",mode,raising=False)
        with pytest.raises(RuntimeError,match="low_ram"):
            resources.guard()
    event = threading.Event()
    event.set()
    with pytest.raises(jobs.JobCancelledError):
        resources.guard(event)


def test_gemini_unbilled_dpapi_attestation(tmp_path, monkeypatch):
    from vanta_backend.core.secrets import SecretStore
    from vanta_backend.ai.providers import LLMConfig, UnifiedLLMClient, unbilled_key_verified
    monkeypatch.delenv("VANTA_GEMINI_UNBILLED_KEY_SHA256", raising=False)
    store = SecretStore(path=tmp_path / "secrets.dpapi")
    store.set_secret("gemini_api_key", "AIza_UNIT_TEST_A")
    cfg = LLMConfig("hybrid", "gemini", "gemini-3.5-flash", "https://generativelanguage.googleapis.com/v1beta", free_only=True)
    assert not unbilled_key_verified("AIza_UNIT_TEST_A", store)
    assert UnifiedLLMClient(cfg, store).is_available()[0] is False
    import hashlib
    store.set_secret("gemini_unbilled_attestation_sha256", hashlib.sha256(b"AIza_UNIT_TEST_A").hexdigest())
    assert unbilled_key_verified("AIza_UNIT_TEST_A", store) is True
    assert UnifiedLLMClient(cfg, store).is_available()[0] is True
    # Rotating the key must invalidate the previous attestation automatically
    store.set_secret("gemini_api_key", "AIza_UNIT_TEST_B")
    assert not unbilled_key_verified("AIza_UNIT_TEST_B", store)
    assert UnifiedLLMClient(cfg, store).is_available()[0] is False


def test_smart_boundary_joke_stitching():
    g1 = [stream.Segment(Decimal(0), Decimal(120), 0, "https://x.ttvnw.net/0.ts")]
    g2 = [stream.Segment(Decimal(120), Decimal(240), 0, "https://x.ttvnw.net/1.ts")]
    segs = [
        {"start": 109.0, "end": 115.0, "text": "Подожди, подожди! Что это такое?!"},
        {"start": 115.5, "end": 119.5, "text": "Нет нет нет, стоп стоп!"},
        {"start": 120.5, "end": 127.0, "text": "АХАХАХА это лучший момент за стрим!"},
    ]
    moments = []
    stream._stitch_boundary_moments([g1, g2], segs, [{"start": 115.0, "end": 125.0, "laugh": 0.9, "hype": 0.8}], moments, 240.0)
    assert len(moments) == 1 and moments[0]["start"] < 120.0 < moments[0]["end"]
