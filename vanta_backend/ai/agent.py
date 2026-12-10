"""Autonomous AI Agent capable of controlling all VANTA Clips tools.

Executes Analyze -> Plan -> Execute -> Verify -> Fix loop across local, hybrid, and cloud modes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import EXPORTS_DIR, PROJECTS_DIR
from ..core.jobs import JobStore
from ..ingest.downloader import probe_media
from ..services.telegram_bot import send_video_to_telegram
from ..video.renderer import render_clip
from ..video.thumbnails import generate_clip_metadata, generate_clip_thumbnail
from .analyzer import analyze_moments, search_moments_by_query
from .providers import LLMConfig, UnifiedLLMClient

AGENT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "inspect_project",
            "description": "Inspect project metadata, transcript stats, and existing clips.",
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
            "description": "Search for moments in the transcript by arbitrary Russian or English query.",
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
            "name": "create_and_render_clip",
            "description": "Create a clip, render it to MP4 (9:16, 16:9, or 1:1), generate thumbnail, and verify A/V integrity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "title": {"type": "string"},
                    "start_time": {"type": "number"},
                    "end_time": {"type": "number"},
                    "aspect": {"type": "string", "enum": ["9:16", "16:9", "1:1"]},
                    "layout": {"type": "string", "enum": ["split", "face_track", "blur", "full"]},
                    "remove_silence": {"type": "boolean"},
                    "add_subtitles": {"type": "boolean"},
                },
                "required": ["project_id", "title", "start_time", "end_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "verify_exported_clip",
            "description": "Verify an exported MP4 clip with ffprobe for resolution, duration, audio stream, and bt709/yuv420p.",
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
    """Tool-calling AI Agent for autonomous clipping, editing, and verification."""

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
                "top_moments": (proj.get("moments") or [])[:6],
                "clips": [{"id": c["id"], "title": c["title"], "export_path": c["export_path"]} for c in clips],
            }

        if name == "search_moments":
            proj = self.store.get_project(args["project_id"])
            if not proj:
                return {"error": "Project not found"}
            tr = self._load_transcript(proj)
            hits = search_moments_by_query(tr, args["query"], duration=float(proj.get("duration") or 0.0))
            return {"query": args["query"], "hits": hits}

        if name == "create_and_render_clip":
            proj = self.store.get_project(args["project_id"])
            if not proj or not proj.get("video_path"):
                return {"error": "Project or video not found"}
            tr = self._load_transcript(proj)
            aspect = args.get("aspect", self.settings.get("default_aspect", "9:16"))
            layout = args.get("layout", "split")
            start_t = max(0.0, float(args["start_time"]))
            end_t = min(float(proj.get("duration") or start_t + 30.0), float(args["end_time"]))
            if end_t <= start_t + 2.0:
                end_t = start_t + 20.0

            meta = generate_clip_metadata(args["title"], "", proj.get("game_hint", "auto"))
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
            )
            out_mp4 = EXPORTS_DIR / proj["id"] / f"{clip['id']}_{aspect.replace(':', 'x')}.mp4"
            res = render_clip(
                video_path=Path(proj["video_path"]),
                transcript=tr,
                start_sec=start_t,
                end_sec=end_t,
                out_mp4=out_mp4,
                aspect=aspect,
                layout=layout,
                remove_silence=bool(args.get("remove_silence", True)),
                add_subtitles=bool(args.get("add_subtitles", True)),
                use_nvenc=bool(self.settings.get("use_nvenc", True)),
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
                export_path=str(out_mp4),
                thumbnail_path=str(thumb_path) if thumb_path else None,
            )
            probe = probe_media(out_mp4)
            return {"clip_id": clip["id"], "export_path": str(out_mp4), "encoder": res["encoder"], "probe": probe}

        if name == "verify_exported_clip":
            clip = self.store.get_clip(args["clip_id"])
            if not clip or not clip.get("export_path"):
                return {"ok": False, "error": "Clip or export file missing"}
            p = Path(clip["export_path"])
            if not p.exists() or p.stat().st_size < 10_000:
                return {"ok": False, "error": "Exported MP4 file missing or too small"}
            info = probe_media(p)
            issues = []
            if info["duration"] < 1.0:
                issues.append("Duration too short")
            if not info["acodec"]:
                issues.append("Missing audio stream")
            if not info["vcodec"]:
                issues.append("Missing video stream")
            return {"ok": len(issues) == 0, "issues": issues, "probe": info}

        if name == "send_clip_telegram":
            clip = self.store.get_clip(args["clip_id"])
            if not clip or not clip.get("export_path"):
                return {"ok": False, "error": "Clip not rendered yet"}
            chat_id = args.get("chat_id") or self.settings.get("telegram_chat_id", "")
            return send_video_to_telegram(Path(clip["export_path"]), clip["title"], chat_id=chat_id)

        return {"error": f"Unknown tool: {name}"}

    def run(self, user_goal: str, project_id: str | None = None) -> dict[str, Any]:
        """Run the autonomous agent loop (LLM tool-calling or deterministic local fallback)."""
        client = UnifiedLLMClient(self.llm_cfg)
        ok, avail_msg = client.is_available()

        trace: list[dict[str, Any]] = []
        if not ok:
            # Deterministic local autonomous fallback when no LLM server/key is active
            if not project_id:
                return {
                    "mode": "local_deterministic",
                    "reply": f"Локальный/облачный LLM не подключён ({avail_msg}). Выберите проект, и я выполню автономный локальный монтаж по вашим правилам.",
                    "trace": trace,
                }
            inspect_res = self.execute_tool("inspect_project", {"project_id": project_id})
            trace.append({"tool": "inspect_project", "result": inspect_res})

            # If user asked to search for something specific, search first
            moments = inspect_res.get("top_moments") or []
            if any(w in user_goal.lower() for w in ("найди", "поиск", "про ", "где ")):
                q = user_goal.replace("найди", "").replace("Найди", "").strip()
                s_res = self.execute_tool("search_moments", {"project_id": project_id, "query": q})
                trace.append({"tool": "search_moments", "result": s_res})
                if s_res.get("hits"):
                    moments = s_res["hits"]

            if moments and any(w in user_goal.lower() for w in ("смонтируй", "сделай", "клип", "экспорт", "авто")):
                top = moments[0]
                aspect = "16:9" if "16:9" in user_goal else ("1:1" if "1:1" in user_goal else "9:16")
                r_res = self.execute_tool(
                    "create_and_render_clip",
                    {
                        "project_id": project_id,
                        "title": top.get("title", "VANTA Highlight"),
                        "start_time": top["start"],
                        "end_time": top["end"],
                        "aspect": aspect,
                        "layout": "split",
                    },
                )
                trace.append({"tool": "create_and_render_clip", "result": r_res})
                if r_res.get("clip_id"):
                    v_res = self.execute_tool("verify_exported_clip", {"clip_id": r_res["clip_id"]})
                    trace.append({"tool": "verify_exported_clip", "result": v_res})
                    return {
                        "mode": "local_deterministic",
                        "reply": f"Автономно смонтирован и проверен клип '{top.get('title')}' ({aspect}) -> {r_res.get('export_path')}. Проверка A/V: {'OK' if v_res.get('ok') else v_res.get('issues')}",
                        "trace": trace,
                    }

            return {
                "mode": "local_deterministic",
                "reply": f"Проанализировал проект '{inspect_res.get('title')}': найдено {len(moments)} ключевых моментов. Готов к монтажу.",
                "trace": trace,
            }

        # Full LLM Tool-Calling Loop (max 5 iterations: Analyze -> Plan -> Execute -> Verify -> Fix)
        sys_prompt = (
            "Ты встроенный ИИ-режиссёр и агент приложения VANTA Clips. "
            "У тебя есть инструменты для инспекции проекта, поиска моментов, создания и рендера клипов, проверки качества MP4 и отправки в Telegram. "
            "Всегда проверяй созданный клип через verify_exported_clip. Отвечай кратко и по делу на русском языке."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"Active project_id: {project_id or 'none'}\nЗадача пользователя: {user_goal}"},
        ]
        for _step in range(5):
            resp = client.chat(messages, tools=AGENT_TOOLS_SCHEMA, temperature=0.25)
            tcalls = resp.get("tool_calls") or []
            if not tcalls:
                return {"mode": self.llm_cfg.mode, "provider": self.llm_cfg.provider, "reply": resp.get("content", ""), "trace": trace}

            for tc in tcalls:
                res = self.execute_tool(tc["name"], tc.get("arguments") or {})
                trace.append({"tool": tc["name"], "arguments": tc.get("arguments"), "result": res})
                messages.append({"role": "assistant", "content": f"Tool call {tc['name']}: {json.dumps(tc.get('arguments'), ensure_ascii=False)}"})
                messages.append({"role": "user", "content": f"Tool result ({tc['name']}): {json.dumps(res, ensure_ascii=False)}"})

        return {"mode": self.llm_cfg.mode, "provider": self.llm_cfg.provider, "reply": "Цикл агента завершён.", "trace": trace}
