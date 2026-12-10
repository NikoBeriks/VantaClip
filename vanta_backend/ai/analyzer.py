"""Multimodal moment analyzer: meaning, humor, emotion, chat, Minecraft & CS2 context, and query search."""

from __future__ import annotations

import json
import math
import re
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .providers import LLMConfig, UnifiedLLMClient

# Semantic & emotional lexical cues (Russian + English)
HUMOR_RE = re.compile(
    r"\b(ахах\w*|хаха\w*|ржу|смешно|прикол\w*|шутк\w*|угар\w*|мем\w*|анекдот\w*|лол|кек|пипец|капец|кринж|рофл\w*)\b",
    re.IGNORECASE,
)
SURPRISE_EMOTION_RE = re.compile(
    r"\b(офигеть|охренеть|чё за|что за|нифига|не может быть|серьёзно|реально|какого|блин|чёрт|боже|вау|жесть|шок|легенда|невероятно|wtf|no way|bro|insane|omg)\b",
    re.IGNORECASE,
)
DIALOGUE_HOOK_RE = re.compile(
    r"(\?|почему|зачем|как так|представь|короче|знаешь|слушай|смотри|погоди|стоп|в смысле|да ладно)",
    re.IGNORECASE,
)

# Specialized game context patterns
MINECRAFT_RE = re.compile(
    r"\b(крипер\w*|алмаз\w*|незер\w*|ад|эндер\w*|дракон\w*|динамит|тнт|tnt|лава|шахт\w*|верстак|кирк\w*|портал|рейд|варден|warden|моб\w*|зомби|скелет|спавн\w*|прислуг\w*|дом\w*|строю|майн\w*|minecraft|элитр\w*|тотем\w*|хп|умер|сдох)\b",
    re.IGNORECASE,
)
CS2_RE = re.compile(
    r"\b(клатч|clutch|эйс|ace|хэдшот|хедшот|headshot|авик|awp|дигл|deagle|калаш|ak|эмка|бомб\w*|плент\w*|дефьюз|defuse|раунд|эко|форс|смок|флешк\w*|молотов|прострел|мид|лонг|шорт|банан|коннектор|пять в|один в|1v\d|убил|минус \d|тиммейт|сильвер|глобал|премьер)\b",
    re.IGNORECASE,
)


def compute_audio_energy_buckets(wav_path: Path, bucket_sec: float = 5.0) -> list[float]:
    """Stream 16 kHz WAV in small windows and return normalized RMS energy per bucket."""
    if not wav_path.exists():
        return []
    energies: list[float] = []
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_ch = wf.getnchannels()
        frames_per_bucket = max(1, int(sr * bucket_sec))
        while True:
            raw = wf.readframes(frames_per_bucket)
            if not raw:
                break
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if n_ch > 1:
                arr = arr.reshape(-1, n_ch).mean(axis=1)
            rms = float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0
            energies.append(rms)
    if not energies:
        return []
    p95 = float(np.percentile(energies, 95)) or 1e-5
    return [round(min(1.0, e / max(p95, 1e-5)), 3) for e in energies]


def _snap_to_sentence_bounds(segments: list[dict[str, Any]], start: float, end: float, duration: float) -> tuple[float, float]:
    """Snap clip boundaries to natural speech pauses/sentences for narrative completeness."""
    best_start = start
    best_end = end
    for seg in segments:
        s0, s1 = float(seg["start"]), float(seg["end"])
        if abs(s0 - start) <= 4.0:
            best_start = min(best_start, s0) if s0 < start else s0
            break
    for seg in reversed(segments):
        s0, s1 = float(seg["start"]), float(seg["end"])
        if abs(s1 - end) <= 5.0:
            best_end = s1
            break
    best_start = max(0.0, best_start - 0.35)
    best_end = min(duration, best_end + 0.5)
    if best_end - best_start < 12.0:
        best_end = min(duration, best_start + 22.0)
    return round(best_start, 2), round(best_end, 2)


def analyze_moments(
    transcript: dict[str, Any],
    wav_path: Path,
    chat_heatmap: list[dict[str, Any]],
    game_hint: str = "auto",
    chapters: list[dict[str, Any]] | None = None,
    llm_cfg: LLMConfig | None = None,
    top_k: int = 12,
    min_clip_sec: float = 18.0,
    max_clip_sec: float = 55.0,
) -> dict[str, Any]:
    """Find and rank high-value moments using meaning, humor, emotion, game context, and chat."""
    segments = transcript.get("segments") or []
    duration = float(transcript.get("duration") or 0.0)
    if duration <= 0 and segments:
        duration = float(segments[-1]["end"])
    if duration <= 0:
        return {"moments": [], "heatmap": []}

    audio_buckets = compute_audio_energy_buckets(wav_path, bucket_sec=5.0)
    window_sec = 32.0
    step_sec = 10.0

    # Index segments into sliding windows
    candidates: list[dict[str, Any]] = []
    t = 0.0
    while t < max(1.0, duration - 10.0):
        w_end = min(duration, t + window_sec)
        win_segs = [s for s in segments if float(s["end"]) > t and float(s["start"]) < w_end]
        text = " ".join(s["text"] for s in win_segs).strip()
        word_count = len(text.split())

        # Determine active game from chapters or hint
        active_game = game_hint
        if chapters:
            for ch in chapters:
                if float(ch.get("start_time", 0)) <= (t + w_end) / 2 <= float(ch.get("end_time", 0)):
                    ct = str(ch.get("title", "")).lower()
                    if "counter-strike" in ct or "cs2" in ct:
                        active_game = "cs2"
                    elif "minecraft" in ct:
                        active_game = "minecraft"

        humor_hits = len(HUMOR_RE.findall(text))
        emotion_hits = len(SURPRISE_EMOTION_RE.findall(text))
        dialogue_hits = len(DIALOGUE_HOOK_RE.findall(text))
        mc_hits = len(MINECRAFT_RE.findall(text))
        cs_hits = len(CS2_RE.findall(text))

        # Audio energy dynamics (variance + peak, not just raw loudness)
        b0 = int(t // 5.0)
        b1 = max(b0 + 1, int(math.ceil(w_end / 5.0)))
        win_audio = audio_buckets[b0:b1] if audio_buckets else [0.2]
        audio_peak = max(win_audio) if win_audio else 0.2
        audio_dyn = float(np.std(win_audio)) if len(win_audio) > 1 else 0.05

        # Chat signal
        win_chat = [c for c in chat_heatmap if float(c["end"]) > t and float(c["start"]) < w_end]
        chat_score = max((float(c["norm_intensity"]) for c in win_chat), default=0.0)

        # Completeness & hook score
        has_speech = word_count >= 12
        completeness = 1.0 if (win_segs and len(win_segs) >= 2 and text.endswith((".", "!", "?"))) else 0.7

        # Weighted VANTA Score (0-100): meaning/humor/emotion prioritized over pure volume
        raw_score = (
            min(28.0, humor_hits * 9.5)
            + min(24.0, emotion_hits * 8.0)
            + min(16.0, dialogue_hits * 4.5)
            + min(18.0, (mc_hits if active_game != "cs2" else cs_hits) * 6.0 + max(mc_hits, cs_hits) * 2.0)
            + min(12.0, chat_score * 12.0)
            + min(10.0, audio_dyn * 35.0 + audio_peak * 4.0)
        )
        if has_speech:
            raw_score = raw_score * completeness + 10.0
        score = round(min(99.0, max(5.0, raw_score)), 1)

        reasons: list[str] = []
        if humor_hits > 0:
            reasons.append("Юмор / смешная реакция")
        if emotion_hits > 0:
            reasons.append("Сильная эмоция / неожиданность")
        if dialogue_hits >= 2:
            reasons.append("Живой диалог / хук")
        if mc_hits > 0 and active_game in ("minecraft", "auto"):
            reasons.append("Minecraft событие")
        if cs_hits > 0 and active_game in ("cs2", "auto"):
            reasons.append("CS2 игровой момент")
        if chat_score >= 0.45:
            reasons.append("Всплеск чата")
        if not reasons and has_speech:
            reasons.append("Связный фрагмент речи")

        if score >= 22.0 or has_speech:
            candidates.append(
                {
                    "start": t,
                    "end": w_end,
                    "score": score,
                    "game": active_game,
                    "text": text[:600],
                    "reasons": reasons,
                    "audio_peak": round(audio_peak, 3),
                    "chat_intensity": round(chat_score, 3),
                }
            )
        t += step_sec

    # Non-maximum suppression to avoid overlapping clips
    candidates.sort(key=lambda x: x["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    for cand in candidates:
        s0, s1 = _snap_to_sentence_bounds(segments, cand["start"], cand["end"], duration)
        if s1 - s0 > max_clip_sec:
            s1 = round(s0 + max_clip_sec, 2)
        if s1 - s0 < min_clip_sec and duration >= min_clip_sec:
            s1 = round(min(duration, s0 + min_clip_sec), 2)
        overlaps = any(not (s1 <= sel["start"] + 3.0 or s0 >= sel["end"] - 3.0) for sel in selected)
        if not overlaps:
            cand["start"] = s0
            cand["end"] = s1
            selected.append(cand)
        if len(selected) >= top_k:
            break

    # Optional LLM semantic re-ranking & title synthesis in hybrid/cloud/local-LLM mode
    if llm_cfg and selected:
        try:
            client = UnifiedLLMClient(llm_cfg)
            ok, _ = client.is_available()
            if ok:
                summary_items = [
                    {"idx": i, "start": m["start"], "end": m["end"], "game": m["game"], "text": m["text"][:320]}
                    for i, m in enumerate(selected[:8])
                ]
                prompt = (
                    "Ты режиссёр вирусных шортсов. Оцени каждый фрагмент по смыслу, юмору, неожиданности и завершённости. "
                    "Верни JSON массив объектов: [{\"idx\": 0, \"title\": \"короткий цепляющий заголовок на русском\", "
                    "\"score_delta\": -10..+15, \"reason\": \"почему это интересно\"}].\n\n"
                    + json.dumps(summary_items, ensure_ascii=False)
                )
                resp = client.chat([{"role": "user", "content": prompt}], temperature=0.3, max_tokens=1000)
                m_json = re.search(r"\[.*\]", resp.get("content", ""), re.DOTALL)
                if m_json:
                    llm_items = json.loads(m_json.group(0))
                    for item in llm_items:
                        idx = int(item.get("idx", -1))
                        if 0 <= idx < len(selected):
                            if item.get("title"):
                                selected[idx]["title"] = str(item["title"])[:80]
                            delta = float(item.get("score_delta", 0.0))
                            selected[idx]["score"] = round(max(1.0, min(99.5, selected[idx]["score"] + delta)), 1)
                            if item.get("reason"):
                                selected[idx]["reasons"].insert(0, str(item["reason"])[:60])
        except Exception:
            pass

    for i, m in enumerate(selected):
        if not m.get("title"):
            snippet = (m["text"][:48] + "...") if len(m["text"]) > 48 else (m["text"] or f"Момент #{i + 1}")
            m["title"] = snippet

    selected.sort(key=lambda x: x["score"], reverse=True)

    # Combined 10s heatmap for timeline visualization
    n_heat = max(1, int(math.ceil(duration / 10.0)))
    heatmap = []
    for i in range(n_heat):
        a_idx = min(i * 2, len(audio_buckets) - 1) if audio_buckets else 0
        a_val = audio_buckets[a_idx] if audio_buckets else 0.1
        c_val = chat_heatmap[i]["norm_intensity"] if i < len(chat_heatmap) else 0.0
        heatmap.append({"time": i * 10.0, "audio": a_val, "chat": c_val, "combined": round(min(1.0, a_val * 0.5 + c_val * 0.5), 3)})

    return {"moments": selected, "heatmap": heatmap}


def search_moments_by_query(
    transcript: dict[str, Any],
    query: str,
    duration: float = 0.0,
    max_results: int = 10,
) -> list[dict[str, Any]]:
    """Search moments in transcript by arbitrary Russian/English text query."""
    segments = transcript.get("segments") or []
    if not segments or not query.strip():
        return []
    if duration <= 0:
        duration = float(segments[-1]["end"])

    tokens = [tok.lower() for tok in re.findall(r"\w+", query) if len(tok) >= 2]
    if not tokens:
        tokens = [query.strip().lower()]

    hits: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        txt = str(seg.get("text", "")).lower()
        matches = sum(1 for tok in tokens if tok in txt)
        if matches > 0:
            s0 = max(0.0, float(seg["start"]) - 6.0)
            s1 = min(duration, float(seg["end"]) + 14.0)
            ctx = " ".join(s["text"] for s in segments[max(0, idx - 1) : min(len(segments), idx + 4)])
            hits.append(
                {
                    "start": round(s0, 2),
                    "end": round(s1, 2),
                    "score": round(min(99.0, 50.0 + (matches / len(tokens)) * 45.0), 1),
                    "title": seg["text"].strip()[:64],
                    "text": ctx[:400],
                    "reasons": [f"Совпадение по запросу: '{query}'"],
                }
            )
    # Deduplicate overlapping hits
    hits.sort(key=lambda x: x["score"], reverse=True)
    out: list[dict[str, Any]] = []
    for h in hits:
        if not any(not (h["end"] <= o["start"] or h["start"] >= o["end"]) for o in out):
            out.append(h)
        if len(out) >= max_results:
            break
    return out
