"""Local diagnostics without request data, signed URLs, exception arguments or locals."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import traceback

from ..config import LOGS_DIR


def _file(value):
    if not value:
        return None
    name = Path(os.fsdecode(value)).name
    if re.fullmatch(r"[a-zA-Z0-9_.-]{1,90}\.(?:mp4|ts|m4s|wav|raw|json|m3u8|part|tmp)", name):
        return name
    return "<file>"


def record_failure(exc, stage, *, job=None, project=None, window=None):
    detail = f"{type(exc).__name__} · {stage}"
    try:
        from ..native import media
        chain = []
        seen = set()
        current = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            frames = [f"{Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
                      for frame, line in traceback.walk_tb(current.__traceback__)]
            item = dict(type=type(current).__name__, traceback=frames)
            if isinstance(current, OSError):
                win = getattr(current, "winerror", None)
                if current.filename:
                    for part in Path(os.fsdecode(current.filename)).parts:
                        if re.fullmatch(r"(?:chunk|cut)_[a-f0-9]{16}", part):
                            window = part
                item.update(errno=current.errno, winerror=win, file=_file(current.filename),
                            destination=_file(current.filename2))
                if current is exc:
                    detail += f" · WinError {win}" if win else f" · errno {current.errno}"
                    if item["file"]:
                        detail += " · " + item["file"]
                    if win in (32, 33):
                        detail += " · Файл занят. Закройте его и возобновите задание."
                    elif isinstance(exc, PermissionError):
                        detail += " · Проверьте права доступа к файлу и папке."
            chain.append(item)
            current = current.__cause__ or current.__context__
        entry = dict(time=datetime.now(timezone.utc).isoformat(), pid=os.getpid(), job=job,
                     project=project, stage=stage, window=window, exceptions=chain)
        path = media.local(LOGS_DIR / "clipmaster.log")
        with path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        return detail + " · Не удалось записать журнал"
    return detail
