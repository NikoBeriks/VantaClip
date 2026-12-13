"""Offline regression scenarios for independent acceptance. No provider or media needed."""
from vanta_backend.ai import moment_semantics as mi


def discover(rows, events=(), seeds=(), preferences=None):
    segments = [dict(start=t, end=t+4, text=text) for t, text in rows]
    batch, _ = mi.discover(segments, events, seeds, 360, 10, preferences or {}, lambda: None)
    return batch


def story():
    return discover([
        (96, "Однажды в детстве я потерял собаку."),
        (114, "Дело было в деревне у бабушки."),
        (121, "Потом мы с друзьями ходили по полям."),
        (145, "Но тут я услышал за дверью тихий звук."),
        (165, "Оказалось, она сама пришла домой."),
        (185, "В итоге мы нашли её на кухне."),
        (190, "Я до сих пор помню, как друг поддержал меня."),
    ])[0]


def test_quiet_story_across_seam_preserves_setup_and_reaction():
    item, error = mi.finalize(story(), None, {})
    assert error is None and item["start"] <= 96 and item["end"] >= 194
    assert {"story", "heartfelt"} <= set(item["categories"])
    assert item["director"]["style"] == "calm"
    assert item["axes"]["visual"] is None
    assert len(item["axes"]) == 14 and item["context"]["participants"] == []
    ids = {e["id"] for e in item["evidence"]}
    assert set(item["beats"].values()) <= ids
    assert all(set(refs) <= ids for refs in item["axis_evidence"].values())


def test_no_minimum_despite_loud_routine_and_high_seed_score():
    events = [dict(start=6, end=7, modality=k, label=k, confidence=1)
              for k in ("audio_event", "chat", "visual")]
    rows = [(0, "Убил одного. Убил ещё одного."), (6, "Аааа!"), (12, "Ставлю блоки. Строю дом.")]
    batch = discover(rows, events, [dict(start=0, end=19, score=100)])
    assert batch and not any(mi.finalize(c, None, {})[0] for c in batch)


def test_open_thread_and_silent_spike_do_not_pass_locally():
    for batch in (discover([(110, "Однажды в детстве я встретил друга."), (121, "Потом мы пошли...")]),
                  discover([], [dict(start=3, end=4, modality="visual", label="scene cut")],
                           [dict(start=1, end=14, score=99)])):
        assert batch and all(mi.finalize(c, None, {})[1] for c in batch)


def test_references_and_context_gate_override_model_and_preferences():
    c = story()
    refs = [c["evidence"][0]["id"], c["evidence"][-1]["id"]]
    ev = dict(reject=False, scores=[4]*14, categories=["story"], refs=refs,
              reason="Завязка и развязка", title="Домой")
    assert mi.finalize(c, ev, {})[0]
    for bad in (dict(refs=["b0", "bogus"]), dict(refs=["b0", "b0"]),
                dict(scores=[True]*14), dict(categories=["unknown"]), dict(reject=True)):
        assert mi.finalize(c, {**ev, **bad}, {})[0] is None
    ev["scores"][mi.AXES.index("standalone")] = 1
    assert mi.finalize(c, ev, {"category:story": 1})[0] is None


def test_preference_separation_duplicate_and_cold_start():
    rows = [dict(project_id="p", clip_id=str(i), features=dict(v2=dict(
        start_ms=i, overall=5, interest=5, editing_score=1, reasons=["Плохие субтитры"],
        content=["category:story"], editing=["subtitle:clean", "zoom:on"]))) for i in range(3)]
    assert not mi.preference_profile(rows[:2] + [rows[0]])
    weights = mi.preference_profile(rows)
    assert 0 < weights["category:story"] < .4
    assert weights["subtitle:clean"] < 0 and "zoom:on" not in weights
    axes = dict.fromkeys(mi.AXES, 3)
    assert mi.weighted(axes, ["epic"], 18, weights) == mi.weighted(axes, ["epic"], 18)
    assert not mi.director(["funny", "sad"], weights)["sfx"]


def test_long_caption_uses_only_observed_word_times():
    from vanta_backend.native.clipmaster import caption_phrases
    words = [dict(word=f"слово{i}", start=i, end=i+.5) for i in range(24)]
    row = dict(start=0, end=24, words=words, text=" ".join(w["word"] for w in words))
    phrases = caption_phrases(row)
    assert len(phrases) > 1 and all(len(p["text"]) <= 128 for p in phrases)
    assert " ".join(p["text"] for p in phrases) == row["text"]
    assert all(p["end"] in {w["end"] for w in words} for p in phrases)
    row["text"] += " лишнее"
    assert caption_phrases(row) == [row]
