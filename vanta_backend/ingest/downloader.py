"""Video, audio, and chat ingestion for Twitch, YouTube, Kick, and local files."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from ..config import PROJECTS_DIR, ensure_dirs
from ..core.resources import limits, guard
from ..core.jobs import JobCancelledError, check_cancelled, kill_process_tree, run_cancellable_subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ProgressCb = Callable[[float, str], None]

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_PUBLIC_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"


def detect_platform(source: str) -> str:
    """Detect source platform from URL or local file path."""
    s = source.strip().lower()
    if s.startswith("http://") or s.startswith("https://"):
        host = urlparse(s).netloc
        if "twitch.tv" in host:
            return "twitch"
        if "youtube.com" in host or "youtu.be" in host:
            return "youtube"
        if "kick.com" in host:
            return "kick"
        return "web"
    return "local"


def probe_media(path: Path) -> dict[str, Any]:
    """Probe duration, resolution, fps, and codecs via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    out = subprocess.check_output(cmd, text=True, encoding="utf-8", errors="replace", stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30)
    info = json.loads(out)
    duration = float(info.get("format", {}).get("duration", 0.0) or 0.0)
    vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    astream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    fps_raw = str(vstream.get("r_frame_rate", "30/1"))
    try:
        num, den = fps_raw.split("/")
        fps = float(num) / max(float(den), 1.0)
    except Exception:
        fps = 30.0
    return {
        "duration": duration,
        "width": int(vstream.get("width", 0) or 0),
        "height": int(vstream.get("height", 0) or 0),
        "fps": round(fps, 3),
        "vcodec": vstream.get("codec_name", ""),
        "acodec": astream.get("codec_name", ""),
        "color_space": vstream.get("color_space", ""),
    }


def extract_audio_wav(
    video_path: Path,
    audio_out: Path,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Extract 16 kHz mono PCM WAV for low-memory Whisper & audio analysis."""
    if audio_out.exists() and audio_out.stat().st_size > 1024:
        return audio_out
    check_cancelled(cancel_event)
    tmp_out = audio_out.with_name(audio_out.stem + ".tmp.wav")
    tmp_out.unlink(missing_ok=True)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(tmp_out),
    ]
    try:
        res = run_cancellable_subprocess(cmd, cancel_event=cancel_event)
        if res.returncode != 0 or not tmp_out.exists():
            raise RuntimeError(f"ffmpeg audio extraction failed ({res.returncode})")
        os.replace(tmp_out, audio_out)
        return audio_out
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise


def fetch_url_metadata(url: str) -> dict[str, Any]:
    """Fetch VOD/video metadata using yt-dlp without downloading media."""
    cmd = ["yt-dlp", "--ignore-config", "--dump-json", "--no-playlist", url]
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, creationflags=NO_WINDOW, timeout=45)
    data = json.loads(out.splitlines()[0])
    chapters = data.get("chapters") or []
    game_hint = "auto"
    joined_ch = " ".join(str(c.get("title", "")).lower() for c in chapters)
    if "counter-strike" in joined_ch or "cs2" in joined_ch:
        game_hint = "cs2"
    elif "minecraft" in joined_ch:
        game_hint = "minecraft"
    from .stream import VOD, author_fields
    match = VOD.fullmatch(url)
    return {
        "author": author_fields(match[1],data) if match else {},
        "id": data.get("id", ""),
        "title": data.get("title", "Untitled Stream"),
        "uploader": data.get("uploader", ""),
        "duration": float(data.get("duration") or 0.0),
        "chapters": chapters,
        "game_hint": game_hint,
        "platform": detect_platform(url),
    }


def download_twitch_chat(
    vod_url: str,
    out_json: Path,
    max_pages: int = 2500,
    progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Download full Twitch VOD chat comments via public GQL API (Clean Room) with caching."""
    done_marker = out_json.with_suffix(".done")
    if out_json.exists() and out_json.stat().st_size > 2 and done_marker.exists():
        try:
            return json.loads(out_json.read_text(encoding="utf-8"))
        except Exception:
            pass

    m = re.search(r"twitch\.tv/videos/(\d+)", vod_url)
    if not m:
        out_json.write_text("[]", encoding="utf-8")
        done_marker.write_text("ok", encoding="utf-8")
        return []
    video_id = m.group(1)

    headers = {
        "Client-ID": TWITCH_PUBLIC_CLIENT_ID,
        "Content-Type": "application/json",
    }
    query = """
    query($videoID: ID!, $cursor: Cursor, $offset: Int) {
      video(id: $videoID) {
        comments(after: $cursor, contentOffsetSeconds: $offset) {
          edges {
            cursor
            node {
              contentOffsetSeconds
              commenter { displayName }
              message {
                fragments {
                  text
                  emote { emoteID }
                }
              }
            }
          }
          pageInfo { hasNextPage }
        }
      }
    }
    """
    comments: list[dict[str, Any]] = []
    cursor: str | None = None
    session = requests.Session()
    retries_left = 3
    for page in range(max_pages):
        check_cancelled(cancel_event)
        variables: dict[str, Any] = {"videoID": video_id}
        if cursor:
            variables["cursor"] = cursor
        else:
            variables["offset"] = 0
        try:
            resp = session.post(
                TWITCH_GQL_URL,
                headers=headers,
                json={"query": query, "variables": variables},
                timeout=15,
            )
            if resp.status_code != 200:
                if retries_left > 0:
                    retries_left -= 1
                    continue
                break
            payload = resp.json()
            comm = (((payload.get("data") or {}).get("video") or {}).get("comments")) or {}
            edges = comm.get("edges") or []
            if not edges:
                break
            retries_left = 3
            for edge in edges:
                node = edge.get("node") or {}
                frags = (node.get("message") or {}).get("fragments") or []
                text = "".join(str(f.get("text") or "") for f in frags).strip()
                emotes = [f["emote"]["emoteID"] for f in frags if f.get("emote")]
                comments.append(
                    {
                        "offset_sec": float(node.get("contentOffsetSeconds") or 0.0),
                        "user": ((node.get("commenter") or {}).get("displayName") or "anon"),
                        "text": text,
                        "emotes": len(emotes),
                    }
                )
                cursor = edge.get("cursor")
            if progress_cb and page % 10 == 0:
                last_off = comments[-1]["offset_sec"] if comments else 0.0
                progress_cb(0.75, f"Загрузка чата Twitch: {len(comments)} сообщ. ({int(last_off)}с)")
            if not (comm.get("pageInfo") or {}).get("hasNextPage"):
                break
        except Exception:
            if retries_left > 0:
                retries_left -= 1
                continue
            break

    out_json.write_text(json.dumps(comments, ensure_ascii=False), encoding="utf-8")
    done_marker.write_text("ok", encoding="utf-8")
    return comments


def ingest_source(
    project_id: str,
    source: str,
    progress_cb: ProgressCb | None = None,
    max_height: int = 720,
    download_section: tuple[float, float] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Download or import video, extract 16 kHz WAV audio, and fetch chat if Twitch."""
    ensure_dirs()
    proj_dir = PROJECTS_DIR / project_id
    proj_dir.mkdir(parents=True, exist_ok=True)
    platform = detect_platform(source)

    video_path = proj_dir / "source.mp4"
    audio_path = proj_dir / "audio_16k.wav"
    chat_path = proj_dir / "chat.json"
    meta: dict[str, Any] = {"title": Path(source).stem if platform == "local" else "Stream VOD", "game_hint": "auto"}

    if platform == "local":
        src_path = Path(source)
        if not src_path.exists():
            raise FileNotFoundError(f"Local video file not found: {source}")
        video_path = src_path
        if progress_cb:
            progress_cb(0.5, "Probing local video...")
    else:
        if progress_cb:
            progress_cb(0.05, f"Fetching {platform} metadata...")
        try:
            meta = fetch_url_metadata(source)
        except Exception:
            pass

        if not (video_path.exists() and video_path.stat().st_size > 100_000):
            check_cancelled(cancel_event)
            if progress_cb:
                progress_cb(0.15, f"Downloading video from {platform}...")
            fmt = f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={max_height}][ext=mp4]/best[height<={max_height}]/best"
            cmd = [
                "yt-dlp",
                "--ignore-config",
                "--no-playlist",
                "--continue",
                "--concurrent-fragments",
                str(limits()[0]),
                "--newline",
                "-f",
                fmt,
                "--merge-output-format",
                "mp4",
                "-o",
                str(video_path),
            ]
            if download_section is not None:
                s_t, e_t = download_section
                cmd.extend(["--download-sections", f"*{int(s_t)}-{int(e_t)}"])
            cmd.extend(["--",source])
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=NO_WINDOW,
            )
            assert proc.stdout is not None
            stop_watch = threading.Event()
            if cancel_event is not None:
                def _watch():
                    while not stop_watch.wait(0.1):
                        if cancel_event.is_set():
                            kill_process_tree(proc)
                            return
                threading.Thread(target=_watch, daemon=True).start()
            try:
                for line in proc.stdout:
                    check_cancelled(cancel_event)
                    guard(cancel_event)
                    m = re.search(r"(\d+(?:\.\d+)?)%", line)
                    if m and progress_cb:
                        pct = min(float(m.group(1)) / 100.0, 1.0)
                        progress_cb(0.15 + pct * 0.55, f"Downloading: {pct * 100:.1f}%")
            except BaseException:
                stop_watch.set()
                kill_process_tree(proc)
                raise
            finally:
                stop_watch.set()
            rc = proc.wait()
            check_cancelled(cancel_event)
            if rc != 0 or not video_path.exists():
                raise RuntimeError(f"yt-dlp failed with exit code {rc}")

        if platform == "twitch":
            check_cancelled(cancel_event)
            if progress_cb:
                progress_cb(0.75, "Downloading Twitch chat...")
            download_twitch_chat(source, chat_path, progress_cb=progress_cb, cancel_event=cancel_event)
        else:
            if not chat_path.exists():
                chat_path.write_text("[]", encoding="utf-8")

    if not chat_path.exists():
        chat_path.write_text("[]", encoding="utf-8")

    check_cancelled(cancel_event)
    if progress_cb:
        progress_cb(0.85, "Extracting 16 kHz mono audio...")
    extract_audio_wav(video_path, audio_path, cancel_event=cancel_event)
    media_info = probe_media(video_path)

    if progress_cb:
        progress_cb(1.0, "Ingestion complete")

    return {
        "platform": platform,
        "title": meta.get("title", "Stream VOD"),
        "author": meta.get("author",{}),
        "game_hint": meta.get("game_hint", "auto"),
        "chapters": meta.get("chapters", []),
        "video_path": str(video_path),
        "audio_path": str(audio_path),
        "chat_path": str(chat_path),
        "media_info": media_info,
    }
