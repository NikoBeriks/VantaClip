"""Editor Document 2. Source spans use project seconds, all tracks use output seconds."""
from copy import deepcopy
from pathlib import Path
from typing import Literal
from pydantic import Field

from . import editing, media
from .contract import Color, Key, Model, Plan, Scale, Span, Unit, require
from ..config import ASSETS_DIR
from ..video.banners import build_rotating_profile_banners
from ..video.layouts import compute_layout_geometry


class TimedWord(Span):
    word: str = Field(max_length=128)


class Caption(Span):
    id: Key
    text: str = Field(min_length=1, max_length=512)
    words: list[TimedWord] = Field(default_factory=list, max_length=180)


class CaptionStyle(Model):
    font: Literal["Segoe UI", "Arial", "Tahoma", "Verdana"] | None = None
    color: Color | None = None
    outline: int | None = Field(default=None, ge=0, le=12)
    shadow: int | None = Field(default=None, ge=0, le=10)
    background: bool | None = None


class Surface(Span):
    id: Key
    kind: Literal["banner","sticker","text","image"]
    visible: bool = True
    locked: bool = False
    x: Unit
    y: Unit
    z_index: int = Field(ge=-1000, le=1000)
    scale: Scale = 1
    opacity: float = Field(ge=.05, le=1, default=1)
    animation: Key = "none"
    preset: Key | None = None
    nick: str = Field(default="", max_length=100)
    custom_text: str = Field(default="", max_length=100)
    bg_color: Color | None = None
    text_color: Color | None = None
    text: str = Field(default="", max_length=512)
    image_path: str | None = Field(default=None, max_length=1024)
    width: float = Field(default=.45, ge=.05, le=.9)
    font_size: int = Field(default=44, ge=12, le=180)
    color: Color = "#FFFFFF"
    bg_enabled: bool = True
    loop: bool = True
    # Retain compatible template parameters without accepting arbitrary renderer paths.
    style: dict = Field(default_factory=dict)


class Document(Model):
    schema_version: Literal[2]
    title: str = Field(min_length=1, max_length=256)
    base_kind: Literal["clean","baked"]
    plan: Plan
    layers: list[Surface] = Field(max_length=48)
    captions: list[Caption] = Field(max_length=1800)
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
    safe_zone: Literal["none","tiktok","shorts","reels"] = "tiktok"
    framing_mode: Literal["auto","stable","manual"] = "stable"
    locked: bool = False
    manual: list[Key] = Field(default_factory=list, max_length=64)
    censor: bool = False


TEXT_STYLE = {"align","stroke_width","stroke_color","font_family","shadow_enabled","shadow_blur",
              "shadow_color","bg_opacity","bg_radius","glow_enabled","glow_color","rotation",
              "letter_spacing","fade_out_sec","alt_texts","period_sec"}


def geometry(plan, width, height):
    return compute_layout_geometry(plan["layout"], aspect=plan["aspect"], src_w=width, src_h=height,
        **{key:plan.get(key) for key in ("split_ratio","cam1_crop","cam2_crop","custom_regions","game_crop","game_zoom")})


def cues(segments, transcript):
    result = []
    for pos, span in editing.positioned(segments):
        def project(item):
            return editing.intersect(item["start"], item["end"], span["start"], span["end"], pos-span["start"])
        for seg in transcript.get("segments", []):
            times = project(seg)
            if not times or not str(seg.get("text") or "").strip():
                continue
            words = [dict(word=w["word"], **t) for w in seg.get("words") or [] if (t := project(w))]
            text = " ".join(w["word"].strip() for w in words) if words else seg["text"]
            result.append(dict(id=f"line_{len(result)}", text=text.strip(), words=words, **times))
    return result


def migrate(clip, kind, length, transcript):
    tl = clip["timeline"]
    saved = tl.get("editor_document")
    if saved and saved["base_kind"] == kind:
        return Document.model_validate(saved).model_dump()
    plan = deepcopy(editing.read_plan(clip))
    lines = cues(plan["segments"], transcript)
    if plan.get("words"):
        speech = editing.render_args({**plan,"layers":[]}, transcript)["transcript"]
        lines = cues([dict(start=0., end=editing.duration(plan["segments"]))], speech)
    if tl.get("custom_subtitles"):
        lines = cues(plan["segments"], dict(segments=tl["custom_subtitles"]))
    if kind == "baked":
        lines = cues([dict(start=0., end=length)], dict(segments=lines))
        plan = Plan(segments=[dict(start=0.,end=length)], aspect=clip["aspect"], layout="fit_16_9",
                    add_subtitles=False, mix=dict(normalize_audio=False)).model_dump()
        tl = {}
    total = editing.duration(plan["segments"])
    projected = editing.project_to_studio(plan)
    banners = tl.get("banners", projected["banners"]) or []
    if plan["rotate_banners"] and not banners:
        banners = build_rotating_profile_banners(editing.profile(),layout_id=plan["layout"],
                                                 aspect=plan["aspect"],clip_dur=total)
    layers = []
    for kind_name, items in (("banner",banners), ("sticker",tl.get("stickers", projected["stickers"])),
                             ("text",tl.get("overlays"))):
        for raw in items or []:
            item = {k:v for k,v in raw.items() if k in Surface.model_fields}
            mode = raw.get("timing_mode", "custom" if kind_name=="sticker" else "full")
            start = raw.get("delay",raw.get("start_sec",0.))
            dur = raw.get("duration",raw.get("duration_sec",total))
            if mode == "full":
                start,dur = 0.,total
            elif mode == "end_only":
                start = max(0.,total-dur)
            item.update(id=raw.get("id") or f"layer_{len(layers)}", kind=raw.get("kind",kind_name),
                        start=start,end=min(total,start+dur),z_index=raw.get("z_index",20),
                        style={k:v for k,v in raw.items() if k in TEXT_STYLE})
            if kind_name == "sticker":
                item.update(preset=raw["sticker_id"],animation=raw.get("effect","pop"))
            item["scale"] = min(1.5,max(.65,item.get("scale",1.)))
            layers.append(item)
    plan.update(words=None,layers=[],rotate_banners=False)
    if not lines:
        plan["add_subtitles"] = False
    return Document(schema_version=2,title=clip["title"],base_kind=kind,plan=plan,layers=layers,
                    safe_zone=tl.get("safe_zone_platform") or "tiktok",captions=lines,
                    framing_mode="auto" if any(plan["framing"].values()) else "stable").model_dump()


def compile_document(raw, origin, limit, *, exporting=False):
    """The sole adapter for both persistence and export. Never silently omit a visible layer."""
    doc = Document.model_validate(raw).model_dump()
    plan = deepcopy(doc["plan"])
    require(not plan["layers"] and not plan["words"] and not plan["rotate_banners"], "second_track")
    require(all(origin-.00001 <= s["start"] and s["end"] <= limit+.00001 for s in plan["segments"]),
            "outside_fragment","Обрезка выходит за границы сохранённого видео")
    total = editing.duration(plan["segments"])
    tracks = doc["layers"] + doc["captions"]
    require(len({x["id"] for x in tracks}) == len(tracks), "duplicate_id")
    require(all(x["end"] <= total+.00001 and x["end"]-x["start"] >= .01 for x in tracks),
            "invalid_time","Проверьте границы слоёв и реплик")
    last = 0.
    native_words = []
    for cue in doc["captions"]:
        require(cue["start"] >= last-.00001 and cue["text"].strip(), "overlap","Проверьте порядок и текст реплик")
        last = cue["end"]
        edge = cue["start"]
        for w in cue["words"]:
            require(edge-.0001 <= w["start"] and w["end"] <= last+.0001, "word_time","Проверьте время слов")
            edge = w["end"]
        for w in cue["words"] or [dict(word=cue["text"],start=cue["start"],end=cue["end"])]:
            text = w["word"].strip().translate(str.maketrans("", "", "{}\\\n\r\t"))
            if text:
                native_words.append(dict(start=w["start"],end=w["end"],text=text))
    if len(native_words) <= 1800 and all(len(w["text"]) <= 128 for w in native_words):
        plan["words"] = native_words
    if exporting:
        require(not plan["add_subtitles"] or native_words, "empty_captions",
                "Добавьте реплики, распознайте речь или выключите субтитры")
        if plan["layout"] in ("top_cam","bottom_cam","circle_cam","fixed_split","dual_cam"):
            require(plan["cam1_crop"], "camera_required","Укажите область камеры или выберите полный кадр")
        require(not plan["add_zoom"] or plan["layout"] == "fullscreen","zoom_layout","Зум доступен в режиме «На весь экран»")
    bins = {"banners":[], "stickers":[], "overlays":[]}
    for l in doc["layers"]:
        if not l["visible"]:
            continue
        start, end = l["start"], l["end"]
        kind = l["kind"]
        item = {k:v for k,v in l.items() if v is not None}
        item.update(start_sec=start,duration_sec=end-start, timing_mode="custom",exact_interval=True)
        if kind in ("banner","sticker"):
            layer = {k:l[k] for k in ("kind","preset","start","end","x","y","scale","animation","opacity","z_index")}
            if kind == "banner":
                layer["nick"] = (l["custom_text"] or l["nick"]).strip()
                require(layer["nick"], "no_text","Укажите ник или текст баннера")
                bins["banners"].append(item)
            else:
                item.update(sticker_id=l["preset"],delay=start,duration=end-start,effect=l["animation"])
                if l["preset"] not in editing.STICKER_BY_ID:
                    item["asset_path"] = editing.saved_assets().get(l["preset"])
                    require(item["asset_path"], "asset_missing","Файл стикера недоступен. Замените стикер")
                bins["stickers"].append(item)
            plan["layers"].append(layer)
        else:
            if kind == "image":
                path = media.inside(Path(l["image_path"] or ""), ASSETS_DIR)
                require(path.is_file() and path.suffix.lower() in (".png",".jpg",".webp",".jpeg"),"asset_missing",
                        "Файл логотипа недоступен. Загрузите его ещё раз")
            else:
                require(l["text"].strip(),"empty_text","Введите текст слоя")
            require(l["animation"] in ("none","fade_in","fade_out","slide_left","slide_right","slide_up","slide_down",
                   "bounce","pulse","scale","typewriter","dynamic_switch","glow","platinum_shimmer"),"unknown_animation")
            item.update({k:v for k,v in l["style"].items() if k in TEXT_STYLE})
            item.update(width=min(.85,l["width"]*l["scale"]),font_size=round(l["font_size"]*l["scale"]))
            bins["overlays"].append(item)
    return doc, editing.validate(plan,limit), bins


def options(doc, origin, limit):
    doc, plan, bins = compile_document(doc, origin, limit, exporting=True)
    opts = editing.render_args({**plan,"words":[]}, {})
    opts.update(**bins, transcript=dict(segments=doc["captions"]), studio=True,
                caption_style=doc["caption_style"], censor_profanity=doc["censor"],
                safe_zone_platform=doc["safe_zone"], auto_qc_fix=False, trim_stream_borders=False,
                game_zoom=plan["game_zoom"] or 1.)
    opts["source_segments"] = [dict(start=round(s["start"]-origin,6), end=round(s["end"]-origin,6))
                               for s in plan["segments"]]
    return opts
