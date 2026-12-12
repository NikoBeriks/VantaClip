"""Finite public Twitch HLS only. Signed URLs live in memory until the next playlist refresh."""
from contextlib import contextmanager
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
from ..core.jobs import check_cancelled, kill_process_tree, run_cancellable_subprocess
from ..core.resources import guard, limits
from ..native import media
from ..native.bridge import atomic
from .downloader import probe_media, extract_audio_wav

VOD = re.compile(r"https://(?:www\.)?twitch\.tv/videos/([0-9]{1,20})(?:[?#].*)?")
NO_WINDOW = getattr(subprocess,"CREATE_NO_WINDOW",0)
TEMP = re.compile(r"(?:\d+\.ts(?:\.part)?|input\.m3u8|audio_16k(?:\.tmp)?\.wav|proxy\.mp4|frames\.raw|cut\.mp4)")
WORKER = BASE_DIR / "bin" / "vanta-stream-worker.exe"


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


def parse(text, base):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U" or "#EXT-X-ENDLIST" not in lines:
        raise StreamError("Требуется завершённая VOD-запись Twitch")
    start, epoch, pending = Decimal(0), 0, None
    segments = []
    for line in lines[1:]:
        if line.startswith(("#EXT-X-KEY:", "#EXT-X-BYTERANGE:", "#EXT-X-MAP:", "#EXT-X-GAP",
                            "#EXT-X-STREAM-INF:", "#EXT-X-PART:", "#EXT-X-SKIP:")):
            raise StreamError("Вариант HLS не поддерживается. Используйте полную загрузку при наличии доступа.")
        if line == "#EXT-X-DISCONTINUITY":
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
            segments.append(Segment(start,start+pending,epoch,checked(urljoin(base,line))))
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


def discover(source, cancel):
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
    data = json.loads(raw)
    variants = [f for f in data.get("formats",[]) if f.get("protocol","").startswith("m3u8")
                and f.get("vcodec") != "none" and f.get("acodec") != "none" and f.get("height")]
    if not variants:
        raise StreamError("Нет разрешённого HLS-варианта с видео и аудио")
    variants.sort(key=lambda f:(f["height"], f.get("fps") or 0, f.get("tbr") or 0))
    return data.get("title","Twitch VOD"), min(variants,key=lambda f:abs(f["height"]-360)), variants[-1]


def download_python(client, folder, urls, budget, cancel):
    for i, url in enumerate(urls):
        check_cancelled(cancel)
        temp = folder / f"{i}.ts.part"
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
            temp.rename(temp.with_suffix(""))


def download_rust(folder, urls, budget, cancel):
    cmd = dict(protocol=1, urls=urls, slots=limits()[0], budget=budget)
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


def cleanup(folder):
    for file in media.local(folder).iterdir():
        if TEMP.fullmatch(file.name):
            media.inside(file,folder).unlink()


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
        for folder in self.root.iterdir():
            if re.fullmatch("(chunk|cut)_[a-f0-9]{16}",folder.name):
                cleanup(folder)
        self.limit = min(4096,max(128,int(settings.get("stream_cache_mb",768)))) * 2**20
        self.client = httpx.Client(timeout=20, trust_env=False, follow_redirects=False)
        self.signature = None

    def close(self):
        self.client.close()

    def connect(self, pct=.01):
        for attempt in range(3):
            try:
                self.report("connecting",pct,"Подключение к Twitch")
                title, low, high = discover(self.source,self.cancel)
                lists = []
                for item in (low,high):
                    u = checked(item["url"])
                    res = self.client.get(u)
                    res.raise_for_status()
                    lists.append(parse(res.text,u))
                a,b = lists
                if abs(a[-1].end - b[-1].end) > Decimal(".25"):
                    raise StreamError("Варианты HLS расходятся по длительности")
                sig = hashlib.sha256(json.dumps([self.source,low.get("format_id"),high.get("format_id"),
                    descriptor(a),descriptor(b)]).encode()).hexdigest()
                if self.signature and self.signature != sig:
                    raise StreamError("Таймлайн VOD изменился. Остановлено для сохранности планов.")
                self.signature, self.title, self.lists = sig,title,lists
                self.duration = float(a[-1].end)
                return
            except (httpx.HTTPError,ConnectionError,ValueError) as exc:
                wait_retry(exc,attempt,self.cancel,lambda msg:self.report("connecting",pct,msg))

    @contextmanager
    def materialize(self, group, full, pct, label):
        start, end = group[0].start,group[-1].end
        folder = media.local(self.root / (("cut_" if full else "chunk_")+self.key(group)))
        folder.mkdir(exist_ok=True)
        name = "cut.mp4" if full else "proxy.mp4"
        dest = folder / name
        try:
            for attempt in range(3):
                check_cancelled(self.cancel)
                guard(self.cancel,lambda msg:self.report("segments",pct,msg))
                cleanup(folder)
                try:
                    current = [s for s in self.lists[int(full)] if start<=s.start<end]
                    if descriptor(current) != descriptor(group):
                        raise StreamError("Границы HLS изменились")
                    urls = [s.url for s in current]
                    budget = (min(self.limit,shutil.disk_usage(folder).free-512*2**20)-8*2**20)//2
                    if budget < 1:
                        raise StreamError("Недостаточно места для кэша")
                    self.report("segments",pct,label)
                    if WORKER.is_file() and os.environ.get("VANTA_RUST_WORKER", "1") != "0":
                        download_rust(folder,urls,budget,self.cancel)
                    else:
                        download_python(self.client,folder,urls,budget,self.cancel)
                    break
                except (httpx.HTTPError,StreamError) as exc:
                    wait_retry(exc,attempt,self.cancel,lambda msg:self.report("segments",pct,msg))
                    self.connect(pct)
            playlist = ["#EXTM3U","#EXT-X-VERSION:3","#EXT-X-TARGETDURATION:60","#EXT-X-MEDIA-SEQUENCE:0"]
            for i,s in enumerate(group):
                if i and s.epoch != group[i-1].epoch:
                    playlist.append("#EXT-X-DISCONTINUITY")
                playlist.extend([f"#EXTINF:{s.end-s.start},",f"{i}.ts"])
            playlist.append("#EXT-X-ENDLIST")
            (folder/"input.m3u8").write_text("\n".join(playlist)+"\n",encoding="ascii")
            cp = run_cancellable_subprocess(["ffmpeg","-v","error","-nostdin","-protocol_whitelist","file",
                    "-i","input.m3u8","-map","0:v:0","-map","0:a:0","-c","copy","-bsf:a","aac_adtstoasc",
                    "-fs",str(budget+4*2**20),name],self.cancel,cwd=str(folder),timeout=120)
            if cp.returncode or not dest.is_file():
                raise StreamError("Не удалось собрать HLS без перекодирования")
            info = probe_media(dest)
            if info["vcodec"]!="h264" or info["acodec"]!="aac" or abs(info["duration"]-float(end-start))>.25:
                raise StreamError("Нарушена синхронизация HLS или неподдерживаемые кодеки. Выберите Full Download.")
            for f in folder.glob("*.ts"):
                media.inside(f,folder).unlink()
            yield dest
        finally:
            cleanup(folder)

    def key(self, group):
        return hashlib.sha256(f"{self.signature}:{group[0].start}:{group[-1].end}".encode()).hexdigest()[:16]

    def selected(self, start, end, pct):
        group = [s for s in self.lists[1] if float(s.end)>start-6 and float(s.start)<end+6]
        if not group or len({s.epoch for s in group}) != 1:
            raise StreamError("Выбранный клип пересекает разрыв HLS. Для него нужна полная запись.")
        return float(group[0].start), self.materialize(group,True,pct,"Получение фрагмента в исходном качестве")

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

        with SpeechSession(model,cfg.get("use_cuda",True),cfg.get("whisper_cpu_fallback",True)) as session:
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
                fingerprint = [self.signature,model,lang,2]
                saved = {}
                if cache.exists():
                    try:
                        saved = json.loads(cache.read_text(encoding="utf-8"))
                    except ValueError:
                        pass
                if not isinstance(saved,dict) or saved.get("key") != fingerprint or not all(
                        isinstance(saved.get(k),list) for k in ("segments","events","candidates")):
                    with self.materialize(group,False,pct,"Сегменты · "+label) as video:
                        self.report("audio",pct,"Аудио · "+label)
                        wav = extract_audio_wav(video,folder/"audio_16k.wav",self.cancel)
                        if abs(probe_media(wav)["duration"]-float(group[-1].end-group[0].start))>.25:
                            raise StreamError("Расхождение длительности аудио и видео")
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
        raw.unlink(missing_ok=True)
