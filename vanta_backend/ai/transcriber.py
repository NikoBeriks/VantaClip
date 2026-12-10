"""Chunked Russian-ready speech transcription with faster-whisper and crash recovery."""

from __future__ import annotations

import gc
import json
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ..core.hardware import SequentialGPUSession, pick_whisper_config, register_cuda_dlls

CHUNK_SECONDS = 600.0  # 10-minute chunks to bound RAM & enable resume
ProgressCb = Callable[[float, str], None]


def _read_wav_chunk(wav_path: Path, start_sec: float, duration_sec: float) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_channels = wf.getnchannels()
        total_frames = wf.getnframes()
        start_frame = int(start_sec * sr)
        num_frames = min(int(duration_sec * sr), max(0, total_frames - start_frame))
        if num_frames <= 0:
            return np.zeros(0, dtype=np.float32), sr
        wf.setpos(start_frame)
        raw = wf.readframes(num_frames)
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        audio = audio.reshape(-1, n_channels).mean(axis=1)
    return audio, sr


def get_wav_duration(wav_path: Path) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def transcribe_audio_chunked(
    audio_path: Path,
    project_dir: Path,
    preferred_model: str = "medium",
    language: str | None = "ru",
    use_cuda: bool = True,
    progress_cb: ProgressCb | None = None,
) -> dict[str, Any]:
    """Transcribe WAV audio in 10-minute chunks with per-chunk disk caching."""
    transcript_out = project_dir / "transcript.json"
    if transcript_out.exists() and transcript_out.stat().st_size > 20:
        try:
            cached = json.loads(transcript_out.read_text(encoding="utf-8"))
            if cached.get("segments") is not None:
                if progress_cb:
                    progress_cb(1.0, "Loaded cached transcript")
                return cached
        except Exception:
            pass

    chunks_dir = project_dir / "transcript_chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    total_dur = get_wav_duration(audio_path)
    num_chunks = max(1, int(np.ceil(total_dur / CHUNK_SECONDS)))

    model_name, device, compute_type = pick_whisper_config(preferred_model, use_cuda=use_cuda)
    all_segments: list[dict[str, Any]] = []
    detected_lang = language or "ru"

    # Determine which chunks still need processing
    missing = [i for i in range(num_chunks) if not (chunks_dir / f"chunk_{i:04d}.json").exists()]

    if missing:
        register_cuda_dlls()
        with SequentialGPUSession("faster-whisper"):
            from faster_whisper import WhisperModel

            if progress_cb:
                progress_cb(0.05, f"Loading Whisper {model_name} ({device}/{compute_type})...")
            try:
                model = WhisperModel(model_name, device=device, compute_type=compute_type)
            except Exception:
                # Fallback to CPU int8 if CUDA init fails
                model_name, device, compute_type = ("small", "cpu", "int8")
                model = WhisperModel(model_name, device=device, compute_type=compute_type)

            try:
                for idx in range(num_chunks):
                    chunk_file = chunks_dir / f"chunk_{idx:04d}.json"
                    if chunk_file.exists():
                        continue
                    t0 = idx * CHUNK_SECONDS
                    audio_arr, _sr = _read_wav_chunk(audio_path, t0, CHUNK_SECONDS)
                    if len(audio_arr) < 1600:
                        chunk_file.write_text(json.dumps({"segments": [], "language": detected_lang}), encoding="utf-8")
                        continue

                    if progress_cb:
                        progress_cb(0.1 + 0.85 * (idx / num_chunks), f"Transcribing chunk {idx + 1}/{num_chunks}...")

                    try:
                        segs_iter, info = model.transcribe(
                            audio_arr,
                            language=language if language and language != "auto" else None,
                            word_timestamps=True,
                            vad_filter=True,
                            vad_parameters={"min_silence_duration_ms": 400},
                            beam_size=5,
                        )
                        raw_segs = list(segs_iter)
                    except Exception:
                        # Runtime CUDA DLL error (e.g. cublas) -> fall back to CPU int8
                        del model
                        gc.collect()
                        model_name, device, compute_type = ("small", "cpu", "int8")
                        model = WhisperModel(model_name, device=device, compute_type=compute_type)
                        segs_iter, info = model.transcribe(
                            audio_arr,
                            language=language if language and language != "auto" else None,
                            word_timestamps=True,
                            vad_filter=True,
                            vad_parameters={"min_silence_duration_ms": 400},
                            beam_size=5,
                        )
                        raw_segs = list(segs_iter)

                    if getattr(info, "language", None):
                        detected_lang = info.language

                    chunk_segs: list[dict[str, Any]] = []
                    for s in raw_segs:
                        words = [
                            {
                                "word": w.word,
                                "start": round(t0 + float(w.start), 3),
                                "end": round(t0 + float(w.end), 3),
                                "prob": round(float(getattr(w, "probability", 1.0)), 3),
                            }
                            for w in (s.words or [])
                        ]
                        chunk_segs.append(
                            {
                                "start": round(t0 + float(s.start), 3),
                                "end": round(t0 + float(s.end), 3),
                                "text": s.text.strip(),
                                "words": words,
                            }
                        )
                    chunk_file.write_text(
                        json.dumps({"segments": chunk_segs, "language": detected_lang}, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    del audio_arr
                    gc.collect()
            finally:
                del model
                gc.collect()

    for idx in range(num_chunks):
        chunk_file = chunks_dir / f"chunk_{idx:04d}.json"
        if chunk_file.exists():
            data = json.loads(chunk_file.read_text(encoding="utf-8"))
            all_segments.extend(data.get("segments", []))
            detected_lang = data.get("language") or detected_lang

    result = {
        "language": detected_lang,
        "model": model_name,
        "device": device,
        "duration": round(total_dur, 3),
        "segments": all_segments,
    }
    transcript_out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if progress_cb:
        progress_cb(1.0, f"Transcription complete ({len(all_segments)} segments)")
    return result
