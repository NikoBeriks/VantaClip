"""Hardware detection, VRAM/RAM budgeting, and sequential model execution lock.

Optimized for Windows 11 x64, NVIDIA GTX 1660 SUPER (6 GB VRAM), and 16 GB RAM.
"""

from __future__ import annotations

import gc
from functools import lru_cache
import os
import site
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import psutil


def register_cuda_dlls() -> None:
    """Register pip-installed NVIDIA CUDA/cuBLAS/cuDNN DLL directories on Windows."""
    if os.name != "nt":
        return
    roots = list(site.getsitepackages()) + [site.getusersitepackages()]
    base_sp = str(Path(sys.base_prefix) / "Lib" / "site-packages")
    if base_sp not in roots:
        roots.append(base_sp)
    for root in roots:
        nvidia_dir = Path(root) / "nvidia"
        if nvidia_dir.is_dir():
            for bin_dir in nvidia_dir.glob("*/bin"):
                if bin_dir.is_dir():
                    try:
                        os.add_dll_directory(str(bin_dir))
                    except Exception:
                        pass
                    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


@dataclass
class GPUStatus:
    available: bool
    name: str
    vram_total_mb: int
    vram_free_mb: int
    driver_version: str
    cuda_devices: int
    nvenc_h264: bool
    nvenc_hevc: bool
    temperature_c: int = 0
    utilization_pct: int = 0


@dataclass
class SystemStatus:
    os: str
    cpu_cores_physical: int
    cpu_cores_logical: int
    ram_total_gb: float
    ram_available_gb: float
    ram_used_percent: float
    gpu: GPUStatus

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Global lock ensuring heavy GPU models (Whisper CUDA, Vision, local LLM) run sequentially
# so 6 GB VRAM is never oversubscribed.
_GPU_MODEL_LOCK = threading.Lock()


class SequentialGPUSession:
    """Context manager to serialize heavy GPU/VRAM workloads and reclaim memory on exit."""

    def __init__(self, task_name: str):
        self.task_name = task_name

    def __enter__(self) -> SequentialGPUSession:
        _GPU_MODEL_LOCK.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            gc.collect()
            try:
                if 'torch' not in sys.modules:
                    return
                import torch  # type: ignore

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except ImportError:
                pass
        finally:
            _GPU_MODEL_LOCK.release()


def _query_nvidia_smi() -> tuple[str, int, int, str, int, int] | None:
    try:
        env = os.environ.copy()
        if os.name == "nt":
            sys_drive = env.get("SYSTEMDRIVE", "C:")
            env.setdefault("PROGRAMFILES", f"{sys_drive}\\Program Files")
            env.setdefault("PROGRAMW6432", f"{sys_drive}\\Program Files")
            env.setdefault("WINDIR", env.get("SYSTEMROOT", f"{sys_drive}\\Windows"))
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free,driver_version,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            env=env,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        if not out:
            return None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        temp = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        util = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
        return parts[0], int(parts[1]), int(parts[2]), parts[3], temp, util
    except Exception:
        return None


@lru_cache(maxsize=1)
def _check_nvenc_encoders() -> tuple[bool, bool]:
    try:
        out = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return ("h264_nvenc" in out, "hevc_nvenc" in out)
    except Exception:
        return (False, False)


def get_system_status() -> SystemStatus:
    """Return live CPU, RAM, CUDA, and NVENC hardware telemetry."""
    vm = psutil.virtual_memory()
    smi = _query_nvidia_smi()
    cuda_count = 0
    try:
        import ctranslate2

        cuda_count = ctranslate2.get_cuda_device_count()
    except Exception:
        cuda_count = 0

    nvenc_h264, nvenc_hevc = _check_nvenc_encoders()
    if smi:
        gpu = GPUStatus(
            available=True,
            name=smi[0],
            vram_total_mb=smi[1],
            vram_free_mb=smi[2],
            driver_version=smi[3],
            cuda_devices=cuda_count,
            nvenc_h264=nvenc_h264,
            nvenc_hevc=nvenc_hevc,
            temperature_c=smi[4],
            utilization_pct=smi[5],
        )
    else:
        gpu = GPUStatus(
            available=False,
            name="CPU Fallback",
            vram_total_mb=0,
            vram_free_mb=0,
            driver_version="",
            cuda_devices=0,
            nvenc_h264=False,
            nvenc_hevc=False,
        )

    import platform

    return SystemStatus(
        os=f"{platform.system()} {platform.release()}",
        cpu_cores_physical=psutil.cpu_count(logical=False) or 1,
        cpu_cores_logical=psutil.cpu_count(logical=True) or 1,
        ram_total_gb=round(vm.total / (1024**3), 2),
        ram_available_gb=round(vm.available / (1024**3), 2),
        ram_used_percent=vm.percent,
        gpu=gpu,
    )


def pick_whisper_config(preferred_model: str = "medium", use_cuda: bool = True) -> tuple[str, str, str]:
    """Select optimal (model_name, device, compute_type) for GTX 1660 SUPER 6 GB VRAM."""
    status = get_system_status()
    if use_cuda and status.gpu.available and status.gpu.cuda_devices > 0:
        vram_free = status.gpu.vram_free_mb
        # Sequential loading: medium (~1.5 GB in int8_float16) or large-v3-turbo (~1.8 GB in int8_float16)
        model = "medium" if preferred_model == "auto" else preferred_model
        return (model, "cuda", "int8_float16")
    # CPU fallback
    model = "medium" if preferred_model == "auto" else preferred_model
    return (model, "cpu", "int8")
