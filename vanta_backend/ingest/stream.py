"""Finite public Twitch HLS only. Signed URLs live in memory until the next playlist refresh."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import wave
import psutil
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import urljoin, urlsplit

import httpx

from ..config import BASE_DIR
from ..core.clipmaster_errors import record_failure
from ..core.jobs import check_cancelled, kill_process_tree, run_cancellable_subprocess
from ..core.resources import guard, limits, profile
from ..core.hardware import _query_nvidia_smi
from ..native import media
from ..native.bridge import atomic
from .downloader import probe_media

VOD = re.compile(r"https://(?:www\.)?twitch\.tv/videos/([0-9]{1,20})(?:[?#].*)?")
NO_WINDOW = getattr(subprocess,"CREATE_NO_WINDOW",0)
TEMP = re.compile(r"(?:(?:a_)?\d+\.(?:ts|mp4|m4s)(?:\.part)?|(?:a_)?init_\d+\.mp4(?:\.part)?|(?:audio_)?input\.m3u8|audio_16k(?:\.tmp)?\.wav|proxy\.mp4|frames\.raw|cut\.mp4)")
SAFE_SEG_NAME = re.compile(r"^[a-zA-Z0-9_]+\.(?:ts|mp4|m4s)$")
MAP_URI_RE = re.compile(r'URI="([^"]+)"')
WORKER = BASE_DIR / "bin" / "vanta-stream-worker.exe"


def _probe_window(path):
    # Local, just-remuxed MP4. Read container metadata in-process when PyAV is available.
    try:
        import av
        with av.open(str(path), format="mp4") as container:
            return dict(vcodec=container.streams.video[0].codec_context.name,
                        acodec=container.streams.audio[0].codec_context.name,
                        duration=container.duration / av.time_base)
    except (ImportError, OSError, IndexError, TypeError, ValueError, AttributeError):
        return probe_media(path)


def _prefetch_allowed(mode, limit, root, cuda):
    if mode not in ("balanced","max") or not cuda or limit < 256*2**20:
        return False
    if (psutil.cpu_count() or 1) < 4 or psutil.cpu_percent() >= 90:
        return False
    if psutil.virtual_memory().available < (2.5 if mode=="max" else 3)*2**30:
        return False
    if shutil.disk_usage(root).free < limit + 512*2**20:
        return False
    gpu = _query_nvidia_smi()
    return bool(gpu and gpu[2] >= 1024)


class StreamError(RuntimeError):
    pass


def checked(url):
    u = urlsplit(url)
    if (u.scheme != "https" or u.username is not None or u.password is not None or u.port not in (443,None)
            or not (u.hostname or "").endswith((".ttvnw.net",".twitch.tv",".cloudfront.net",".twitchcdn.net"))):
        raise StreamError("Недопустимый адрес сегмента Twitch")
    return url


@dataclass(frozen=True)
class Segment:
    start: Decimal
    end: Decimal
    epoch: int
    url: str
    map_url: str | None = None


def parse(text, base):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U" or "#EXT-X-ENDLIST" not in lines:
        raise StreamError("Требуется завершённая VOD-запись Twitch (отсутствует EXT-X-ENDLIST).")
    start, epoch, pending, current_map = Decimal(0), 0, None, None
    segments = []
    unsupported_reasons = {
        "#EXT-X-KEY:": "Зашифрованный HLS (EXT-X-KEY / DRM) не поддерживается в Smart Streaming. Используйте Full Download.",
        "#EXT-X-BYTERANGE:": "HLS с байтовыми диапазонами (EXT-X-BYTERANGE) не поддерживается в Smart Streaming. Используйте Full Download.",
        "#EXT-X-GAP": "HLS содержит пропуски (EXT-X-GAP) и не поддерживается в Smart Streaming. Используйте Full Download.",
        "#EXT-X-STREAM-INF:": "Получен мастер-плейлист вместо медиа-плейлиста HLS. Используйте Full Download.",
        "#EXT-X-PART:": "Низколатентный LL-HLS (EXT-X-PART) не поддерживается в Smart Streaming. Используйте Full Download.",
        "#EXT-X-SKIP:": "Дельта-плейлист HLS (EXT-X-SKIP) не поддерживается в Smart Streaming. Используйте Full Download.",
    }
    for line in lines[1:]:
        for prefix, reason in unsupported_reasons.items():
            if line.startswith(prefix):
                raise StreamError(reason)
        if line.startswith("#EXT-X-MAP:"):
            if "BYTERANGE=" in line.upper():
                raise StreamError("Инициализация HLS (EXT-X-MAP) с BYTERANGE не поддерживается в Smart Streaming. Используйте Full Download.")
            m = MAP_URI_RE.search(line)
            if not m:
                raise StreamError("Некорректный тег EXT-X-MAP в плейлисте HLS.")
            current_map = checked(urljoin(base, m.group(1)))
        elif line == "#EXT-X-DISCONTINUITY":
            epoch += 1
        elif line.startswith("#EXTINF:"):
            try:
                pending = Decimal(line.split(":",1)[1].split(",")[0])
            except InvalidOperation:
                raise StreamError("Некорректный EXTINF") from None
            if not pending.is_finite() or not 0 < pending <= 60:
                raise StreamError("Некорректная длительность сегмента")
        elif not line.startswith("#"):
            if not pending:
                raise StreamError("Отсутствует EXTINF")
            segments.append(Segment(start,start+pending,epoch,checked(urljoin(base,line)),current_map))
            start += pending
            pending = None
    if not segments or pending:
        raise StreamError("Пустой или незавершённый плейлист")
    return segments


def windows(segments, seconds=120):
    group = []
    for s in segments:
        if group and (group[0].epoch != s.epoch or s.end - group[0].start > seconds or len(group) >= 128):
            yield group
            group = []
        group.append(s)
    if group:
        yield group


def descriptor(rows):
    return [(str(s.start),str(s.end),s.epoch) for s in rows]


def _vod_info(source, cancel):
    # No browser cookies or yt-dlp configuration. Keep signed manifests off argv/logs.
    proc = subprocess.Popen(["yt-dlp","--ignore-config","--no-playlist","--skip-download",
                             "--socket-timeout","12","--retries","1","-J","--",source],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    until = time.monotonic()+60
    try:
        while True:
            check_cancelled(cancel)
            try:
                raw,_ = proc.communicate(timeout=.3)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic()>until:
                    raise StreamError("Тайм-аут получения сведений о VOD")
    finally:
        if proc.poll() is None:
            kill_process_tree(proc)
    if proc.returncode:
        raise ConnectionError("Twitch VOD недоступен. Проверьте сеть и права доступа.")
    return json.loads(raw)


_metadata_lock = threading.Lock()
_metadata = {}
_slots = threading.BoundedSemaphore(2)


def author_fields(vod, data):
    def image(value):
        parsed = urlsplit(str(value or ""))
        if parsed.scheme=="https" and (parsed.hostname or "").endswith((".ttvnw.net",".jtvnw.net",".twitchcdn.net")):
            return value
        return ""
    name = str(data.get("uploader") or data.get("channel") or "")[:100]
    profile = re.fullmatch(r"https://(?:www\.)?twitch\.tv/([a-zA-Z0-9_]{1,25})/?", data.get("uploader_url") or "")
    login = next((str(x).lower() for x in (profile and profile[1],data.get("uploader_id"),name)
                  if x and not str(x).isdigit() and re.fullmatch(r"[a-zA-Z0-9_]{1,25}",str(x))),"")
    return dict(vod=vod,login=login,display_name=name,channel="https://www.twitch.tv/"+login if login else "",
                title=str(data.get("title") or "")[:256],duration=data.get("duration"),
                date=data.get("upload_date"),avatar=image(data.get("uploader_thumbnail") or data.get("channel_thumbnail")),
                thumbnail=image(data.get("thumbnail")))


def _with_avatar(vod, data):
    fields = author_fields(vod, data)
    if fields["avatar"] or not fields["login"]:
        return fields
    try:
        # Anonymous public VOD data only. Never use a user's token or cookies.
        from yt_dlp import YoutubeDL
        from yt_dlp.extractor.twitch import TwitchVodIE
        with YoutubeDL({"quiet":True}, auto_init=False) as client:
            client_id = TwitchVodIE(client)._CLIENT_ID
        response = httpx.post("https://gql.twitch.tv/gql", timeout=3, trust_env=False,
            headers={"Client-ID": client_id},
            json={"query":"query($id:ID!){video(id:$id){owner{login profileImageURL(width:150)}}}",
                  "variables":{"id":vod}})
        response.raise_for_status()
        owner = response.json()["data"]["video"]["owner"]
        if owner["login"].lower() == fields["login"]:
            fields["avatar"] = author_fields(vod, {"uploader_thumbnail":owner["profileImageURL"]})["avatar"]
    except (httpx.HTTPError, ImportError, AttributeError, KeyError, TypeError, ValueError):
        pass  # An unavailable avatar must not block import.
    return fields


def vod_metadata(source, fetch=True):
    match = VOD.fullmatch(source)
    if not match:
        return {}
    vod = match[1]
    with _metadata_lock:
        cached = _metadata.get(vod)
        if cached and time.monotonic()-cached[0]<900:
            return dict(cached[1])
    if not fetch:
        return {}
    if not _slots.acquire(blocking=False):
        raise StreamError("Дождитесь загрузки данных")
    try:
        fields = _with_avatar(vod,_vod_info("https://www.twitch.tv/videos/"+vod,None))
        with _metadata_lock:
            if len(_metadata)>=32:
                _metadata.pop(next(iter(_metadata)))
            _metadata[vod] = time.monotonic(),fields
        return fields
    finally:
        _slots.release()


def discover(source, cancel):
    data = _vod_info(source,cancel)
    match = VOD.fullmatch(source)
    if match:
        fields = vod_metadata(source, fetch=False) or _with_avatar(match[1],data)
        with _metadata_lock:
            if len(_metadata)>=32:
                _metadata.pop(next(iter(_metadata)))
            _metadata[match[1]] = time.monotonic(),fields
    formats = [f for f in data.get("formats",[]) if f.get("protocol","").startswith("m3u8")]
    muxed = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") != "none" and f.get("height")]
    if muxed:
        muxed.sort(key=lambda f:(f["height"], f.get("fps") or 0, f.get("tbr") or 0))
        return data.get("title","Twitch VOD"), min(muxed,key=lambda f:abs(f["height"]-360)), muxed[-1], None
    # Support separate video-only + audio-only HLS variants
    video_only = [f for f in formats if f.get("vcodec") != "none" and f.get("acodec") == "none" and f.get("height")]
    audio_only = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]
    if video_only and audio_only:
        video_only.sort(key=lambda f:(f["height"], f.get("fps") or 0, f.get("tbr") or 0))
        audio_only.sort(key=lambda f:(f.get("abr") or f.get("tbr") or 0))
        return data.get("title","Twitch VOD"), min(video_only,key=lambda f:abs(f["height"]-360)), video_only[-1], audio_only[-1]
    raise StreamError("Нет разрешённого HLS-варианта с видео и аудио. Используйте Full Download.")


def download_python(client, folder, urls, budget, cancel, names=None):
    file_names = names if names is not None else [f"{i}.ts" for i in range(len(urls))]
    if len(file_names) != len(urls) or not all(SAFE_SEG_NAME.fullmatch(n) for n in file_names):
        raise StreamError("Некорректное имя сегмента HLS")
    for url, fname in zip(urls, file_names):
        check_cancelled(cancel)
        temp = folder / f"{fname}.part"
        with client.stream("GET", checked(url)) as resp:
            resp.raise_for_status()
            if resp.status_code != 200:
                raise StreamError("Неполный ответ CDN")
            with temp.open("xb") as file:
                for block in resp.iter_bytes(65536):
                    check_cancelled(cancel)
                    budget -= len(block)
                    if budget < 0 or file.tell()+len(block)>64*2**20:
                        raise StreamError("Недостаточный лимит кэша HLS")
                    file.write(block)
                if not file.tell():
                    raise StreamError("Пустой сегмент")
            temp.rename(folder / fname)


def download_rust(folder, urls, budget, cancel, names=None):
    cmd = dict(protocol=1, urls=urls, slots=limits()[0], budget=budget)
    if names is not None:
        if len(names) != len(urls) or not all(SAFE_SEG_NAME.fullmatch(n) for n in names):
            raise StreamError("Некорректное имя сегмента HLS")
        cmd["names"] = names
    env = {k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","WINDIR","TEMP","TMP","SYSTEMDRIVE")}
    proc = subprocess.Popen([str(media.local(WORKER))], cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        line = json.dumps(cmd).encode()+b"\n"
        if len(line)>2*2**20:
            raise StreamError("Слишком большой пакет HLS")
        proc.stdin.write(line)
        proc.stdin.flush()
        until = time.monotonic()+45*len(urls)
        while proc.poll() is None:
            check_cancelled(cancel)
            if time.monotonic() > until:
                raise StreamError("Истекло время загрузки сегментов")
            time.sleep(.1)
        if proc.returncode:
            raise StreamError("Ошибка процесса Rust")
        reply = json.loads(proc.stdout.read(1024))
        if reply.get("protocol") != 1 or not 0 < reply.get("bytes",0) <= budget:
            raise StreamError("Ошибка загрузки Rust или лимит кэша")
    finally:
        if proc.poll() is None:
            kill_process_tree(proc)
        proc.stdin.close()
        proc.stdout.close()


def _unlink_temp(file):
    if not TEMP.fullmatch(file.name):
        raise StreamError("Некорректное имя временного файла HLS")
    for delay in (.05, .15, .35, .7, None):
        try:
            media.inside(file, file.parent).unlink(missing_ok=True)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (32, 33) or delay is None:
                raise
            time.sleep(delay)


def cleanup(folder, defer_proxy=None):
    failure = None
    for file in media.local(folder).iterdir():
        if TEMP.fullmatch(file.name):
            try:
                _unlink_temp(file)
            except PermissionError as exc:
                if (defer_proxy and file.name == "proxy.mp4" and
                        getattr(exc, "winerror", None) in (32, 33) and defer_proxy(file)):
                    record_failure(exc, "proxy_deferred", project=folder.parent.parent.name, window=folder.name)
                    continue
                failure = failure or exc
    if failure:
        raise failure


def wait_retry(exc, attempt, cancel, report):
    delay = 2**attempt + random.random()
    if isinstance(exc,httpx.HTTPStatusError):
        value = exc.response.headers.get("retry-after","")
        if value.isdigit():
            delay = max(delay,int(value))
    if attempt >= 2 or delay > 30:
        raise StreamError("VOD недоступен или соединение прервано. Возобновите задание позднее.") from None
    report(f"Повтор подключения {attempt+1}/2 через {delay:.1f} с")
    until = time.monotonic()+delay
    while time.monotonic()<until:
        check_cancelled(cancel)
        time.sleep(.1)


class Stream:
    def __init__(self, pid, source, settings, report, cancel):
        match = VOD.fullmatch(source)
        if not match:
            raise StreamError("Smart Streaming доступен для записей Twitch")
        self.source = "https://www.twitch.tv/videos/" + match.group(1)
        self.settings, self.report, self.cancel = settings, report, cancel
        self.root = media.local(media.project_dir(pid) / "stream14")
        self.root.mkdir(parents=True,exist_ok=True)
        self.pending_proxy = None
        for folder in self.root.iterdir():
            if re.fullmatch("(chunk|cut)_[a-f0-9]{16}",folder.name):
                cleanup(folder, self._defer_proxy)
        self.limit = min(4096,max(128,int(settings.get("stream_cache_mb",768)))) * 2**20
        self.client = httpx.Client(timeout=20, trust_env=False, follow_redirects=False)
        self._selection = ExitStack()
        self._last_cut = None
        self.signature = None
        self.audio_list = None

    def _defer_proxy(self, file):
        # Bound retained media to one completed window. A cache miss still requires
        # strict cleanup before writing anything into the same directory.
        if not file.parent.name.startswith("chunk_"):
            return False
        if not media.inside(file.with_name("result.json"), file.parent).is_file():
            return False
        if self.pending_proxy:
            try:
                _unlink_temp(self.pending_proxy)
            except PermissionError:
                return False
        self.pending_proxy = file
        return True

    def close(self):
        self.client.close()
        self._selection.close()
        self._last_cut = None
        if self.pending_proxy:
            try:
                _unlink_temp(self.pending_proxy)
            except PermissionError as exc:
                record_failure(exc, "proxy_close", project=self.root.parent.name,
                               window=self.pending_proxy.parent.name)

    def connect(self, pct=.01):
        for attempt in range(3):
            try:
                self.report("connecting",pct,"Подключение к Twitch")
                title, low, high, audio_fmt = discover(self.source,self.cancel)
                lists = []
                for item in (low,high):
                    u = checked(item["url"])
                    res = self.client.get(u)
                    res.raise_for_status()
                    lists.append(parse(res.text,u))
                audio_segs = None
                if audio_fmt is not None:
                    au = checked(audio_fmt["url"])
                    ares = self.client.get(au)
                    ares.raise_for_status()
                    audio_segs = parse(ares.text, au)
                a,b = lists
                if abs(a[-1].end - b[-1].end) > Decimal(".5"):
                    raise StreamError("Варианты HLS расходятся по длительности. Используйте Full Download.")
                if audio_segs is not None and abs(a[-1].end - audio_segs[-1].end) > Decimal(".5"):
                    raise StreamError("Аудио- и видеодорожки HLS расходятся по длительности. Используйте Full Download.")
                sig_payload = [self.source,low.get("format_id"),high.get("format_id"),
                    descriptor(a),descriptor(b)]
                if audio_segs is not None:
                    sig_payload.append(descriptor(audio_segs))
                sig = hashlib.sha256(json.dumps(sig_payload).encode()).hexdigest()
                if self.signature and self.signature != sig:
                    raise StreamError("Таймлайн VOD изменился. Остановлено для сохранности планов.")
                self.signature, self.title, self.lists, self.audio_list = sig,title,lists,audio_segs
                self.duration = float(a[-1].end)
                return
            except (httpx.HTTPError,ConnectionError,ValueError) as exc:
                wait_retry(exc,attempt,self.cancel,lambda msg:self.report("connecting",pct,msg))

    @staticmethod
    def _build_local_playlist(segments, ext, prefix=""):
        is_fmp4 = any(s.map_url for s in segments)
        playlist = [
            "#EXTM3U",
            f"#EXT-X-VERSION:{6 if is_fmp4 else 3}",
            "#EXT-X-TARGETDURATION:60",
            "#EXT-X-MEDIA-SEQUENCE:0",
        ]
        map_names: dict[str, str] = {}
        urls: list[str] = []
        names: list[str] = []
        last_map = None
        for i, s in enumerate(segments):
            if i and s.epoch != segments[i - 1].epoch:
                playlist.append("#EXT-X-DISCONTINUITY")
                last_map = None
            if s.map_url and s.map_url != last_map:
                if s.map_url not in map_names:
                    mname = f"{prefix}init_{len(map_names)}.mp4"
                    map_names[s.map_url] = mname
                    urls.append(s.map_url)
                    names.append(mname)
                playlist.append(f'#EXT-X-MAP:URI="{map_names[s.map_url]}"')
                last_map = s.map_url
            sname = f"{prefix}{i}.{ext}"
            urls.append(s.url)
            names.append(sname)
            playlist.extend([f"#EXTINF:{s.end - s.start},", sname])
        playlist.append("#EXT-X-ENDLIST")
        return "\n".join(playlist) + "\n", urls, names, is_fmp4

    @contextmanager
    def materialize(self, group, full, pct, label, *, shared=False):
        start, end = group[0].start,group[-1].end
        folder = media.local(self.root / (("cut_" if full else "chunk_")+self.key(group)))
        folder.mkdir(exist_ok=True)
        name = "cut.mp4" if full else "proxy.mp4"
        dest = folder / name
        try:
            current = group
            audio_current = None
            for attempt in range(3):
                check_cancelled(self.cancel)
                guard(self.cancel,lambda msg:self.report("segments",pct,msg))
                cleanup(folder)
                if self.pending_proxy and self.pending_proxy.parent == folder:
                    self.pending_proxy = None
                try:
                    current = [s for s in self.lists[int(full)] if start<=s.start<end]
                    if descriptor(current) != descriptor(group):
                        raise StreamError("Границы HLS изменились")
                    v_ext = "mp4" if any(s.map_url for s in current) else "ts"
                    v_m3u8, urls, names, v_is_fmp4 = self._build_local_playlist(current, v_ext, prefix="")
                    a_m3u8, a_is_fmp4 = None, False
                    if self.audio_list is not None:
                        audio_current = [s for s in self.audio_list if s.end > start and s.start < end]
                        if not audio_current:
                            raise StreamError("Не найдены соответствующие аудиосегменты HLS")
                        a_ext = "mp4" if any(s.map_url for s in audio_current) else "ts"
                        a_m3u8, a_urls, a_names, a_is_fmp4 = self._build_local_playlist(audio_current, a_ext, prefix="a_")
                        urls.extend(a_urls)
                        names.extend(a_names)
                    retained = 0
                    if self.pending_proxy:
                        try:
                            retained = media.inside(self.pending_proxy, self.root).stat().st_size
                        except FileNotFoundError:
                            self.pending_proxy = None
                    capacity = (self.limit-retained)//(2 if shared else 1)
                    budget = (min(capacity,shutil.disk_usage(folder).free-512*2**20)-12*2**20)//2
                    if budget < 1:
                        raise StreamError("Недостаточно места для кэша")
                    self.report("segments",pct,label)
                    if WORKER.is_file() and os.environ.get("VANTA_RUST_WORKER", "1") != "0":
                        download_rust(folder,urls,budget,self.cancel,names=names)
                    else:
                        download_python(self.client,folder,urls,budget,self.cancel,names=names)
                    break
                except (httpx.HTTPError,StreamError) as exc:
                    wait_retry(exc,attempt,self.cancel,lambda msg:self.report("segments",pct,msg))
                    self.connect(pct)
            (folder/"input.m3u8").write_text(v_m3u8,encoding="ascii")
            ff_cmd = ["ffmpeg","-v","error","-nostdin","-protocol_whitelist","file","-i","input.m3u8"]
            if a_m3u8 is not None:
                (folder/"audio_input.m3u8").write_text(a_m3u8,encoding="ascii")
                ff_cmd.extend(["-protocol_whitelist","file","-i","audio_input.m3u8","-map","0:v:0","-map","1:a:0","-c","copy"])
                if not a_is_fmp4:
                    ff_cmd.extend(["-bsf:a","aac_adtstoasc"])
            else:
                ff_cmd.extend(["-map","0:v:0","-map","0:a:0","-c","copy"])
                if not v_is_fmp4:
                    ff_cmd.extend(["-bsf:a","aac_adtstoasc"])
            ff_cmd.extend(["-fs",str(budget+4*2**20),name])
            if not full:
                ff_cmd.extend(["-map","1:a:0" if a_m3u8 else "0:a:0","-ac","1","-ar","16000",
                               "-c:a","pcm_s16le","-fs",str(8*2**20),"audio_16k.wav"])
            cp = run_cancellable_subprocess(ff_cmd,self.cancel,cwd=str(folder),timeout=120)
            if cp.returncode or not dest.is_file():
                raise StreamError("Не удалось собрать HLS без перекодирования. Используйте Full Download.")
            info = _probe_window(dest)
            if info["vcodec"] not in ("h264","hevc") or info["acodec"]!="aac" or abs(info["duration"]-float(end-start))>.5:
                raise StreamError("Нарушена синхронизация HLS или неподдерживаемые кодеки. Выберите Full Download.")
            if not full:
                with wave.open(str(folder/"audio_16k.wav"),"rb") as wav:
                    if (wav.getframerate()!=16000 or wav.getnchannels()!=1 or
                            abs(wav.getnframes()/16000-float(end-start))>.5):
                        raise StreamError("Расхождение длительности аудио и видео")
            for fname in names:
                _unlink_temp(folder / fname)
            yield dest
        except BaseException:
            # Never replace cancellation or the original analysis error with cleanup.
            try:
                cleanup(folder)
            except Exception as exc:
                record_failure(exc, "cleanup", project=self.root.parent.name, window=folder.name)
            raise
        else:
            cleanup(folder, self._defer_proxy)

    def key(self, group):
        return hashlib.sha256(f"{self.signature}:{group[0].start}:{group[-1].end}".encode()).hexdigest()[:16]

    def selected(self, start, end, pct):
        group = [s for s in self.lists[1] if float(s.end)>start-6 and float(s.start)<end+6]
        if not group or len({s.epoch for s in group}) != 1:
            raise StreamError("Выбранный клип пересекает разрыв HLS. Для него нужна полная запись.")
        # Only one full-quality range lives until replacement or stream.close().
        if self._last_cut:
            first,last,path = self._last_cut
            if first <= group[0].start and group[-1].end <= last and path.is_file():
                from contextlib import nullcontext
                return float(first), nullcontext(path)
        return float(group[0].start), self._select_cut(group,pct)

    @contextmanager
    def _select_cut(self, group, pct):
        self._last_cut = None
        self._selection.close()
        path = self._selection.enter_context(self.materialize(group,True,pct,"Получение фрагмента в исходном качестве"))
        self._last_cut = (group[0].start,group[-1].end,path)
        yield path

    @contextmanager
    def proxy_queue(self):
        """One network producer, one ordered ASR consumer. No speculative ASR."""
        mode = self.settings.get("performance_mode", "balanced")
        pending = None
        executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix="hls-next")
        def prepare(group, pct, label, shared):
            with profile(mode):
                stack = ExitStack()
                path = stack.enter_context(self.materialize(group,False,pct,label,shared=shared))
                return stack,path

        @contextmanager
        def take(group, following, pct, label):
            nonlocal pending
            check_cancelled(self.cancel)
            parallel = (following is not None and not self.pending_proxy and
                        _prefetch_allowed(mode,self.limit,self.root,self.settings.get("use_cuda",True)))
            if pending is None:
                stack,path = prepare(group,pct,label,parallel)
            else:
                future,pending = pending,None
                stack,path = future.result()
            with stack:
                check_cancelled(self.cancel)
                if parallel:
                    pending = executor.submit(prepare,following,pct,"Предзагрузка следующего окна",True)
                yield path
        try:
            yield take
        finally:
            executor.shutdown(wait=True,cancel_futures=True)
            if pending and not pending.cancelled() and pending.exception() is None:
                pending.result()[0].close()

    def analyze(self, pid):
        from ..ai.transcriber import SpeechSession, transcribe_audio_chunked
        from ..ai.analyzer import analyze_moments
        from .downloader import download_twitch_chat
        from .chat import analyze_chat_heatmap
        cfg = self.settings
        groups = list(windows(self.lists[0]))
        segments, moments, events = [], [], []
        model = cfg.get("whisper_model","medium")
        lang = cfg.get("whisper_language","ru")
        began = time.monotonic()
        downloaded_duration = 0.
        proj_dir = media.local(media.project_dir(pid))
        chat_path = media.local(proj_dir / "chat.json")
        chat_heatmap: list[dict] = []
        chat_ready = threading.Event()

        def _fetch_chat():
            nonlocal chat_heatmap
            try:
                download_twitch_chat(self.source, chat_path, cancel_event=self.cancel)
                if chat_path.is_file():
                    chat_heatmap = analyze_chat_heatmap(chat_path, self.duration)
            except Exception:
                chat_heatmap = []
            finally:
                chat_ready.set()

        chat_thread = threading.Thread(target=_fetch_chat, daemon=True)
        chat_thread.start()

        def _window_heatmap(offset_sec: float, end_sec: float) -> list[dict]:
            if not chat_ready.is_set() or not chat_heatmap:
                return []
            sliced = []
            for bucket in chat_heatmap:
                bs = float(bucket.get("start", 0.0))
                be = float(bucket.get("end", bs))
                if be > offset_sec and bs < end_sec:
                    b = dict(bucket)
                    b["start"] = round(max(0.0, bs - offset_sec), 3)
                    b["end"] = round(max(0.0, be - offset_sec), 3)
                    sliced.append(b)
            return sliced

        fingerprint = [self.signature,model,lang,2]
        def cached(group):
            cache = media.local(self.root / ("chunk_"+self.key(group)) / "result.json")
            try:
                entry = json.loads(cache.read_text(encoding="utf-8"))
            except (FileNotFoundError,ValueError):
                return None
            if isinstance(entry,dict) and entry.get("key")==fingerprint and all(
                    isinstance(entry.get(k),list) for k in ("segments","events","candidates")):
                return entry
            return None

        next_saved = cached(groups[0]) if groups else None
        with self.proxy_queue() as take, SpeechSession(model,cfg.get("use_cuda",True),cfg.get("whisper_cpu_fallback",True)) as session:
            for i,group in enumerate(groups):
                check_cancelled(self.cancel)
                offset = float(group[0].start)
                end_offset = float(group[-1].end)
                pct = .03+.5*offset/self.duration
                label = f"Окно {i+1}/{len(groups)} · сегментов {len(group)} · осталось {self.duration-offset:.0f} с записи"
                if downloaded_duration:
                    label += f" · {downloaded_duration/(time.monotonic()-began):.2f}×"
                folder = media.local(self.root / ("chunk_"+self.key(group)))
                cache = media.local(folder / "result.json")
                saved = next_saved
                following = groups[i+1] if i+1<len(groups) else None
                next_saved = cached(following) if following else None
                if saved is None:
                    with take(group,following if next_saved is None else None,pct,"Сегменты · "+label) as video:
                        self.report("audio",pct,"Аудио · "+label)
                        wav = video.with_name("audio_16k.wav")
                        tr = transcribe_audio_chunked(wav,folder,model,lang,cancel_event=self.cancel,session=session,
                            identity=self.key(group),progress_cb=lambda _,m:self.report("transcribing",pct,label+" · "+m))
                        self.report("discovering",pct,"Поиск событий · "+label)
                        timeline = []
                        result = analyze_moments(tr,wav,_window_heatmap(offset, end_offset),video_path=video,top_k=4,max_clip_sec=55,
                                                 cancel_event=self.cancel,event_sink=timeline)
                        candidates = result.get("moments",[])
                        visual_candidates(video,candidates,timeline,tr,self.cancel,cfg.get("gpu_decode",False))
                        camera = result.get("webcam_info") or {}
                        for c in candidates:
                            c["_camera"] = {k:camera.get(k) for k in ("has_webcam","cam_crop")} if camera else {}
                        saved = dict(key=fingerprint,segments=tr["segments"],events=timeline,candidates=candidates)
                        atomic(cache,json.dumps(saved,ensure_ascii=False).encode())
                        downloaded_duration += float(group[-1].end-group[0].start)
                else:
                    self.report("discovering",pct,"Из кэша · "+label)
                for name,output in (("segments",segments),("events",events),("candidates",moments)):
                    for item in saved[name]:
                        shift(item,offset)
                        output.append(item)
        chat_thread.join(timeout=5.0)
        _stitch_boundary_moments(groups, segments, chat_heatmap if chat_ready.is_set() else [], moments, self.duration)
        transcript = dict(segments=segments,model=model,language=lang,duration=self.duration,stream=self.signature)
        for name,value in (("transcript",transcript),("timeline_events",events)):
            atomic(media.local(proj_dir/(name+".json")),json.dumps(value,ensure_ascii=False).encode())
        moments.sort(key=lambda c:-float(c["score"]))
        self.analysis_events = events
        return transcript,moments


def _stitch_boundary_moments(groups, segments, chat_heatmap, moments, total_duration):
    """Preserve jokes and dialogues that cross 120s Smart Streaming window boundaries."""
    if len(groups) < 2 or not segments:
        return
    from ..ai.moment_intelligence import compute_exclamation_score, compute_repetition_score
    for idx in range(len(groups) - 1):
        left_g, right_g = groups[idx], groups[idx + 1]
        if left_g[0].epoch != right_g[0].epoch:
            continue
        seam = float(left_g[-1].end)
        win_start = max(0.0, seam - 28.0)
        win_end = min(total_duration, seam + 28.0)
        seam_segs = [s for s in segments if float(s.get("end", 0)) > win_start and float(s.get("start", 0)) < win_end]
        if not seam_segs:
            continue
        has_left = any(seam - 8.0 <= float(s.get("end", 0)) <= seam + 1.0 for s in seam_segs)
        has_right = any(seam - 1.0 <= float(s.get("start", 0)) <= seam + 8.0 for s in seam_segs)
        if not (has_left and has_right):
            continue
        if any(float(m.get("start", 0)) < seam - 4.0 and float(m.get("end", 0)) > seam + 4.0 for m in moments):
            continue
        text = " ".join(str(s.get("text") or "").strip() for s in seam_segs).strip()
        if len(text.split()) < 8:
            continue
        rep = compute_repetition_score(text)
        excl = compute_exclamation_score(seam_segs)
        chat_boost = 0.0
        for b in chat_heatmap:
            if float(b.get("end", 0)) > win_start and float(b.get("start", 0)) < win_end:
                chat_boost = max(chat_boost, float(b.get("laugh", 0)) * 18.0 + float(b.get("hype", 0)) * 12.0)
        score = round(min(88.0, 46.0 + rep * 22.0 + excl * 16.0 + min(20.0, chat_boost)), 2)
        if score < 54.0:
            continue
        c_start = max(win_start, float(seam_segs[0].get("start", win_start)) - 1.0)
        c_end = min(win_end, float(seam_segs[-1].get("end", win_end)) + 1.5)
        if c_end - c_start < 12.0:
            continue
        if c_end - c_start > 52.0:
            c_start = max(0.0, seam - 24.0)
            c_end = min(total_duration, seam + 24.0)
        moments.append(dict(
            start=round(c_start, 3),
            end=round(c_end, 3),
            score=score,
            title="Диалог на стыке сцен",
            text=text[:400],
            moment_category="comedy",
            reasons=["Диалог/шутка на стыке сегментов (контекст сохранён)"],
        ))


def shift(item, offset):
    for key in ("start","end"):
        if key in item:
            item[key] = round(item[key]+offset,3)
    for nested in ("words","timeline_events"):
        for child in item.get(nested) or []:
            shift(child,offset)

@lru_cache(maxsize=1)
def supports_scale_cuda():
    try:
        flags = dict(timeout=5,creationflags=NO_WINDOW,stderr=subprocess.DEVNULL)
        return b"scale_cuda" in subprocess.check_output(["ffmpeg","-hide_banner","-filters"],**flags) and (
            b"cuda" in subprocess.check_output(["ffmpeg","-hide_banner","-hwaccels"],**flags))
    except (OSError,subprocess.SubprocessError):
        return False


def visual_candidates(path, candidates, events, transcript, cancel, gpu=False):
    """Bounded 2 Hz analysis frames. Use GPU downscaling only for opted-in compatible H264 inputs."""
    import numpy as np
    raw = path.with_name("frames.raw")
    base = ["ffmpeg","-v","error","-nostdin","-y"]
    gpu_args = ["-hwaccel","cuda","-hwaccel_output_format","cuda"]
    try:
        if gpu:
            from ..core.hardware import _query_nvidia_smi
            smi = _query_nvidia_smi()
            gpu = bool(smi and smi[2] >= 1024 and supports_scale_cuda())
        for hw in ([True,False] if gpu else [False]):
            vf = ("fps=2,scale_cuda=160:90:format=nv12,hwdownload,format=nv12,format=gray"
                  if hw else "fps=2,scale=160:90,format=gray")
            cp = run_cancellable_subprocess([*base,*(gpu_args if hw else []),"-i",str(path),
                "-an","-vf",vf,"-frames:v","242","-f","rawvideo",str(raw)],cancel,timeout=100)
            if not cp.returncode:
                break
        if cp.returncode:
            raise StreamError("Не удалось прочитать кадры анализа")
        last = None
        changes = []
        with raw.open("rb") as f:
            while block := f.read(160*90):
                frame = np.frombuffer(block,np.uint8).astype(np.int16)
                if last is not None:
                    changes.append(float(np.abs(frame-last).mean()))
                last = frame
        if len(changes)<8:
            return
        median = np.median(changes)
        threshold = max(18,median+5*np.median(np.abs(changes-median)))
        peaks = []
        for i in np.argsort(changes)[::-1]:
            if changes[i]<threshold or len(peaks)>=2:
                break
            t = (int(i)+1)*.5
            if any(abs(t-p)<16 for p in peaks):
                continue
            peaks.append(t)
            events.append(dict(start=t,end=t+.25,modality="visual",label="Резкая смена изображения",
                               confidence=round(min(.9,changes[i]/100),3)))
            end = min(transcript["duration"],t+10)
            start = max(0,t-14)
            if end-start >= 10:
                words = " ".join(s["text"] for s in transcript["segments"] if s["end"]>start and s["start"]<end)
                candidates.append(dict(start=start,end=end,score=round(min(82,40+changes[i]*.5),2),
                    title="Неожиданная смена кадра",text=words,moment_category="unexpected",
                    reasons=["Визуальное событие · требуется оценка контекста"]))
        # Reuse the sampled frames for the ranking contact sheet, including speechless events.
        with raw.open("rb") as f:
            import base64
            for c in candidates:
                f.seek(int(c["start"]+c["end"])*160*90)
                tile = f.read(160*90)
                if len(tile)==160*90:
                    c["_tile"] = base64.b64encode(tile).decode("ascii")
    finally:
        _unlink_temp(raw)
