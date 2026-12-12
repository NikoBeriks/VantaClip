"""Trusted runtime material and ClipPlan 1.0 -> native Plan 1 boundary."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from . import editing, media
from .contract import Fault, require
from ..core.jobs import _connect

ROOT = Path(__file__).resolve().parents[1] / "vanta-clipmaster"
TRUST = "c4ad3cec2683287523248ea0a3a00fcff990bf18e7507a967e5ebce1cce4269a"
FULL = dict(x=0, y=0, w=1, h=1)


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


def context(service, sel):
    from .service import clean
    p = service.store.get_project(sel["project_id"])
    c = service.store.get_clip(sel["clip_id"]) if sel["clip_id"] else None
    require(p and (not sel["clip_id"] or c and c["project_id"] == p["id"]), "project_scope")
    require(sel["operation"] == "discover" or c and editing.version(c), "native_clip_required")
    stamp = source_stamp(p, service.roots())
    length = round((p["duration"] or 0) * 1000)
    actual = media.probe_media(media.video(p, service.roots()))["duration"]
    require(actual > 0 and abs(actual*1000-length) <= 100, "source_duration_mismatch")
    length = min(length, round(actual*1000))
    lo = sel["start_ms"]
    hi = min(length, lo + sel["seconds"] * 1000)
    require(lo < hi, "source_range_conflict")
    window = dict(start=lo/1000, seconds=(hi-lo)/1000, offset=0, limit=50)
    records, missing, truncated, speech_bounds = [], [], [], []

    def record(kind, a, b, text, confidence):
        i, j = round(a*1000), round(b*1000)
        if text and lo <= i < j <= hi and len(text) <= 256:
            records.append(dict(id=f"e{len(records)}", kind=kind, source_in_ms=i, source_out_ms=j,
                                observation=clean(text), confidence=min(1., max(0., float(confidence or 0)))))
        else:
            truncated.append(kind)

    for name, kind, limit in [("get_transcript", "asr", 32), ("get_audio_events", "audio", 8),
                              ("get_visual_events", "frame", 8), ("get_chat_events", "chat", 6)]:
        try:
            page = media.evidence(p, name, window)
        except Fault as exc:
            if exc.code != "unavailable":
                raise
            page = {}
        if kind == "asr":
            speech_bounds = [[round(row["start"]*1000), round(row["end"]*1000)]
                             for row in page.get("items", [])]
            if page.get("total", 0) > window["limit"]:
                require(sel["operation"] != "plan", "HLT-06", "Use a shorter window to preserve speech boundaries")
        if not page.get("items"):
            missing.append(kind)
        if page.get("total", 0) > limit:
            truncated.append(kind)
        for row in page.get("items", [])[:limit]:
            if kind == "chat":
                t = row["offset_sec"]
                record(kind, t, t+.001, row.get("text"), 0)
            else:
                record(kind, row["start"], row["end"], row.get("text") or row.get("label"),
                       row.get("confidence", 0))
    moments = [clean(media.pick(m, "start end game title moment_category")) for m in p["moments"]
               if m["start"]*1000 < hi and m["end"]*1000 > lo][:8]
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
    caps = dict(adapter="1.0/native-1", speed=1, max_segments=32, max_seconds=300,
                framing="static full/gameplay + optional confirmed webcam, contain",
                captions="exact ASR phrase" if "captions" in features else None,
                brand_profile_id="current" if brand else None, music=False,
                effects=sorted(editing.STICKER_BY_ID) if sel["motion"] else [],
                animation="fade" if "fade" in {m["id"] for m in editing.MOTION_EFFECTS} else None,
                camera_crop=editing.read_plan(c)["cam1_crop"] if sel["webcam"] == "present" else None,
                assets=[], visual_qc="unknown", confidence_zero="unknown unless measured")
    previous = c["timeline"].get("native_clipmaster", {}) if c else {}
    packet = dict(skill=skill(features), selection=sel, speech_bounds=speech_bounds,
                  fixes_used=previous.get("fixes_used", 0), source_id=p["id"], source_duration_ms=length,
                  revision=editing.version(c) if c else 0, window_ms=[lo, hi], source_stamp=stamp,
                  game=clean(p.get("game_hint")), candidates=moments, evidence=records,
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
    require(len(json.dumps(plan, allow_nan=False)) <= 120000, "plan_too_large")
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
    require(plan["audio"]["music_asset_id"] is None and plan["audio"]["dialogue_priority"], "AUD-02")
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
    for fx in plan["effects"]:
        require(type(fx["in_ms"]) is int and type(fx["out_ms"]) is int, "invalid_time")
        require(fx["preset_id"] in caps["effects"] and fx["asset_id"] is None and caps["animation"], "MOT-03")
        layers.append(dict(kind="sticker", preset=fx["preset_id"], animation=caps["animation"],
                           start=fx["in_ms"]/1000, end=fx["out_ms"]/1000))
    native = editing.validate(dict(segments=spans, aspect=sel["aspect"], layout="freeform",
        custom_regions=regions, game_crop=crops["game"], cam1_crop=crops.get("cam1"),
        words=words, add_subtitles=bool(words), layers=layers, rotate_banners=bool(plan["brand_profile_id"]),
        mix={"normalize_audio": True}), packet["source_duration_ms"]/1000)
    require(Draft202012Validator(schema).is_valid(plan), "invalid_correction")
    return dict(status="validated", plan=native, clip_plan=plan, conflicts=fixes, snapshot=packet["snapshot"],
                qc=dict(visual="unknown", audio="unknown", status="needs_review"))

def read(service, request):
    sel, proposal = request["selection"], request["proposal"]
    require(not (sel and proposal))
    if proposal:
        return validate(context(service, proposal["selection"]), proposal)
    return context(service, sel) if sel else skill()


def apply(service, args, actor, authorize):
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
        packet = context(service, sel)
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
