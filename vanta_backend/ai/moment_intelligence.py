"""VANTA Moment Intelligence — Multimodal Highlight Discovery & Ranking Engine.

Combines free, permissively licensed specialized models on a single Unified Multimodal Timeline:
  - Faster Whisper (MIT)            : Speech & word-level timestamps
  - Silero VAD ONNX (MIT)           : Exact speech islands & dramatic pauses
  - YAMNet ONNX (Apache-2.0)        : Real 521-class AudioSet neural acoustic detector (with honest spectral_heuristic fallback)
  - Rolling-Median + MAD Audio (MIT): Game-volume-invariant audio excitement baseline (adapted from auto-video-editor)
  - Comedy & Banter Cues (MIT)      : Russian/English repetition, punchy exclamations & post-speech wordless laughter (adapted from streamclip-ai)
  - OpenCV (Apache-2.0)             : Motion dynamics, flash/jumpscare, Minecraft death tint & CS2 killfeed HSV cues
  - PaddleOCR via RapidOCR (Apache) : Game HUD / killfeed / death / victory OCR with static overlay filtering
  - PySceneDetect (BSD-3-Clause)    : Scene cuts & round/menu boundary anchoring
  - MediaPipe Tasks (Apache-2.0)    : BlazeFace webcam detector with stream-level no-webcam verification
  - Free Multimodal LLM (Optional)  : Setup/Punchline/Reaction + Pairwise Tournament (Gemini Free / OpenRouter :free / Local)

Designed for GTX 1660 SUPER 6 GB VRAM & 16 GB RAM (sequential CPU/ONNX execution, low memory,
adaptive weights for small streams with empty chat, and Like/Dislike preference learning).
"""

from __future__ import annotations

import base64
import csv
import itertools
import json
import math
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..config import CACHE_DIR
from .providers import LLMConfig, QuotaExhaustedError, UnifiedLLMClient

MODELS_DIR = CACHE_DIR / "models"
YAMNET_ONNX_PATH = MODELS_DIR / "yamnet_wave15600.onnx"
YAMNET_CLASS_MAP_PATH = MODELS_DIR / "yamnet_class_map.csv"
BLAZEFACE_TFLITE_PATH = MODELS_DIR / "blaze_face_short_range.tflite"

# --- Component compatibility & license registry ---
COMPONENT_LICENSES: list[dict[str, str]] = [
    {"component": "Faster Whisper", "package": "faster-whisper", "license": "MIT", "role": "Speech recognition (CUDA/CPU)"},
    {"component": "Silero VAD", "package": "faster_whisper.vad (ONNX)", "license": "MIT", "role": "Voice activity & pause detection"},
    {"component": "YAMNet ONNX (AudioSet 521)", "package": "onnxruntime + bragigmbh/yamnet-onnx", "license": "Apache-2.0", "role": "Neural acoustic events: laughter, screaming, gasp, explosion, gunfire"},
    {"component": "Spectral Heuristic (Fallback)", "package": "scipy + numpy", "license": "BSD-3-Clause", "role": "Fallback acoustic detector when YAMNet ONNX is absent"},
    {"component": "OpenCV", "package": "opencv-python", "license": "Apache-2.0", "role": "Motion spikes, flash/jumpscare, Minecraft/CS2 HUD color cues"},
    {"component": "PaddleOCR (PP-OCRv4 ONNX)", "package": "rapidocr-onnxruntime", "license": "Apache-2.0", "role": "Game HUD, killfeed, death & victory OCR (with static overlay filter)"},
    {"component": "PySceneDetect", "package": "scenedetect", "license": "BSD-3-Clause", "role": "Scene cuts & natural clip boundaries"},
    {"component": "MediaPipe FaceDetector", "package": "mediapipe.tasks + blaze_face_short_range", "license": "Apache-2.0", "role": "Webcam presence check & face reaction movement"},
    {"component": "Comedy & Tournament Logic", "package": "Adapted from streamclip-ai & auto-video-editor", "license": "MIT", "role": "Repetition, wordless laughter, setup/payoff, pairwise tournament, rolling-median audio"},
    {"component": "Free Multimodal LLM", "package": "Gemini Free / OpenRouter :free / Ollama", "license": "Free Tier / Local", "role": "Deep setup/punchline analysis, boundary refinement & pairwise ranking"},
]

# Game HUD OCR trigger patterns (CS2, Minecraft, Valorant, general competitive/survival games)
HUD_EVENT_PATTERNS: list[tuple[str, re.Pattern[str], float, str]] = [
    ("cs2_clutch_ace", re.compile(r"\b(ACE|CLUTCH|1V[2-5]|COUNTER-TERRORISTS WIN|TERRORISTS WIN|VICTORY|WIN|ПОБЕДА|КЛАТЧ|ЭЙС)\b", re.IGNORECASE), 0.95, "cs2"),
    ("cs2_kill_headshot", re.compile(r"\b(HEADSHOT|ELIMINATED|DOUBLE|TRIPLE|QUADRA|PENTA|NO\s*SCOPE|WALLBANG|ХЭДШОТ)\b", re.IGNORECASE), 0.85, "cs2"),
    ("cs2_bomb_objective", re.compile(r"\b(BOMB HAS BEEN PLANTED|BOMB HAS BEEN DEFUSED|PLANTED|DEFUSED|C4|БОМБА УСТАНОВЛЕНА|БОМБА ОБЕЗВРЕЖЕНА)\b", re.IGNORECASE), 0.88, "cs2"),
    ("mc_death_fail", re.compile(r"\b(YOU DIED|RESPAWN|SLAIN BY|BLEW UP|FELL FROM A HIGH PLACE|TRIED TO SWIM IN LAVA|CREEPER|WASTED|ВЫ УМЕРЛИ|ВОЗРОДИТЬСЯ|ВЗОРВАЛ|УПАЛ С ВЫСОТЫ|ПОГИБ)\b", re.IGNORECASE), 0.92, "minecraft"),
    ("mc_advancement_boss", re.compile(r"\b(ADVANCEMENT MADE|GOAL REACHED|CHALLENGE COMPLETE|ENDER DRAGON|WITHER|WARDEN|ДОСТИЖЕНИЕ|ДРАКОН КРАЯ)\b", re.IGNORECASE), 0.86, "minecraft"),
]

# Lazy singletons so heavy ONNX/TFLite sessions are loaded once and stay lightweight
_RAPID_OCR: Any = None
_RAPID_OCR_TRIED = False
_YAMNET_SESS: Any = None
_YAMNET_CLASSES: dict[int, str] = {}
_YAMNET_TRIED = False
_MP_FACE_DETECTOR: Any = None
_MP_FACE_TRIED = False


def _get_ocr_engine() -> Any:
    global _RAPID_OCR, _RAPID_OCR_TRIED
    if _RAPID_OCR_TRIED:
        return _RAPID_OCR
    _RAPID_OCR_TRIED = True
    try:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_OCR = RapidOCR()
    except Exception:
        _RAPID_OCR = None
    return _RAPID_OCR


def _get_yamnet_session() -> tuple[Any, dict[int, str]]:
    """Load real pre-trained YAMNet ONNX (Apache-2.0, 521 AudioSet classes)."""
    global _YAMNET_SESS, _YAMNET_CLASSES, _YAMNET_TRIED
    if _YAMNET_TRIED:
        return _YAMNET_SESS, _YAMNET_CLASSES
    _YAMNET_TRIED = True
    if not YAMNET_ONNX_PATH.exists() or not YAMNET_CLASS_MAP_PATH.exists():
        return None, {}
    try:
        import onnxruntime as ort

        _YAMNET_SESS = ort.InferenceSession(str(YAMNET_ONNX_PATH), providers=["CPUExecutionProvider"])
        classes: dict[int, str] = {}
        with open(YAMNET_CLASS_MAP_PATH, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                classes[int(row["index"])] = row["display_name"]
        _YAMNET_CLASSES = classes
    except Exception:
        _YAMNET_SESS = None
        _YAMNET_CLASSES = {}
    return _YAMNET_SESS, _YAMNET_CLASSES


def _get_mediapipe_face_detector() -> Any:
    """Load real MediaPipe Tasks FaceDetector (BlazeFace short-range, Apache-2.0)."""
    global _MP_FACE_DETECTOR, _MP_FACE_TRIED
    if _MP_FACE_TRIED:
        return _MP_FACE_DETECTOR
    _MP_FACE_TRIED = True
    if not BLAZEFACE_TFLITE_PATH.exists():
        return None
    try:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        model_bytes = BLAZEFACE_TFLITE_PATH.read_bytes()
        opts = vision.FaceDetectorOptions(
            base_options=mp_python.BaseOptions(model_asset_buffer=model_bytes),
            min_detection_confidence=0.55,
        )
        _MP_FACE_DETECTOR = vision.FaceDetector.create_from_options(opts)
    except Exception:
        _MP_FACE_DETECTOR = None
    return _MP_FACE_DETECTOR


@dataclass
class TimelineEvent:
    start: float
    end: float
    modality: str  # speech | vad | audio_event | scene | visual | ocr | face | chat
    label: str
    confidence: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 2),
            "end": round(self.end, 2),
            "modality": self.modality,
            "label": self.label,
            "confidence": round(float(self.confidence), 3),
            "metadata": self.metadata,
        }


class UnifiedTimeline:
    """Single unified multimodal timeline holding events from every specialized detector."""

    def __init__(self, duration: float):
        self.duration = max(1.0, float(duration))
        self.events: list[TimelineEvent] = []

    def add(self, ev: TimelineEvent) -> None:
        self.events.append(ev)

    def extend(self, evs: list[TimelineEvent]) -> None:
        self.events.extend(evs)

    def query(self, start: float, end: float, modality: str | None = None) -> list[TimelineEvent]:
        out: list[TimelineEvent] = []
        for ev in self.events:
            if ev.end >= start and ev.start <= end:
                if modality is None or ev.modality == modality:
                    out.append(ev)
        return out

    def summary_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for ev in self.events:
            counts[ev.modality] = counts.get(ev.modality, 0) + 1
        return counts


# --- 1. Silero VAD ONNX (via faster_whisper.vad, MIT) ---
def run_silero_vad_timeline(wav_path: Path, max_duration_sec: float = 0.0) -> tuple[list[TimelineEvent], bool]:
    """Run Silero VAD ONNX on 16 kHz mono WAV in memory-safe 10-minute chunks."""
    if not wav_path.exists():
        return [], False
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    except Exception:
        return [], False

    events: list[TimelineEvent] = []
    chunk_sec = 600.0  # 10 min chunks -> <20 MB RAM per chunk
    opts = VadOptions(threshold=0.45, min_speech_duration_ms=250, min_silence_duration_ms=350)
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            n_ch = wf.getnchannels()
            frames_per_chunk = int(sr * chunk_sec)
            offset_sec = 0.0
            while True:
                raw = wf.readframes(frames_per_chunk)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch > 1:
                    arr = arr.reshape(-1, n_ch).mean(axis=1)
                if len(arr) < sr // 2:
                    break
                stamps = get_speech_timestamps(arr, vad_options=opts, sampling_rate=sr)
                for st in stamps:
                    s0 = offset_sec + float(st["start"]) / sr
                    s1 = offset_sec + float(st["end"]) / sr
                    if s1 > s0 + 0.15:
                        events.append(TimelineEvent(s0, s1, "vad", "speech_active", 0.9))
                offset_sec += len(arr) / sr
                if max_duration_sec > 0 and offset_sec >= max_duration_sec:
                    break
        return events, True
    except Exception:
        return [], False


# --- 2a. Real YAMNet ONNX Neural Acoustic Detector (Apache-2.0, 521 AudioSet classes) ---
def run_yamnet_onnx_detector(wav_path: Path, hop_sec: float = 1.0) -> tuple[list[TimelineEvent], bool]:
    """Run real pre-trained YAMNet ONNX neural network on 16 kHz mono WAV."""
    if not wav_path.exists():
        return [], False
    sess, classes = _get_yamnet_session()
    if sess is None or not classes:
        return [], False

    in_name = sess.get_inputs()[0].name
    laugh_ids = [i for i, n in classes.items() if any(k in n.lower() for k in ("laughter", "giggle", "snicker", "chuckle", "belly laugh", "cackle"))]
    scream_ids = [i for i, n in classes.items() if any(k in n.lower() for k in ("screaming", "gasp", "yell", "shout", "wail", "groan"))]
    expl_ids = [i for i, n in classes.items() if any(k in n.lower() for k in ("explosion", "boom"))]
    gun_ids = [i for i, n in classes.items() if any(k in n.lower() for k in ("gunshot", "machine gun", "burst, pop"))]
    cheer_ids = [i for i, n in classes.items() if any(k in n.lower() for k in ("cheering", "applause", "whoop"))]

    events: list[TimelineEvent] = []
    win = 15600  # 0.975s at 16kHz (YAMNet native window)
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            n_ch = wf.getnchannels()
            hop = max(1, int(sr * hop_sec))
            # Stream in 10-minute chunks for low RAM usage on 16GB systems
            chunk_frames = int(sr * 600)
            offset_sec = 0.0
            while True:
                raw = wf.readframes(chunk_frames)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch > 1:
                    arr = arr.reshape(-1, n_ch).mean(axis=1)
                if len(arr) < win:
                    break
                for start_i in range(0, len(arr) - win + 1, hop):
                    seg = arr[start_i : start_i + win]
                    scores = sess.run(["scores"], {in_name: seg})[0][0]
                    t0 = offset_sec + start_i / sr
                    t1 = t0 + hop_sec

                    ls = float(np.max(scores[laugh_ids])) if laugh_ids else 0.0
                    ss = float(np.max(scores[scream_ids])) if scream_ids else 0.0
                    es = float(np.max(scores[expl_ids])) if expl_ids else 0.0
                    gs = float(np.max(scores[gun_ids])) if gun_ids else 0.0
                    cs = float(np.max(scores[cheer_ids])) if cheer_ids else 0.0

                    if ls >= 0.14:
                        lbl_name = classes[laugh_ids[int(np.argmax(scores[laugh_ids]))]]
                        events.append(TimelineEvent(t0, t1, "audio_event", "laughter_burst", min(0.98, ls), {"yamnet_class": lbl_name, "backend": "yamnet_onnx"}))
                    elif ss >= 0.10:
                        lbl_name = classes[scream_ids[int(np.argmax(scores[scream_ids]))]]
                        events.append(TimelineEvent(t0, t1, "audio_event", "scream_startle", min(0.98, ss), {"yamnet_class": lbl_name, "backend": "yamnet_onnx"}))
                    elif es >= 0.25:
                        lbl_name = classes[expl_ids[int(np.argmax(scores[expl_ids]))]]
                        events.append(TimelineEvent(t0, t1, "audio_event", "explosion_impact", min(0.98, es), {"yamnet_class": lbl_name, "backend": "yamnet_onnx"}))
                    elif gs >= 0.30:
                        lbl_name = classes[gun_ids[int(np.argmax(scores[gun_ids]))]]
                        events.append(TimelineEvent(t0, t1, "audio_event", "rapid_gunfire", min(0.98, gs), {"yamnet_class": lbl_name, "backend": "yamnet_onnx"}))
                    elif cs >= 0.25:
                        lbl_name = classes[cheer_ids[int(np.argmax(scores[cheer_ids]))]]
                        events.append(TimelineEvent(t0, t1, "audio_event", "cheering_hype", min(0.98, cs), {"yamnet_class": lbl_name, "backend": "yamnet_onnx"}))
                offset_sec += len(arr) / sr
        return events, True
    except Exception:
        return [], False


# --- 2b. Spectral Acoustic Heuristic (Honest Fallback — NEVER labeled as YAMNet) ---
def run_spectral_acoustic_heuristic(wav_path: Path, hop_sec: float = 1.0) -> list[TimelineEvent]:
    """Stream 16 kHz WAV and detect acoustic spikes using spectral/modulation heuristics (non-neural fallback)."""
    if not wav_path.exists():
        return []
    events: list[TimelineEvent] = []
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            n_ch = wf.getnchannels()
            n_frames = wf.getnframes()
            hop_frames = max(1, int(sr * hop_sec))
            rms_list: list[float] = []
            zcr_list: list[float] = []
            centroid_list: list[float] = []
            low_ratio_list: list[float] = []
            mod_laugh_list: list[float] = []

            freqs = np.fft.rfftfreq(hop_frames, d=1.0 / sr)
            low_mask = freqs < 300.0
            high_mask = freqs >= 2800.0

            total_windows = int(math.ceil(n_frames / hop_frames))
            for _ in range(total_windows):
                raw = wf.readframes(hop_frames)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch > 1:
                    arr = arr.reshape(-1, n_ch).mean(axis=1)
                if len(arr) < 512:
                    break
                rms = float(np.sqrt(np.mean(arr * arr))) + 1e-7
                zcr = float(np.mean(np.abs(np.diff(np.signbit(arr)))))
                spec = np.abs(np.fft.rfft(arr, n=hop_frames)) + 1e-9
                spec_sum = float(np.sum(spec))
                centroid = float(np.sum(freqs * spec) / spec_sum)
                low_r = float(np.sum(spec[low_mask]) / spec_sum)
                high_r = float(np.sum(spec[high_mask]) / spec_sum)

                sub_frames = len(arr) // 320
                laugh_mod = 0.0
                if sub_frames >= 20:
                    env = np.sqrt(np.mean(arr[: sub_frames * 320].reshape(sub_frames, 320) ** 2, axis=1))
                    env = env - np.mean(env)
                    env_spec = np.abs(np.fft.rfft(env))
                    env_freqs = np.fft.rfftfreq(len(env), d=0.02)
                    l_band = (env_freqs >= 4.0) & (env_freqs <= 9.0)
                    laugh_mod = float(np.sum(env_spec[l_band]) / (float(np.sum(env_spec)) + 1e-7))

                rms_list.append(rms)
                zcr_list.append(zcr)
                centroid_list.append(centroid)
                low_ratio_list.append(low_r - high_r * 0.5)
                mod_laugh_list.append(laugh_mod)

        if len(rms_list) < 3:
            return []

        rms_arr = np.array(rms_list)
        p75 = float(np.percentile(rms_arr, 75))
        p90 = float(np.percentile(rms_arr, 90))
        p96 = float(np.percentile(rms_arr, 96))

        for i in range(len(rms_list)):
            t0, t1 = i * hop_sec, (i + 1) * hop_sec
            r, c, z, lr, lm = rms_list[i], centroid_list[i], zcr_list[i], low_ratio_list[i], mod_laugh_list[i]
            if r >= p90 and lm >= 0.42 and 650.0 <= c <= 2600.0:
                events.append(TimelineEvent(t0, t1, "audio_event", "laughter_burst", min(0.85, 0.45 + (lm - 0.38) * 1.4), {"backend": "spectral_heuristic"}))
            elif r >= p96 and c >= 1800.0 and z >= 0.09:
                events.append(TimelineEvent(t0, t1, "audio_event", "scream_startle", 0.72, {"backend": "spectral_heuristic"}))
            elif r >= p96 and lr >= 0.28:
                events.append(TimelineEvent(t0, t1, "audio_event", "explosion_impact", 0.72, {"backend": "spectral_heuristic"}))
            elif r >= p90 and z >= 0.14 and c >= 2400.0:
                events.append(TimelineEvent(t0, t1, "audio_event", "rapid_gunfire", 0.65, {"backend": "spectral_heuristic"}))
            elif r >= p90 and i > 0 and rms_list[i - 1] < p75 * 0.45:
                events.append(TimelineEvent(t0, t1, "audio_event", "dramatic_spike", 0.68, {"backend": "spectral_heuristic"}))
        return events
    except Exception:
        return []


def run_acoustic_event_detector(wav_path: Path, hop_sec: float = 1.0, prefer_yamnet: bool = True) -> list[TimelineEvent]:
    """Run real YAMNet ONNX if available, otherwise fall back honestly to spectral_heuristic."""
    if prefer_yamnet:
        evs, ok = run_yamnet_onnx_detector(wav_path, hop_sec=hop_sec)
        if ok:
            return evs
    return run_spectral_acoustic_heuristic(wav_path, hop_sec=hop_sec)


# --- 2c. Rolling-Median + MAD Audio Excitement Curve (adapted from auto-video-editor, MIT) ---
def compute_rolling_audio_excitement(wav_path: Path, hop_sec: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-second RMS (0..1) and rolling-median MAD excitement (0..1) invariant to game volume shifts."""
    if not wav_path.exists():
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
    rms_vals: list[float] = []
    db_vals: list[float] = []
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            n_ch = wf.getnchannels()
            hop = max(1, int(sr * hop_sec))
            while True:
                raw = wf.readframes(hop)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch > 1:
                    arr = arr.reshape(-1, n_ch).mean(axis=1)
                if len(arr) < 256:
                    break
                rms = float(np.sqrt(np.mean(arr * arr))) + 1e-7
                rms_vals.append(rms)
                db_vals.append(20.0 * math.log10(rms))
    except Exception:
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)

    if len(rms_vals) < 3:
        return np.array(rms_vals, dtype=np.float32), np.zeros(len(rms_vals), dtype=np.float32)

    rms_arr = np.array(rms_vals, dtype=np.float32)
    p95 = float(np.percentile(rms_arr, 95)) or 1e-5
    norm_rms = np.clip(rms_arr / max(p95, 1e-5), 0.0, 1.0)

    loud = np.array(db_vals, dtype=np.float32)
    # 5-minute (301s) rolling median baseline clamped to global 40th percentile of audible audio
    win = min(301, max(5, (len(loud) // 2) * 2 - 1))
    half = win // 2
    padded = np.pad(loud, half, mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(padded, win)
    step = max(1, view.shape[1] // 31)
    local_med = np.median(view[:, ::step], axis=1).astype(np.float32)
    audible = loud[loud > -65.0]
    global_level = float(np.percentile(audible, 40)) if audible.size else float(local_med.min())
    baseline = np.maximum(local_med, global_level)
    dev = loud - baseline
    mad = float(np.median(np.abs(dev - np.median(dev))) * 1.4826)
    spread = max(mad, 1.8)
    excitement = np.clip(dev / spread, 0.0, 4.0) / 4.0
    return norm_rms.astype(np.float32), excitement.astype(np.float32)


# --- 2d. Comedy & Banter Cues (adapted from streamclip-ai, MIT, extended for Russian + English) ---
_WORD_RU_EN_RE = re.compile(r"[a-zа-яё']+", re.IGNORECASE)


def compute_repetition_score(text: str) -> float:
    """Detect incredulous comedic repetition in Russian & English ('Нет-нет-нет!', 'Что это? Что это?')."""
    words = _WORD_RU_EN_RE.findall((text or "").lower().replace("ё", "е"))
    if len(words) < 2:
        return 0.0
    repeats = 0
    for a, b in zip(words, words[1:]):
        if a == b and len(a) > 1:
            repeats += 1
    for size in (2, 3, 4):
        for i in range(len(words) - 2 * size + 1):
            if words[i : i + size] == words[i + size : i + 2 * size]:
                repeats += 1
    return round(min(repeats / 3.0, 1.0), 3)


def compute_exclamation_score(segments: list[dict[str, Any]]) -> float:
    """Short punchy lines (<= 6 words) ending in ! or ? back-to-back signal punchline + reaction."""
    if not segments:
        return 0.0
    punchy = 0
    for seg in segments:
        t = str(seg.get("text", "")).strip()
        if len(t.split()) <= 6 and t.endswith(("!", "?")):
            punchy += 1
    return round(min(punchy / 3.0, 1.0), 3)


def compute_wordless_laughter_energy(
    norm_rms_1s: np.ndarray,
    segments: list[dict[str, Any]],
    start: float,
    end: float,
    loud_threshold: float = 0.42,
    max_after_speech: float = 3.0,
) -> float:
    """Loud 1-second audio windows with NO transcribed words that immediately follow speech (Whisper drops laughter!)."""
    if norm_rms_1s.size == 0 or not segments:
        return 0.0
    word_spans: list[tuple[float, float]] = []
    for seg in segments:
        ws = seg.get("words") or []
        if ws:
            for w in ws:
                word_spans.append((float(w["start"]), float(w["end"])))
        else:
            word_spans.append((float(seg["start"]), float(seg["end"])))

    i0 = max(0, int(start))
    i1 = min(len(norm_rms_1s), int(math.ceil(end)))
    loud_ts = [float(i) + 0.5 for i in range(i0, i1) if float(norm_rms_1s[i]) >= loud_threshold]
    if not loud_ts:
        return 0.0

    wordless = 0
    for t in loud_ts:
        has_words = any(w0 - 0.25 <= t <= w1 + 0.25 for w0, w1 in word_spans)
        follows_speech = any(0.0 < t - w1 <= max_after_speech for _, w1 in word_spans)
        if not has_words and follows_speech:
            wordless += 1
    return round(wordless / len(loud_ts), 3)


# --- 3a. Stream-Level Webcam Verification (prevents false positives on no-webcam streams) ---
def detect_stream_webcam(video_path: Path, duration: float) -> dict[str, Any]:
    """Check 6 evenly spaced frames across the stream to determine if a real webcam is present."""
    from ..video.face_tracker import _ascii_safe_path

    if not video_path.exists() or duration < 5.0:
        return {"has_webcam": False, "corner": None, "hits": 0, "samples": 0}
    mp_det = _get_mediapipe_face_detector()
    sample_ts = [duration * ((i + 0.5) / 6.0) for i in range(6)]
    corners: list[str] = []
    samples = 0
    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    try:
        if not cap.isOpened():
            return {"has_webcam": False, "corner": None, "hits": 0, "samples": 0}
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        import mediapipe as mp

        for ts in sample_ts:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(ts * fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            samples += 1
            h, w = frame.shape[:2]
            if mp_det is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = mp_det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if res and res.detections:
                    bb = res.detections[0].bounding_box
                    cx = (bb.origin_x + bb.width * 0.5) / max(w, 1)
                    cy = (bb.origin_y + bb.height * 0.5) / max(h, 1)
                    if (cx < 0.35 or cx > 0.65) and (cy < 0.38 or cy > 0.62):
                        corners.append(f"{'top' if cy < 0.5 else 'bottom'}_{'left' if cx < 0.5 else 'right'}")
    except Exception:
        pass
    finally:
        cap.release()

    if not corners or samples == 0:
        return {"has_webcam": False, "corner": None, "hits": 0, "samples": samples}
    # Require consistent corner presence in >= 40% of sampled frames (eliminates game-character false positives)
    best_corner = max(set(corners), key=corners.count)
    best_hits = corners.count(best_corner)
    has_cam = best_hits >= max(2, int(math.ceil(samples * 0.4)))
    return {"has_webcam": has_cam, "corner": best_corner if has_cam else None, "hits": best_hits, "samples": samples}


# --- 3b. Targeted OpenCV + PySceneDetect + PaddleOCR (RapidOCR) + MediaPipe Face Scan ---
def analyze_candidate_multimodal_video(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    enable_ocr: bool = True,
    enable_scenes: bool = True,
    enable_face: bool = True,
    game_hint: str = "auto",
) -> dict[str, Any]:
    """Inspect a candidate window with OpenCV, PySceneDetect, RapidOCR (with static overlay filter), and MediaPipe."""
    from ..video.face_tracker import _ascii_safe_path

    events: list[TimelineEvent] = []
    dur = max(1.0, end_sec - start_sec)
    n_samples = 6
    sample_times = [start_sec + dur * ((i + 0.5) / n_samples) for i in range(n_samples)]

    prev_gray: np.ndarray | None = None
    prev_bright: float | None = None
    motions: list[float] = []
    brightnesses: list[float] = []
    flash_detected = False
    ocr_raw_by_frame: list[tuple[float, str, list[str]]] = []
    hud_visual_hits: list[dict[str, Any]] = []
    face_centers: list[tuple[float, float]] = []
    face_detected = False
    face_corner: str | None = None
    keyframes_b64: list[str] = []

    mp_detector = _get_mediapipe_face_detector() if enable_face else None
    ocr_engine = _get_ocr_engine() if enable_ocr else None

    try:
        import mediapipe as mp
    except Exception:
        mp = None  # type: ignore[assignment]

    cap = cv2.VideoCapture(_ascii_safe_path(str(video_path)))
    try:
        if not cap.isOpened():
            return {"ok": False, "events": [], "visual_score": 0.0, "ocr_score": 0.0, "face_score": 0.0, "keyframes_b64": []}
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        for idx, ts in enumerate(sample_times):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(ts * fps))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            h, w = frame.shape[:2]
            small = cv2.resize(frame, (320, 180))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            bright = float(np.mean(gray))
            brightnesses.append(bright)

            if prev_gray is not None:
                mot = float(np.mean(cv2.absdiff(gray, prev_gray)))
                motions.append(mot)
                if mot >= 22.0:
                    events.append(TimelineEvent(ts - 0.5, ts + 0.5, "visual", "action_burst", min(0.95, mot / 35.0), {"motion": round(mot, 1)}))
            if prev_bright is not None and abs(bright - prev_bright) >= 38.0:
                flash_detected = True
                events.append(TimelineEvent(ts - 0.3, ts + 0.3, "visual", "flash_or_jumpscare", 0.88, {"delta_bright": round(abs(bright - prev_bright), 1)}))
            prev_gray = gray
            prev_bright = bright

            # HSV Game HUD visual cues (Minecraft red death tint / CS2 red killfeed highlight)
            if idx in (1, 3, 5):
                hsv_small = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                # Minecraft death screen has a distinct translucent red wash over the frame
                if game_hint in ("minecraft", "auto"):
                    red_m1 = cv2.inRange(hsv_small, np.array([0, 90, 50]), np.array([8, 255, 220]))
                    red_m2 = cv2.inRange(hsv_small, np.array([170, 90, 50]), np.array([180, 255, 220]))
                    red_ratio = float(np.mean((red_m1 | red_m2) > 0))
                    if red_ratio >= 0.42:
                        hud_visual_hits.append({"label": "mc_death_red_screen", "time": round(ts, 2), "ratio": round(red_ratio, 2)})
                        events.append(TimelineEvent(ts - 1.0, ts + 1.0, "visual", "mc_death_red_screen", 0.88, {"red_ratio": round(red_ratio, 2)}))
                # CS2 top-right killfeed player kill has a bright red border rectangle
                if game_hint in ("cs2", "auto"):
                    kf = hsv_small[0 : int(180 * 0.28), int(320 * 0.62) : 320]
                    kf_red = cv2.inRange(kf, np.array([0, 150, 140]), np.array([8, 255, 255])) | cv2.inRange(kf, np.array([172, 150, 140]), np.array([180, 255, 255]))
                    kf_ratio = float(np.mean(kf_red > 0))
                    if 0.015 <= kf_ratio <= 0.25:
                        hud_visual_hits.append({"label": "cs2_killfeed_red_box", "time": round(ts, 2), "ratio": round(kf_ratio, 3)})

            # Save 2 compact JPEG keyframes for optional Free Multimodal LLM analysis
            if idx in (1, 4):
                ok_jpg, buf = cv2.imencode(".jpg", cv2.resize(frame, (384, 216)), [int(cv2.IMWRITE_JPEG_QUALITY), 65])
                if ok_jpg:
                    keyframes_b64.append(base64.b64encode(buf.tobytes()).decode("ascii"))

            # Real MediaPipe Tasks FaceDetector (only when webcam enabled)
            if mp_detector is not None and mp is not None:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res_mp = mp_detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
                if res_mp and res_mp.detections:
                    bb = res_mp.detections[0].bounding_box
                    cx = float((bb.origin_x + bb.width * 0.5) / max(w, 1))
                    cy = float((bb.origin_y + bb.height * 0.5) / max(h, 1))
                    face_centers.append((cx, cy))
                    face_detected = True

            # PaddleOCR (RapidOCR ONNX) on 3 downscaled game HUD regions on 2 frames (5x faster, preserves HUD text)
            if ocr_engine is not None and idx in (1, 4):
                rois = [
                    ("top_right_hud", frame[0 : int(h * 0.32), int(w * 0.55) : w]),
                    ("bottom_left_chat", frame[int(h * 0.58) : int(h * 0.92), 0 : int(w * 0.48)]),
                    ("center_banner", frame[int(h * 0.18) : int(h * 0.65), int(w * 0.22) : int(w * 0.78)]),
                ]
                for zone_name, roi in rois:
                    if roi.size == 0:
                        continue
                    rh, rw = roi.shape[:2]
                    if rw > 480:
                        scale_r = 480.0 / rw
                        roi = cv2.resize(roi, (480, max(16, int(rh * scale_r))))
                    try:
                        ocr_out, _ = ocr_engine(roi)
                        if ocr_out:
                            tokens = [str(item[1]).strip() for item in ocr_out if len(item) >= 2 and str(item[1]).strip()]
                            if tokens:
                                ocr_raw_by_frame.append((ts, zone_name, tokens))
                    except Exception:
                        pass
    finally:
        cap.release()

    # Filter out persistent/static stream overlays (e.g., donation goals like "15 000" present in both frames)
    token_freq: dict[str, int] = {}
    for _, _, toks in ocr_raw_by_frame:
        for tk in set(t.lower() for t in toks):
            token_freq[tk] = token_freq.get(tk, 0) + 1
    static_tokens = {tk for tk, cnt in token_freq.items() if cnt >= 2 and len(tk) <= 18}

    ocr_hits: list[dict[str, Any]] = []
    seen_ocr_keys: set[tuple[str, str]] = set()
    for ts, zone_name, toks in ocr_raw_by_frame:
        dynamic_toks = [t for t in toks if t.lower() not in static_tokens]
        if not dynamic_toks:
            continue
        joined = " ".join(dynamic_toks)
        for lbl, pat, conf, pat_game in HUD_EVENT_PATTERNS:
            if game_hint in ("minecraft", "cs2") and pat_game != game_hint:
                continue
            m_hud = pat.search(joined)
            if m_hud:
                key = (lbl, m_hud.group(0).lower())
                if key not in seen_ocr_keys:
                    seen_ocr_keys.add(key)
                    ocr_hits.append({"label": lbl, "text": m_hud.group(0), "zone": zone_name, "time": round(ts, 2)})
                    events.append(TimelineEvent(ts - 1.0, ts + 1.0, "ocr", lbl, conf, {"text": m_hud.group(0), "zone": zone_name}))

    # PySceneDetect (ContentDetector) inside candidate window
    scene_cuts: list[float] = []
    if enable_scenes:
        try:
            from scenedetect import ContentDetector, SceneManager, open_video

            # Release the decoder before Smart Streaming unlinks the proxy on Windows.
            with open_video(_ascii_safe_path(str(video_path))) as vid:
                vid.seek(start_sec)
                sm = SceneManager()
                sm.add_detector(ContentDetector(threshold=28.0, min_scene_len=30))
                sm.detect_scenes(video=vid, end_time=end_sec, frame_skip=10)
            for s_start, _ in sm.get_scene_list():
                cut_t = float(s_start.get_seconds())
                if start_sec + 1.0 < cut_t < end_sec - 1.0:
                    scene_cuts.append(round(cut_t, 2))
                    events.append(TimelineEvent(cut_t - 0.2, cut_t + 0.2, "scene", "scene_cut", 0.85))
        except Exception:
            pass

    # Face reaction movement delta
    face_reaction_delta = 0.0
    if len(face_centers) >= 2:
        xs = [c[0] for c in face_centers]
        ys = [c[1] for c in face_centers]
        face_reaction_delta = float(math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
        avg_cx, avg_cy = float(np.mean(xs)), float(np.mean(ys))
        if (avg_cx < 0.35 or avg_cx > 0.65) and (avg_cy < 0.35 or avg_cy > 0.65):
            face_corner = f"{'top' if avg_cy < 0.5 else 'bottom'}_{'left' if avg_cx < 0.5 else 'right'}"
        if face_reaction_delta >= 0.045:
            events.append(TimelineEvent(start_sec, end_sec, "face", "face_reaction_movement", min(0.92, face_reaction_delta * 8.0), {"delta": round(face_reaction_delta, 4)}))

    avg_motion = round(float(np.mean(motions)) if motions else 0.0, 1)
    avg_bright = round(float(np.mean(brightnesses)) if brightnesses else 50.0, 1)

    visual_score = min(100.0, avg_motion * 2.8 + (25.0 if flash_detected else 0.0) + min(20.0, len(scene_cuts) * 8.0) + len(hud_visual_hits) * 18.0)
    if avg_bright < 14.0:
        visual_score = max(0.0, visual_score - 30.0)
    ocr_score = min(100.0, len(ocr_hits) * 40.0 + len(hud_visual_hits) * 15.0)
    face_score = min(100.0, (35.0 if face_detected else 0.0) + min(65.0, face_reaction_delta * 700.0))

    return {
        "ok": True,
        "avg_brightness": avg_bright,
        "avg_motion": avg_motion,
        "flash_detected": flash_detected,
        "scene_cuts": scene_cuts,
        "ocr_hits": ocr_hits,
        "hud_visual_hits": hud_visual_hits,
        "face_detected": face_detected,
        "face_corner": face_corner,
        "face_reaction_delta": round(face_reaction_delta, 4),
        "visual_score": round(visual_score, 1),
        "ocr_score": round(ocr_score, 1),
        "face_score": round(face_score, 1),
        "events": events,
        "keyframes_b64": keyframes_b64,
    }


# --- 4. Intelligent Clip Boundary Anchoring (Silero VAD + PySceneDetect + Speech Bounds) ---
def refine_clip_boundaries(
    start_sec: float,
    end_sec: float,
    duration: float,
    vad_events: list[TimelineEvent],
    scene_cuts: list[float],
    min_clip_sec: float = 16.0,
    max_clip_sec: float = 110.0,
) -> tuple[float, float]:
    """Align start/end cleanly to Silero VAD speech islands and scene cuts so setup & payoff are intact."""
    s0, s1 = float(start_sec), float(end_sec)

    for ev in vad_events:
        if ev.start < s0 < ev.end and (s0 - ev.start) <= 3.5:
            s0 = max(0.0, ev.start - 0.25)
            break
    for ev in vad_events:
        if ev.start < s1 < ev.end and (ev.end - s1) <= 3.5:
            s1 = min(duration, ev.end + 0.35)
            break

    for cut in scene_cuts:
        if abs(cut - s0) <= 1.5:
            s0 = cut
        if abs(cut - s1) <= 1.5:
            s1 = cut

    if s1 - s0 < min_clip_sec and duration >= min_clip_sec:
        s1 = min(duration, s0 + min_clip_sec)
    if s1 - s0 > max_clip_sec:
        s1 = s0 + max_clip_sec
    return round(max(0.0, s0), 2), round(min(duration, s1), 2)


# --- 5. Text & Time Duplicate Elimination ---
def _text_jaccard(a: str, b: str) -> float:
    sa = set(re.findall(r"\w{3,}", (a or "").lower()))
    sb = set(re.findall(r"\w{3,}", (b or "").lower()))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(1, len(sa | sb))


def deduplicate_moments(moments: list[dict[str, Any]], max_count: int = 12) -> list[dict[str, Any]]:
    """Eliminate time-overlapping and semantically duplicate moments."""
    out: list[dict[str, Any]] = []
    for m in moments:
        time_dup = any(not (m["end"] <= o["start"] + 4.0 or m["start"] >= o["end"] - 4.0) for o in out)
        text_dup = any(_text_jaccard(m.get("text", ""), o.get("text", "")) >= 0.62 for o in out)
        if not time_dup and not text_dup:
            out.append(m)
        if len(out) >= max_count:
            break
    return out


# --- 6. Streamer Preference Scoring (Like / Dislike Feedback Learning) ---
def extract_moment_features(moment: dict[str, Any]) -> dict[str, float]:
    """Convert a moment/clip into a compact feature vector for Like/Dislike preference learning."""
    bd = moment.get("score_breakdown") or {}
    mm = moment.get("modality_scores") or {}
    return {
        "humor": float(bd.get("humor_sarcasm", 0.0)) / 100.0,
        "emotion": float(bd.get("emotion_reaction", 0.0)) / 100.0,
        "dialogue": float(bd.get("dialogue_context", 0.0)) / 100.0,
        "unexpected": float(bd.get("unexpectedness", 0.0)) / 100.0,
        "game_events": float(bd.get("game_events", 0.0)) / 100.0,
        "audio_events": float(mm.get("audio_events", 0.0)) / 100.0,
        "visual": float(mm.get("visual", 0.0)) / 100.0,
        "ocr": float(mm.get("ocr", 0.0)) / 100.0,
        "face": float(mm.get("face", 0.0)) / 100.0,
    }


def compute_preference_delta(moment: dict[str, Any], preference_weights: dict[str, float] | None) -> float:
    """Apply learned streamer Like/Dislike weights (-12 .. +12 points)."""
    if not preference_weights:
        return 0.0
    feats = extract_moment_features(moment)
    dot = sum(feats.get(k, 0.0) * float(w) for k, w in preference_weights.items())
    return round(max(-12.0, min(12.0, dot * 12.0)), 2)


# --- 7. Deep Free Multimodal LLM Evaluation + Setup/Punchline Boundary Refinement ---
def run_gemini_multimodal_rerank(
    candidates: list[dict[str, Any]],
    llm_cfg: LLMConfig | None,
    free_only: bool = True,
    duration: float = 0.0,
) -> dict[str, Any]:
    """Evaluate top candidates (context before/after + timeline + keyframes) using verified Free LLM.

    Returns {used: bool, quota_exhausted: bool, notice: str, evaluated_count: int}.
    Never silently switches models on quota exhaustion.
    """
    if not llm_cfg or not candidates:
        return {"used": False, "quota_exhausted": False, "notice": "", "evaluated_count": 0}
    if free_only and llm_cfg.provider not in ("ollama", "lmstudio", "gemini", "openrouter"):
        return {"used": False, "quota_exhausted": False, "notice": "Провайдер отключён в режиме Free Only.", "evaluated_count": 0}

    cfg = LLMConfig(
        mode=llm_cfg.mode,
        provider=llm_cfg.provider,
        model=llm_cfg.model,
        base_url=llm_cfg.base_url,
        free_only=free_only,
    )
    client = UnifiedLLMClient(cfg)
    ok, reason = client.is_available()
    if not ok:
        return {"used": False, "quota_exhausted": False, "notice": reason, "evaluated_count": 0}

    evaluated = 0
    last_notice = ""
    batch_size = 4
    top_cands = candidates[:8]

    for b_start in range(0, len(top_cands), batch_size):
        batch = top_cands[b_start : b_start + batch_size]
        summary_items = []
        sample_images: list[str] = []
        imaged_idxs: list[int] = []
        for offset, m in enumerate(batch):
            global_idx = b_start + offset
            ev_labels = sorted({e["label"] for e in (m.get("timeline_events") or [])})[:5]
            ocr_texts = [h.get("text", "") for h in ((m.get("visual") or {}).get("ocr_hits") or [])][:3]
            has_img = False
            if len(sample_images) < 2 and m.get("_keyframes_b64"):
                sample_images.append(m["_keyframes_b64"][0])
                imaged_idxs.append(global_idx)
                has_img = True
            summary_items.append(
                {
                    "idx": global_idx,
                    "start": m["start"],
                    "end": m["end"],
                    "game": m.get("game", "auto"),
                    "score": m["score"],
                    "has_keyframe": has_img,
                    "multimodal_signals": ev_labels,
                    "ocr_hud": ocr_texts,
                    "context_before": str(m.get("context_before", ""))[:120],
                    "text": str(m.get("text", ""))[:280],
                    "context_after": str(m.get("context_after", ""))[:120],
                }
            )

        img_note = (
            f"Приложенные {len(sample_images)} кадров (по порядку) соответствуют кандидатам idx={imaged_idxs}. "
            "Используй визуальный контекст кадров (игра, HUD, экшен, реакция), чтобы отсеять скучные меню/ожидание и выделить яркие игровые или комичные моменты. "
            if sample_images
            else ""
        )
        prompt = (
            "Ты опытный русскоязычный режиссёр и продюсер нарезок Twitch для TikTok/Shorts/Reels (VANTA Moment Intelligence V3 + AI Director 2.0). "
            "Перед тобой кандидаты из стрима: контекст ДО, основной фрагмент, контекст ПОСЛЕ, события YAMNet/OCR/сцен и ключевые кадры. "
            + img_note
            + "Оцени каждый момент как целостную интересную историю:\n"
            "- Юмор, сарказм, смешные диалоги и подколы с тиммейтами/чатом.\n"
            "- Неожиданные ситуации, испуг, живые эмоциональные реакции, игровые фейлы.\n"
            "- Обязательно наличие завязки (setup), кульминации и развязки (payoff).\n"
            "- Понятность момента без контекста всего стрима и потенциал удержания внимания.\n"
            "СТРОГО ОТСЕИВАЙ (keep=false, category='filler'): обычные убийства без эмоций, монотонное строительство, перемещение по карте, афк-меню.\n"
            "НЕ ограничивай длительность искусственно: если смешная/интересная история длится 50-85 секунд, сохрани её полностью в best_start..best_end (до 115 с), чтобы не обрезать развязку!\n"
            "Сформируй для каждого клипа индивидуальный план режиссуры (director_plan): layout_id (fit_16_9|blur_backdrop|fullscreen|top_cam|circle_cam — используй blur_backdrop или fit_16_9 для игр без вебкамеры, чтобы не резать HUD!), "
            "subtitle_style (viral_white_yellow|competitor_clean_bold|obsidian_gold|twitch_purple_pop|fire_punch|neon_mint), "
            "banner_style (twitch_purple_white|twitch_capsule|twitch_obsidian_premium|twitch_glass|twitch_purple), "
            "sticker_id (none|reaction_haha|reaction_omg|gaming_creeper|gaming_clutch|live_pulse|twitch_spin — добавляй умеренно, только если реально улучшает ролик!), "
            "zoom_mode (none|subtle_punch|payoff_punch), transition (none|fade — НИКОГДА белые вспышки!), sfx_style (none|pop|impact|whoosh|ding), "
            "trim_boring_pauses (false по умолчанию; true только если внутри есть длинные скучные паузы > 2.5с), hook_text (короткий хук первых секунд до 55 символов), director_notes.\n"
            "Верни ТОЛЬКО JSON-массив: "
            "[{\"idx\": 0, \"title\": \"цепляющий заголовок до 60 символов\", "
            "\"category\": \"humor|dialogue|sarcasm|startle|emotion|fail|game_highlight|filler\", "
            "\"comedic_device\": \"roast|deadpan|repetition|self_own|contrast|overreaction|none\", "
            "\"recommended_style\": \"dynamic|meme|gaming|minimal|auto\", "
            "\"setup\": \"кратко завязка\", \"punchline\": \"кратко развязка/реакция\", "
            "\"standalone_score\": 0..100, \"retention_score\": 0..100, "
            "\"best_start\": 120.0, \"best_end\": 168.0, "
            "\"director_plan\": {\"layout_id\": \"blur_backdrop\", \"subtitle_style\": \"viral_white_yellow\", \"banner_style\": \"twitch_purple_white\", \"sticker_id\": \"none\", \"sticker_effect\": \"pop\", \"zoom_mode\": \"none\", \"transition\": \"none\", \"sfx_style\": \"none\", \"trim_boring_pauses\": false, \"hook_text\": \"\", \"director_notes\": \"кратко план монтажа\"}, "
            "\"score_delta\": -25..+25, \"keep\": true, \"why_interesting\": \"почему момент реально интересен зрителю\"}].\n\n"
            + json.dumps(summary_items, ensure_ascii=False)
        )
        try:
            resp = client.chat(
                [{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1800,
                images_b64=sample_images if llm_cfg.provider in ("gemini", "openrouter") else None,
                use_cache=True,
                json_mode=True,
            )
            m_json = re.search(r"\[.*\]", resp.get("content", ""), re.DOTALL)
            if not m_json:
                last_notice = "Некорректный JSON-ответ модели."
                continue
            items = json.loads(m_json.group(0))
            for item in items:
                idx = int(item.get("idx", -1))
                if 0 <= idx < len(candidates):
                    evaluated += 1
                    cand = candidates[idx]
                    if item.get("title"):
                        cand["title"] = str(item["title"]).strip()[:72]
                    delta = max(-25.0, min(25.0, float(item.get("score_delta", 0.0))))
                    cand["score"] = round(max(1.0, min(99.5, cand["score"] + delta)), 1)
                    expl = item.get("why_interesting") or item.get("explanation")
                    if expl:
                        cand["explanation"] = str(expl).strip()[:320]
                    cand["llm_verified"] = True
                    cand["llm_model"] = cfg.model
                    cand["moment_category"] = str(item.get("category") or "dialogue")
                    cand["comedic_device"] = str(item.get("comedic_device") or "none")
                    rec_style = str(item.get("recommended_style") or "").strip().lower()
                    if rec_style in ("dynamic", "meme", "gaming", "minimal", "auto"):
                        cand["llm_recommended_style"] = rec_style
                    cand["setup_summary"] = str(item.get("setup") or "")[:160]
                    cand["punchline_summary"] = str(item.get("punchline") or "")[:160]
                    if isinstance(item.get("director_plan"), dict):
                        cand["llm_director_plan"] = item["director_plan"]
                    if isinstance(item.get("standalone_score"), (int, float)):
                        cand["standalone_score"] = round(float(item["standalone_score"]), 1)
                    if isinstance(item.get("retention_score"), (int, float)):
                        cand["retention_score"] = round(float(item["retention_score"]), 1)
                    # Apply LLM boundary refinement — allow full stories up to 120s (never artificially truncate!)
                    bs = item.get("best_start")
                    be = item.get("best_end")
                    if isinstance(bs, (int, float)) and isinstance(be, (int, float)):
                        bs_f, be_f = float(bs), float(be)
                        if 10.0 <= (be_f - bs_f) <= 120.0 and bs_f >= max(0.0, cand["start"] - 25.0) and be_f <= (duration or cand["end"] + 25.0):
                            cand["start"] = round(bs_f, 2)
                            cand["end"] = round(be_f, 2)
                    if item.get("keep") is False or cand["moment_category"] == "filler":
                        cand["score"] = min(cand["score"], 22.0)
        except QuotaExhaustedError as qerr:
            return {
                "used": evaluated > 0,
                "quota_exhausted": True,
                "notice": str(qerr),
                "retry_after_sec": qerr.retry_after_sec,
                "evaluated_count": evaluated,
            }
        except Exception as exc:
            last_notice = str(exc)[:200]
            continue

    return {"used": evaluated > 0, "quota_exhausted": False, "notice": "" if evaluated > 0 else last_notice, "evaluated_count": evaluated}


# --- 8. Pairwise Tournament Comparison (adapted from streamclip-ai, MIT) ---
def run_pairwise_tournament(
    finalists: list[dict[str, Any]],
    llm_cfg: LLMConfig | None,
    free_only: bool = True,
    taste_examples: str = "",
) -> dict[str, Any]:
    """Compare top finalists pairwise (A vs B, alternating order to cancel position bias) using Free LLM."""
    if not llm_cfg or len(finalists) < 3:
        return {"used": False, "quota_exhausted": False, "matchups": 0}
    if free_only and llm_cfg.provider not in ("ollama", "lmstudio", "gemini", "openrouter"):
        return {"used": False, "quota_exhausted": False, "matchups": 0}

    cfg = LLMConfig(
        mode=llm_cfg.mode,
        provider=llm_cfg.provider,
        model=llm_cfg.model,
        base_url=llm_cfg.base_url,
        free_only=free_only,
    )
    client = UnifiedLLMClient(cfg)
    ok, _ = client.is_available()
    if not ok:
        return {"used": False, "quota_exhausted": False, "matchups": 0}

    # Cap at top 3 finalists -> 3 matchups max (2 rerank + 3 tournament = 5 RPM, fits Google Free Tier cleanly!)
    pool = finalists[:3]
    wins = [0] * len(pool)
    pairs = list(itertools.combinations(range(len(pool)), 2))
    completed = 0
    quota_hit = False

    for num, (i, j) in enumerate(pairs, 1):
        first, second = (i, j) if (num % 2 == 1) else (j, i)
        a, b = pool[first], pool[second]
        a_sig = ", ".join(sorted({e["label"] for e in (a.get("timeline_events") or [])})[:4])
        b_sig = ", ".join(sorted({e["label"] for e in (b.get("timeline_events") or [])})[:4])
        prompt = (
            "Выбери, какой из двух клипов со стрима будет ИНТЕРЕСНЕЕ и СМЕШНЕЕ для зрителей TikTok/Shorts.\n"
            f"{taste_examples}\n"
            f"КЛИП A ({a['start']:.1f}s-{a['end']:.1f}s | сигналы: {a_sig or 'речь'} | завязка: {a.get('setup_summary', '')} | развязка: {a.get('punchline_summary', '')}):\n"
            f"{str(a.get('text', ''))[:380]}\n\n"
            f"КЛИП B ({b['start']:.1f}s-{b['end']:.1f}s | сигналы: {b_sig or 'речь'} | завязка: {b.get('setup_summary', '')} | развязка: {b.get('punchline_summary', '')}):\n"
            f"{str(b.get('text', ''))[:380]}\n\n"
            "Оцени наличие завязки и панчлайна, юмор, сарказм, живые эмоции и понятность без контекста стрима.\n"
            "Верни ТОЛЬКО JSON: {\"winner\": \"A\" или \"B\", \"reason\": \"одно предложение\"}"
        )
        try:
            resp = client.chat([{"role": "user", "content": prompt}], temperature=0.0, max_tokens=220, use_cache=True, json_mode=True)
            m_j = re.search(r"\{.*\}", resp.get("content", ""), re.DOTALL)
            if not m_j:
                continue
            parsed = json.loads(m_j.group(0))
            w = str(parsed.get("winner", "")).strip().upper()[:1]
            if w in ("A", "B"):
                winner_idx = first if w == "A" else second
                wins[winner_idx] += 1
                completed += 1
        except QuotaExhaustedError:
            quota_hit = True
            break
        except Exception:
            continue

    if completed > 0:
        for idx, cand in enumerate(pool):
            cand["tournament_wins"] = wins[idx]
            cand["score"] = round(min(99.5, cand["score"] + wins[idx] * 2.2), 1)
    return {"used": completed > 0, "quota_exhausted": quota_hit, "matchups": completed}
