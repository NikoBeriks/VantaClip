"""Background live stream monitor for Twitch, Kick, and YouTube channels."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from typing import Any, Callable

from ..core.jobs import JobStore

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def check_channel_latest(platform: str, channel: str) -> dict[str, Any]:
    """Check if a channel is live or has a new VOD via yt-dlp."""
    ch = channel.strip().lstrip("@")
    if platform == "twitch":
        url = f"https://www.twitch.tv/{ch}/videos?filter=archives&sort=time"
    elif platform == "kick":
        url = f"https://kick.com/{ch}"
    else:
        url = f"https://www.youtube.com/@{ch}/streams"

    try:
        out = subprocess.check_output(
            ["yt-dlp", "--dump-json", "--playlist-items", "1", url],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=25,
            creationflags=NO_WINDOW,
        )
        data = json.loads(out.splitlines()[0])
        return {
            "ok": True,
            "stream_id": str(data.get("id", "")),
            "title": data.get("title", ""),
            "url": data.get("webpage_url") or url,
            "is_live": bool(data.get("is_live", False)),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:180]}


class StreamMonitorService:
    """Periodic background watcher that queues new streams/VODs."""

    def __init__(self, store: JobStore, on_new_vod: Callable[[str, str], None], interval_sec: int = 120):
        self.store = store
        self.on_new_vod = on_new_vod
        self.interval_sec = max(30, interval_sec)
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="vanta-monitor")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def is_paused(self) -> bool:
        return self._paused.is_set()

    def check_once(self, force_reprocess: bool = False) -> list[dict[str, Any]]:
        results = []
        for m in self.store.list_monitors():
            if not m.get("enabled"):
                continue
            res = check_channel_latest(m["platform"], m["channel"])
            self.store.update_monitor(
                m["id"],
                last_checked=time.time(),
                status="online" if res.get("is_live") else ("ok" if res.get("ok") else "error"),
            )
            sid = str(res.get("stream_id") or "")
            already_done = self.store.is_stream_processed(sid) if sid else False
            if res.get("ok") and sid and (force_reprocess or (sid != m.get("last_stream_id") and not already_done)):
                self.store.update_monitor(m["id"], last_stream_id=sid)
                if m.get("auto_process") and not res.get("is_live"):
                    self.store.mark_stream_processed(sid, m["platform"], m["channel"], res["url"], res.get("title", ""))
                    self.on_new_vod(res["url"], m["platform"])
            results.append({"channel": m["channel"], "already_processed": already_done, **res})
        return results

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_sec):
            if self._paused.is_set():
                continue
            try:
                self.check_once()
            except Exception:
                pass
