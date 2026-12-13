import pytest
from fastapi import HTTPException
from vanta_backend.api import studio
from vanta_backend.core import resources
from vanta_backend.video.subtitles import generate_word_highlight_ass


def test_caption_boundary(tmp_path):
    captions = [dict(start=.8,end=4.5,text="Исправлено тест старого MP4"),
                dict(start=5,end=7,text="Баннер",words=[dict(word="Баннер",start=5,end=7)])]
    file = tmp_path/"test.ass"
    generate_word_highlight_ass(dict(segments=captions),0,8,file)
    lines = [s for s in file.read_text(encoding="utf-8-sig").splitlines() if s.startswith("Dialogue")]
    assert any("БАННЕР" in s.upper() for s in lines)
    assert all("БАННЕР" not in s.upper() for s in lines if s.split(",")[1] < "0:00:05.00")


def test_profile_error_and_restore():
    prior = resources.limits()
    with pytest.raises(HTTPException, match="оперативной памяти") as error:
        with resources.profile("max"), studio.errors():
            assert resources.limits()[3] == 2
            raise RuntimeError("low_ram")
    assert "2 ГиБ" in error.value.detail and resources.limits() == prior


def test_duration_invalidated_by_file_change(tmp_path,monkeypatch):
    file = tmp_path/"baked.mp4"
    calls = []
    def probe(path):
        calls.append(path)
        return dict(duration=len(calls), width=1920, height=1080, acodec='aac')
    monkeypatch.setattr(studio.media,"probe_media",probe)
    file.write_bytes(b"a")
    assert studio.fragments.verify(file,1)["duration"] == 1
    assert studio.duration(file) == studio.duration(file) == 1
    assert len(calls) == 1
    file.write_bytes(b"bb")
    assert studio.duration(file) == 2
