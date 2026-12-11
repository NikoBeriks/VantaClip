"""Chat timeline analysis for Twitch/Kick chat JSON with reaction categorization."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

LAUGH_RE = re.compile(
    r"(ахах|хаха|хех|лол|кек|ор+|ржу|kekw|lul|omegalul|lmao|rofl|ахха|\){3,})",
    re.IGNORECASE,
)
HYPE_SHOCK_RE = re.compile(
    r"(пздц|жесть|имба|красава|легенда|шок|офигеть|gg|clutch|pog|wtf|rip|no way|insane|ez|\?{2,}|!{2,})",
    re.IGNORECASE,
)


def analyze_chat_heatmap(chat_path: Path, duration: float, bucket_sec: float = 10.0) -> list[dict[str, Any]]:
    """Compute per-bucket message velocity, laugh density, shock/hype density, and samples."""
    if not chat_path.exists():
        return []
    try:
        messages = json.loads(chat_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not messages:
        return []

    max_t = max(duration, max((float(m.get("offset_sec", 0.0)) for m in messages), default=0.0), bucket_sec)
    n_buckets = max(1, int(math.ceil(max_t / bucket_sec)))
    counts = [0] * n_buckets
    laughs = [0] * n_buckets
    hypes = [0] * n_buckets
    emotes_cnt = [0] * n_buckets
    samples: list[list[str]] = [[] for _ in range(n_buckets)]

    for msg in messages:
        t = float(msg.get("offset_sec", 0.0))
        if t < 0:
            continue
        idx = min(int(t // bucket_sec), n_buckets - 1)
        counts[idx] += 1
        txt = str(msg.get("text", ""))
        em = int(msg.get("emotes", 0))
        emotes_cnt[idx] += em
        if LAUGH_RE.search(txt):
            laughs[idx] += 1
        if HYPE_SHOCK_RE.search(txt) or em > 0:
            hypes[idx] += 1
        if len(samples[idx]) < 5 and txt:
            samples[idx].append(txt[:80])

    avg_c = sum(counts) / max(len(counts), 1)
    max_c = max(counts) or 1
    buckets: list[dict[str, Any]] = []
    for i in range(n_buckets):
        c = counts[i]
        l_cnt = laughs[i]
        h_cnt = hypes[i]
        r_total = l_cnt + h_cnt
        spike = (c / max(avg_c, 1.0)) * 0.6 + (r_total / max(c, 1)) * 0.4 if c > 0 else 0.0
        buckets.append(
            {
                "start": i * bucket_sec,
                "end": (i + 1) * bucket_sec,
                "count": c,
                "reactions": r_total,
                "laughs": l_cnt,
                "hypes": h_cnt,
                "emotes": emotes_cnt[i],
                "norm_intensity": round(min(1.0, (c / max_c) * 0.65 + (spike / 4.0) * 0.35), 3),
                "samples": samples[i],
            }
        )
    return buckets
