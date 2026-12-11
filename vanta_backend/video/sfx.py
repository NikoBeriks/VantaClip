"""Clean-room procedural sound effects generator (royalty-free WAV synthesis)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from ..config import SFX_DIR, ensure_dirs


def _write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> Path:
    pcm = np.clip(samples * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def ensure_sfx_pack() -> dict[str, Path]:
    """Generate clean-room SFX WAVs if missing and return their paths."""
    ensure_dirs()
    sr = 44100
    pack: dict[str, Path] = {}

    whoosh = SFX_DIR / "whoosh.wav"
    if not whoosh.exists():
        t = np.linspace(0, 0.28, int(sr * 0.28), endpoint=False)
        rng = np.random.default_rng(42)
        noise = rng.normal(0, 0.35, len(t))
        env = np.sin(np.pi * t / 0.28) ** 1.5
        kernel = np.ones(18) / 18.0
        soft = np.convolve(noise, kernel, mode="same") * env
        _write_wav(whoosh, soft, sr)
    pack["whoosh"] = whoosh

    pop = SFX_DIR / "pop.wav"
    if not pop.exists():
        t = np.linspace(0, 0.09, int(sr * 0.09), endpoint=False)
        freq = 320.0 + 480.0 * np.exp(-t * 35.0)
        sig = np.sin(2 * np.pi * freq * t) * np.exp(-t * 42.0) * 0.5
        _write_wav(pop, sig, sr)
    pack["pop"] = pop

    impact = SFX_DIR / "impact.wav"
    if not impact.exists():
        t = np.linspace(0, 0.35, int(sr * 0.35), endpoint=False)
        freq = 110.0 * np.exp(-t * 8.0) + 42.0
        sig = np.sin(2 * np.pi * freq * t) * np.exp(-t * 9.5) * 0.65
        _write_wav(impact, sig, sr)
    pack["impact"] = impact

    riser = SFX_DIR / "riser.wav"
    if not riser.exists():
        t = np.linspace(0, 0.55, int(sr * 0.55), endpoint=False)
        freq = 180.0 + 950.0 * (t / 0.55) ** 2
        phase = 2 * np.pi * np.cumsum(freq) / sr
        env = (t / 0.55) ** 1.4 * np.exp(-np.maximum(0.0, t - 0.48) * 35.0)
        sig = np.sin(phase) * env * 0.35
        _write_wav(riser, sig, sr)
    pack["riser"] = riser

    ding = SFX_DIR / "ding.wav"
    if not ding.exists():
        t = np.linspace(0, 0.40, int(sr * 0.40), endpoint=False)
        sig = (np.sin(2 * np.pi * 1046.5 * t) * 0.4 + np.sin(2 * np.pi * 1568.0 * t) * 0.25) * np.exp(-t * 8.5)
        _write_wav(ding, sig, sr)
    pack["ding"] = ding

    return pack
