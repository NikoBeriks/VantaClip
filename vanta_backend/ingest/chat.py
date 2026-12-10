"""Chat timeline analysis for Twitch/Kick chat JSON."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

REACTION_PATTERNS = re.compile(
    r"(ахах|хаха|хех|лол|кек|ор+|пздц|жесть|имба|красава|gg|clutch|kekw|lul|omegalul|pog|wtf|rip|\?{2,}|!{2,})",
    re.IGNORECASE,
)


def analyze_chat_heatmap(chat_path: Path, duration: float, bucket_sec: float = 10.0) -> list[dict[str, Any]]:
    """Compute per-bucket message velocity and reaction density."""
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
    reactions = [0] * n_buckets
    samples: list[list[str]] = [[] for _ in range(n_buckets)]

    for msg in messages:
        t = float(msg.get("offset_sec", 0.0))
        if t < 0:
            continue
        idx = min(int(t // bucket_sec), n_buckets - 1)
        counts[idx] += 1
        txt = str(msg.get("text", ""))
        if REACTION_PATTERNS.search(txt) or int(msg.get("emotes", 0)) > 0:
            reactions[idx] += 1
        if len(samples[idx]) < 5 and txt:
            samples[idx].append(txt[:80])

    avg_c = sum(counts) / max(len(counts), 1)
    max_c = max(counts) or 1
    buckets: list[dict[str, Any]] = []
    for i in range(n_buckets):
        c = counts[i]
        r = reactions[i]
        spike = (c / max(avg_c, 1.0)) * 0.6 + (r / max(c, 1)) * 0.4 if c > 0 else 0.0
        buckets.append(
            {
                "start": i * bucket_sec,
                "end": (i + 1) * bucket_sec,
                "count": c,
                "reactions": r,
                "norm_intensity": round(min(1.0, (c / max_c) * 0.7 + (spike / 4.0) * 0.3), 3),
                "samples": samples[i],
            }
        )
    return buckets
