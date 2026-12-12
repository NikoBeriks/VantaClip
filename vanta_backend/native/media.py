"""Read-only projections and local media boundary."""
import base64
import io
import json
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
DECODER = threading.BoundedSemaphore(1)


def local(value):
    """Reject device paths, alternate streams, relative paths and existing reparse points."""
    p = Path(value)
    require(p.is_absolute() and re.fullmatch("[A-Za-z]:", p.drive) and ".." not in p.parts, "invalid_path")
    for item in [*reversed(p.parents), p]:
        if item.name:
            require(not re.search(r'[:*?"<>|\x00-\x1f]', item.name) and not item.name.endswith((" ", "."))
                    and not os.path.isreserved(str(item)), "invalid_path")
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
    require(re.fullmatch("[a-f0-9]{12}", pid), "invalid_project")
    return inside(PROJECTS_DIR / pid, DATA_DIR)


def media_file(value, roots):
    p = Path(value)
    require(p.suffix.lower() in VIDEO and any(p == r or p.is_relative_to(r) for r in roots), "access_denied")
    p = local(p)
    require(p.is_file() and p.stat().st_nlink == 1, "unavailable")
    with p.open("rb") as f:
        header = f.read(12)
    require(header[4:8] == b"ftyp" or header.startswith(b"\x1aE\xdf\xa3"), "unsupported_container")
    return p


def video(p, roots):
    require(p.get("video_path"), "unavailable")
    return media_file(p["video_path"], [project_dir(p["id"]), *roots])


def load(p, name, default=None):
    f = local(project_dir(p["id"]) / name)
    if not f.is_file() and default is not None:
        return default
    require(f.is_file() and f.stat().st_nlink == 1, "unavailable")
    return json.loads(f.read_text(encoding="utf-8"))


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
                    "modality_scores explanation visual timeline_events moment_category edit_plan"))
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
    rows = [pick(item, "start end word text") for item in items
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


def frames(path, times, sheet=False):
    require(DECODER.acquire(False), "decoder_busy")
    try:
        until = time.monotonic() + 23
        images = []
        for t in times:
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

