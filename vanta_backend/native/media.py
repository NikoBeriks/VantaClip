"""Read-only projections and local media boundary."""
import base64
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import io
import json
import msvcrt
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time

from PIL import Image, ImageDraw

from ..config import PROJECTS_DIR, EXPORTS_DIR, DATA_DIR
from ..ingest.downloader import probe_media
from .contract import require

VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
VOD = re.compile(r"https://(?:(?:www\.)?twitch\.tv/videos/[0-9]{1,20}|(?:(?:www\.)?youtube\.com/watch\?v=|youtu\.be/)[a-zA-Z0-9_-]{11})")
PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
DECODER = threading.BoundedSemaphore(1)

# Win32 constants for TOCTOU-hardened handle opening (note: does not isolate against
# processes running under the same Windows user account, which share user-level privileges).
_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x00000001
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_VOLUME_NAME_DOS = 0x0
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", _FILETIME),
        ("ftLastAccessTime", _FILETIME),
        ("ftLastWriteTime", _FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]


if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CreateFileW = _k32.CreateFileW
    _CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _CreateFileW.restype = wintypes.HANDLE

    _GetFileInformationByHandle = _k32.GetFileInformationByHandle
    _GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)]
    _GetFileInformationByHandle.restype = wintypes.BOOL

    _GetFinalPathNameByHandleW = _k32.GetFinalPathNameByHandleW
    _GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    _GetFinalPathNameByHandleW.restype = wintypes.DWORD

    _CloseHandle = _k32.CloseHandle
    _CloseHandle.argtypes = [wintypes.HANDLE]
    _CloseHandle.restype = wintypes.BOOL


def _strip_dos_prefix(raw: str) -> str:
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[8:]
    if raw.startswith("\\\\?\\"):
        return raw[4:]
    return raw


@contextmanager
def open_verified_readonly(path: Path, roots: list[Path] | None = None):
    """Open a regular local file on Windows with TOCTOU mitigation:
    - Uses FILE_FLAG_OPEN_REPARSE_POINT so a swapped symlink/junction is opened itself and rejected.
    - Uses FILE_SHARE_READ only (denies concurrent write/delete/rename while open).
    - Verifies attributes, link count == 1, and GetFinalPathNameByHandleW against expected path & roots.
    Yields a Python binary file object backed by the verified OS handle.
    """
    p = local(path)
    if roots is not None:
        require(any(p == r or p.is_relative_to(r) for r in roots), "access_denied")
    if os.name != "nt":
        require(p.is_file() and p.stat().st_nlink == 1, "unavailable")
        with p.open("rb") as f:
            yield f
        return

    handle = _CreateFileW(
        str(p),
        _GENERIC_READ,
        _FILE_SHARE_READ,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle in (None, 0, _INVALID_HANDLE_VALUE):
        raise_code = "unavailable"
        require(False, raise_code)
    fd = None
    try:
        info = _BY_HANDLE_FILE_INFORMATION()
        require(bool(_GetFileInformationByHandle(handle, ctypes.byref(info))), "unavailable")
        require(not (info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT), "reparse_point")
        require(not (info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY), "unavailable")
        require(info.nNumberOfLinks == 1, "hard_link")

        buf_len = _GetFinalPathNameByHandleW(handle, None, 0, _VOLUME_NAME_DOS)
        require(buf_len > 0, "invalid_path")
        buf = ctypes.create_unicode_buffer(buf_len + 1)
        written = _GetFinalPathNameByHandleW(handle, buf, buf_len + 1, _VOLUME_NAME_DOS)
        require(written > 0, "invalid_path")
        final_path = Path(_strip_dos_prefix(buf.value))
        require(os.path.normcase(str(final_path)) == os.path.normcase(str(p)), "invalid_path")
        if roots is not None:
            require(any(final_path == r or final_path.is_relative_to(r) for r in roots), "access_denied")

        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None  # Ownership transferred to fd / Python file object
        with os.fdopen(fd, "rb") as f:
            fd = None
            yield f
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        elif handle not in (None, 0, _INVALID_HANDLE_VALUE):
            _CloseHandle(handle)


def reserved(value):
    if hasattr(os.path,"isreserved"):
        return os.path.isreserved(str(value))
    return Path(value).is_reserved()


def local(value):
    """Reject device paths, alternate streams, relative paths and existing reparse points."""
    p = Path(value)
    require(p.is_absolute() and re.fullmatch("[A-Za-z]:", p.drive) and ".." not in p.parts, "invalid_path")
    for item in [*reversed(p.parents), p]:
        if item.name:
            require(not re.search(r'[:*?"<>|\x00-\x1f]', item.name) and not item.name.endswith((" ", "."))
                    and not reserved(item), "invalid_path")
        try:
            attrs = item.lstat()
        except FileNotFoundError:
            continue
        require(not attrs.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, "reparse_point")
        require(not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink == 1, "hard_link")
    require(p.resolve() == p, "invalid_path")
    return p


def inside(path, root):
    require(path.is_relative_to(root), "access_denied")
    return local(path)


def project_dir(pid):
    require(bool(PROJECT_ID_RE.fullmatch(pid)) and not reserved(pid), "invalid_project")
    return inside(PROJECTS_DIR / pid, DATA_DIR)


def media_file(value, roots):
    p = Path(value)
    require(p.suffix.lower() in VIDEO and any(p == r or p.is_relative_to(r) for r in roots), "access_denied")
    with open_verified_readonly(p, roots) as f:
        header = f.read(12)
    require(header[4:8] == b"ftyp" or header.startswith(b"\x1aE\xdf\xa3"), "unsupported_container")
    return local(p)


def video(p, roots):
    require(p.get("video_path"), "unavailable")
    return media_file(p["video_path"], [project_dir(p["id"]), *roots])


def load(p, name, default=None):
    f = local(project_dir(p["id"]) / name)
    if not f.is_file() and default is not None:
        return default
    with open_verified_readonly(f, [project_dir(p["id"])]) as fh:
        return json.loads(fh.read().decode("utf-8"))


def pick(obj, keys):
    return {k: obj[k] for k in keys.split() if k in obj}


def page(rows, args):
    offset, limit = args["offset"], args["limit"]
    return dict(items=rows[offset:offset+limit], offset=offset, total=len(rows))


def project_summary(p):
    return dict(**pick(p, "id title platform duration game_hint updated_at"),
                assets={k: bool(p.get(k + "_path")) for k in ("video", "audio", "chat", "transcript")},
                moments=len(p["moments"]))


def evidence(p, name, a):
    moments = p["moments"]
    if name in ("find_moments", "get_moment", "get_moment_context", "compare_moments"):
        require(moments, "unavailable", "No ranked candidates. Check analyze_stream result")
        rows = [dict(moment_index=i, **pick(m, "title start end score game text reasons score_breakdown "
                    "modality_scores explanation visual timeline_events moment_category edit_plan categories axes axis_evidence evidence beats confidence director reason analysis_version"))
                for i, m in enumerate(moments)]
        if name == "find_moments":
            q = (a["query"] or "").casefold()
            return page([m for m in rows if q in str(m).casefold()], a)
        if name == "compare_moments":
            return {"items": [rows[i] for i in a["indices"]]}
        m = rows[a["moment_index"]]
        if name == "get_moment":
            return m
        start, end = max(0, m["start"]-a["padding"]), min(p["duration"], m["end"]+a["padding"])
        end = min(start+120, end)
        a = dict(start=start, seconds=end-start, offset=0, limit=50)
        return dict(moment=m, start=start, end=end, transcript=speech(p, a, False),
                    events=events(p, a, {"audio_event", "vad", "scene", "visual", "ocr", "face", "chat"}))
    if name == "get_chat_events":
        rows = [pick(m, "offset_sec text emotes") for m in load(p, "chat.json", [])
                if a["start"] <= m["offset_sec"] < a["start"] + a["seconds"]]
        require(rows, "unavailable")
        return page(rows, a)
    if name in ("get_audio_events", "get_visual_events"):
        return events(p, a, {"audio_event", "vad"} if name == "get_audio_events" else {"scene", "visual", "ocr", "face", "game"})
    return speech(p, a, name == "get_word_timestamps")


def speech(p, a, words):
    segs = load(p, "transcript.json", {}).get("segments", [])
    items = (w for s in segs for w in s.get("words") or []) if words else iter(segs)
    fields = "start end word text words" if a.get("_phrase_words") and not words else "start end word text"
    rows = [pick(item, fields) for item in items
            if item["end"] > a["start"] and item["start"] < a["start"] + a["seconds"]]
    return page(rows, a) if rows else {"state": "unavailable"}


def events(p, a, modalities):
    data = load(p, "timeline_events.json", [])
    scope = "analysis"
    if not data:
        scope = "candidates"
        data = [e for m in p["moments"] for e in m.get("timeline_events", [])]
    rows = [pick(e, "start end label modality confidence") for e in data if e["modality"] in modalities
            and e["end"] >= a["start"] and e["start"] < a["start"] + a["seconds"]]
    return dict(scope=scope, **page(rows, a)) if rows else {"state": "unavailable"}


def jpeg(im):
    stream = io.BytesIO()
    im.save(stream, "JPEG", quality=78)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def _batch_frames(file, times, until):
    """Reuse one demuxer and decoder for all seeks, using presentation time for VFR."""
    import av
    import math
    result = {}
    with av.open(file, mode="r") as source:
        track = source.streams.video[0]
        track.thread_count = 2
        origin = (source.start_time or 0) / 1e6
        for t in sorted(set(times)):
            if not math.isfinite(t) or t<0 or time.monotonic()>until:
                raise ValueError
            source.seek(int((t+origin)/track.time_base),stream=track,backward=True)
            for frame in source.decode(track):
                if time.monotonic()>until:
                    raise TimeoutError
                if frame.time is not None and frame.time-origin>=t-.001:
                    scale = min(480/frame.width,270/frame.height)
                    w,h = max(1,round(frame.width*scale)),max(1,round(frame.height*scale))
                    tile = frame.reformat(width=w,height=h,format="rgb24").to_image()
                    image = Image.new("RGB",(480,270))
                    image.paste(tile,((480-w)//2,(270-h)//2))
                    result[t] = image
                    break
            if t not in result:
                raise ValueError
    return [result[t] for t in times]


def frames(path, times, sheet=False):
    require(DECODER.acquire(False), "decoder_busy")
    try:
        until = time.monotonic() + 23
        images = []
        # Hold a verified read-shared handle (FILE_SHARE_READ only) during decode to
        # prevent concurrent rename/delete/write swaps while ffmpeg reads the file.
        with open_verified_readonly(Path(path)) as file:
            if len(times)>1 and Path(path).suffix.lower()==".mp4":
                try:
                    images = _batch_frames(file,times,until)
                except (ImportError,ValueError,TypeError,AttributeError,OSError,IndexError):
                    images = []
            for t in ([] if images else times):
                raw = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                    "-threads", "2", "-ss", f"{t:.4f}", "-i", str(path), "-frames:v", "1",
                    "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                    "-f", "image2pipe", "-vcodec", "mjpeg", "-"], timeout=max(.1, until-time.monotonic()),
                    creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL)
                require(raw, "frame_unavailable")
                images.append(Image.open(io.BytesIO(raw)).convert("RGB"))
        if sheet:
            grid = Image.new("RGB", (480*min(3, len(times)), 292*((len(times)+2)//3)))
            draw = ImageDraw.Draw(grid)
            for i, im in enumerate(images):
                x, y = 480*(i % 3), 292*(i//3)
                grid.paste(im, (x, y))
                draw.text((x+4, y+272), f"{times[i]:.3f}s")
            images = [grid]
        return dict(requested_seconds=times, _images=[jpeg(im) for im in images])
    finally:
        DECODER.release()

