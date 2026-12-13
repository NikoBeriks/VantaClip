"""One heavy worker, bounded child processes and sampled, locally persisted telemetry."""
from contextlib import contextmanager
import json
import shutil
import threading
import time

import psutil

from ..config import DATA_DIR
from .hardware import _query_nvidia_smi
from .jobs import _connect, check_cancelled

# HLS workers, Whisper batch ceiling, FFmpeg CPU threads, foreground headroom in GiB.
MODES = {"max": (4, 8, 8, 2), "balanced": (2, 4, 4, 2.5),
         "background": (1, 2, 2, 3), "eco": (1, 1, 1, 3.5)}
_local = threading.local()


def limits():
    return MODES.get(getattr(_local, "mode", ""), MODES["balanced"])


@contextmanager
def profile(mode):
    previous = getattr(_local, "mode", "balanced")
    _local.mode = mode if mode in MODES else "balanced"
    try:
        yield
    finally:
        _local.mode = previous


def guard(cancel=None, wait=None, min_ram_gb=None):
    threshold = limits()[3] if min_ram_gb is None else float(min_ram_gb)
    for attempt in range(31):
        check_cancelled(cancel)
        if shutil.disk_usage(DATA_DIR).free < 512 * 1024**2:
            raise RuntimeError("low_disk")
        if psutil.virtual_memory().available >= threshold * 1024**3:
            return
        if not wait or attempt == 30:
            raise RuntimeError("low_ram")
        wait("Ожидание свободной памяти · low_ram")
        time.sleep(1)


def sample(previous):
    now = time.monotonic()
    proc = psutil.Process()
    children = proc.children(recursive=True)
    rss = 0
    for p in [proc, *children]:
        try:
            rss += p.memory_info().rss
        except psutil.Error:
            pass
    net = psutil.net_io_counters()
    traffic = net.bytes_recv + net.bytes_sent
    data = dict(rss_mb=round(rss/2**20), available_mb=round(psutil.virtual_memory().available/2**20),
                processes=len(children)+1, disk_free_mb=shutil.disk_usage(DATA_DIR).free//2**20,
                cpu_pct=psutil.cpu_percent())
    if previous:
        data["network_mbps"] = round(max(0,traffic-previous[1])*8/1e6/max(.01, now-previous[0]), 2)
    gpu = _query_nvidia_smi()
    if gpu:
        data.update(vram_mb=gpu[1]-gpu[2], gpu_pct=gpu[5])
    return data, (now, traffic)


@contextmanager
def observe(store, jid, mode):
    _local.mode = mode if mode in MODES else "balanced"
    start = time.monotonic()
    stop = threading.Event()
    metrics = dict(mode=_local.mode, peaks={}, stages={}, samples=0)
    previous = None
    def track():
        nonlocal previous
        psutil.cpu_percent()
        while not stop.is_set():
            try:
                current, previous = sample(previous)
                metrics.update(current=current, samples=metrics["samples"]+1)
                for k, v in current.items():
                    reduce = min if k in ("available_mb","disk_free_mb") else max
                    metrics["peaks"][k] = reduce(metrics["peaks"].get(k,v),v)
                save()
            except (OSError, psutil.Error):
                pass
            stop.wait(3)

    def save():
        metrics["elapsed"] = round(time.monotonic()-start,1)
        with _connect(store.db_path) as db:
            db.execute("INSERT OR REPLACE INTO job_metrics VALUES(?, ?)",(jid,json.dumps(metrics)))

    sampler = threading.Thread(target=track, daemon=True)
    sampler.start()
    try:
        yield metrics
    finally:
        stop.set()
        sampler.join()
        save()
        _local.mode = "balanced"


def stage(name):
    state = getattr(_local, "timing", None)
    if state:
        metrics, prev, started = state
        now = time.monotonic()
        metrics["stages"][prev] = round(metrics["stages"].get(prev,0)+now-started, 3)
        _local.timing = (metrics,name,now)


def measured(store, jid, settings, fn, *args, **kwargs):
    with observe(store, jid, settings.get("performance_mode", "balanced")) as metrics:
        _local.timing = (metrics,"init",time.monotonic())
        try:
            return fn(*args, **kwargs)
        finally:
            stage("done")
            _local.timing = None
