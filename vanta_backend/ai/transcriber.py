"""Chunked Russian-ready speech transcription with faster-whisper and crash recovery."""

from __future__ import annotations

import gc
import io
import json
import subprocess
import threading
import wave
from pathlib import Path
from typing import Any, BinaryIO, Callable, Union

import numpy as np

from ..core.hardware import SequentialGPUSession, pick_whisper_config, register_cuda_dlls
from ..core.jobs import check_cancelled

CHUNK_SECONDS = 600.0  # 10-minute chunks to bound RAM & enable resume
ProgressCb = Callable[[float, str], None]
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FW_PATCHED = False


def decode_audio_compat(
    input_file: Union[str, Path, BinaryIO],
    sampling_rate: int = 16000,
    split_stereo: bool = False,
) -> Union[np.ndarray, tuple[np.ndarray, np.ndarray]]:
    """Decode audio robustly on Python 3.14 + PyAV 19+ (where metadata_errors was removed),
    with an automatic FFmpeg PCM pipe fallback when PyAV cannot open the input.
    """
    path_str = str(input_file) if isinstance(input_file, (str, Path)) else None
    try:
        import av  # type: ignore[import-untyped]

        resampler = av.audio.resampler.AudioResampler(
            format="s16",
            layout="mono" if not split_stereo else "stereo",
            rate=sampling_rate,
        )
        raw_buffer = io.BytesIO()
        dtype = np.int16
        open_target = path_str if path_str is not None else input_file
        with av.open(open_target, mode="r") as container:
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()
                    dtype = arr.dtype
                    raw_buffer.write(arr.tobytes())
            for resampled in resampler.resample(None):
                arr = resampled.to_ndarray()
                dtype = arr.dtype
                raw_buffer.write(arr.tobytes())
        del resampler
        audio = np.frombuffer(raw_buffer.getbuffer(), dtype=dtype).astype(np.float32) / 32768.0
        if split_stereo:
            return audio[0::2], audio[1::2]
        return audio
    except Exception:
        if path_str is None:
            raise
        channels = "2" if split_stereo else "1"
        raw = subprocess.check_output(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-i", path_str,
                "-vn", "-f", "s16le", "-acodec", "pcm_s16le",
                "-ac", channels, "-ar", str(sampling_rate), "pipe:1",
            ],
            stderr=subprocess.PIPE,
            creationflags=_NO_WINDOW,
        )
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if split_stereo:
            return audio[0::2], audio[1::2]
        return audio


def install_faster_whisper_audio_patch() -> None:
    """Patch faster_whisper.decode_audio so string paths work with PyAV 19+ on Python 3.14."""
    global _FW_PATCHED
    if _FW_PATCHED:
        return
    try:
        import faster_whisper.audio as fwa  # type: ignore[import-untyped]
        import faster_whisper.transcribe as fwt  # type: ignore[import-untyped]

        orig_decode = fwa.decode_audio

        def _patched_decode(input_file, sampling_rate=16000, split_stereo=False):
            try:
                return orig_decode(input_file, sampling_rate=sampling_rate, split_stereo=split_stereo)
            except TypeError as exc:
                if "metadata_errors" in str(exc):
                    return decode_audio_compat(input_file, sampling_rate=sampling_rate, split_stereo=split_stereo)
                raise

        fwa.decode_audio = _patched_decode
        fwt.decode_audio = _patched_decode
        _FW_PATCHED = True
    except Exception:
        pass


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
    cancel_event: threading.Event | None = None,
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
        check_cancelled(cancel_event)
        register_cuda_dlls()
        install_faster_whisper_audio_patch()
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
                    check_cancelled(cancel_event)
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
