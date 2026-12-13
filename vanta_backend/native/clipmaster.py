"""Trusted runtime material and ClipPlan 1.0 -> native Plan 1 boundary."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from . import editing, media
from .contract import Fault, require
from ..config import ASSETS_DIR
from ..core.jobs import _connect
from ..video.subtitles import SUBTITLE_PRESETS

ROOT = Path(__file__).resolve().parents[1] / "vanta-clipmaster"
TRUST = "cd9a9aaece7c5f32dd818ad20339f13f59dd5dcdbb886e511d0d2e08cc8f1a81"
FULL = dict(x=0, y=0, w=1, h=1)
WEBCAM_LAYOUTS = frozenset({"top_cam", "bottom_cam", "circle_cam", "fixed_split", "dual_cam"})
SFX_STYLES = ("whoosh", "pop", "impact", "riser", "ding")


def allowed_music_assets():
    """Return verified local royalty-free music assets under ASSETS_DIR/music (never arbitrary paths)."""
    root = ASSETS_DIR / "music"
    if not root.is_dir():
        return {}
    out = {}
    for p in sorted(root.glob("*")):
        if p.suffix.lower() not in (".mp3", ".wav", ".ogg", ".m4a", ".flac"):
            continue
        try:
            verified = media.inside(p, ASSETS_DIR)
            if verified.is_file() and verified.stat().st_nlink == 1:
                out["music_" + verified.stem] = str(verified)
        except (Fault, OSError):
            continue
    return out


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def skill(features=None):
    raw = (ROOT / "manifest.json").read_text(encoding="utf8")
    require(sha256(raw.encode()).hexdigest() == TRUST, "untrusted_manifest")
    hashes = json.loads(raw)

    def read(name):
        require(name in hashes, "untrusted_module")
        text = (ROOT / name).read_text(encoding="utf8")
        require(sha256(text.encode()).hexdigest() == hashes[name], "untrusted_module")
        return text

    reg = json.loads(read("module-registry.json"))
    catalog = {m["id"]: m for m in reg["modules"]}
    reasons, modules = {}, {}

    def add(key, why, stack=()):
        require(key in catalog and key not in stack, "bad_dependency")
        if key in modules:
            return
        for dep in catalog[key]["depends_on"]:
            add(dep, "dependency:" + key, (*stack, key))
        modules[key] = read(catalog[key]["file"])
        reasons[key] = why

    for key in reg["always"]:
        add(key, "mandatory")
    for key in catalog if features is None else features:
        add(key, "catalog" if features is None else features[key])
    result = dict(version=reg["version"], skill_hash=TRUST, instructions=read("SKILL.md"),
                  modules=modules, reasons=reasons, schema=json.loads(read("schemas/clip-plan.schema.json")))
    if features is None:
        result.update(registry=reg, manifest=hashes, references={k: read(k) for k in
                      ("references/runtime-contract.md", "references/acceptance.md")})
    return result


def source_stamp(project, roots):
    path = media.video(project, roots)
    st = path.stat()
    return digest([project["id"], str(path), st.st_ino, st.st_size, st.st_mtime_ns])


def caption_phrases(row):
    """Split long ASR only on real, ordered word times and an exact token match."""
    text, words = row.get("text") or "", row.get("words") or []
    if len(text) <= 128 or not words:
        return [row]
    chunks, current = [], []
    last = row["start"]
    for word in words:
        token = str(word.get("word", "")).strip()
        if not token or len(token) > 128 or not last <= word["start"] < word["end"] <= row["end"]:
            return [row]
        if current and len(" ".join([*current, token])) > 96:
            chunks.append(dict(start=start, end=last, text=" ".join(current)))
            current = []
        if not current:
            start = word["start"]
        current.append(token)
        last = word["end"]
    chunks.append(dict(start=start, end=last, text=" ".join(current)))
    if "".join(text.split()) != "".join("".join(c["text"].split()) for c in chunks):
        return [row]
    return chunks


def context(service, sel, *, desktop_source=None, desktop_end_ms=None):
    from .service import clean
    p = service.store.get_project(sel["project_id"])
    c = service.store.get_clip(sel["clip_id"]) if sel["clip_id"] else None
    require(p and (not sel["clip_id"] or c and c["project_id"] == p["id"]), "project_scope")
    require(sel["operation"] == "discover" or c and editing.version(c), "native_clip_required")
    length = round((p["duration"] or 0) * 1000)
    if desktop_end_ms is not None:
        require(sel["start_ms"] < desktop_end_ms <= sel["start_ms"]+sel["seconds"]*1000,"source_range_conflict")
    if desktop_source is None:
        stamp = source_stamp(p, service.roots())
        actual = media.probe_media(media.video(p, service.roots()))["duration"]
    else:
        # This argument is supplied by the internal auto worker, never a request schema.
        path, offset, identity = desktop_source
        if identity:
            require(not p.get("video_path"), "source_changed")
            path = media.media_file(path, [media.project_dir(p["id"]) / "stream14"])
            size = media.probe_media(path)["duration"]
            require(offset*1000 <= sel["start_ms"] and min(length,desktop_end_ms or sel["start_ms"]+sel["seconds"]*1000)
                    <= round((offset+size)*1000), "source_range_conflict")
            stamp = digest([p["id"], identity, offset, path.stat().st_size])
            actual = length / 1000
        else:
            require(p.get("platform") == "local" and Path(p["source_url"]) == Path(p["video_path"]) == path,
                    "source_changed")
            stamp = source_stamp(p, [path])
            actual = media.probe_media(path)["duration"]
    require(actual > 0 and abs(actual*1000-length) <= 100, "source_duration_mismatch")
    length = min(length, round(actual*1000))
    lo = sel["start_ms"]
    hi = min(length, desktop_end_ms or lo + sel["seconds"] * 1000)
    require(lo < hi, "source_range_conflict")
    from ..ai.moment_semantics import MAX_DESKTOP_SEGMENTS, preference_profile
    # Only the internal desktop worker supplies an exact end. MCP keeps its
    # original packet budget and fails closed on truncated speech.
    speech_limit = MAX_DESKTOP_SEGMENTS if desktop_end_ms is not None else 192
    window = dict(start=lo/1000, seconds=(hi-lo)/1000, offset=0, limit=192, _phrase_words=True)
    records, missing, truncated, speech_bounds = [], [], [], []

    def record(kind, a, b, text, confidence):
        i, j = round(a*1000), round(b*1000)
        if text and lo <= i < j <= hi and len(text) <= 256:
            records.append(dict(id=f"e{len(records)}", kind=kind, source_in_ms=i, source_out_ms=j,
                                observation=clean(text), confidence=min(1., max(0., float(confidence or 0)))))
        else:
            truncated.append(kind)

    for name, kind, limit in [("get_transcript", "asr", speech_limit), ("get_audio_events", "audio", 8),
                              ("get_visual_events", "frame", 8), ("get_chat_events", "chat", 6)]:
        try:
            page = media.evidence(p, name, dict(window, limit=speech_limit) if kind == "asr" else window)
        except Fault as exc:
            if exc.code != "unavailable":
                raise
            page = {}
        if kind == "asr":
            speech_bounds = [[round(row["start"]*1000), round(row["end"]*1000)]
                             for row in page.get("items", [])]
            if page.get("total", 0) > speech_limit:
                require(sel["operation"] != "plan", "HLT-06", "Use a shorter window to preserve speech boundaries")
        if not page.get("items"):
            missing.append(kind)
        if page.get("total", 0) > limit:
            truncated.append(kind)
        for row in page.get("items", [])[:limit]:
            if kind == "asr":
                for phrase in caption_phrases(row):
                    record(kind, phrase["start"], phrase["end"], phrase.get("text"), 0)
            elif kind == "chat":
                t = row["offset_sec"]
                record(kind, t, t+.001, row.get("text"), 0)
            else:
                record(kind, row["start"], row["end"], row.get("text") or row.get("label"),
                       row.get("confidence", 0))
    moments = [clean(media.pick(m, "start end game title moment_category categories reason confidence director beats")) for m in p["moments"]
               if m["start"]*1000 < hi and m["end"]*1000 > lo][:8]
    preferences = preference_profile(service.store.list_clip_feedback())
    features = {}
    if sel["comedy"] and sel["operation"] != "qc":
        features["comedy"] = "humor requested"
    if sel["operation"] == "plan":
        features.update(retention="story pacing", framing=sel["aspect"], audio="original mix")
        if sel["captions"] and any(e["kind"] == "asr" for e in records):
            features["captions"] = "timed ASR"
        if sel["motion"]:
            features["motion"] = "catalog effects"
        if sel["brand"] and any(v.strip() for v in editing.profile().values()):
            features["branding"] = "saved profile"
    brand = "branding" in features
    if sel["webcam"] == "present":
        require(c and editing.read_plan(c).get("cam1_crop"), "FRM-01",
                "Confirm webcam crop on the target clip before requesting a split")
    music_map = allowed_music_assets()
    all_animations = sorted(m["id"] for m in editing.MOTION_EFFECTS)
    caps = dict(adapter="1.1/native-1", speed=1, max_segments=32, max_seconds=300,
                framing="dynamic/static layouts (blur_backdrop, fit_16_9, fullscreen, freeform, top_cam, circle_cam)",
                layouts=["freeform", "blur_backdrop", "fit_16_9", "fullscreen"] + (
                    ["top_cam", "bottom_cam", "circle_cam", "fixed_split"] if sel["webcam"] == "present" else []
                ),
                dynamic_framing=True,
                captions="exact ASR phrase" if "captions" in features else None,
                subtitle_presets=sorted(SUBTITLE_PRESETS.keys()) if "captions" in features else [],
                brand_profile_id="current" if brand else None,
                music=bool(music_map),
                music_assets=sorted(music_map.keys()),
                sfx_styles=list(SFX_STYLES),
                effects=sorted(editing.STICKER_BY_ID) if sel["motion"] else [],
                animation="fade" if "fade" in all_animations else (all_animations[0] if all_animations else None),
                animations=all_animations if sel["motion"] else [],
                camera_crop=editing.read_plan(c)["cam1_crop"] if sel["webcam"] == "present" else None,
                assets=[], visual_qc="unknown", confidence_zero="unknown unless measured")
    previous = c["timeline"].get("native_clipmaster", {}) if c else {}
    packet = dict(skill=skill(features), selection=sel, speech_bounds=speech_bounds,
                  fixes_used=previous.get("fixes_used", 0), source_id=p["id"], source_duration_ms=length,
                  revision=editing.version(c) if c else 0, window_ms=[lo, hi], source_stamp=stamp,
                  game=clean(p.get("game_hint")), candidates=moments, preferences=preferences, evidence=records,
                  missing=missing, truncated=sorted(set(truncated)), capabilities=caps,
                  profile_stamp=digest(editing.profile()) if brand else None)
    packet["snapshot"] = digest(packet)
    return packet


def conflict(rule, decision, reason):
    return dict(rule=rule, decision=decision, reason=reason)


def validate(packet, proposal):
    """Only deterministic, reversible corrections to redundant timing fields."""
    require(packet["snapshot"] == proposal["snapshot"] and packet["selection"] == proposal["selection"],
            "stale_snapshot")
    plan = deepcopy(proposal["clip_plan"])
    require(len(json.dumps(plan, ensure_ascii=False, allow_nan=False).encode()) <= 180000, "plan_too_large")
    schema = packet["skill"]["schema"]
    require(Draft202012Validator(schema).is_valid(plan), "invalid_clip_schema")
    sel, caps = packet["selection"], packet["capabilities"]
    require(sel["operation"] == "plan", "planning_required")
    require(type(plan["revision"]) is int and type(plan["source_duration_ms"]) is int, "invalid_clip_schema")
    require(plan["source_id"] == packet["source_id"] and
            plan["source_duration_ms"] == packet["source_duration_ms"], "project_scope")
    require(plan["revision"] == packet["revision"], "version_conflict")
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", plan["plan_id"]), "invalid_plan_id")
    require(plan["format"] == sel["aspect"] and plan["webcam"] == sel["webcam"], "FRM-01")
    require(plan["brand_profile_id"] in (None, caps["brand_profile_id"]), "BRD-01")
    music_id = plan["audio"]["music_asset_id"]
    music_map = allowed_music_assets()
    require((music_id is None or music_id in music_map) and plan["audio"]["dialogue_priority"], "AUD-02")
    chosen_layout = plan.get("layout") or "freeform"
    if chosen_layout in WEBCAM_LAYOUTS:
        require(sel["webcam"] == "present", "FRM-01", "Webcam layout requires confirmed webcam")
    fixes = []

    def fix(rule, obj, start, end):
        require(type(obj["in_ms"]) is int and type(obj["out_ms"]) is int, "invalid_time")
        if (obj["in_ms"], obj["out_ms"]) != (start, end):
            require(packet["fixes_used"] + len(fixes) < 2, "needs_review", "FIX-03 correction budget exhausted")
            fixes.append(conflict(rule, [start, end], f"restore exact timing from {obj['in_ms']},{obj['out_ms']}"))
            obj.update(in_ms=start, out_ms=end)

    lo, hi = packet["window_ms"]
    total, last, spans = 0, lo, []
    for s in plan["segments"]:
        a, b = s["source_in_ms"], s["source_out_ms"]
        require(all(type(x) is int for x in s.values()) and last <= a < b <= hi and
                (s["timeline_in_ms"], s["timeline_out_ms"]) == (total, total+b-a), "EDT-01")
        spans.append(dict(start=a/1000, end=b/1000))
        total += b-a
        last = b

    def mapped(item):
        a, b = item["source_in_ms"], item["source_out_ms"]
        for s in plan["segments"]:
            if type(a) is int and type(b) is int and s["source_in_ms"] <= a < b <= s["source_out_ms"]:
                offset = s["timeline_in_ms"] - s["source_in_ms"]
                return a+offset, b+offset
        raise Fault("COM-03", "Keep each beat and cited observation intact")

    refs = {}
    for e in plan["evidence"]:
        require(e in packet["evidence"] and e["id"] not in refs, "HLT-03")
        mapped(e)
        refs[e["id"]] = e
    require(any(e["kind"] in ("asr", "frame") for e in refs.values()), "HLT-02")
    require(plan["protected_beats"] or len(spans) == 1, "COM-03")
    for beat in plan["protected_beats"]:
        mapped(beat)
    for start, end in packet["speech_bounds"]:
        require(not any(start < t < end for s in plan["segments"]
                        for t in (s["source_in_ms"], s["source_out_ms"])), "STR-02")
    words = []
    for cap in plan["captions"]:
        e = refs.get(cap["evidence_id"])
        require(caps["captions"] and e and e["kind"] == "asr" and cap["text"] == e["observation"], "CAP-01")
        fix("CAP-02", cap, *mapped(e))
        words.append(dict(start=cap["in_ms"]/1000, end=cap["out_ms"]/1000, text=cap["text"]))
    regions, crops = [], {}
    for frame in plan["framing"]:
        require(type(frame["in_ms"]) is int and type(frame["out_ms"]) is int, "invalid_time")
        require(frame["in_ms"] == 0 and frame["out_ms"] == total, "FRM-03")
        camera = frame["role"] == "webcam"
        key = "cam1" if camera else "game"
        require(key not in crops and (not camera or sel["webcam"] == "present"), "FRM-01")
        if camera:
            require(frame["source_crop"] == caps["camera_crop"], "FRM-01")
        if sel["webcam"] == "unknown":
            require(frame["source_crop"] == FULL, "FRM-01")
        crops[key] = frame["source_crop"]
        regions.append(dict(id=key, fit="contain", **frame["destination"]))
    require("game" in crops, "FRM-02")
    layers = []
    valid_anims = {m["id"] for m in editing.MOTION_EFFECTS}
    for fx in plan["effects"]:
        require(type(fx["in_ms"]) is int and type(fx["out_ms"]) is int, "invalid_time")
        anim = fx.get("animation") or caps["animation"]
        require(fx["preset_id"] in caps["effects"] and fx["asset_id"] is None and anim in valid_anims, "MOT-03")
        layer = dict(kind="sticker", preset=fx["preset_id"], animation=anim,
                     start=fx["in_ms"]/1000, end=fx["out_ms"]/1000)
        for coord in ("x", "y", "scale"):
            if coord in fx:
                layer[coord] = float(fx[coord])
        layers.append(layer)
    audio_cfg = plan["audio"]
    sfx_cues = []
    for cue in audio_cfg.get("sfx_cues") or []:
        require(type(cue["at_ms"]) is int and 0 <= cue["at_ms"] < total, "AUD-03")
        sfx_cues.append(dict(at=cue["at_ms"]/1000, style=cue["style"]))
    mix_cfg = dict(
        normalize_audio=bool(audio_cfg.get("normalize_audio", True)),
        denoise_audio=bool(audio_cfg.get("denoise_audio", False)),
        volume_gain=float(audio_cfg.get("volume_gain", 1.0)),
        cues=sfx_cues,
    )
    dyn = plan.get("dynamic_framing") or {}
    can_auto_comp = sel["aspect"] == "9:16" and sel["webcam"] != "present"
    framing_cfg = dict(
        enable_dynamic_pan=bool(dyn.get("enable_dynamic_pan", False)),
        enable_dynamic_composition=bool(dyn.get("enable_dynamic_composition", False)) and can_auto_comp,
    )
    if "accent_ms" in dyn:
        at = dyn["accent_ms"]
        require(type(at) is int and 500 <= at <= total-2000 and can_auto_comp
                and chosen_layout == "blur_backdrop", "EDT-07")
        framing_cfg.update(enable_dynamic_pan=False, enable_dynamic_composition=False,
                           composition_segments=[
                               dict(start=a/1000, end=b/1000, layout="blur_backdrop", game_zoom=z)
                               for a, b, z in ((0, at, 1.), (at, at+1400, 1.07), (at+1400, total, 1.))])
    cap_style = plan.get("caption_style") or {}
    native_kwargs = dict(
        segments=spans, aspect=sel["aspect"], layout=chosen_layout,
        custom_regions=regions if chosen_layout == "freeform" else [],
        game_crop=crops["game"], cam1_crop=crops.get("cam1"),
        split_ratio=(max(.30, min(.35, .5625 * crops["cam1"]["h"] / crops["cam1"]["w"]))
                     if chosen_layout == "top_cam" and "cam1" in crops and sel["aspect"] == "9:16" else None),
        words=words, add_subtitles=bool(words), layers=layers,
        rotate_banners=bool(plan["brand_profile_id"]),
        mix=mix_cfg, framing=framing_cfg,
        add_zoom=bool(dyn.get("add_zoom", False)),
        transition=plan.get("transition") or "none",
    )
    if dyn.get("game_zoom") is not None:
        native_kwargs["game_zoom"] = float(dyn["game_zoom"])
    if cap_style.get("preset"):
        native_kwargs["subtitle_preset"] = str(cap_style["preset"])
    if cap_style.get("scale") is not None:
        native_kwargs["subtitle_scale"] = float(cap_style["scale"])
    if cap_style.get("bottom") is not None:
        native_kwargs["bottom"] = float(cap_style["bottom"])
    if "highlight" in cap_style:
        native_kwargs["highlight"] = cap_style["highlight"]
    native = editing.validate(native_kwargs, packet["source_duration_ms"]/1000)
    require(Draft202012Validator(schema).is_valid(plan), "invalid_correction")
    return dict(status="validated", plan=native, clip_plan=plan, conflicts=fixes, snapshot=packet["snapshot"],
                qc=dict(visual="unknown", audio="unknown", status="needs_review"))

def read(service, request):
    sel, proposal = request["selection"], request["proposal"]
    ranking = request.get("ranking")
    require(not (sel and proposal))
    if ranking is not None:
        from ..ai.clipmaster import rank
        require(sel and not proposal, "selection_required")
        packet = context(service, sel)
        require(packet["snapshot"] == ranking["snapshot"], "stale_snapshot")
        return rank(packet, {"candidates": ranking["candidates"]})
    if proposal:
        return validate(context(service, proposal["selection"]), proposal)
    return context(service, sel) if sel else skill()


def apply(service, args, actor, authorize, *, desktop_source=None, desktop_end_ms=None):
    proposal = args["clipmaster"]
    sel = proposal["selection"]
    require(args["clip_id"] == sel["clip_id"] and args.get("plan") is None and
            args.get("moment_index") is None, "project_scope")
    pid = sel["project_id"]
    key = digest([actor, pid, proposal["idempotency_key"]])
    fingerprint = digest([args["expected_version"], proposal])
    with service.locks[sha256(pid.encode()).digest()[0] % len(service.locks)]:
        authorize()
        c = service.store.get_clip(sel["clip_id"])
        require(c and c["project_id"] == pid, "project_scope")
        with _connect(service.store.db_path) as db:
            prior = db.execute("SELECT digest,result FROM clipmaster_edits WHERE key=?", (key,)).fetchone()
        if prior:
            require(prior["digest"] == fingerprint, "idempotency_conflict")
            return dict(json.loads(prior["result"]), reused=True)
        require(editing.version(c) == args["expected_version"], "version_conflict")
        packet = context(service, sel, desktop_source=desktop_source, desktop_end_ms=desktop_end_ms)
        checked = validate(packet, proposal)
        p = service.store.get_project(pid)
        summary = dict(clip_id=c["id"], project_id=pid, version=editing.version(c)+1,
                       snapshot=packet["snapshot"], conflicts=checked["conflicts"], status="applied",
                       qc=checked["qc"], reused=False)
        audit = dict(skill_hash=TRUST, source_stamp=packet["source_stamp"], snapshot=packet["snapshot"],
                     profile_stamp=packet["profile_stamp"], modules=list(packet["skill"]["modules"]),
                     plan=checked["clip_plan"], conflicts=checked["conflicts"],
                     fixes_used=packet["fixes_used"] + len(checked["conflicts"]))
        authorize()
        editing.operate(service.store, p, c, "apply_director_plan",
                        dict(expected_version=editing.version(c), plan=checked["plan"], moment_index=None),
                        lambda: {}, receipt=(key, fingerprint, summary, audit))
        return summary


def preflight(service, project, clip, preview=False):
    audit = clip["timeline"].get("native_clipmaster")
    if not audit:
        return
    require(audit["skill_hash"] == TRUST and source_stamp(project, service.roots()) == audit["source_stamp"],
            "stale_snapshot")
    if audit["profile_stamp"]:
        require(digest(editing.profile()) == audit["profile_stamp"], "BRD-01")
    if not preview:
        with _connect(service.store.db_path) as db:
            row = db.execute("""SELECT id FROM native_renders WHERE clip_id=? AND version=? AND project_id=?
                              AND preview=1 ORDER BY created DESC LIMIT 1""",
                             (clip["id"], editing.version(clip), project["id"])).fetchone()
        require(row, "preview_required")
        service.queue.output(row["id"])


def post_render_self_correct(service, clip_id, qc_report, sync_report=None, max_iterations=2):
    """Bounded post-render self-correction (FIX-01..FIX-04).

    Inspects measurable Visual QC 2.1 + subtitle sync defects and applies deterministic
    corrective edits to the clip's native_plan (strictly capped at max_iterations, zero infinite loops).
    """
    clip = service.store.get_clip(clip_id)
    require(clip and editing.version(clip), "native_clip_required")
    project = service.store.get_project(clip["project_id"])
    require(project, "not_found")
    audit = deepcopy(clip["timeline"].get("native_clipmaster") or {})
    qc_iters = int(audit.get("qc_correction_iterations", 0))
    cap_iters = min(2, max(1, int(max_iterations)))
    if qc_iters >= cap_iters:
        return dict(
            status="needs_review",
            corrected=False,
            iterations_used=qc_iters,
            max_iterations=cap_iters,
            fixes=[],
            reason="FIX-03: post-render self-correction iteration limit reached",
        )

    plan = deepcopy(editing.read_plan(clip))
    total_dur = editing.duration(plan["segments"])
    fixes = []
    hints = set(qc_report.get("auto_fix_hints") or [])
    vis_checks = (qc_report.get("visual_quality") or {}).get("checks") or {}
    all_issues = " ".join(
        list(qc_report.get("critical_issues") or [])
        + list(qc_report.get("warnings") or [])
        + list(qc_report.get("issues") or [])
    ).lower()

    # 1. Framing / webcam authenticity / webcam-inside-gameplay duplication
    if "fallback_non_camera_layout" in hints or "фиктивная камера" in all_issues or "дублирование игрового" in all_issues:
        old_layout = plan["layout"]
        new_layout = "blur_backdrop" if plan["aspect"] == "9:16" else "fit_16_9"
        if old_layout != new_layout or plan.get("cam1_crop") is not None:
            plan["layout"] = new_layout
            plan["cam1_crop"] = None
            plan["custom_regions"] = []
            fixes.append(conflict("FRM-01", dict(layout=new_layout, cam1_crop=None),
                                  f"QC detected invalid/duplicate webcam in layout '{old_layout}'"))
    elif (vis_checks.get("game_area_ratio") or 1.0) < 0.24 and plan["aspect"] == "9:16" and plan["layout"] not in ("blur_backdrop", "fullscreen"):
        old_layout = plan["layout"]
        plan["layout"] = "blur_backdrop"
        plan["custom_regions"] = []
        fixes.append(conflict("FRM-02", dict(layout="blur_backdrop"),
                              f"Game area ratio too small ({vis_checks.get('game_area_ratio')}); switched from '{old_layout}'"))

    # 2. Subtitle clipping / too-small font / unsafe margin / banner-subtitle overlap
    if "shrink_subtitles" in hints or "обрезание субтитров" in all_issues:
        old_scale = float(plan.get("subtitle_scale", 1.0))
        new_scale = round(max(0.72, old_scale - 0.14), 2)
        if new_scale < old_scale:
            plan["subtitle_scale"] = new_scale
            fixes.append(conflict("CAP-03", dict(subtitle_scale=new_scale),
                                  f"Shrunk clipped subtitles from {old_scale} to {new_scale}"))
    elif "субтитры мелковаты" in all_issues:
        old_scale = float(plan.get("subtitle_scale", 1.0))
        new_scale = round(min(1.35, old_scale + 0.18), 2)
        if new_scale > old_scale:
            plan["subtitle_scale"] = new_scale
            fixes.append(conflict("CAP-03", dict(subtitle_scale=new_scale),
                                  f"Increased small smartphone subtitles from {old_scale} to {new_scale}"))
    if "перекры" in all_issues or "overlap" in all_issues:
        old_bottom = plan.get("bottom")
        new_bottom = 0.28 if (old_bottom is None or old_bottom > 0.34) else 0.36
        if old_bottom != new_bottom:
            plan["bottom"] = new_bottom
            fixes.append(conflict("CAP-03", dict(bottom=new_bottom),
                                  f"Adjusted caption bottom margin from {old_bottom} to {new_bottom} to avoid HUD/overlay overlap"))
        if len(plan.get("layers") or []) > 0:
            kept = [l for l in plan["layers"] if l["kind"] == "banner"][:1]
            if len(kept) < len(plan["layers"]):
                removed = len(plan["layers"]) - len(kept)
                plan["layers"] = kept
                fixes.append(conflict("MOT-02", dict(layers_remaining=len(kept)),
                                      f"Removed {removed} colliding decorative overlay(s) to preserve readability"))

    # 3. Subtitle-audio synchronization drift
    sync = sync_report or vis_checks.get("subtitle_sync") or {}
    if isinstance(sync, dict) and sync.get("available"):
        offset_ms = float(sync.get("median_offset_ms") or 0.0)
        sync_score = float(sync.get("sync_score") or 100.0)
        if (sync_score < 70.0 or abs(offset_ms) >= 180.0) and plan.get("words"):
            shift_sec = round(-max(-0.6, min(0.6, offset_ms / 1000.0)), 3)
            if abs(shift_sec) >= 0.05:
                shifted = []
                last_end = 0.0
                for w in plan["words"]:
                    s0 = max(last_end, min(total_dur - 0.06, round(float(w["start"]) + shift_sec, 3)))
                    s1 = max(s0 + 0.05, min(total_dur, round(float(w["end"]) + shift_sec, 3)))
                    shifted.append(dict(w, start=s0, end=s1))
                    last_end = s1
                plan["words"] = shifted
                fixes.append(conflict("CAP-02", dict(shift_sec=shift_sec),
                                      f"Corrected subtitle audio drift (offset={offset_ms:.0f}ms, sync_score={sync_score:.0f})"))

    # 4. Audio loudness / silence issues
    probe = qc_report.get("probe") or {}
    mean_vol = probe.get("mean_volume_db")
    if ("тишина в аудио" in all_issues or (isinstance(mean_vol, (int, float)) and mean_vol < -32.0)):
        mix = dict(plan.get("mix") or {})
        old_gain = float(mix.get("volume_gain", 1.0))
        new_gain = round(min(1.5, max(old_gain, 1.25)), 2)
        if not mix.get("normalize_audio", True) or new_gain != old_gain:
            mix["normalize_audio"] = True
            mix["volume_gain"] = new_gain
            plan["mix"] = mix
            fixes.append(conflict("AUD-01", dict(normalize_audio=True, volume_gain=new_gain),
                                  f"Boosted quiet audio mix (mean_vol={mean_vol})"))

    # 5. Bad cut boundaries / white flash at start
    if "disable_transition_flash" in hints or "белая вспышка" in all_issues:
        if plan.get("transition") != "none":
            plan["transition"] = "none"
            fixes.append(conflict("EDT-02", dict(transition="none"), "Disabled start transition to eliminate white flash"))

    # 6. Excessive decorative effects (>2 stickers)
    stickers = [l for l in (plan.get("layers") or []) if l["kind"] == "sticker"]
    if len(stickers) > 2:
        banners = [l for l in plan["layers"] if l["kind"] == "banner"]
        plan["layers"] = banners + stickers[:2]
        fixes.append(conflict("MOT-02", dict(stickers_kept=2),
                              f"Pruned excessive decorative stickers ({len(stickers)} -> 2)"))

    if not fixes:
        passed = bool(qc_report.get("ok")) and int(qc_report.get("score") or 0) >= 80
        return dict(
            status="pass" if passed else "needs_review",
            corrected=False,
            iterations_used=qc_iters,
            max_iterations=cap_iters,
            fixes=[],
            reason="No deterministic correction needed" if passed else "Unresolved QC issue requires manual review",
        )

    validated = editing.validate(plan, project["duration"])
    audit["qc_correction_iterations"] = qc_iters + 1
    audit.setdefault("qc_correction_history", []).append(dict(iteration=qc_iters + 1, fixes=fixes))
    audit["fixes_used"] = int(audit.get("fixes_used", 0)) + len(fixes)
    key = digest(["qc_fix", clip_id, editing.version(clip), qc_iters + 1])
    fp = digest([editing.version(clip), validated])
    summary = dict(clip_id=clip_id, project_id=project["id"], version=editing.version(clip) + 1,
                   status="corrected", iteration=qc_iters + 1, fixes=fixes)
    editing.operate(
        service.store, project, clip, "apply_director_plan",
        dict(expected_version=editing.version(clip), plan=validated, moment_index=None),
        lambda: {},
        receipt=(key, fp, summary, audit),
    )
    return dict(
        status="corrected",
        corrected=True,
        new_version=editing.version(clip) + 1,
        iterations_used=qc_iters + 1,
        max_iterations=cap_iters,
        fixes=fixes,
    )
