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
    require(source_duration is not None and source_duration > 0, "unavailable", "Source media duration unavailable")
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
            require(layer.get("nick") or handles.get(HANDLES.get(BANNER_PRESETS[layer["preset"]]["platform"]), "").strip(), "missing_handle")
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


def project_to_studio(plan):
    """Project canonical native_plan fields into Studio-readable timeline keys."""
    out = style_fields(plan)
    mix = plan.get("mix") or {}
    out["normalize_audio"] = bool(mix.get("normalize_audio", True))
    out["denoise_audio"] = bool(mix.get("denoise_audio", False))
    out["volume_gain"] = float(mix.get("volume_gain", 1.0))
    cues = mix.get("cues") or []
    out["sfx_style"] = cues[0]["style"] if cues else "none"
    handles = profile()
    banners, stickers = [], []
    for layer in plan.get("layers") or []:
        length = round(float(layer["end"]) - float(layer["start"]), 4)
        if layer["kind"] == "banner":
            platform = BANNER_PRESETS.get(layer["preset"], {}).get("platform", "twitch")
            banners.append({
                "preset": layer["preset"],
                "platform": platform,
                "nick": layer.get("nick") or handles.get(HANDLES.get(platform, ""), ""),
                "x": layer["x"],
                "y": layer["y"],
                "scale": layer["scale"], "opacity": layer.get("opacity",1), "z_index": layer.get("z_index",20),
                "animation": layer["animation"],
                "timing_mode": "custom",
                "start_sec": layer["start"],
                "duration_sec": length,
            })
        else:
            stickers.append({
                "sticker_id": layer["preset"],
                "x": layer["x"],
                "y": layer["y"],
                "scale": layer["scale"], "opacity": layer.get("opacity",1), "z_index": layer.get("z_index",20),
                "effect": layer["animation"],
                "delay": layer["start"],
                "duration": length,
            })
    out["banners"] = banners
    out["stickers"] = stickers
    return out


def merge_studio_edits(existing_clip, start_time, end_time, aspect, layout, studio_tl, source_duration):
    """Merge Studio UI or AI Director edits into the unified versioned native_plan.

    Returns (timeline_dict, warnings). Preserves MCP-authored tracks (words, framing,
    multi-segment cuts, highlight, bottom, game_crop) and records a legacy_backup if
    migrating a legacy 1.1.2 clip with non-portable fields.
    """
    import copy

    warnings = []
    studio_tl = dict(studio_tl or {})
    prev_tl = dict(existing_clip.get("timeline") or {}) if existing_clip else {}
    cur_ver = int(prev_tl.get("native_version") or 0)
    legacy_backup = prev_tl.get("legacy_backup")

    if existing_clip and "native_plan" in prev_tl:
        plan = copy.deepcopy(prev_tl["native_plan"])
    else:
        if existing_clip and not cur_ver:
            non_portable = [k for k in ("overlays", "cut_ranges", "remove_silence", "music_path") if prev_tl.get(k)]
            if non_portable:
                legacy_backup = copy.deepcopy(prev_tl)
                warnings.append(
                    f"Сохранена резервная копия legacy_backup для непереносимых полей 1.1.2: {', '.join(non_portable)}"
                )
        base_style = style_fields({**prev_tl, "layout": layout, "aspect": aspect})
        plan = Plan(**base_style, segments=[dict(start=float(start_time), end=float(end_time))]).model_dump()

    # Update timeline span if start/end changed on a single-segment plan
    old_start = min(s["start"] for s in plan["segments"])
    old_end = max(s["end"] for s in plan["segments"])
    if abs(float(start_time) - old_start) > 1e-3 or abs(float(end_time) - old_end) > 1e-3:
        if len(plan["segments"]) == 1:
            remap(plan, [dict(start=float(start_time), end=float(end_time))])
        else:
            warnings.append("Многосегментная шкала сохранена; для изменения отдельных сегментов используйте MCP.")

    # Normalize layout/aspect and style fields
    resolved_layout = layout if layout in LAYOUT_BY_ID else LEGACY_LAYOUT_MAP.get(layout, plan["layout"])
    plan["layout"] = resolved_layout
    if aspect in ("9:16", "16:9", "1:1", "4:5"):
        plan["aspect"] = aspect

    for field in ("subtitle_preset", "subtitle_scale", "add_subtitles", "add_zoom", "rotate_banners",
                  "split_ratio", "game_zoom", "cam1_crop", "cam2_crop", "custom_regions"):
        if field in studio_tl:
            val = studio_tl[field]
            if field == "subtitle_preset" and val not in SUBTITLE_PRESETS and val not in SUBTITLE_PRESET_ALIASES:
                continue
            if field == "custom_regions" and val is None:
                continue
            if field == "subtitle_scale" and val is not None:
                val = max(0.65, min(1.5, float(val)))
            if field == "split_ratio" and val is not None:
                val = max(0.25, min(0.75, float(val)))
            if field == "game_zoom" and val is not None:
                val = max(1.0, min(1.5, float(val)))
            plan[field] = val

    if "transition" in studio_tl:
        tr_val = str(studio_tl["transition"] or "none")
        plan["transition"] = tr_val if tr_val in ("none", "fade") else "fade"

    # Audio mix
    mix = dict(plan.get("mix") or {})
    if "normalize_audio" in studio_tl:
        mix["normalize_audio"] = bool(studio_tl["normalize_audio"])
    if "denoise_audio" in studio_tl:
        mix["denoise_audio"] = bool(studio_tl["denoise_audio"])
    if "volume_gain" in studio_tl and studio_tl["volume_gain"] is not None:
        mix["volume_gain"] = max(0.1, min(2.0, float(studio_tl["volume_gain"])))
    if "sfx_style" in studio_tl:
        sfx = str(studio_tl["sfx_style"] or "none")
        if sfx in ("whoosh", "pop", "impact", "riser", "ding"):
            if not mix.get("cues"):
                mix["cues"] = [dict(at=0.12, style=sfx)]
            else:
                mix["cues"][0]["style"] = sfx
        elif sfx == "none" and len(mix.get("cues") or []) <= 1:
            mix["cues"] = []
    plan["mix"] = mix

    # Banners & stickers from Studio -> unified layers (only if Studio explicitly sent them)
    studio_banners_meta: list[dict] = []
    studio_stickers_meta: list[dict] = []
    if "banners" in studio_tl or "stickers" in studio_tl:
        total_dur = duration(plan["segments"])
        handles = profile()
        new_layers = []
        valid_effects = {m["id"] for m in MOTION_EFFECTS}
        saved_st = saved_assets()
        for b in studio_tl.get("banners") or []:
            preset_id = resolve_banner_preset(b.get("preset", ""))["id"] if b.get("preset") else None
            if not preset_id or preset_id not in BANNER_PRESETS:
                continue
            plat = BANNER_PRESETS[preset_id]["platform"]
            eff_nick = str(b.get("custom_text") or b.get("nick") or handles.get(HANDLES.get(plat, ""), "") or "").strip()
            if not eff_nick:
                warnings.append(f"Баннер {preset_id} пропущен: не указан ник {plat}")
                continue
            s0 = max(0.0, float(b.get("start_sec", 0.0)))
            s1 = min(total_dur, s0 + max(0.25, float(b.get("duration_sec", total_dur))))
            if s1 <= s0:
                continue
            anim = str(b.get("animation", "fade_in"))
            if anim not in ANIMATIONS:
                anim = "fade_in"
            if b.get("timing_mode", "full") == "full":
                s0, s1 = 0., total_dur
            elif b.get("timing_mode") == "end_only":
                s0, s1 = max(0., total_dur - b["duration_sec"]), total_dur
            if b.get("visible", True) is not False:
                new_layers.append(dict(
                    kind="banner", preset=preset_id, animation=anim, nick=eff_nick,
                    opacity=b.get("opacity",1), z_index=b.get("z_index",20),
                    start=round(s0, 4), end=round(s1, 4),
                    x=max(0.0, min(1.0, float(b.get("x", 0.5)))),
                    y=max(0.0, min(1.0, float(b.get("y", 0.2)))),
                    scale=max(0.65, min(1.5, float(b.get("scale", 1.0)))),
                ))
            studio_banners_meta.append({
                "id": str(b.get("id") or f"bnr_{len(studio_banners_meta)}"),
                "platform": plat,
                "preset": preset_id,
                "nick": eff_nick,
                "custom_text": str(b.get("custom_text") or ""),
                "x": max(0.0, min(1.0, float(b.get("x", 0.5)))),
                "y": max(0.0, min(1.0, float(b.get("y", 0.2)))),
                "scale": max(0.5, min(1.8, float(b.get("scale", 1.0)))),
                "opacity": max(0.1, min(1.0, float(b.get("opacity", 0.98)))),
                "timing_mode": str(b.get("timing_mode") or "full"),
                "start_sec": round(s0, 4),
                "duration_sec": round(float(b.get("duration_sec", total_dur)), 4),
                "animation": anim,
                "visible": b.get("visible", True) is not False,
                "z_index": int(b.get("z_index", 20)),
            })
        for st in studio_tl.get("stickers") or []:
            sid = str(st.get("sticker_id") or "")
            if sid not in STICKER_BY_ID and sid not in saved_st:
                continue
            s0 = max(0.0, float(st.get("delay", 0.0)))
            s1 = min(total_dur, s0 + max(0.25, float(st.get("duration", total_dur))))
            if s1 <= s0:
                continue
            eff = str(st.get("effect", "fade"))
            if eff not in valid_effects:
                eff = "fade"
            if st.get("visible", True) is not False:
                new_layers.append(dict(
                    kind="sticker", preset=sid, animation=eff,
                    opacity=st.get("opacity",1), z_index=st.get("z_index",25),
                    start=round(s0, 4), end=round(s1, 4),
                    x=max(0.0, min(1.0, float(st.get("x", 0.5)))),
                    y=max(0.0, min(1.0, float(st.get("y", 0.2)))),
                    scale=max(0.65, min(1.5, float(st.get("scale", 1.0)))),
                ))
            studio_stickers_meta.append({
                "id": str(st.get("id") or f"stk_{len(studio_stickers_meta)}"),
                "sticker_id": sid,
                "name": str(st.get("name") or sid),
                "asset_path": st.get("asset_path"),
                "effect": eff,
                "x": max(0.0, min(1.0, float(st.get("x", 0.5)))),
                "y": max(0.0, min(1.0, float(st.get("y", 0.2)))),
                "scale": max(0.4, min(1.8, float(st.get("scale", 0.85)))),
                "opacity": max(0.1, min(1.0, float(st.get("opacity", 0.96)))),
                "delay": round(s0, 4),
                "duration": round(float(st.get("duration", total_dur)), 4),
                "loop": bool(st.get("loop", True)),
                "z_index": int(st.get("z_index", 25)),
                "visible": st.get("visible", True) is not False,
            })
        if new_layers and plan.get("rotate_banners") and any(l["kind"] == "banner" for l in new_layers):
            plan["rotate_banners"] = False
        plan["layers"] = new_layers

    if source_duration and source_duration > 0:
        plan = validate(plan, source_duration)
    else:
        plan = Plan.model_validate(plan).model_dump()

    tl = dict(native_plan=plan, native_version=cur_ver + 1, **project_to_studio(plan))
    if "banners" in studio_tl:
        tl["banners"] = studio_banners_meta
    if "stickers" in studio_tl:
        tl["stickers"] = studio_stickers_meta
    for passthrough in ("template", "safe_zone_platform", "overlays", "custom_subtitles", "cut_ranges", "remove_silence"):
        if passthrough in studio_tl:
            tl[passthrough] = studio_tl[passthrough]
        elif passthrough in prev_tl:
            tl[passthrough] = prev_tl[passthrough]
    if legacy_backup is not None:
        tl["legacy_backup"] = legacy_backup
    return tl, warnings


def summary(c):
    return dict(clip_id=c["id"], project_id=c["project_id"], title=c["title"],
                version=version(c), legacy=not version(c))


def operate(store, project, c, name, args, transcript, receipt=None):
    if name == "create_clip":
        plan = Plan(segments=[dict(start=args["start"], end=args["end"])]).model_dump()
    else:
        from copy import deepcopy
        plan = deepcopy(read_plan(c))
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
    tl = dict(native_plan=plan, native_version=1 if new else version(c)+1, **project_to_studio(plan))
    if c and c["timeline"].get("editor_document"):
        from .document import rebase
        require(c["timeline"].get("base_kind")!="baked","studio_base_required",
                "Монтаж поверх MP4 доступен в Studio. Исходная шкала проекта отличается.")
        tl = rebase(c,plan,name,args,project["duration"])
        if new:
            tl["editor_document"]["title"] = args["title"]
        tl.update(native_version=1 if new else version(c)+1)
        tl.pop("native_clipmaster",None)
        for k,v in project_to_studio(tl["native_plan"]).items():
            if k not in ("banners","stickers"):
                tl[k] = v
    if receipt and not new:
        tl["native_clipmaster"] = receipt[3]
    if not new and c["timeline"].get("legacy_backup") is not None:
        tl["legacy_backup"] = c["timeline"]["legacy_backup"]
    return summary(store.save_clip(project["id"], args["title"] if new else c["title"],
        min(s["start"] for s in plan["segments"]), max(s["end"] for s in plan["segments"]),
        layout=plan["layout"], aspect=plan["aspect"], clip_id=None if new else c["id"], timeline=tl,
        export_path=None if new else c.get("export_path"),
        thumbnail_path=None if new else c.get("thumbnail_path"),
        expected_version=None if new else version(c), edit_receipt=receipt[:3] if receipt else None))


def render_args(p, transcript):
    handles = profile()
    banners, stickers = [], []
    for layer in p["layers"]:
        opts = {k: layer[k] for k in ("x", "y", "scale")}
        opts.update(exact_interval=True, opacity=layer.get("opacity",1), z_index=layer.get("z_index",20))
        length = layer["end"] - layer["start"]
        if layer["kind"] == "banner":
            platform = BANNER_PRESETS[layer["preset"]]["platform"]
            banners.append(dict(**opts, preset=layer["preset"], nick=layer.get("nick") or handles[HANDLES[platform]],
                timing_mode="custom", start_sec=layer["start"], duration_sec=length, animation=layer["animation"]))
        else:
            if layer["preset"] not in STICKER_BY_ID:
                opts["asset_path"] = saved_assets()[layer["preset"]]
            stickers.append(dict(**opts, sticker_id=layer["preset"], delay=layer["start"],
                                 duration=length, effect=layer["animation"]))
    words = words_for(p, transcript)
    has_transcript = bool(transcript.get("segments"))
    require(not p["add_subtitles"] or words or p["words"] == [] or has_transcript, "unavailable",
            "Analyze speech, supply timed words or disable subtitles")
    asr_words = words_for({**p, "words": None}, transcript) if any(len(str(w["text"]).split()) > 1 for w in words) else []
    rendered_segments = []
    for w in words:
        tokens = str(w["text"]).strip().split()
        if len(tokens) <= 1:
            seg_words = [dict(start=w["start"], end=w["end"], word=w["text"])]
        else:
            matched = [
                dict(start=max(w["start"], aw["start"]), end=min(w["end"], aw["end"]), word=aw["text"])
                for aw in asr_words
                if aw["end"] > w["start"] + 0.02 and aw["start"] < w["end"] - 0.02
                and min(w["end"], aw["end"]) > max(w["start"], aw["start"]) + 0.01
            ]
            norm_m = "".join(ch for ch in "".join(m["word"] for m in matched).lower() if ch.isalnum())
            norm_w = "".join(ch for ch in str(w["text"]).lower() if ch.isalnum())
            seg_words = matched if (matched and norm_m == norm_w) else []
        rendered_segments.append(dict(start=w["start"], end=w["end"], text=w["text"], words=seg_words))
    h = p["highlight"]
    options = {k: p[k] for k in ("layout", "aspect", "subtitle_preset", "subtitle_scale", "rotate_banners",
                                  "game_crop", "cam1_crop", "cam2_crop", "split_ratio", "add_subtitles")}
    return dict(**options, **p["mix"], **p["framing"], banners=banners, stickers=stickers,
                game_zoom=p["game_zoom"], transition=p["transition"], add_zoom=p["add_zoom"],
                force_layout=True, custom_regions=p["custom_regions"], source_segments=p["segments"],
                start_sec=0., end_sec=duration(p["segments"]),
                caption_bottom=p["bottom"], caption_highlight="&H00"+h[5:7]+h[3:5]+h[1:3] if h else None,
                transcript={"segments": rendered_segments})

