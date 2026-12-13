"""Full-frame Studio media. Only server-owned paths, never cache or render work files."""
import os
from functools import lru_cache
import re
import shutil
import threading
from pathlib import Path
from uuid import uuid4

from ..native import media
from ..native.contract import require
from ..core.jobs import check_cancelled, run_cancellable_subprocess

_LOCK = threading.RLock()
CLEAN = re.compile(r"([a-f0-9]{12})_(\d+)_(\d+)\.mp4")


def folder(clip):
    require(re.fullmatch("[a-f0-9]{12}", clip["id"]), "invalid_clip")
    return media.local(media.project_dir(clip["project_id"]) / "editable")


def bounds(clip):
    spans = clip["timeline"].get("native_plan", {}).get("segments") or [
        dict(start=clip["start_time"], end=clip["end_time"])]
    return min(s["start"] for s in spans), max(s["end"] for s in spans)


def find(clip):
    """Return file, absolute source origin, exclusive end. Never match by title."""
    start, end = bounds(clip)
    for path in folder(clip).glob(clip["id"] + "_*.mp4"):
        m = CLEAN.fullmatch(path.name)
        if m:
            a, b = int(m[2])/1e6, int(m[3])/1e6
            if a <= start+.001 and end <= b+.001 and media.local(path).is_file():
                return path, a, b
    return None


@lru_cache(maxsize=128)
def _probe(path, size, modified, identity):
    return media.probe_media(path)


def metadata(path):
    stat = path.stat()
    return dict(_probe(path, stat.st_size, stat.st_mtime_ns, stat.st_ino))


def verify(path, length):
    info = metadata(path)
    require(info["width"] and info["height"] and info["acodec"] and
            abs(info["duration"] - length) <= .35, "fragment_invalid",
            "Не удалось проверить длительность, видео или звук фрагмента")
    return info


def capture(clip, source, *, window_origin=None, cancel=None, baked=False):
    """Smart already owns a remuxed full-quality window. Full seeks to exact frame."""
    with _LOCK:
        root = folder(clip)
        root.mkdir(exist_ok=True, parents=True)
        if not baked:
            previous = find(clip)
            if previous:
                verify(previous[0], previous[2]-previous[1])
                return previous
        source = media.local(Path(source))
        a, b = bounds(clip)
        with media.open_verified_readonly(source):
            if window_origin is not None or baked:
                first = 0. if baked else window_origin
                last = first + media.probe_media(source)["duration"]
                require(baked or first <= a+.001 and last+.05 >= b, "fragment_short")
            else:
                # ClipPlan rounds to milliseconds. Keep both sides of that conversion.
                first, last = min(round(a,6),round(a,3)), max(round(b,6),round(b,3))
            require(0 <= first < last <= first + 600, "fragment_bounds",
                    "Слишком большой диапазон для короткого исходника")
            suffix = "base" if baked else f"{round(first*1e6)}_{round(last*1e6)}"
            dest = media.local(root / f"{clip['id']}_{suffix}.mp4")
            tmp = media.local(root / f"{uuid4().hex}.tmp.mp4")
            if not dest.exists():
                try:
                    if baked or window_origin is not None:
                        shutil.copyfile(source, tmp)
                    else:
                        result = run_cancellable_subprocess([
                            "ffmpeg", "-nostdin", "-v", "error", "-n", "-ss", str(first),
                            "-i", str(source), "-t", f"{last-first:.6f}", "-map", "0:v:0",
                            "-map", "0:a:0", "-c:v", "libx264", "-preset", "veryfast",
                            "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                            "-movflags", "+faststart", str(tmp)], cancel_event=cancel)
                        require(not result.returncode, "fragment_failed", "Проверьте свободное место и доступ к записи")
                    check_cancelled(cancel)
                    verify(tmp, last-first)
                    with tmp.open("rb+") as f:
                        os.fsync(f.fileno())
                    tmp.rename(dest)
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                verify(dest, last-first)
            return dest, first, last
