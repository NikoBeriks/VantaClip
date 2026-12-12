"""Multi-level moment analyzer: dialogue context, humor/sarcasm, emotion, unexpectedness,
viewer reactions, game events, completeness, retention, hook/outro, anti-noise filters,
human-readable explanations, and Russian/English semantic query search.
"""

from __future__ import annotations

import json
import math
import re
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np

from ..core.branding import load_profile
from ..core.jobs import check_cancelled
from .director import build_director_plan
from .moment_intelligence import (
    COMPONENT_LICENSES,
    TimelineEvent,
    UnifiedTimeline,
    analyze_candidate_multimodal_video,
    compute_exclamation_score,
    compute_preference_delta,
    compute_repetition_score,
    compute_rolling_audio_excitement,
    compute_wordless_laughter_energy,
    deduplicate_moments,
    detect_stream_webcam,
    extract_moment_features,
    refine_clip_boundaries,
    run_acoustic_event_detector,
    run_gemini_multimodal_rerank,
    run_pairwise_tournament,
    run_silero_vad_timeline,
    run_spectral_acoustic_heuristic,
    run_yamnet_onnx_detector,
)
from .providers import LLMConfig, UnifiedLLMClient

# --- Multi-level Russian + English lexical signals ---
HUMOR_RE = re.compile(
    r"\b(ахах\w*|хаха\w*|ржу|смешн\w*|прикол\w*|шутк\w*|угар\w*|мем\w*|анекдот\w*|лол|кек|пипец|капец|кринж\w*|рофл\w*|дурк\w*|клоун\w*|тролл\w*|посмея\w*)\b",
    re.IGNORECASE,
)
SARCASM_RE = re.compile(
    r"(ну конечно|гений|молодец какой|обожаю когда|как неожиданно|спасибо игра|спасибо габен|найс игра|очень интересно|да-да конечно|вот это поворот|прям мечта|ага щас|потрясающе|лучшая игра|типичн\w+)",
    re.IGNORECASE,
)
SURPRISE_EMOTION_RE = re.compile(
    r"\b(офигеть|охренеть|чё за|что за|нифига|не может быть|серьёзно|реально|какого|блин|чёрт|боже|вау|жесть|шок|легенда|невероятно|капец|ужас|страшно|испугал\w*|помогите|спасите|wtf|no way|insane|omg)\b",
    re.IGNORECASE,
)
UNEXPECTED_RE = re.compile(
    r"(внезапно|откуда|как он|что произошло|подожди|стой|стоп|погоди|эй|куда|ты видел|вы видели|не понял|в смысле|да ладно|как так|серьёзно\?|чё происходит|что случилось)",
    re.IGNORECASE,
)
HOOK_OPEN_RE = re.compile(
    r"(\?|!|смотри|слушай|короче|знаешь|представь|ребят|погоди|стоп|сейчас|почему|зачем|кстати|угадай|спорим|вопрос|смотрите)",
    re.IGNORECASE,
)
OUTRO_PAYOFF_RE = re.compile(
    r"(ахах|хаха|лол|жесть|капец|легенда|идеально|gg|готово|вот так|понял|угар|невероятно|спасибо|красава|всё|победа|умер|сдох|взорвал|\!|\?)",
    re.IGNORECASE,
)

# High-value game events vs routine/monotonous noise
MC_HIGH_EVENT_RE = re.compile(
    r"\b(крипер\w*|взорвал\w*|алмаз\w*|эндер\w*|дракон\w*|динамит|тнт|tnt|лава|упал в лаву|варден|warden|рейд|тотем\w*|умер|сдох|ловушк\w*|затролл\w*|прислуг\w*|портал|босс\w*|элитр\w*)\b",
    re.IGNORECASE,
)
MC_ROUTINE_BUILD_RE = re.compile(
    r"\b(ставлю блок|копаю|рублю дерево|добываю|крафчу|верстак|сундук|кирк\w*|лопат\w*|ступеньк\w*|забор\w*|крыш\w*|стен\w*|факел\w*|печк\w*)\b",
    re.IGNORECASE,
)
CS2_HIGH_EVENT_RE = re.compile(
    r"\b(клатч|clutch|эйс|ace|1v[2-5]|один в [дватричетырепять2-5]|ниндзя|дефьюз|defuse|прострел|ноускоп|noscope|флик|flick|камбэк|comeback|тимкилл|нож\w*|зарезал|слепой|в смок|через стену|фейл|слил)\b",
    re.IGNORECASE,
)
CS2_ROUTINE_KILL_RE = re.compile(
    r"\b(минус один|один есть|убил|дал инфу|иду мид|иду лонг|иду б|иду а|кидаю смок|флешку|эко раунд|закуп|дефолт)\b",
    re.IGNORECASE,
)

TEAMMATE_BANTER_RE = re.compile(
    r"\b(тиммейт\w*|брат\w*|чувак\w*|ребят\w*|пацан\w*|ты чего|ты чё|зачем ты|почему ты|ты куда|дай мне|кинь|помоги|смотри на него|он меня|вы чё|вы чего|скажи|ответь)\b",
    re.IGNORECASE,
)
FEAR_STARTLE_RE = re.compile(
    r"\b(испугал\w*|страшн\w*|крипер\w*|скример\w*|ужас\w*|ааа+|а-а+|мама|боже мой|сердце|чуть не|умру|умерла|умер|сдох|убей его|беги|бежим|сзади|осторожно)\b",
    re.IGNORECASE,
)

# Concept synonyms for arbitrary Russian/English query search
QUERY_SYNONYMS: dict[str, list[str]] = {
    "юмор": ["смеш", "ахах", "хаха", "прикол", "шутк", "угар", "лол", "кек", "мем", "рофл", "сарказм"],
    "смешной": ["смеш", "ахах", "хаха", "прикол", "шутк", "угар", "лол", "кек", "ржу"],
    "смешные": ["смеш", "ахах", "хаха", "прикол", "шутк", "угар", "лол", "кек", "ржу"],
    "сарказм": ["конечно", "гений", "молодец", "обожаю", "спасибо", "найс", "ирони"],
    "эмоции": ["офигеть", "жесть", "шок", "вау", "не может быть", "серьезн", "блин", "боже"],
    "испуг": ["испуг", "страшн", "скример", "а-а", "помоги", "крипер", "внезапн", "умру", "ужас"],
    "испугалась": ["испуг", "страшн", "крипер", "умру", "ужас", "внезапн", "боже"],
    "крипер": ["крипер", "взорв", "испуг", "страшн", "сзади", "зомби", "моб"],
    "тиммейты": ["тиммейт", "ты че", "ты чего", "зачем ты", "почему ты", "ребят", "брат", "помоги", "дай", "он меня"],
    "разговоры": ["почему", "зачем", "знаешь", "слушай", "представь", "вопрос", "сказал", "говор", "типа"],
    "клатч": ["клатч", "clutch", "1v", "эйс", "ace", "камбэк", "тащи", "дефьюз"],
    "фейл": ["фейл", "слил", "умер", "сдох", "взорвал", "упал", "проиграл", "капец"],
    "майнкрафт": ["майн", "крипер", "алмаз", "лава", "дом", "прислуг", "моб", "портал", "зомби"],
    "кс2": ["cs2", "кс", "авик", "awp", "дигл", "калаш", "клатч", "бомб", "раунд", "хэдшот"],
    "диалог": ["почему", "зачем", "угадал", "знаешь", "слушай", "представь", "вопрос"],
}


def _ru_stem(word: str) -> str:
    w = word.lower().replace("ё", "е")
    if len(w) <= 4:
        return w
    # Lightweight Russian suffix strip for query matching
    for suf in (
        "иями", "ями", "ами", "его", "ого", "ему", "ому", "ыми", "ими",
        "ая", "яя", "ое", "ее", "ые", "ие", "ой", "ей", "ий", "ый",
        "ом", "ем", "ам", "ям", "ах", "ях", "ов", "ев", "ть", "ся",
        "ет", "ит", "ут", "ют", "ал", "ил", "ул", "а", "я", "у", "ю", "ы", "и", "е", "о",
    ):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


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


def _snap_to_sentence_bounds(
    segments: list[dict[str, Any]],
    start: float,
    end: float,
    duration: float,
    min_clip_sec: float = 18.0,
    max_clip_sec: float = 110.0,
) -> tuple[float, float]:
    """Snap clip boundaries to natural speech pauses/sentences for clean hook & ending."""
    best_start = start
    best_end = end
    for seg in segments:
        s0, s1 = float(seg["start"]), float(seg["end"])
        if s1 > start - 2.0 and s0 <= start + 4.5:
            best_start = s0
            break
    for seg in reversed(segments):
        s0, s1 = float(seg["start"]), float(seg["end"])
        if s0 < end + 2.0 and s1 >= end - 5.5:
            best_end = s1
            break
    best_start = max(0.0, best_start - 0.35)
    best_end = min(duration, best_end + 0.55)
    if best_end - best_start < min_clip_sec and duration >= min_clip_sec:
        best_end = min(duration, best_start + min_clip_sec)
    if best_end - best_start > max_clip_sec:
        best_end = best_start + max_clip_sec
    return round(best_start, 2), round(best_end, 2)


def _build_explanation(
    breakdown: dict[str, float],
    active_game: str,
    penalties: list[str],
    reasons: list[str],
) -> str:
    """Synthesize a clear Russian explanation of why this clip was chosen."""
    strengths: list[str] = []
    if breakdown["humor_sarcasm"] >= 55:
        strengths.append("яркий юмор или сарказм в речи")
    if breakdown["emotion_reaction"] >= 55:
        strengths.append("живая эмоциональная реакция")
    if breakdown["unexpectedness"] >= 50:
        strengths.append("неожиданный поворот ситуации")
    if breakdown["dialogue_context"] >= 55:
        strengths.append("содержательный и динамичный диалог")
    if breakdown["viewer_reaction"] >= 45:
        strengths.append("активный отклик зрителей в чате")
    if breakdown["game_events"] >= 50:
        g_label = "CS2" if active_game == "cs2" else ("Minecraft" if active_game == "minecraft" else "игре")
        strengths.append(f"значимое событие в {g_label}")
    if breakdown["hook_and_outro"] >= 60:
        strengths.append("цепляющее начало и завершённая концовка")
    if breakdown["retention_potential"] >= 65:
        strengths.append("высокий темп речи и потенциал удержания")

    if not strengths:
        strengths = [r.lower() for r in reasons[:2]] or ["связный выразительный фрагмент"]

    text = "Выбран за: " + ", ".join(strengths[:4]) + "."
    if penalties:
        text += " Учтён фильтр шума: " + "; ".join(penalties) + "."
    return text


def _build_individual_edit_plan(moment: dict[str, Any], has_webcam: bool = False) -> dict[str, Any]:
    """Generate a tailored per-clip AI Director 2.0 plan based on moment semantics, game, profile, and framing."""
    profile = load_profile()
    return build_director_plan(moment, profile=profile, has_webcam=has_webcam, mode="auto")


def analyze_moments(
    transcript: dict[str, Any],
    wav_path: Path,
    chat_heatmap: list[dict[str, Any]],
    game_hint: str = "auto",
    chapters: list[dict[str, Any]] | None = None,
    llm_cfg: LLMConfig | None = None,
    top_k: int = 12,
    min_clip_sec: float = 18.0,
    max_clip_sec: float = 95.0,
    video_path: Path | None = None,
    auto_count: bool = False,
    preference_weights: dict[str, float] | None = None,
    free_only: bool = True,
    engine_mode: str = "v3",  # legacy_9factor | v1_spectral | v2 | v3 (Moment Intelligence V3 + AI Director 2.0)
    event_sink: list | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """VANTA Moment Intelligence v2 — 10-Stage Unified Multimodal Highlight Pipeline:
    1) Speech (Faster Whisper) + Silero VAD ONNX + Rolling-Median MAD Audio Baseline
    2) Real YAMNet ONNX 521-class Acoustic Events (with honest spectral_heuristic fallback)
    3) Multimodal timeline fusion + stream-level no-webcam verification
    4) Candidate discovery with Russian/English comedy cues (repetition, exclamations, wordless laughter)
    5) Before/After context extraction + OpenCV/PySceneDetect/RapidOCR(static-filtered)/MediaPipe Tasks
    6) Deep Free Multimodal LLM evaluation (Setup/Punchline/Reaction + boundary hints + cache)
    7) Pairwise Tournament comparison among top finalists (A/B bias cancellation)
    8) Time + semantic duplicate elimination & Silero VAD + Scene boundary refinement
    9) Streamer Like/Dislike preference personalization & Auto Clip Count
    10) Individual per-clip Edit Plan generation
    """
    segments = transcript.get("segments") or []
    duration = float(transcript.get("duration") or 0.0)
    if duration <= 0 and segments:
        duration = float(segments[-1]["end"])
    if duration <= 0:
        return {"moments": [], "heatmap": [], "stages": [], "timeline_summary": {}, "components": COMPONENT_LICENSES}

    use_multimodal = engine_mode != "legacy_9factor"
    use_v2_upgrades = engine_mode == "v2"

    # Build Unified Multimodal Timeline
    timeline = UnifiedTimeline(duration)
    for seg in segments:
        timeline.add(TimelineEvent(float(seg["start"]), float(seg["end"]), "speech", "utterance", 0.9))

    # Stage 1b: Silero VAD ONNX (fast CPU ONNX, <40 MB RAM)
    check_cancelled(cancel_event)
    vad_events, vad_used = run_silero_vad_timeline(wav_path) if use_multimodal else ([], False)
    timeline.extend(vad_events)

    # Stage 1c: Rolling-Median + MAD Audio Excitement Curve (1s resolution, MIT auto-video-editor)
    check_cancelled(cancel_event)
    norm_rms_1s, excitement_1s = compute_rolling_audio_excitement(wav_path, hop_sec=1.0) if use_v2_upgrades else (np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32))

    # Stage 2: Acoustic Event Detection — Real YAMNet ONNX vs Honest Spectral Heuristic
    check_cancelled(cancel_event)
    acoustic_backend = "disabled"
    acoustic_events: list[TimelineEvent] = []
    if use_multimodal:
        if use_v2_upgrades:
            acoustic_events, yam_ok = run_yamnet_onnx_detector(wav_path, hop_sec=1.0)
            if yam_ok:
                acoustic_backend = "yamnet_onnx"
            else:
                acoustic_events = run_spectral_acoustic_heuristic(wav_path, hop_sec=1.0)
                acoustic_backend = "spectral_heuristic"
        else:
            acoustic_events = run_spectral_acoustic_heuristic(wav_path, hop_sec=1.0)
            acoustic_backend = "spectral_heuristic"
    timeline.extend(acoustic_events)

    # Stream-level webcam verification (prevents false positives & wasted CPU on no-webcam streams)
    check_cancelled(cancel_event)
    webcam_info = {"has_webcam": True, "corner": None, "hits": 0, "samples": 0}
    if use_v2_upgrades and video_path and Path(video_path).exists():
        webcam_info = detect_stream_webcam(Path(video_path), duration)

    # Add chat events onto unified timeline & detect small-stream sparse chat
    total_chat_msgs = sum(int(c.get("count", 0)) for c in (chat_heatmap or []))
    chat_sparse = total_chat_msgs < 15
    for c in (chat_heatmap or []):
        if float(c.get("norm_intensity", 0.0)) >= 0.35:
            timeline.add(TimelineEvent(float(c["start"]), float(c["end"]), "chat", "chat_spike", float(c["norm_intensity"])))

    audio_buckets = compute_audio_energy_buckets(wav_path, bucket_sec=5.0)
    window_sec = 34.0
    step_sec = 10.0

    # Pre-index segments by time for O(N) fast scanning on 1.5h+ VODs
    seg_starts = [float(s["start"]) for s in segments]
    n_segs = len(segments)
    left_ptr = 0

    candidates: list[dict[str, Any]] = []
    t = 0.0
    while t < max(1.0, duration - 10.0):
        check_cancelled(cancel_event)
        w_end = min(duration, t + window_sec)
        while left_ptr < n_segs and float(segments[left_ptr]["end"]) <= t:
            left_ptr += 1
        win_segs: list[dict[str, Any]] = []
        p = left_ptr
        while p < n_segs and seg_starts[p] < w_end:
            win_segs.append(segments[p])
            p += 1

        text = " ".join(str(s.get("text", "")).strip() for s in win_segs).strip()
        words_list = re.findall(r"\w+", text.lower())
        word_count = len(words_list)
        unique_ratio = len(set(words_list)) / max(word_count, 1)

        # Active game from chapters or hint
        active_game = game_hint
        mid_t = (t + w_end) / 2.0
        if chapters:
            for ch in chapters:
                if float(ch.get("start_time", 0)) <= mid_t <= float(ch.get("end_time", 0)):
                    ct = str(ch.get("title", "")).lower()
                    if "counter-strike" in ct or "cs2" in ct:
                        active_game = "cs2"
                    elif "minecraft" in ct:
                        active_game = "minecraft"

        # Lexical & conversational discourse counts
        humor_hits = len(HUMOR_RE.findall(text))
        sarcasm_hits = len(SARCASM_RE.findall(text))
        emotion_hits = len(SURPRISE_EMOTION_RE.findall(text))
        unexpected_hits = len(UNEXPECTED_RE.findall(text))
        banter_hits = len(TEAMMATE_BANTER_RE.findall(text))
        fear_hits = len(FEAR_STARTLE_RE.findall(text))
        mc_high = len(MC_HIGH_EVENT_RE.findall(text))
        mc_routine = len(MC_ROUTINE_BUILD_RE.findall(text))
        cs_high = len(CS2_HIGH_EVENT_RE.findall(text))
        cs_routine = len(CS2_ROUTINE_KILL_RE.findall(text))

        # Conversational turn shifts (rapid speaker/thought turns with short gaps)
        turn_shifts = 0
        for si in range(1, len(win_segs)):
            gap = float(win_segs[si]["start"]) - float(win_segs[si - 1]["end"])
            if 0.15 <= gap <= 2.2:
                turn_shifts += 1

        # Audio dynamics (variance + contrast between first half and second half)
        b0 = int(t // 5.0)
        b1 = max(b0 + 1, int(math.ceil(w_end / 5.0)))
        win_audio = audio_buckets[b0:b1] if audio_buckets else [0.2]
        audio_peak = max(win_audio) if win_audio else 0.2
        audio_dyn = float(np.std(win_audio)) if len(win_audio) > 1 else 0.05
        half = max(1, len(win_audio) // 2)
        energy_jump = abs(float(np.mean(win_audio[half:])) - float(np.mean(win_audio[:half]))) if len(win_audio) >= 2 else 0.0

        # Chat signals
        win_chat = [c for c in chat_heatmap if float(c["end"]) > t and float(c["start"]) < w_end]
        chat_intensity = max((float(c["norm_intensity"]) for c in win_chat), default=0.0)
        chat_laughs = sum(int(c.get("laughs", 0)) for c in win_chat)
        chat_hypes = sum(int(c.get("hypes", 0)) for c in win_chat)

        # Speech timing & hook/outro quality
        speech_dur = sum(max(0.0, min(w_end, float(s["end"])) - max(t, float(s["start"]))) for s in win_segs)
        speech_ratio = speech_dur / max(w_end - t, 1.0)
        wps = word_count / max(w_end - t, 1.0)

        first_text = " ".join(str(s.get("text", "")) for s in win_segs[:2])
        last_text = " ".join(str(s.get("text", "")) for s in win_segs[-2:])
        has_hook = bool(HOOK_OPEN_RE.search(first_text)) or ("?" in first_text) or ("!" in first_text)
        has_outro = bool(OUTRO_PAYOFF_RE.search(last_text)) or last_text.strip().endswith((".", "!", "?"))

        # --- 9 Dimension Sub-Scores (0..100 each) ---
        q_marks = text.count("?")
        excl_marks = text.count("!")
        dialogue_context = min(
            100.0,
            (min(word_count, 75) / 75.0) * 40.0
            + unique_ratio * 26.0
            + min(20.0, (q_marks + excl_marks) * 5.5 + min(turn_shifts, 5) * 2.5)
            + min(18.0, banter_hits * 7.0),
        )
        humor_sarcasm = min(
            100.0,
            humor_hits * 24.0 + sarcasm_hits * 28.0 + min(30.0, chat_laughs * 12.0) + (10.0 if banter_hits >= 2 and (q_marks + excl_marks) >= 2 else 0.0),
        )
        emotion_reaction = min(
            100.0,
            emotion_hits * 20.0 + fear_hits * 22.0 + min(30.0, audio_dyn * 110.0) + min(25.0, chat_hypes * 10.0),
        )
        unexpectedness = min(
            100.0,
            unexpected_hits * 22.0 + min(35.0, energy_jump * 120.0) + (15.0 if sarcasm_hits > 0 and emotion_hits > 0 else 0.0),
        )
        viewer_reaction = min(100.0, chat_intensity * 85.0 + min(25.0, (chat_laughs + chat_hypes) * 8.0))

        if active_game == "cs2":
            game_events = min(100.0, cs_high * 32.0 + (cs_routine * 6.0 if (emotion_hits + humor_hits + chat_hypes) > 0 else 0.0))
        elif active_game == "minecraft":
            game_events = min(100.0, mc_high * 30.0 + (mc_routine * 4.0 if (humor_hits + unexpected_hits) > 0 else 0.0))
        else:
            game_events = min(100.0, (cs_high + mc_high) * 26.0)

        completeness = 0.0
        if word_count >= 18 and len(win_segs) >= 3:
            completeness += 45.0
        elif word_count >= 10:
            completeness += 25.0
        if text.endswith((".", "!", "?")):
            completeness += 30.0
        if speech_ratio >= 0.45:
            completeness += 25.0
        completeness = min(100.0, completeness)

        # Sweet-spot pacing for short-form retention: 1.4 .. 4.0 words/sec
        pacing_score = 100.0 if 1.4 <= wps <= 4.0 else (65.0 if 0.8 <= wps < 1.4 else (50.0 if wps > 4.0 else 20.0))
        retention_potential = min(100.0, pacing_score * 0.55 + speech_ratio * 45.0)

        hook_and_outro = (52.0 if has_hook else 20.0) + (48.0 if has_outro else 18.0)

        # Unified timeline acoustic, VAD, rolling-MAD & comedy cues inside this window
        win_acoustic = timeline.query(t, w_end, "audio_event")
        win_vad = timeline.query(t, w_end, "vad")
        laugh_ev = sum(1 for e in win_acoustic if e.label == "laughter_burst")
        scream_ev = sum(1 for e in win_acoustic if e.label in ("scream_startle", "dramatic_spike"))
        action_audio_ev = sum(1 for e in win_acoustic if e.label in ("explosion_impact", "rapid_gunfire"))
        cheer_ev = sum(1 for e in win_acoustic if e.label == "cheering_hype")
        audio_events_score = min(100.0, laugh_ev * 34.0 + scream_ev * 32.0 + action_audio_ev * 28.0 + cheer_ev * 26.0)

        # V2 upgrades: streamclip-ai comedy cues + auto-video-editor rolling-MAD audio excitement
        rep_score = compute_repetition_score(text) if use_v2_upgrades else 0.0
        excl_score = compute_exclamation_score(win_segs) if use_v2_upgrades else 0.0
        wordless_laugh = compute_wordless_laughter_energy(norm_rms_1s, win_segs, t, w_end) if use_v2_upgrades else 0.0
        rolling_exc = 0.0
        if use_v2_upgrades and excitement_1s.size > 0:
            ei0, ei1 = max(0, int(t)), min(len(excitement_1s), int(math.ceil(w_end)))
            if ei1 > ei0:
                rolling_exc = float(np.max(excitement_1s[ei0:ei1]))

        # Boost humor/emotion from real acoustic events & comedy cues (works even without keywords!)
        if laugh_ev > 0:
            humor_sarcasm = min(100.0, humor_sarcasm + laugh_ev * 22.0)
        if use_v2_upgrades:
            humor_sarcasm = min(100.0, humor_sarcasm + rep_score * 22.0 + excl_score * 16.0 + wordless_laugh * 24.0)
            emotion_reaction = min(100.0, emotion_reaction + rolling_exc * 22.0 + excl_score * 12.0)
        if scream_ev > 0:
            emotion_reaction = min(100.0, emotion_reaction + scream_ev * 22.0)
        if action_audio_ev > 0:
            game_events = min(100.0, game_events + action_audio_ev * 18.0)

        # Adaptive weights: when chat is empty/sparse on small streams, redistribute chat weight to multimodal signals
        if chat_sparse:
            weighted = (
                dialogue_context * 0.17
                + humor_sarcasm * 0.19
                + emotion_reaction * 0.16
                + unexpectedness * 0.13
                + audio_events_score * 0.12
                + game_events * 0.09
                + completeness * 0.06
                + retention_potential * 0.04
                + hook_and_outro * 0.04
            )
        else:
            weighted = (
                dialogue_context * 0.15
                + humor_sarcasm * 0.16
                + emotion_reaction * 0.13
                + unexpectedness * 0.11
                + viewer_reaction * 0.09
                + audio_events_score * 0.11
                + game_events * 0.09
                + completeness * 0.06
                + retention_potential * 0.05
                + hook_and_outro * 0.05
            )

        # --- Negative Anti-Noise Filters ---
        penalties: list[str] = []
        # 1. Raw volume spike without meaningful speech/context
        if word_count < 10 and audio_peak > 0.65:
            weighted -= 28.0
            penalties.append("всплеск громкости без содержательной речи")
        elif word_count < 8:
            weighted -= 22.0
            penalties.append("слишком мало речи")

        # 2. Routine CS2 kill without clutch/emotion/humor/chat
        if active_game == "cs2" and cs_routine > 0 and cs_high == 0 and humor_hits == 0 and sarcasm_hits == 0 and emotion_hits == 0 and chat_intensity < 0.35:
            weighted -= 18.0
            penalties.append("обычный игровой момент CS2 без реакции")

        # 3. Monotonous Minecraft building without twist/humor/emotion
        if active_game == "minecraft" and mc_routine >= 2 and mc_high == 0 and humor_hits == 0 and sarcasm_hits == 0 and unexpected_hits == 0 and audio_dyn < 0.15:
            weighted -= 20.0
            penalties.append("монотонное строительство Minecraft")

        # 4. Low lexical diversity (repetitive filler words)
        if word_count >= 12 and unique_ratio < 0.42:
            weighted -= 12.0
            penalties.append("повторяющийся однообразный текст")

        score = round(min(99.0, max(5.0, weighted)), 1)

        reasons: list[str] = []
        if humor_hits > 0:
            reasons.append("Юмор")
        if sarcasm_hits > 0:
            reasons.append("Сарказм / ирония")
        if emotion_hits > 0:
            reasons.append("Эмоциональная реакция")
        if unexpected_hits > 0:
            reasons.append("Неожиданная ситуация")
        if dialogue_context >= 60:
            reasons.append("Живой диалог")
        if mc_high > 0 and active_game in ("minecraft", "auto"):
            reasons.append("Событие Minecraft")
        if cs_high > 0 and active_game in ("cs2", "auto"):
            reasons.append("Хайлайт CS2")
        if chat_intensity >= 0.40 or chat_laughs >= 2:
            reasons.append("Реакция зрителей")
        if has_hook and has_outro:
            reasons.append("Сильный хук и концовка")
        if not reasons and word_count >= 12:
            reasons.append("Связный диалог")

        breakdown = {
            "dialogue_context": round(dialogue_context, 1),
            "humor_sarcasm": round(humor_sarcasm, 1),
            "emotion_reaction": round(emotion_reaction, 1),
            "unexpectedness": round(unexpectedness, 1),
            "viewer_reaction": round(viewer_reaction, 1),
            "game_events": round(game_events, 1),
            "completeness": round(completeness, 1),
            "retention_potential": round(retention_potential, 1),
            "hook_and_outro": round(hook_and_outro, 1),
        }

        if score >= 20.0 and word_count >= 8:
            candidates.append(
                {
                    "start": t,
                    "end": w_end,
                    "score": score,
                    "game": active_game,
                    "text": text[:650],
                    "reasons": reasons[:5],
                    "score_breakdown": breakdown,
                    "modality_scores": {
                        "audio_events": round(audio_events_score, 1),
                        "vad_islands": len(win_vad),
                        "visual": 0.0,
                        "ocr": 0.0,
                        "face": 0.0,
                    },
                    "timeline_events": [e.to_dict() for e in win_acoustic[:6]],
                    "explanation": _build_explanation(breakdown, active_game, penalties, reasons),
                    "audio_peak": round(audio_peak, 3),
                    "chat_intensity": round(chat_intensity, 3),
                }
            )
        t += step_sec

    # Stage 3 & 6: Non-maximum suppression with sentence-boundary completeness snapping
    candidates.sort(key=lambda x: x["score"], reverse=True)
    pool_limit = max(top_k, 16)
    selected: list[dict[str, Any]] = []
    for cand in candidates:
        s0, s1 = _snap_to_sentence_bounds(segments, cand["start"], cand["end"], duration, min_clip_sec, max_clip_sec)
        overlaps = any(not (s1 <= sel["start"] + 4.0 or s0 >= sel["end"] - 4.0) for sel in selected)
        if not overlaps:
            cand["start"] = s0
            cand["end"] = s1
            snapped_segs = [s for s in segments if float(s["end"]) > s0 and float(s["start"]) < s1]
            if snapped_segs:
                cand["text"] = " ".join(str(s.get("text", "")).strip() for s in snapped_segs).strip()[:650]
            # Stage 4a: Context BEFORE (-15s) and AFTER (+10s) for setup/payoff comprehension
            pre_segs = [s for s in segments if float(s["end"]) > max(0.0, s0 - 15.0) and float(s["start"]) < s0]
            post_segs = [s for s in segments if float(s["end"]) > s1 and float(s["start"]) < min(duration, s1 + 10.0)]
            cand["context_before"] = " ".join(str(s.get("text", "")).strip() for s in pre_segs).strip()[:220]
            cand["context_after"] = " ".join(str(s.get("text", "")).strip() for s in post_segs).strip()[:220]
            selected.append(cand)
        if len(selected) >= pool_limit:
            break

    acoustic_label = "YAMNet ONNX (AudioSet 521)" if acoustic_backend == "yamnet_onnx" else ("Спектральный эвристический детектор (fallback)" if acoustic_backend == "spectral_heuristic" else "Отключён (legacy)")
    stages_log: list[dict[str, Any]] = [
        {"stage": 1, "name": "Faster Whisper + Silero VAD ONNX + Rolling-MAD", "status": "done", "detail": f"{len(segments)} сегментов речи · {len(vad_events)} островов VAD ({'ONNX' if vad_used else 'legacy'})"},
        {"stage": 2, "name": f"Акустические события ({acoustic_label})", "status": "done", "detail": f"Обнаружено {len(acoustic_events)} событий · бэкенд: {acoustic_backend}"},
        {"stage": 3, "name": "Единая шкала, комедийные паттерны и отбор кандидатов", "status": "done", "detail": f"Отобрано {len(selected)} кандидатов · веб-камера: {'да' if webcam_info['has_webcam'] else 'нет (игровой HUD)'} · чат: {'малоактивный (0%)' if chat_sparse else f'{total_chat_msgs} сообщ.'}"},
    ]

    # Stage 4: Targeted OpenCV + PySceneDetect + PaddleOCR (RapidOCR) + MediaPipe Tasks Face Scan
    frames_checked = 0
    ocr_total = 0
    scenes_total = 0
    if use_multimodal and video_path and Path(video_path).exists() and selected:
        for m in selected[: min(10, len(selected))]:
            mm = analyze_candidate_multimodal_video(
                Path(video_path),
                float(m["start"]),
                float(m["end"]),
                enable_ocr=True,
                enable_scenes=True,
                enable_face=bool(webcam_info["has_webcam"]),
                game_hint=str(m.get("game") or game_hint),
            )
            if mm.get("ok"):
                frames_checked += 1
                ocr_total += len(mm.get("ocr_hits") or [])
                scenes_total += len(mm.get("scene_cuts") or [])
                timeline.extend(mm.get("events") or [])
                m["visual"] = {
                    "avg_brightness": mm["avg_brightness"],
                    "avg_motion": mm["avg_motion"],
                    "flash_detected": mm["flash_detected"],
                    "face_detected": mm["face_detected"] and bool(webcam_info["has_webcam"]),
                    "face_corner": mm["face_corner"] or webcam_info.get("corner"),
                    "face_reaction_delta": mm["face_reaction_delta"],
                    "ocr_hits": mm["ocr_hits"],
                    "hud_visual_hits": mm.get("hud_visual_hits") or [],
                    "scene_cuts": mm["scene_cuts"],
                }
                m["modality_scores"]["visual"] = mm["visual_score"]
                m["modality_scores"]["ocr"] = mm["ocr_score"]
                m["modality_scores"]["face"] = mm["face_score"] if webcam_info["has_webcam"] else 0.0
                m["timeline_events"] = (m.get("timeline_events") or []) + [e.to_dict() for e in (mm.get("events") or [])[:8]]
                m["_keyframes_b64"] = mm.get("keyframes_b64") or []

                # Fuse multimodal visual + OCR + MediaPipe face reaction (do not penalize no-webcam streams!)
                face_w = 0.06 if webcam_info["has_webcam"] else 0.0
                vis_w = 0.10 if not webcam_info["has_webcam"] else 0.08
                mm_boost = (mm["visual_score"] * vis_w) + (mm["ocr_score"] * 0.14) + (mm["face_score"] * face_w)
                if mm["avg_brightness"] < 14.0:
                    mm_boost -= 10.0
                m["score"] = round(max(5.0, min(99.0, m["score"] + mm_boost)), 1)
                if mm["ocr_hits"]:
                    m["reasons"] = list(dict.fromkeys((m.get("reasons") or []) + [f"HUD OCR: {mm['ocr_hits'][0]['label']}"]))[:6]
                if webcam_info["has_webcam"] and mm["face_reaction_delta"] >= 0.045:
                    m["reasons"] = list(dict.fromkeys((m.get("reasons") or []) + ["Реакция лица (MediaPipe)"]))[:6]

                # Stage 5: Intelligent boundary refinement using Silero VAD + PySceneDetect
                r0, r1 = refine_clip_boundaries(
                    float(m["start"]),
                    float(m["end"]),
                    duration,
                    vad_events,
                    mm.get("scene_cuts") or [],
                    min_clip_sec=min_clip_sec,
                    max_clip_sec=max_clip_sec,
                )
                m["start"], m["end"] = r0, r1

    stages_log.append(
        {
            "stage": 4,
            "name": "OpenCV + PySceneDetect + RapidOCR (HUD) + MediaPipe Tasks",
            "status": "done" if frames_checked > 0 else "skipped",
            "detail": f"Кандидатов: {frames_checked} · HUD OCR событий: {ocr_total} · Сцен: {scenes_total}" if frames_checked else "Видеофайл не передан или legacy-режим",
        }
    )

    # Stage 5 & 6: Deep Free Multimodal LLM Evaluation + Pairwise Tournament Comparison
    llm_res = run_gemini_multimodal_rerank(selected, llm_cfg, free_only=free_only, duration=duration) if use_multimodal else {"used": False, "quota_exhausted": False, "notice": "", "evaluated_count": 0}
    llm_used = bool(llm_res.get("used"))
    quota_exhausted = bool(llm_res.get("quota_exhausted"))
    quota_notice = str(llm_res.get("notice") or "")

    tournament_res = {"used": False, "matchups": 0, "quota_exhausted": False}
    if llm_used and not quota_exhausted and use_v2_upgrades:
        selected.sort(key=lambda x: x["score"], reverse=True)
        tournament_res = run_pairwise_tournament(selected, llm_cfg, free_only=free_only)
        if tournament_res.get("quota_exhausted"):
            quota_exhausted = True
            quota_notice = "Квота исчерпана на этапе парного турнира — результаты предварительной оценки сохранены."

    stages_log.append(
        {
            "stage": 5,
            "name": "Глубокий ИИ-анализ и парное сравнение (Free Only)",
            "status": "quota_exhausted" if quota_exhausted else ("done" if llm_used else "local_free_mode"),
            "detail": (
                quota_notice
                if quota_exhausted
                else (
                    f"{llm_cfg.provider}/{llm_cfg.model}: оценено {llm_res.get('evaluated_count', 0)}, парных сравнений {tournament_res.get('matchups', 0)}"
                    if (llm_used and llm_cfg)
                    else "Локальный Free-режим (мультимодальное слияние без облачных запросов)"
                )
            ),
        }
    )

    # Stage 7: Streamer Preference Learning (Like/Dislike personalization)
    pref_applied = False
    for m in selected:
        m["features"] = extract_moment_features(m)
        p_delta = compute_preference_delta(m, preference_weights)
        m["preference_delta"] = p_delta
        if abs(p_delta) > 0.01:
            pref_applied = True
            m["score"] = round(max(5.0, min(99.5, m["score"] + p_delta)), 1)
        m.pop("_keyframes_b64", None)

    # Stage 8: Titles, Re-ranking, Duplicate Elimination (time + text), Auto Clip Count & Individual Edit Plans
    for i, m in enumerate(selected):
        if not m.get("title"):
            sents = [s.strip() for s in re.split(r"[.!?]+", m["text"]) if len(s.strip()) >= 8]
            base_title = sents[0] if sents else m["text"]
            m["title"] = (base_title[:54] + "...") if len(base_title) > 54 else (base_title or f"Момент #{i + 1}")

    selected.sort(key=lambda x: x["score"], reverse=True)
    selected = deduplicate_moments(selected, max_count=max(top_k, 16))
    if auto_count:
        quality_floor = max(36.0, (selected[0]["score"] * 0.62) if selected else 36.0)
        strong = [m for m in selected if m["score"] >= quality_floor]
        if len(strong) < 2 and selected:
            strong = selected[: min(3, len(selected))]
        selected = strong[:top_k]
    else:
        selected = selected[:top_k]

    for m in selected:
        has_cam = bool((m.get("visual") or {}).get("face_detected", False))
        m["edit_plan"] = _build_individual_edit_plan(m, has_webcam=has_cam)

    stages_log.extend(
        [
            {"stage": 6, "name": "Умные границы (VAD + Сцены + Речь)", "status": "done", "detail": "Границы выровнены без обрыва фраз и реакций"},
            {"stage": 7, "name": "Персонализация и дедупликация", "status": "done", "detail": f"Предпочтения стримера: {'применены' if pref_applied else 'ожидают оценок 👍/👎'} · Итог: {len(selected)} клипов"},
            {"stage": 8, "name": "Индивидуальный план монтажа", "status": "done", "detail": f"Сформировано {len(selected)} персональных планов"},
        ]
    )

    # Combined 10s heatmap for timeline visualization
    n_heat = max(1, int(math.ceil(duration / 10.0)))
    heatmap = []
    for i in range(n_heat):
        a_idx = min(i * 2, len(audio_buckets) - 1) if audio_buckets else 0
        a_val = audio_buckets[a_idx] if audio_buckets else 0.1
        c_val = chat_heatmap[i]["norm_intensity"] if i < len(chat_heatmap) else 0.0
        heatmap.append(
            {
                "time": i * 10.0,
                "audio": a_val,
                "chat": c_val,
                "combined": round(min(1.0, a_val * 0.85 if chat_sparse else (a_val * 0.45 + c_val * 0.55)), 3),
            }
        )

    if event_sink is not None:
        event_sink.extend(e.to_dict() for e in timeline.events if e.modality != "speech")
    return {
        "moments": selected,
        "heatmap": heatmap,
        "stages": stages_log,
        "llm_used": llm_used,
        "llm_provider": llm_cfg.provider if (llm_used and llm_cfg) else None,
        "llm_model": llm_cfg.model if (llm_used and llm_cfg) else None,
        "tournament_matchups": int(tournament_res.get("matchups", 0)),
        "quota_exhausted": quota_exhausted,
        "quota_notice": quota_notice,
        "acoustic_backend": acoustic_backend,
        "webcam_info": webcam_info,
        "has_webcam": bool(webcam_info["has_webcam"]),
        "chat_sparse": chat_sparse,
        "engine_version": engine_mode,
        "director_version": "2.0",
        "timeline_summary": timeline.summary_counts(),
        "components": COMPONENT_LICENSES,
    }


def search_moments_by_query(
    transcript: dict[str, Any],
    query: str,
    duration: float = 0.0,
    max_results: int = 12,
    llm_cfg: LLMConfig | None = None,
) -> list[dict[str, Any]]:
    """Search moments in transcript by arbitrary Russian/English query using stemming, synonyms, and context."""
    segments = transcript.get("segments") or []
    if not segments or not query.strip():
        return []
    if duration <= 0:
        duration = float(segments[-1]["end"])

    raw_tokens = [tok.lower().replace("ё", "е") for tok in re.findall(r"\w+", query) if len(tok) >= 2]
    if not raw_tokens:
        raw_tokens = [query.strip().lower().replace("ё", "е")]

    # Expand with stems and concept synonyms
    exact_stems = [_ru_stem(tok) for tok in raw_tokens]
    expanded_terms: set[str] = set()
    for tok in raw_tokens:
        for k, syns in QUERY_SYNONYMS.items():
            if tok in k or k in tok or _ru_stem(tok) == _ru_stem(k):
                expanded_terms.update(syns)

    hits: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        ctx_segs = segments[max(0, idx - 1) : min(len(segments), idx + 4)]
        ctx_text = " ".join(str(s.get("text", "")).strip() for s in ctx_segs).strip()
        txt_norm = str(seg.get("text", "")).lower().replace("ё", "е")
        ctx_norm = ctx_text.lower().replace("ё", "е")

        exact_hits = sum(1 for st in exact_stems if st in txt_norm)
        ctx_hits = sum(1 for st in exact_stems if st in ctx_norm)
        syn_hits = sum(1 for syn in expanded_terms if syn in txt_norm)

        total_signal = exact_hits * 2.5 + ctx_hits * 1.0 + min(syn_hits, 3) * 1.2
        if total_signal > 0:
            s0, s1 = _snap_to_sentence_bounds(
                segments,
                max(0.0, float(seg["start"]) - 5.0),
                min(duration, float(seg["end"]) + 15.0),
                duration,
                min_clip_sec=14.0,
                max_clip_sec=45.0,
            )
            score = round(min(98.0, 42.0 + total_signal * 12.0), 1)
            matched_desc = "точное совпадение" if exact_hits > 0 else "смысловое совпадение"
            hits.append(
                {
                    "start": s0,
                    "end": s1,
                    "score": score,
                    "title": seg["text"].strip()[:64],
                    "text": ctx_text[:450],
                    "reasons": [f"Запрос: «{query}» ({matched_desc})"],
                    "explanation": f"Фрагмент найден по запросу «{query}» ({matched_desc} в контексте диалога).",
                }
            )

    hits.sort(key=lambda x: x["score"], reverse=True)
    out: list[dict[str, Any]] = []
    for h in hits:
        if not any(not (h["end"] <= o["start"] + 3.0 or h["start"] >= o["end"] - 3.0) for o in out):
            out.append(h)
        if len(out) >= max_results:
            break
    return out
