"""Output-time track operations and the single conversion to renderer arguments."""
from pathlib import Path
from uuid import uuid4

from .contract import Plan, Style, require, Fault
from ..core import branding
from ..config import ASSETS_DIR, PROFILE_PATH
from ..ai.director import LEGACY_LAYOUT_MAP
from . import media
from ..video.banners import BANNER_PRESETS, resolve_banner_preset
from ..video.layouts import LAYOUT_BY_ID
from ..video.motion_studio import MOTION_EFFECTS, STICKER_BY_ID
from ..video.subtitles import SUBTITLE_PRESETS, SUBTITLE_PRESET_ALIASES

HANDLES = dict(twitch="twitch_nick", tiktok="tiktok_nick", telegram="telegram_channel", youtube="youtube_channel")
ANIMATIONS = ["fade_in", "ease_out_slide", "spring_pop", "none"]


def profile():
    media.local(PROFILE_PATH)
    raw = branding.load_profile()
    return {k: str(raw.get(k) or "")[:100] for k in HANDLES.values()}


def saved_assets():
    assets = {}
    root = media.local(ASSETS_DIR / "stickers")
    logo = branding.load_profile().get("logo_path")
    files = list(root.glob("*")) if root.is_dir() else []
    if logo:
        files.append(Path(logo))
    for path in files:
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            continue
        try:
            path = media.inside(path, ASSETS_DIR)
            if path.is_file() and path.stat().st_nlink == 1:
                assets["profile_logo" if str(path) == logo else "custom_"+path.stem] = str(path)
        except (Fault, OSError):
            continue
    return assets


def duration(segments):
    return round(sum(s["end"] - s["start"] for s in segments), 6)


def positioned(segments):
    t = 0.
    for s in segments:
        yield t, s
        t += s["end"] - s["start"]


def intersect(a, b, t0, t1, offset):
    lo, hi = max(a, t0), min(b, t1)
    if hi - lo > .00001:
        return dict(start=round(lo + offset, 6), end=round(hi + offset, 6))


def remap(plan, segments):
    """Project old output intervals through common source samples, even after reorder."""
    old = plan["segments"]
    tracks = [(plan, "words"), (plan, "layers"), (plan["framing"], "composition_segments")]
    pieces = []
    for dst, new in positioned(segments):
        for src, prev in positioned(old):
            a, b = max(new["start"], prev["start"]), min(new["end"], prev["end"])
            if b > a:
                first = src + a - prev["start"]
                pieces.append((first, first + b - a, dst + a - new["start"] - first))
    pieces.sort(key=lambda p: p[0] + p[2])
    for owner, key in tracks:
        if owner[key] is None:
            continue
        result = []
        for a, b, delta in pieces:
            for item in owner[key]:
                times = intersect(item["start"], item["end"], a, b, delta)
                if times:
                    result.append({**item, **times})
        owner[key] = result
    plan["mix"]["cues"] = [
        dict(cue, at=round(cue["at"] + delta, 6))
        for a, b, delta in pieces for cue in plan["mix"]["cues"] if a <= cue["at"] < b
    ]
    plan["segments"] = segments


def trim(plan, start, end):
    require(start < end <= duration(plan["segments"]) + .00001)
    spans = []
    for pos, s in positioned(plan["segments"]):
        span = intersect(start, end, pos, pos + s["end"] - s["start"], s["start"] - pos)
        if span:
            spans.append(span)
    remap(plan, spans)


def words_for(plan, transcript):
    if plan["words"] is not None:
        return plan["words"]
    result = []
    for pos, s in positioned(plan["segments"]):
        for seg in transcript.get("segments", []):
            if seg["end"] <= s["start"] or seg["start"] >= s["end"]:
                continue
            for w in seg.get("words") or []:
                times = intersect(w["start"], w["end"], s["start"], s["end"], pos - s["start"])
                if times:
                    text = str(w["word"]).strip().translate(str.maketrans("", "", "{}\\"))
                    if text:
                        result.append(dict(text=text, **times))
    return result


def validate(plan, source_duration):
    p = Plan.model_validate(plan).model_dump()
    total = duration(p["segments"])
    regions = p["custom_regions"]
    require(len({r["id"] for r in regions}) == len(regions), "duplicate_region")
    require(1 <= total <= 300, "invalid_duration", "Use 1 to 300 output seconds")
    last = -1
    for s in sorted(p["segments"], key=lambda x: x["start"]):
        require(last <= s["start"] and s["end"] <= source_duration + .00001, "source_range_conflict")
        require(s["end"] - s["start"] >= .24999, "segment_too_short")
        last = s["end"]
    require(p["subtitle_preset"] in SUBTITLE_PRESETS or p["subtitle_preset"] in SUBTITLE_PRESET_ALIASES,
            "unknown_caption_style")
    for track in [p["words"] or [], p["framing"]["composition_segments"]]:
        last = 0
        for item in track:
            require(item["start"] >= last - .00001 and item["end"] <= total + .00001, "invalid_track")
            last = item["end"]
    shots = p["framing"]["composition_segments"]
    if shots:
        require(abs(duration(shots) - total) < .0001 and all(s["end"]-s["start"] >= .1 for s in shots),
                "incomplete_shot_track", "Provide continuous shots or replace the full plan")
    if p["framing"]["enable_dynamic_composition"] and not shots:
        require(p["aspect"] == "9:16" and not p["cam1_crop"], "unsupported_auto_composition")
    require(all(c["at"] < total for c in p["mix"]["cues"]), "invalid_audio_time")
    handles = profile()
    if p["rotate_banners"]:
        require(any(handles[HANDLES[k]].strip() for k in ("twitch", "tiktok", "telegram")), "missing_handle")
    for layer in p["layers"]:
        require(layer["end"] <= total + .00001, "invalid_layer_time")
        if layer["kind"] == "banner":
            require(not p["rotate_banners"], "choose_rotation_or_manual_banners")
            require(layer["preset"] in BANNER_PRESETS and layer["animation"] in ANIMATIONS, "unknown_banner")
            require(handles.get(HANDLES.get(BANNER_PRESETS[layer["preset"]]["platform"]), "").strip(), "missing_handle")
        else:
            require((layer["preset"] in STICKER_BY_ID or layer["preset"] in saved_assets())
                    and layer["animation"] in {m["id"] for m in MOTION_EFFECTS},
                    "unknown_sticker_or_effect")
    return p


def style_fields(raw):
    out = {k: raw[k] for k in Style.model_fields if k in raw}
    if out.get("layout") not in LAYOUT_BY_ID:
        out["layout"] = LEGACY_LAYOUT_MAP.get(out.get("layout"), "blur_backdrop")
    if out.get("custom_regions") is None:
        out.pop("custom_regions", None)
    return out


def read_plan(c):
    tl = c["timeline"]
    if "native_plan" in tl:
        return tl["native_plan"]
    return Plan(**style_fields({**tl, "layout": c["layout"], "aspect": c["aspect"]}),
                segments=[dict(start=c["start_time"], end=c["end_time"])]).model_dump()


def version(c):
    return c["timeline"].get("native_version", 0)


def director_plan(moment):
    """Translate only known composition fields. Never pass through provider paths or filters."""
    spec = moment.get("edit_plan")
    require(spec, "unavailable")
    length = moment["end"] - moment["start"]
    layers = []
    for kind, entries in (("banner", spec.get("banners")), ("sticker", spec.get("stickers"))):
        for item in entries or []:
            start = float(item.get("start_sec", item.get("delay", 0)))
            end = min(length, start + float(item.get("duration_sec", item.get("duration", length))))
            if start >= end:
                continue
            preset = item.get("sticker_id")
            if kind == "banner":
                preset = resolve_banner_preset(item["preset"])["id"]
                require(BANNER_PRESETS[preset]["platform"] == item["platform"], "unknown_banner")
            layers.append(dict(kind=kind, start=start, end=end, preset=preset,
                animation=item.get("animation", item.get("effect", "fade")), **media.pick(item, "x y scale")))
    mix = media.pick(spec, "normalize_audio denoise_audio")
    if spec.get("add_sfx") and spec.get("sfx_style") != "none":
        mix["cues"] = [dict(at=.12, style=spec["sfx_style"])]
    return Plan(**style_fields(spec), segments=[media.pick(moment, "start end")],
                layers=layers, mix=mix).model_dump()


def summary(c):
    return dict(clip_id=c["id"], project_id=c["project_id"], title=c["title"],
                version=version(c), legacy=not version(c))


def operate(store, project, c, name, args, transcript):
    if name == "create_clip":
        plan = Plan(segments=[dict(start=args["start"], end=args["end"])]).model_dump()
    else:
        plan = read_plan(c)
        if name in ("get_clip", "get_timeline", "preview_clip"):
            return dict(**summary(c), plan=plan, seconds=duration(plan["segments"]),
                        legacy_projection=not version(c))
        if name == "get_captions":
            words = words_for(plan, transcript())
            require(words, "unavailable", "No timed words")
            return dict(**summary(c), words=words)
        require(version(c) == args["expected_version"], "version_conflict", "Reload get_timeline")
        require(version(c) or name == "duplicate_clip", "legacy_clip", "Duplicate the legacy projection before editing")
    segs = plan["segments"]
    i = args.get("index")
    if name == "apply_director_plan":
        require((args["plan"] is None) != (args["moment_index"] is None))
        plan = args["plan"] or director_plan(project["moments"][args["moment_index"]])
    elif name == "update_timeline":
        remap(plan, args["segments"])
    elif name == "trim_clip":
        trim(plan, args["start"], args["end"])
    elif name == "split_clip":
        for j, (pos, s) in enumerate(positioned(segs)):
            point = round(s["start"] + args["at"] - pos, 6)
            if s["start"] < point < s["end"]:
                segs[j:j+1] = [dict(s, end=point), dict(s, start=point)]
                break
        else:
            raise Fault("invalid_split")
    elif name == "remove_segment":
        require(i < len(segs))
        remap(plan, [s for j, s in enumerate(segs) if j != i])
    elif name == "reorder_segments":
        require(sorted(args["order"]) == list(range(len(segs))))
        remap(plan, [segs[j] for j in args["order"]])
    elif name == "set_game_crop":
        plan["game_crop"] = args["crop"]
    elif name == "set_camera_crop":
        plan[f"cam{args['camera']}_crop"] = args["crop"]
    elif name == "set_caption_timing":
        words = words_for(plan, transcript())
        words[i].update(start=args["start"], end=args["end"])
        plan["words"] = words
    elif name in ("add_banner", "add_sticker"):
        require(name == "add_" + args["layer"]["kind"])
        plan["layers"].append(args["layer"])
    elif name == "remove_overlay":
        plan["layers"].pop(i)
    elif name == "update_overlay":
        plan["layers"][i] = args["layer"]
    elif name == "set_animation":
        plan["layers"][i]["animation"] = args["animation"]
    elif name == "apply_template":
        tpl = next((t for t in branding.list_templates() if t["id"] == args["template_id"]), None)
        require(tpl, "not_found")
        plan.update(style_fields(tpl))
    elif name == "save_template":
        item = branding.save_template(dict(id="tpl_" + uuid4().hex, name=args["name"], **style_fields(plan)))
        return {"template_id": item["id"]}
    elif name not in ("create_clip", "duplicate_clip"):
        updates = {k: v for k, v in args.items() if k in plan}
        require(updates, "unsupported_operation")
        plan.update(updates)
    plan = validate(plan, project["duration"])
    new = name in ("create_clip", "duplicate_clip")
    tl = dict(native_plan=plan, native_version=1 if new else version(c)+1, **style_fields(plan))
    return summary(store.save_clip(project["id"], args["title"] if new else c["title"],
        min(s["start"] for s in plan["segments"]), max(s["end"] for s in plan["segments"]),
        layout=plan["layout"], aspect=plan["aspect"], clip_id=None if new else c["id"], timeline=tl,
        expected_version=None if new else version(c)))


def render_args(p, transcript):
    handles = profile()
    banners, stickers = [], []
    for layer in p["layers"]:
        opts = {k: layer[k] for k in ("x", "y", "scale")}
        opts["exact_interval"] = True
        length = layer["end"] - layer["start"]
        if layer["kind"] == "banner":
            platform = BANNER_PRESETS[layer["preset"]]["platform"]
            banners.append(dict(**opts, preset=layer["preset"], nick=handles[HANDLES[platform]],
                timing_mode="custom", start_sec=layer["start"], duration_sec=length, animation=layer["animation"]))
        else:
            if layer["preset"] not in STICKER_BY_ID:
                opts["asset_path"] = saved_assets()[layer["preset"]]
            stickers.append(dict(**opts, sticker_id=layer["preset"], delay=layer["start"],
                                 duration=length, effect=layer["animation"]))
    words = words_for(p, transcript)
    require(not p["add_subtitles"] or words or p["words"] == [], "unavailable",
            "Analyze speech, supply timed words or disable subtitles")
    h = p["highlight"]
    options = {k: p[k] for k in ("layout", "aspect", "subtitle_preset", "subtitle_scale", "rotate_banners",
                                  "game_crop", "cam1_crop", "cam2_crop", "split_ratio", "add_subtitles")}
    return dict(**options, **p["mix"], **p["framing"], banners=banners, stickers=stickers,
                game_zoom=p["game_zoom"], transition=p["transition"], add_zoom=p["add_zoom"],
                force_layout=True, custom_regions=p["custom_regions"], source_segments=p["segments"],
                start_sec=0., end_sec=duration(p["segments"]),
                caption_bottom=p["bottom"], caption_highlight="&H00"+h[5:7]+h[3:5]+h[1:3] if h else None,
                transcript={"segments": [dict(start=w["start"], end=w["end"], text=w["text"],
                    words=[dict(start=w["start"], end=w["end"], word=w["text"])]) for w in words]})

