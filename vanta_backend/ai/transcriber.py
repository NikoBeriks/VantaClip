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


class SpeechSession:
    """Hold one CTranslate2 model over successive analysis windows. No global VRAM cache."""
    def __init__(self, preferred_model="medium", use_cuda=True, allow_cpu=True):
        self.model = None
        self.name = "medium" if preferred_model == "auto" else preferred_model
        self.use_cuda, self.allow_cpu = use_cuda, allow_cpu
        self.device = "cached"
        self.batch = 1
        self.lock = SequentialGPUSession("Whisper")

    def __enter__(self):
        self.lock.__enter__()
        return self

    def __exit__(self, *exc):
        self.model = None
        self.lock.__exit__(*exc)

    def load(self, notify, fallback=False):
        from ..core.resources import limits, guard
        from ..core.hardware import _query_nvidia_smi
        guard()
        register_cuda_dlls()
        install_faster_whisper_audio_patch()
        from faster_whisper import WhisperModel
        name, device, compute = pick_whisper_config(self.name, self.use_cuda and not fallback)
        gpu = _query_nvidia_smi() if device == "cuda" else None
        if gpu and gpu[2] < 1800:
            device, compute = "cpu", "int8"
        if device == "cpu" and self.use_cuda:
            if not self.allow_cpu:
                raise RuntimeError("CUDA недоступна. Разрешите резервный режим CPU или освободите видеопамять.")
            notify("CUDA недоступна или мало VRAM. Whisper " + name + " продолжит на CPU.")
        else:
            notify(f"Whisper {name} · {device} · {compute}")
        self.device = device
        self.batch = min(limits()[1], 8 if gpu and gpu[2] >= 4800 else 4 if gpu and gpu[2] >= 3400 else 1)
        self.model = WhisperModel(name, device=device, compute_type=compute, cpu_threads=limits()[2])

    def recognize(self, audio, language, notify, cancel):
        from ..core.resources import guard
        from ..core.hardware import _query_nvidia_smi
        guard(cancel, notify)
        while True:
            check_cancelled(cancel)
            try:
                if self.model is None:
                    self.load(notify)
                gpu = _query_nvidia_smi() if self.device == "cuda" else None
                if gpu and gpu[2] < 900:
                    self.batch = 1
                runner = self.model
                options = {}
                if self.batch > 1:
                    from faster_whisper import BatchedInferencePipeline
                    runner = BatchedInferencePipeline(model=self.model)
                    options["batch_size"] = self.batch
                notify(f"Whisper {self.name} · {self.device.upper()} · batch {self.batch}")
                segments, info = runner.transcribe(audio, language=None if language == "auto" else language,
                    beam_size=5, word_timestamps=True, vad_filter=True,
                    vad_parameters={"min_silence_duration_ms":400, "min_speech_duration_ms":80,
                                    "speech_pad_ms":350}, **options)
                items = []
                for item in segments:
                    check_cancelled(cancel)
                    items.append(item)
                return items, info.language
            except (RuntimeError, MemoryError) as exc:
                from ..core.jobs import JobCancelledError
                if isinstance(exc, JobCancelledError) or self.device != "cuda":
                    raise
                if self.model is not None and self.batch > 1 and "memory" in str(exc).lower():
                    runner = segments = None
                    self.batch //= 2
                    continue
            runner = segments = self.model = None
            gc.collect()
            self.load(notify, fallback=True)


def transcribe_audio_chunked(
    audio_path: Path, project_dir: Path, preferred_model: str = "medium",
    language: str | None = "ru", use_cuda: bool = True, progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None, session: SpeechSession | None = None,
    allow_cpu: bool = True, identity: str | None = None,
) -> dict[str, Any]:
    from contextlib import nullcontext
    from ..native.bridge import atomic
    from ..native import media
    from hashlib import sha256
    stat = audio_path.stat()
    key = sha256(json.dumps([identity or [stat.st_size, stat.st_mtime_ns], preferred_model, language, 2]).encode()).hexdigest()
    total = get_wav_duration(audio_path)
    output = media.local(project_dir / "transcript.json")

    def read(path, legacy=False):
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data.get("segments"), list):
                    return
                if data.get("cache_key") == key or (legacy and "cache_key" not in data and
                    data.get("model") == preferred_model and language in ("auto", None, data.get("language"))
                    and abs(data.get("duration",0)-total) < .1 and path.stat().st_mtime_ns >= stat.st_mtime_ns):
                    return data
        except (ValueError, TypeError, AttributeError):
            return

    cached = read(output, not identity)
    if cached:
        if progress_cb:
            progress_cb(1, "Транскрипт загружен из кэша")
        return cached
    chunks = media.local(project_dir / "transcript_chunks")
    chunks.mkdir(exist_ok=True)
    count = max(1, int(np.ceil(total/CHUNK_SECONDS)))
    all_segments = []
    detected = language
    with (nullcontext(session) if session else SpeechSession(preferred_model,use_cuda,allow_cpu)) as engine:
        for idx in range(count):
            check_cancelled(cancel_event)
            path = media.local(chunks / f"chunk_{idx:04d}.json")
            data = read(path)
            if not data:
                offset = idx * CHUNK_SECONDS
                audio, _ = _read_wav_chunk(audio_path, offset, CHUNK_SECONDS)

                def notify(msg):
                    if progress_cb:
                        progress_cb(idx/count, f"{idx+1}/{count} · {msg}")

                segments, detected = engine.recognize(audio,language,notify,cancel_event)
                rows = [dict(start=round(offset+s.start,3), end=round(offset+s.end,3), text=s.text.strip(),
                             words=[dict(word=w.word,start=round(offset+w.start,3),end=round(offset+w.end,3),
                                         prob=round(float(w.probability),3)) for w in s.words or []]) for s in segments]
                data = dict(segments=rows, language=detected, cache_key=key)
                atomic(path,json.dumps(data,ensure_ascii=False).encode())
                del audio
            all_segments.extend(data["segments"])
            detected = data.get("language") or detected
            if progress_cb:
                progress_cb((idx+1)/count, f"Речь · {idx+1}/{count} · {engine.device.upper()}")
        result = dict(language=detected, model=engine.name, device=engine.device,
                      duration=round(total,3), segments=all_segments, cache_key=key)
    atomic(output,json.dumps(result,ensure_ascii=False).encode())
    return result
