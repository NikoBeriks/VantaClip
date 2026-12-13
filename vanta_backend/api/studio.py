"""Desktop-only Studio transport. File identities are resolved exclusively by the server."""
from contextlib import contextmanager
from functools import lru_cache
import io
import json
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from typing import Literal

from ..config import DATA_DIR, EXPORTS_DIR, PROJECTS_DIR
from ..core import fragments, resources
from ..core.jobs import _connect
from ..native import document, editing, media
from ..native.contract import Fault, Plan, require
from ..native.clipmaster import allowed_music_assets
from ..video.banners import render_banner_png
from ..video.layouts import get_canvas_dimensions
from .playback import MediaResponse, export_file

router = APIRouter(prefix="/api/native/studio")


class Choices(BaseModel):
    smart: bool = True
    aspect: Literal["9:16","16:9","1:1"] = "9:16"
    max: int = Field(default=3,ge=1,le=8)
    game: str = Field(default="auto",max_length=64)
    options: dict[Literal["enable_captions","enable_brand","enable_sfx","enable_dynamic_framing","auto_render"],bool]


@router.get("/choices")
def read_choices():
    path = media.local(DATA_DIR/"creation.json")
    try:
        return Choices.model_validate_json(path.read_bytes()) if path.is_file() else {}
    except (OSError,ValueError):
        return {}


@router.post("/choices")
def save_choices(choices: Choices):
    from ..native.bridge import atomic
    atomic(media.local(DATA_DIR/"creation.json"),choices.model_dump_json().encode())
    return {"ok":True}


@contextmanager
def errors():
    try:
        yield
    except Fault as e:
        raise HTTPException(409, f"{e.hint} ({e.code})") from None
    except ValidationError as e:
        issue = e.errors()[0]
        raise HTTPException(422, "Проверьте параметры монтажа · " + ".".join(map(str,issue["loc"]))) from None
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(409, "Проверьте документ и его версию. Исходник сохранён. " + str(e)[:120]) from None
    except (OSError, RuntimeError, MemoryError) as exc:
        if str(exc) == "low_ram" or isinstance(exc, MemoryError):
            raise HTTPException(503, f"Недостаточно свободной оперативной памяти. Требуется минимум {resources.limits()[3]:g} ГиБ. Закройте другие программы и повторите.") from None
        if str(exc) == "low_disk" or getattr(exc, "errno", None) == 28:
            raise HTTPException(507, "Недостаточно места на диске. Освободите место и повторите.") from None
        raise HTTPException(409, "Операция не завершена. Проверьте доступ к файлам и свободное место. Исходник сохранён.") from None


def execute(g, fn, *args):
    mode = g.api.load_settings().get("performance_mode")
    def work():
        with resources.profile(mode), errors():
            return fn(*args)
    return g.api._EXECUTOR.submit(work).result()


@lru_cache(maxsize=128)
def _duration(path, size, modified, identity):
    return media.probe_media(path)["duration"]


def duration(path):
    stat = path.stat()
    return _duration(path, stat.st_size, stat.st_mtime_ns, stat.st_ino)


def target(store, cid, expected=None):
    c = store.get_clip(cid)
    if not c:
        raise HTTPException(404, "Нарезка не найдена")
    if expected is not None and editing.version(c) != expected:
        raise HTTPException(409, "Нарезка изменилась в другом окне. Черновик оставлен локально. Откройте клип заново.")
    return c, store.get_project(c["project_id"])


def base(store, c, p, prepare=False):
    baked = media.local(fragments.folder(c) / (c["id"]+"_base.mp4"))
    if c["timeline"].get("base_kind") != "baked":
        clean = fragments.find(c)
        if clean:
            return ("clean", *clean)
        src = Path(p.get("video_path") or "")
        if prepare and p.get("video_path") and src.is_file():
            video = media.video(p,[src] if p["platform"]=="local" and str(src)==p["source_url"] else [])
            return ("clean", *fragments.capture(c,video))
    if baked.is_file():
        return "baked",baked,0.,duration(baked)
    if prepare and c.get("export_path") and c["timeline"].get("base_kind") != "baked":
        return ("baked", *fragments.capture(c,export_file(store,c["id"]),baked=True))
    raise HTTPException(409, "Видео для монтажа недоступно. Проверьте расположение фрагмента и готового MP4.")


@router.post("/{cid}/open")
def open_document(cid: str, request: Request):
    g = request.app.state.gateway
    store = g.service.store
    with errors():
        c,p = target(store,cid)
        try:
            result = base(store,c,p)
        except HTTPException:
            result = execute(g,base,store,c,p,True)
        kind,path,origin,limit = result
        info = fragments.verify(path,limit-origin)
        tl = c["timeline"]
        tr = {} if tl.get("editor_document") and tl.get("base_kind")==kind else media.load(p,"transcript.json",{})
        doc = document.migrate(c,kind,limit-origin,tr)
        with _connect(store.db_path) as db:
            row = db.execute("""SELECT body FROM studio_drafts WHERE clip_id=? AND revision=?
                              ORDER BY updated DESC LIMIT 1""",(cid,editing.version(c))).fetchone()
        return dict(document=doc, version=editing.version(c), origin=origin, limit=limit,
                    draft=json.loads(row[0]) if row else None, music=list(allowed_music_assets()),
                    export=bool(c.get("export_path")), author=tl.get("author") or media.load(p,"author.json",{}),
                    category=tl.get("moment_category"), size=path.stat().st_size,
                    width=info["width"],height=info["height"], assets=editing.saved_assets(),
                    geometry=document.geometry(doc["plan"],info["width"],info["height"]))


@router.api_route("/{cid}/video", methods=["GET","HEAD"])
def video(cid: str, request: Request):
    with errors():
        store = request.app.state.gateway.service.store
        c,p = target(store,cid)
        return MediaResponse(base(store,c,p)[1],[PROJECTS_DIR])


@router.post("/geometry")
def layout(payload: dict):
    with errors():
        plan = Plan.model_validate(payload["plan"]).model_dump()
        return document.geometry(plan,int(payload["width"]),int(payload["height"]))


@router.get("/banner.png")
def banner(preset: str, nick: str, aspect: str, scale: float=1., bg_color: str="", text_color: str=""):
    with errors():
        require(preset in editing.BANNER_PRESETS and 0<len(nick)<=100 and .65<=scale<=1.5)
        w,h = get_canvas_dimensions(aspect)
        image,_,_ = render_banner_png(dict(preset=preset,nick=nick,scale=scale,bg_color=bg_color,text_color=text_color),w,h)
        buf = io.BytesIO()
        image.save(buf,"PNG")
        return Response(buf.getvalue(),media_type="image/png")


@router.post("/{cid}/draft")
def draft(cid: str, expected: int, session: str, sequence: int, payload: dict, request: Request):
    store = request.app.state.gateway.service.store
    with errors(), _connect(store.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        require(media.PROJECT_ID_RE.fullmatch(session) and db.execute(
            "SELECT 1 FROM clips WHERE id=? AND coalesce(json_extract(timeline_json,'$.native_version'),0)=?",
            (cid,expected)).fetchone(),"version_conflict","Уже есть новая версия. Текущий черновик остался в окне.")
        body = json.dumps(payload,ensure_ascii=False,allow_nan=False)
        require(len(body)<=2_000_000,"draft_size")
        db.execute("""INSERT INTO studio_drafts VALUES(?,?,?,?,?,?)
                      ON CONFLICT(clip_id,session) DO UPDATE SET revision=excluded.revision,
                      sequence=excluded.sequence,body=excluded.body,updated=excluded.updated
                      WHERE excluded.sequence > studio_drafts.sequence""",
                   (cid,session,expected,sequence,body,time.time()))
        return {"ok":True}


@router.post("/{cid}/save")
def save(cid: str, expected: int, payload: dict, request: Request, session: str="", sequence: int=0):
    with errors():
        store = request.app.state.gateway.service.store
        c,p = target(store,cid,expected)
        kind,path,origin,limit = base(store,c,p)
        doc,plan,bins = document.compile_document(payload,origin,limit)
        require(doc["base_kind"]==kind,"base_changed","Основа клипа поменялась. Откройте его заново")
        previous = c["timeline"]
        tl = dict(previous)
        if "editor_document" not in tl or kind != tl.get("base_kind"):
            tl["studio_backup"] = previous
        tl.pop("native_clipmaster",None)  # Original signed proposal belongs to the previous revision.
        tl.update(editing.project_to_studio(plan))
        tl.update(**bins,editor_document=doc,native_plan=plan,native_version=expected+1,
                  base_kind=kind,custom_subtitles=doc["captions"],cut_ranges=[],remove_silence=False)
        store.save_clip(project_id=p["id"],clip_id=cid,title=doc["title"],description=c["description"],
                        start_time=min(s["start"] for s in plan["segments"]),
                        end_time=max(s["end"] for s in plan["segments"]),
                        score=c["score"],reasons=c["reasons"],aspect=plan["aspect"],layout=plan["layout"],
                        timeline=tl,export_path=c.get("export_path"),thumbnail_path=c.get("thumbnail_path"),
                        expected_version=expected or None,draft=(session,sequence))
        return dict(version=expected+1)


@router.post("/{cid}/speech")
def speech(cid: str, expected: int, request: Request):
    from ..ingest.downloader import extract_audio_wav
    from ..ai.transcriber import transcribe_audio_chunked
    g = request.app.state.gateway

    def recognize():
        store = g.service.store
        c,p = target(store,cid,expected)
        kind,path,origin,limit = base(store,c,p)
        doc = document.migrate(c,kind,limit-origin,{})
        resources.guard()
        settings = g.api.load_settings()
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            wav = extract_audio_wav(path,Path(tmp)/"speech.wav")
            tr = transcribe_audio_chunked(wav,Path(tmp),preferred_model="medium",
                language=settings.get("whisper_language","ru"),use_cuda=settings.get("use_cuda",True),
                allow_cpu=settings.get("whisper_cpu_fallback",True))
        spans = [dict(start=s["start"]-origin,end=s["end"]-origin) for s in doc["plan"]["segments"]]
        return document.cues(spans,tr)
    with errors():
        return execute(g,recognize)


@router.post("/{cid}/camera")
def camera(cid: str, request: Request):
    from ..video.face_tracker import detect_face_track
    g = request.app.state.gateway
    with errors():
        store = g.service.store
        c,p = target(store,cid)
        kind,path,origin,limit = base(store,c,p)
        a,b = fragments.bounds(c) if kind=="clean" else (0.,limit)
        return execute(g,detect_face_track,path,a-origin,b-origin)


@router.post("/{cid}/strip")
def strip(cid: str, request: Request):
    """One bounded decode per open. No per-frame calls from the timeline."""
    import base64
    import subprocess
    import numpy as np
    from PIL import Image
    import cv2
    g = request.app.state.gateway

    def sample():
        store = g.service.store
        c,p = target(store,cid)
        _,path,a,b = base(store,c,p)
        length = b-a
        with media.open_verified_readonly(path,[PROJECTS_DIR]):
            frames = Image.new("RGB",(96*12,54))
            reader = cv2.VideoCapture(str(path))
            try:
                for i in range(12):
                    reader.set(cv2.CAP_PROP_POS_MSEC,(i+.5)*length*1000/12)
                    ok,frame = reader.read()
                    if ok:
                        thumb = cv2.resize(frame,(96,54),interpolation=cv2.INTER_AREA)
                        frames.paste(Image.fromarray(thumb[:,:,::-1]),(i*96,0))
            finally:
                reader.release()
            buf = io.BytesIO()
            frames.save(buf,"JPEG",quality=75)
            raw = subprocess.check_output(["ffmpeg","-v","error","-nostdin","-i",str(path),
                    "-vn","-t",str(length),"-ac","1","-ar","2000","-f","s16le","-"],
                    creationflags=subprocess.CREATE_NO_WINDOW,timeout=60)
            amps = np.abs(np.frombuffer(raw,dtype="<i2").astype(float))
            peaks = [float(part.max(initial=0)) for part in np.array_split(amps,300)]
            peak = max(1.,max(peaks))
            return dict(duration=length,frames=base64.b64encode(buf.getvalue()).decode(),
                        peaks=[round(v/peak,3) for v in peaks])
    with errors():
        return execute(g,sample)


@router.get("/{cid}/proof/{rid}")
def proof(cid: str, rid: str, request: Request):
    store = request.app.state.gateway.service.store
    with errors(), _connect(store.db_path) as db:
        require(media.PROJECT_ID_RE.fullmatch(rid) and db.execute(
            "SELECT 1 FROM native_renders WHERE id=? AND clip_id=? AND preview=1",(rid,cid)).fetchone())
        return MediaResponse(EXPORTS_DIR/"native"/rid/"clip.mp4",[EXPORTS_DIR])


def render(api, cid, expected, preview=False, check=False):
    store = api.store
    c,p = target(store,cid,expected)
    tl = c["timeline"]
    kind,path,origin,limit = base(store,c,p)
    require(kind==tl.get("base_kind") and "editor_document" in tl,"save_first","Сначала сохраните документ")
    opts = document.options(tl["editor_document"],origin,limit)
    with media.open_verified_readonly(path,[PROJECTS_DIR]):
        fragments.verify(path,limit-origin)
        if check:
            return {"ok":True}
        rid = uuid4().hex[:12]
        folder = media.inside(EXPORTS_DIR/"native"/rid,EXPORTS_DIR)
        folder.mkdir(parents=True,exist_ok=False)
        output = folder/"clip.mp4"
        result = api.render_clip(video_path=path,out_mp4=output,clip_title=c["title"],
            game_hint=p.get("game_hint") or "auto",use_nvenc=bool(api.load_settings().get("use_nvenc",True)),**opts)
        fragments.verify(output,opts["end_sec"])
    if opts["add_subtitles"]:
        require(result.get("ass_path"),"missing_subtitles")
        (folder/"clip.ass").write_bytes(Path(result["ass_path"]).read_bytes())
    thumb = None
    if not preview:
        thumb = media.inside(EXPORTS_DIR/p["id"]/f"{cid}_{rid}.jpg",EXPORTS_DIR)
        try:
            thumb.parent.mkdir(exist_ok=True,parents=True)
            api.generate_clip_thumbnail(output,min(1.5,opts["end_sec"]/2),c["title"],thumb)
        except Exception:
            thumb = None
    result.update(planned_duration=opts["end_sec"],output_start=0)
    with _connect(store.db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS native_renders (
                    id TEXT PRIMARY KEY, project_id TEXT, clip_id TEXT, version INTEGER,
                    preview INTEGER, meta TEXT, created REAL)""")
        db.execute("INSERT INTO native_renders VALUES(?,?,?,?,?,?,?)",
                   (rid,p["id"],cid,expected,int(preview),json.dumps(result),time.time()))
        require(db.execute("SELECT 1 FROM clips WHERE id=? AND json_extract(timeline_json,'$.native_version')=?",
                           (cid,expected)).fetchone(),"version_conflict","Клип изменился. Предыдущий экспорт сохранён")
        if not preview:
            db.execute("""UPDATE clips SET export_path=?, thumbnail_path=?,
                       timeline_json=json_set(timeline_json,'$.export_version',?) WHERE id=?""",
                       (str(output),str(thumb) if thumb else None,expected,cid))
    return dict(render_id=rid,qc=result.get("qc"),clip=store.get_clip(cid))


@router.post("/{cid}/render")
def run(cid: str, expected: int, request: Request, preview: bool=False, check: bool=False):
    g = request.app.state.gateway
    with errors():
        return execute(g,render,g.api,cid,expected,preview,check)
