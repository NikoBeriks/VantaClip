"""Autonomous AI Video Editor Agent capable of controlling all VANTA Clips tools.

Supports multi-turn conversation, speech & frame inspection, natural-language editing,
re-editing existing clips, batch rendering, and automated self-QC across local, hybrid, and cloud modes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import EXPORTS_DIR, PROJECTS_DIR
from ..core.branding import (
    COMPOSITION_MODES,
    OVERLAY_ANIMATIONS,
    clamp_layer_to_safe_zone,
    compose_smart_overlays,
    get_template,
    load_profile,
    make_overlay_layer,
)
from ..core.jobs import JobStore
from ..services.telegram_bot import send_video_to_telegram
from ..video.renderer import STYLE_TEMPLATES, analyze_clip_frames, render_clip, verify_clip_quality
from ..video.subtitles import SUBTITLE_PRESETS
from ..video.thumbnails import generate_clip_metadata, generate_clip_thumbnail
from .analyzer import search_moments_by_query
from .providers import LLMConfig, UnifiedLLMClient

AGENT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "inspect_project",
            "description": "Inspect project metadata, transcript stats, top moments with explanations, and existing clips.",
            "parameters": {
                "type": "object",
                "properties": {"project_id": {"type": "string"}},
                "required": ["project_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_moments",
            "description": "Search for moments in the transcript by arbitrary Russian or English text query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["project_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_frames",
            "description": "Extract keyframes from a time range and inspect brightness, motion dynamics, and face/webcam position.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "num_frames": {"type": "integer"},
                },
                "required": ["project_id", "start_time", "end_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_and_render_clip",
            "description": "Create a clip, render it to MP4 (9:16, 16:9, or 1:1) with template, subtitles, zoom, transitions, SFX, and generate thumbnail.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "title": {"type": "string"},
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "aspect": {"type": "string", "enum": ["9:16", "16:9", "1:1"]},
                    "layout": {"type": "string", "enum": ["split", "face_track", "blur", "full"]},
                    "template": {"type": "string", "enum": list(STYLE_TEMPLATES.keys())},
                    "subtitle_preset": {"type": "string", "enum": list(SUBTITLE_PRESETS.keys())},
                    "transition": {"type": "string", "enum": ["none", "fade", "flash"]},
                    "sfx_style": {"type": "string", "enum": ["none", "whoosh", "pop", "impact", "riser", "ding"]},
                    "remove_silence": {"type": "boolean"},
                    "add_subtitles": {"type": "boolean"},
                    "add_zoom": {"type": "boolean"},
                },
                "required": ["project_id", "title", "start_time", "end_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_existing_clip",
            "description": "Re-edit an existing clip (trim start/end, aspect, layout, template, subtitles, zoom, transition, SFX) and re-render it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "clip_id": {"type": "string"},
                    "title": {"type": "string"},
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "aspect": {"type": "string", "enum": ["9:16", "16:9", "1:1"]},
                    "layout": {"type": "string", "enum": ["split", "face_track", "blur", "full"]},
                    "template": {"type": "string", "enum": list(STYLE_TEMPLATES.keys())},
                    "subtitle_preset": {"type": "string", "enum": list(SUBTITLE_PRESETS.keys())},
                    "transition": {"type": "string", "enum": ["none", "fade", "flash"]},
                    "sfx_style": {"type": "string", "enum": ["none", "whoosh", "pop", "impact", "riser", "ding"]},
                    "remove_silence": {"type": "boolean"},
                    "add_subtitles": {"type": "boolean"},
                    "add_zoom": {"type": "boolean"},
                    "subtitle_scale": {"type": "number"},
                    "trim_start_delta": {"type": "number"},
                    "add_twitch_nick": {"type": "boolean"},
                    "custom_overlay_text": {"type": "string"},
                    "overlay_animation": {"type": "string", "enum": list(OVERLAY_ANIMATIONS.keys())},
                    "composition_mode": {"type": "string", "enum": list(COMPOSITION_MODES.keys())},
                    "safe_zone_platform": {"type": "string", "enum": ["tiktok", "shorts", "reels", "none"]},
                    "alternative_variant": {"type": "boolean"},
                },
                "required": ["clip_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "batch_render_clips",
            "description": "Batch render top N detected moments of a project in the specified aspect and style template.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "count": {"type": "integer"},
                    "aspect": {"type": "string", "enum": ["9:16", "16:9", "1:1"]},
                    "template": {"type": "string", "enum": list(STYLE_TEMPLATES.keys())},
                },
                "required": ["project_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_exported_clip",
            "description": "Run automated QC on an exported MP4 clip: resolution, streams, bt709 color, loudness, black frames.",
            "parameters": {
                "type": "object",
                "properties": {"clip_id": {"type": "string"}},
                "required": ["clip_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_clip_telegram",
            "description": "Send a rendered clip to the configured Telegram chat.",
            "parameters": {
                "type": "object",
                "properties": {"clip_id": {"type": "string"}, "chat_id": {"type": "string"}},
                "required": ["clip_id"],
            },
        },
    },
]


class VantaAgent:
    """Tool-calling AI Editor Agent for autonomous clipping, natural-language editing, and QC."""

    def __init__(self, store: JobStore, llm_cfg: LLMConfig, settings: dict[str, Any]):
        self.store = store
        self.llm_cfg = llm_cfg
        self.settings = settings

    def _load_transcript(self, project: dict[str, Any]) -> dict[str, Any]:
        tp = project.get("transcript_path")
        if tp and Path(tp).exists():
            return json.loads(Path(tp).read_text(encoding="utf-8"))
        return {"segments": [], "duration": project.get("duration", 0.0)}

    def execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "inspect_project":
            proj = self.store.get_project(args["project_id"])
            if not proj:
                return {"error": "Project not found"}
            tr = self._load_transcript(proj)
            clips = self.store.list_clips(proj["id"])
            return {
                "id": proj["id"],
                "title": proj["title"],
                "duration": proj["duration"],
                "game_hint": proj["game_hint"],
                "transcript_segments": len(tr.get("segments") or []),
                "top_moments": (proj.get("moments") or [])[:8],
                "clips": [
                    {
                        "id": c["id"],
                        "title": c["title"],
                        "start_time": c["start_time"],
                        "end_time": c["end_time"],
                        "aspect": c["aspect"],
                        "layout": c["layout"],
                        "export_path": c["export_path"],
                    }
                    for c in clips
                ],
            }

        if name == "search_moments":
            proj = self.store.get_project(args["project_id"])
            if not proj:
                return {"error": "Project not found"}
            tr = self._load_transcript(proj)
            hits = search_moments_by_query(tr, args["query"], duration=float(proj.get("duration") or 0.0))
            return {"query": args["query"], "hits": hits}

        if name == "analyze_frames":
            proj = self.store.get_project(args["project_id"])
            if not proj or not proj.get("video_path"):
                return {"error": "Project or video not found"}
            out_dir = PROJECTS_DIR / proj["id"] / "agent_frames"
            return analyze_clip_frames(
                Path(proj["video_path"]),
                float(args["start_time"]),
                float(args["end_time"]),
                num_frames=int(args.get("num_frames", 4)),
                out_dir=out_dir,
            )

        if name == "create_and_render_clip":
            proj = self.store.get_project(args["project_id"])
            if not proj or not proj.get("video_path"):
                return {"error": "Project or video not found"}
            tr = self._load_transcript(proj)
            aspect = args.get("aspect", self.settings.get("default_aspect", "9:16"))
            layout = args.get("layout", "split")
            template = args.get("template", "vanta_obsidian")
            subtitle_preset = args.get("subtitle_preset", "obsidian_minimal")
            transition = args.get("transition", "fade")
            sfx_style = args.get("sfx_style", "whoosh")
            remove_silence = bool(args.get("remove_silence", True))
            add_subtitles = bool(args.get("add_subtitles", True))
            add_zoom = bool(args.get("add_zoom", True))

            start_t = max(0.0, float(args["start_time"]))
            end_t = min(float(proj.get("duration") or start_t + 30.0), float(args["end_time"]))
            if end_t <= start_t + 2.0:
                end_t = start_t + 20.0

            meta = generate_clip_metadata(args["title"], "", proj.get("game_hint", "auto"))
            prof = load_profile()
            tpl_obj = get_template(prof.get("default_template_id", "vanta_obsidian")) if prof.get("auto_apply_profile", True) else None
            overlays = list(args.get("overlays") or (tpl_obj.get("overlays") if tpl_obj else []) or [])
            if not overlays and prof.get("auto_apply_profile", True) and prof.get("twitch_nick"):
                overlays = compose_smart_overlays(
                    prof,
                    mode=str(prof.get("edit_style", "auto")),
                    platform=str(prof.get("safe_zone_platform", "tiktok")),
                    game=str(proj.get("game_hint", "auto")),
                    clip_title=meta["title"],
                )
            subtitle_scale = float(args.get("subtitle_scale", (tpl_obj or {}).get("subtitle_scale", 1.0)))
            safe_zone = str(args.get("safe_zone_platform", prof.get("safe_zone_platform", "tiktok")))
            timeline = {
                "template": template,
                "subtitle_preset": subtitle_preset,
                "subtitle_scale": subtitle_scale,
                "transition": transition,
                "sfx_style": sfx_style,
                "remove_silence": remove_silence,
                "add_subtitles": add_subtitles,
                "add_zoom": add_zoom,
                "overlays": overlays,
                "safe_zone_platform": safe_zone,
                "normalize_audio": bool(prof.get("normalize_audio", True)),
                "denoise_audio": bool(prof.get("denoise_audio", False)),
            }
            clip = self.store.save_clip(
                project_id=proj["id"],
                title=meta["title"],
                description=meta["description"],
                start_time=start_t,
                end_time=end_t,
                score=85.0,
                reasons=["Создано ИИ-агентом"],
                aspect=aspect,
                layout=layout,
                timeline=timeline,
            )
            if is_versioned:
                from ..native import editing as native_editing
                merged_tl, _warnings = native_editing.merge_studio_edits(
                    clip, start_t, end_t, aspect, layout, tl, float(proj.get("duration") or 0.0)
                )
                plan = merged_tl["native_plan"]
                saved_clip = self.store.save_clip(
                    project_id=proj["id"],
                    clip_id=clip["id"],
                    title=title,
                    description=clip.get("description", ""),
                    start_time=min(s["start"] for s in plan["segments"]),
                    end_time=max(s["end"] for s in plan["segments"]),
                    score=clip.get("score", 85.0),
                    reasons=clip.get("reasons", []),
                    aspect=plan["aspect"],
                    layout=plan["layout"],
                    timeline=merged_tl,
                    export_path=clip.get("export_path"),
                    thumbnail_path=clip.get("thumbnail_path"),
                    expected_version=cur_ver,
                )
                opts = native_editing.render_args(plan, tr if plan["add_subtitles"] else {})
                out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip['id']}_{plan['aspect'].replace(':', 'x')}.mp4"
                res = render_clip(
                    video_path=Path(proj["video_path"]),
                    out_mp4=out_mp4,
                    use_nvenc=bool(self.settings.get("use_nvenc", True)),
                    safe_zone_platform=safe_zone,
                    game_hint=str(proj.get("game_hint", "auto")),
                    clip_title=title,
                    **opts,
                )
                thumb_path = EXPORTS_DIR / proj["id"] / f"{clip['id']}.jpg"
                try:
                    generate_clip_thumbnail(out_mp4, 1.5, title, thumb_path)
                except Exception:
                    thumb_path = None  # type: ignore[assignment]
                new_ver = int(saved_clip["timeline"]["native_version"])
                from ..core.jobs import _connect as _db_connect
                with _db_connect(self.store.db_path) as db:
                    db.execute(
                        "UPDATE clips SET export_path=?, thumbnail_path=? WHERE id=? AND json_extract(timeline_json, '$.native_version')=?",
                        (str(out_mp4), str(thumb_path) if thumb_path else saved_clip.get("thumbnail_path"), clip["id"], new_ver),
                    )
                qc = verify_clip_quality(out_mp4)
                return {"clip_id": clip["id"], "version": new_ver, "export_path": str(out_mp4), "encoder": res["encoder"], "qc": qc}

            out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip['id']}_{aspect.replace(':', 'x')}.mp4"
            res = render_clip(
                video_path=Path(proj["video_path"]),
                transcript=tr,
                start_sec=start_t,
                end_sec=end_t,
                out_mp4=out_mp4,
                aspect=aspect,
                layout=layout,
                remove_silence=remove_silence,
                add_subtitles=add_subtitles,
                add_zoom=add_zoom,
                add_sfx=sfx_style != "none",
                use_nvenc=bool(self.settings.get("use_nvenc", True)),
                subtitle_preset=subtitle_preset,
                subtitle_scale=subtitle_scale,
                transition=transition,
                sfx_style=sfx_style,
                template=template,
                overlays=overlays,
                safe_zone_platform=safe_zone,
                normalize_audio=timeline["normalize_audio"],
                denoise_audio=timeline["denoise_audio"],
                game_hint=str(proj.get("game_hint", "auto")),
                clip_title=meta["title"],
            )
            thumb_path = EXPORTS_DIR / proj["id"] / f"{clip['id']}.jpg"
            try:
                generate_clip_thumbnail(out_mp4, 1.5, meta["title"], thumb_path)
            except Exception:
                thumb_path = None  # type: ignore[assignment]

            self.store.save_clip(
                project_id=proj["id"],
                clip_id=clip["id"],
                title=meta["title"],
                description=meta["description"],
                start_time=start_t,
                end_time=end_t,
                score=85.0,
                reasons=["Создано ИИ-агентом"],
                aspect=aspect,
                layout=layout,
                timeline=timeline,
                export_path=str(out_mp4),
                thumbnail_path=str(thumb_path) if thumb_path else None,
            )
            qc = verify_clip_quality(out_mp4)
            return {"clip_id": clip["id"], "export_path": str(out_mp4), "encoder": res["encoder"], "qc": qc}

        if name == "edit_existing_clip":
            clip = self.store.get_clip(args["clip_id"])
            if not clip:
                return {"error": f"Clip '{args['clip_id']}' not found"}
            proj = self.store.get_project(clip["project_id"])
            if not proj or not proj.get("video_path"):
                return {"error": "Project or video missing"}
            tr = self._load_transcript(proj)
            tl = dict(clip.get("timeline") or {})
            is_versioned = bool(tl.get("native_version"))
            cur_ver = int(tl.get("native_version") or 0)

            title = args.get("title") or clip["title"]
            start_t = float(args["start_time"]) if args.get("start_time") is not None else float(clip["start_time"])
            end_t = float(args["end_time"]) if args.get("end_time") is not None else float(clip["end_time"])
            if args.get("trim_start_delta"):
                start_t = min(end_t - 4.0, max(0.0, start_t + float(args["trim_start_delta"])))
            aspect = args.get("aspect") or clip.get("aspect", "9:16")
            layout = args.get("layout") or clip.get("layout", "split")
            template = args.get("template") or tl.get("template", "vanta_obsidian")
            subtitle_preset = args.get("subtitle_preset") or tl.get("subtitle_preset", "obsidian_minimal")
            subtitle_scale = float(args["subtitle_scale"]) if args.get("subtitle_scale") is not None else float(tl.get("subtitle_scale", 1.0))
            transition = args.get("transition") or tl.get("transition", "fade")
            sfx_style = args.get("sfx_style") if args.get("sfx_style") is not None else tl.get("sfx_style", "whoosh")
            remove_silence = bool(args["remove_silence"]) if "remove_silence" in args else bool(tl.get("remove_silence", True))
            add_subtitles = bool(args["add_subtitles"]) if "add_subtitles" in args else bool(tl.get("add_subtitles", True))
            add_zoom = bool(args["add_zoom"]) if "add_zoom" in args else bool(tl.get("add_zoom", True))
            safe_zone = str(args.get("safe_zone_platform") or tl.get("safe_zone_platform", "tiktok"))

            # Handle alternative variant switching
            if args.get("alternative_variant"):
                alt_presets = ["karaoke_gold", "neon_bounce", "cyber_pop", "box_highlight", "obsidian_minimal"]
                cur_idx = alt_presets.index(subtitle_preset) if subtitle_preset in alt_presets else 0
                subtitle_preset = alt_presets[(cur_idx + 1) % len(alt_presets)]
                layout = "blur" if layout == "split" else ("face_track" if layout == "blur" else "split")
                transition = "flash" if transition != "flash" else "fade"
                add_zoom = not add_zoom

            overlays = list(tl.get("overlays") or [])
            prof = load_profile()
            if args.get("composition_mode"):
                overlays = compose_smart_overlays(
                    prof,
                    mode=str(args["composition_mode"]),
                    platform=safe_zone,
                    game=str(proj.get("game_hint", "auto")),
                    clip_title=title,
                )
            if args.get("add_twitch_nick"):
                tw = str(prof.get("twitch_nick") or "").strip()
                if tw:
                    if not tw.startswith("@"):
                        tw = f"@{tw}"
                    overlays = [o for o in overlays if o.get("role") != "twitch"]
                    overlays.append(
                        clamp_layer_to_safe_zone(
                            make_overlay_layer(
                                role="twitch",
                                text=f"Twitch: {tw}",
                                x=0.07,
                                y=0.125,
                                font_family=str(prof.get("preferred_font", "Segoe UI")),
                                font_size=36,
                                animation=str(args.get("overlay_animation") or "platinum_shimmer"),
                                timing_mode="full",
                            ),
                            safe_zone,
                        )
                    )
            if args.get("custom_overlay_text"):
                overlays.append(
                    clamp_layer_to_safe_zone(
                        make_overlay_layer(
                            role="custom",
                            text=str(args["custom_overlay_text"]).strip(),
                            x=0.08,
                            y=0.22,
                            font_family=str(prof.get("preferred_font", "Segoe UI")),
                            font_size=36,
                            animation=str(args.get("overlay_animation") or "fade_in"),
                            timing_mode="full",
                        ),
                        safe_zone,
                    )
                )

            tl.update(
                {
                    "template": template,
                    "subtitle_preset": subtitle_preset,
                    "subtitle_scale": subtitle_scale,
                    "transition": transition,
                    "sfx_style": sfx_style,
                    "remove_silence": remove_silence,
                    "add_subtitles": add_subtitles,
                    "add_zoom": add_zoom,
                    "overlays": overlays,
                    "safe_zone_platform": safe_zone,
                }
            )
            if is_versioned:
                from ..native import editing as native_editing
                merged_tl, _warnings = native_editing.merge_studio_edits(
                    clip, start_t, end_t, aspect, layout, tl, float(proj.get("duration") or 0.0)
                )
                plan = merged_tl["native_plan"]
                saved_clip = self.store.save_clip(
                    project_id=proj["id"],
                    clip_id=clip["id"],
                    title=title,
                    description=clip.get("description", ""),
                    start_time=min(s["start"] for s in plan["segments"]),
                    end_time=max(s["end"] for s in plan["segments"]),
                    score=clip.get("score", 85.0),
                    reasons=clip.get("reasons", []),
                    aspect=plan["aspect"],
                    layout=plan["layout"],
                    timeline=merged_tl,
                    export_path=clip.get("export_path"),
                    thumbnail_path=clip.get("thumbnail_path"),
                    expected_version=cur_ver,
                )
                opts = native_editing.render_args(plan, tr if plan["add_subtitles"] else {})
                out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip['id']}_{plan['aspect'].replace(':', 'x')}.mp4"
                res = render_clip(
                    video_path=Path(proj["video_path"]),
                    out_mp4=out_mp4,
                    use_nvenc=bool(self.settings.get("use_nvenc", True)),
                    safe_zone_platform=safe_zone,
                    game_hint=str(proj.get("game_hint", "auto")),
                    clip_title=title,
                    **opts,
                )
                thumb_path = EXPORTS_DIR / proj["id"] / f"{clip['id']}.jpg"
                try:
                    generate_clip_thumbnail(out_mp4, 1.5, title, thumb_path)
                except Exception:
                    thumb_path = None  # type: ignore[assignment]
                new_ver = int(saved_clip["timeline"]["native_version"])
                from ..core.jobs import _connect as _db_connect
                with _db_connect(self.store.db_path) as db:
                    db.execute(
                        "UPDATE clips SET export_path=?, thumbnail_path=? WHERE id=? AND json_extract(timeline_json, '$.native_version')=?",
                        (str(out_mp4), str(thumb_path) if thumb_path else saved_clip.get("thumbnail_path"), clip["id"], new_ver),
                    )
                qc = verify_clip_quality(out_mp4)
                return {"clip_id": clip["id"], "version": new_ver, "export_path": str(out_mp4), "encoder": res["encoder"], "qc": qc}

            out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip['id']}_{aspect.replace(':', 'x')}.mp4"
            res = render_clip(
                video_path=Path(proj["video_path"]),
                transcript=tr,
                start_sec=start_t,
                end_sec=end_t,
                out_mp4=out_mp4,
                aspect=aspect,
                layout=layout,
                remove_silence=remove_silence,
                add_subtitles=add_subtitles,
                add_zoom=add_zoom,
                add_sfx=sfx_style != "none",
                use_nvenc=bool(self.settings.get("use_nvenc", True)),
                subtitle_preset=subtitle_preset,
                subtitle_scale=subtitle_scale,
                transition=transition,
                sfx_style=sfx_style,
                template=template,
                custom_subtitles=tl.get("custom_subtitles"),
                overlays=overlays,
                safe_zone_platform=safe_zone,
                normalize_audio=bool(tl.get("normalize_audio", True)),
                denoise_audio=bool(tl.get("denoise_audio", False)),
                volume_gain=float(tl.get("volume_gain", 1.0)),
                cut_ranges=tl.get("cut_ranges"),
                game_hint=str(proj.get("game_hint", "auto")),
                clip_title=title,
            )
            thumb_path = EXPORTS_DIR / proj["id"] / f"{clip['id']}.jpg"
            try:
                generate_clip_thumbnail(out_mp4, 1.5, title, thumb_path)
            except Exception:
                thumb_path = None  # type: ignore[assignment]

            self.store.save_clip(
                project_id=proj["id"],
                clip_id=clip["id"],
                title=title,
                description=clip.get("description", ""),
                start_time=start_t,
                end_time=end_t,
                score=float(clip.get("score", 80.0)),
                reasons=clip.get("reasons", []),
                aspect=aspect,
                layout=layout,
                timeline=tl,
                export_path=str(out_mp4),
                thumbnail_path=str(thumb_path) if thumb_path else None,
            )
            qc = verify_clip_quality(out_mp4)
            return {"clip_id": clip["id"], "export_path": str(out_mp4), "encoder": res["encoder"], "qc": qc}

        if name == "batch_render_clips":
            proj = self.store.get_project(args["project_id"])
            if not proj:
                return {"error": "Project not found"}
            count = max(1, min(6, int(args.get("count", 3))))
            aspect = args.get("aspect", "9:16")
            template = args.get("template", "vanta_obsidian")
            moments = (proj.get("moments") or [])[:count]
            rendered = []
            for m in moments:
                r = self.execute_tool(
                    "create_and_render_clip",
                    {
                        "project_id": proj["id"],
                        "title": m.get("title", "VANTA Highlight"),
                        "start_time": m["start"],
                        "end_time": m["end"],
                        "aspect": aspect,
                        "template": template,
                    },
                )
                rendered.append(r)
            return {"count": len(rendered), "rendered": rendered}

        if name == "verify_exported_clip":
            clip = self.store.get_clip(args["clip_id"])
            if not clip or not clip.get("export_path"):
                return {"ok": False, "error": "Clip or export file missing"}
            return verify_clip_quality(Path(clip["export_path"]))

        if name == "send_clip_telegram":
            clip = self.store.get_clip(args["clip_id"])
            if not clip or not clip.get("export_path"):
                return {"ok": False, "error": "Clip not rendered yet"}
            chat_id = args.get("chat_id") or self.settings.get("telegram_chat_id", "")
            return send_video_to_telegram(Path(clip["export_path"]), clip["title"], chat_id=chat_id)

        return {"error": f"Unknown tool: {name}"}

    def _parse_local_params(self, text: str) -> dict[str, Any]:
        low = text.lower()
        params: dict[str, Any] = {}
        if "16:9" in low:
            params["aspect"] = "16:9"
        elif "1:1" in low:
            params["aspect"] = "1:1"
        elif "9:16" in low:
            params["aspect"] = "9:16"

        if "blur" in low or "размыт" in low:
            params["layout"] = "blur"
        elif "face" in low or "лиц" in low:
            params["layout"] = "face_track"
        elif "full" in low or "полн" in low:
            params["layout"] = "full"
        elif "split" in low or "вебк" in low:
            params["layout"] = "split"

        if "без субтитр" in low:
            params["add_subtitles"] = False
        elif "субтитр" in low:
            params["add_subtitles"] = True

        if "без зум" in low:
            params["add_zoom"] = False
        elif "зум" in low or "приближ" in low:
            params["add_zoom"] = True

        if "без пауз" in low or "удали пауз" in low:
            params["remove_silence"] = True
        elif "оставь пауз" in low:
            params["remove_silence"] = False

        if "вспыш" in low or "flash" in low:
            params["transition"] = "flash"
        elif "без переход" in low:
            params["transition"] = "none"

        if any(w in low for w in ("динамичн", "быстре", "бодре", "энергичн")):
            params["add_zoom"] = True
            params["remove_silence"] = True
            params["transition"] = "flash"
            params["sfx_style"] = "pop"
            params["subtitle_preset"] = "neon_bounce"

        if any(w in low for w in ("ник twitch", "мой ник", "добавь ник", "ник твич", "добавь твич")):
            params["add_twitch_nick"] = True

        if any(w in low for w in ("субтитры крупн", "крупнее субтитр", "увеличь субтитр", "больше субтитр")):
            params["subtitle_scale"] = 1.32
            params["add_subtitles"] = True
        elif any(w in low for w in ("субтитры меньш", "уменьши субтитр")):
            params["subtitle_scale"] = 0.85

        if any(w in low for w in ("убери начал", "обрежь начал", "срежь начал")):
            m_sec = re.search(r"(\d+(?:\.\d+)?)\s*(?:сек|с\b)", low)
            params["trim_start_delta"] = float(m_sec.group(1)) if m_sec else 3.0

        if any(w in low for w in ("убери лишн", "без звуков", "убери звук", "убери sfx", "отключи sfx", "убери эффект")):
            params["sfx_style"] = "none"

        if any(w in low for w in ("другой вариант", "альтернатив", "по-другому", "новый вариант")):
            params["alternative_variant"] = True

        if "минималистич" in low:
            params["composition_mode"] = "minimal"
        elif "мемн" in low:
            params["composition_mode"] = "meme"
        elif "игров" in low:
            params["composition_mode"] = "gaming"
        elif "кинематограф" in low:
            params["composition_mode"] = "cinematic"

        m_txt = re.search(r"(?:добавь текст|надпись)\s*[«\"']([^»\"']+)[»\"']", text, re.IGNORECASE)
        if m_txt:
            params["custom_overlay_text"] = m_txt.group(1).strip()

        for preset in SUBTITLE_PRESETS:
            if preset in low:
                params["subtitle_preset"] = preset
        for tpl in STYLE_TEMPLATES:
            if tpl in low:
                params["template"] = tpl

        m_range = re.search(r"с\s*(\d+(?:\.\d+)?)\s*(?:по|до|-)\s*(\d+(?:\.\d+)?)", low)
        if m_range:
            params["start_time"] = float(m_range.group(1))
            params["end_time"] = float(m_range.group(2))
        return params

    def run(self, user_goal: str, project_id: str | None = None) -> dict[str, Any]:
        """Run multi-turn autonomous agent loop (LLM tool-calling or deterministic local editor)."""
        self.store.add_agent_message(project_id, "user", user_goal)

        client = UnifiedLLMClient(self.llm_cfg)
        ok, avail_msg = client.is_available()
        trace: list[dict[str, Any]] = []

        if not ok:
            # Deterministic local AI editor fallback with full tool access
            if not project_id:
                reply = (
                    f"Внешний/локальный LLM не активен ({avail_msg}). "
                    "Выберите проект, и я выполню локальный поиск моментов, анализ кадров, монтаж, "
                    "повторное редактирование клипов и контроль качества."
                )
                self.store.add_agent_message(project_id, "assistant", reply, trace)
                return {"mode": "local_deterministic", "reply": reply, "trace": trace}

            inspect_res = self.execute_tool("inspect_project", {"project_id": project_id})
            trace.append({"tool": "inspect_project", "result": inspect_res})
            low = user_goal.lower()
            params = self._parse_local_params(user_goal)

            # 1. Re-edit existing clip by text command
            existing_clips = inspect_res.get("clips") or []
            edit_triggers = (
                "перемонтируй", "измени", "обнови", "переделай", "обрежь", "отредактируй",
                "динамичн", "мой ник", "ник twitch", "ник твич", "субтитры крупн", "крупнее",
                "убери начал", "приближ", "зум", "убери лишн", "убери звук", "убери sfx",
                "другой вариант", "добавь текст", "надпись",
            )
            if existing_clips and any(w in low for w in edit_triggers):
                target_clip = existing_clips[0]
                edit_args = {"clip_id": target_clip["id"], **params}
                e_res = self.execute_tool("edit_existing_clip", edit_args)
                trace.append({"tool": "edit_existing_clip", "arguments": edit_args, "result": e_res})
                qc_ok = (e_res.get("qc") or {}).get("ok", False)
                applied = ", ".join(f"{k}={v}" for k, v in params.items()) or "обновлённые параметры"
                reply = (
                    f"Клип «{target_clip['title']}» реально перемонтирован ({applied}) -> {e_res.get('export_path')}. "
                    f"Самопроверка качества: {'OK' if qc_ok else (e_res.get('qc') or {}).get('issues')}."
                )
                self.store.add_agent_message(project_id, "assistant", reply, trace)
                return {"mode": "local_deterministic", "reply": reply, "trace": trace}

            # 2. Batch export command
            if any(w in low for w in ("пакет", "несколько", "топ 3", "топ-3", "все клипы", "batch")):
                m_cnt = re.search(r"(\d+)", low)
                cnt = int(m_cnt.group(1)) if m_cnt else 3
                b_args = {"project_id": project_id, "count": min(cnt, 5), "aspect": params.get("aspect", "9:16"), "template": params.get("template", "vanta_obsidian")}
                b_res = self.execute_tool("batch_render_clips", b_args)
                trace.append({"tool": "batch_render_clips", "arguments": b_args, "result": b_res})
                reply = f"Пакетный экспорт завершён: смонтировано и проверено {b_res.get('count', 0)} клипов в формате {b_args['aspect']}."
                self.store.add_agent_message(project_id, "assistant", reply, trace)
                return {"mode": "local_deterministic", "reply": reply, "trace": trace}

            # 3. Search moments if requested
            moments = inspect_res.get("top_moments") or []
            if any(w in low for w in ("найди", "поиск", "про ", "где ")):
                q = re.sub(r"(?i)\b(найди|поиск|момент|клип|смонтируй|сделай|и|в|9:16|16:9|1:1)\b", "", user_goal).strip() or user_goal
                s_res = self.execute_tool("search_moments", {"project_id": project_id, "query": q})
                trace.append({"tool": "search_moments", "arguments": {"query": q}, "result": s_res})
                if s_res.get("hits"):
                    moments = s_res["hits"]

            # 4. Frame inspection if requested or before rendering
            if moments and any(w in low for w in ("кадр", "визуал", "проверь видео", "смонтируй", "сделай", "клип")):
                top = moments[0]
                f_res = self.execute_tool(
                    "analyze_frames",
                    {
                        "project_id": project_id,
                        "start_time": params.get("start_time", top["start"]),
                        "end_time": params.get("end_time", top["end"]),
                        "num_frames": 3,
                    },
                )
                trace.append({"tool": "analyze_frames", "result": f_res})
                if not any(w in low for w in ("смонтируй", "сделай", "клип", "экспорт", "авто")):
                    reply = (
                        f"Анализ кадров завершён: яркость {f_res.get('avg_brightness')}, динамика {f_res.get('avg_motion')}, "
                        f"лицо/вебка: {'найдена (' + str(f_res.get('face_corner') or 'центр') + ')' if f_res.get('face_detected') else 'не обнаружена'}."
                    )
                    self.store.add_agent_message(project_id, "assistant", reply, trace)
                    return {"mode": "local_deterministic", "reply": reply, "trace": trace}

            # 5. Create & render clip + QC
            if moments and any(w in low for w in ("смонтируй", "сделай", "клип", "экспорт", "авто")):
                top = moments[0]
                c_args = {
                    "project_id": project_id,
                    "title": top.get("title", "VANTA Highlight"),
                    "start_time": params.get("start_time", top["start"]),
                    "end_time": params.get("end_time", top["end"]),
                    "aspect": params.get("aspect", "9:16"),
                    "layout": params.get("layout", "split"),
                    "template": params.get("template", "vanta_obsidian"),
                    "subtitle_preset": params.get("subtitle_preset", "obsidian_minimal"),
                    "transition": params.get("transition", "fade"),
                    "add_subtitles": params.get("add_subtitles", True),
                    "add_zoom": params.get("add_zoom", True),
                    "remove_silence": params.get("remove_silence", True),
                }
                r_res = self.execute_tool("create_and_render_clip", c_args)
                trace.append({"tool": "create_and_render_clip", "arguments": c_args, "result": r_res})
                if r_res.get("clip_id"):
                    v_res = self.execute_tool("verify_exported_clip", {"clip_id": r_res["clip_id"]})
                    trace.append({"tool": "verify_exported_clip", "result": v_res})
                    reply = (
                        f"Автономно смонтирован и проверен клип «{top.get('title')}» ({c_args['aspect']}, {c_args['layout']}) "
                        f"-> {r_res.get('export_path')}. Контроль качества: {'OK' if v_res.get('ok') else v_res.get('issues')} "
                        f"(громкость {v_res.get('mean_volume_db')} dB)."
                    )
                    self.store.add_agent_message(project_id, "assistant", reply, trace)
                    return {"mode": "local_deterministic", "reply": reply, "trace": trace}

            reply = f"Проект «{inspect_res.get('title')}»: найдено {len(moments)} моментов и {len(existing_clips)} готовых клипов. Напишите, что смонтировать или изменить."
            self.store.add_agent_message(project_id, "assistant", reply, trace)
            return {"mode": "local_deterministic", "reply": reply, "trace": trace}

        # Full LLM Tool-Calling Loop with conversation history
        sys_prompt = (
            "Ты встроенный ИИ-монтажёр и режиссёр VANTA Clips. "
            "У тебя есть инструменты: inspect_project, search_moments, analyze_frames, create_and_render_clip, "
            "edit_existing_clip, batch_render_clips, verify_exported_clip, send_clip_telegram. "
            "Всегда проверяй созданный или изменённый клип через verify_exported_clip. "
            "Отвечай чётко, профессионально и на русском языке."
        )
        history = self.store.list_agent_messages(project_id, limit=12)
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        for h in history[:-1]:
            messages.append({"role": h["role"], "content": h["content"][:1000]})
        messages.append({"role": "user", "content": f"Active project_id: {project_id or 'none'}\nЗапрос пользователя: {user_goal}"})

        final_reply = "Цикл агента завершён."
        for _step in range(6):
            resp = client.chat(messages, tools=AGENT_TOOLS_SCHEMA, temperature=0.25)
            tcalls = resp.get("tool_calls") or []
            if not tcalls:
                final_reply = resp.get("content", "") or final_reply
                break
            for tc in tcalls:
                res = self.execute_tool(tc["name"], tc.get("arguments") or {})
                trace.append({"tool": tc["name"], "arguments": tc.get("arguments"), "result": res})
                messages.append({"role": "assistant", "content": f"Tool call {tc['name']}: {json.dumps(tc.get('arguments'), ensure_ascii=False)}"})
                messages.append({"role": "user", "content": f"Tool result ({tc['name']}): {json.dumps(res, ensure_ascii=False)}"})

        self.store.add_agent_message(project_id, "assistant", final_reply, trace)
        return {"mode": self.llm_cfg.mode, "provider": self.llm_cfg.provider, "reply": final_reply, "trace": trace}
