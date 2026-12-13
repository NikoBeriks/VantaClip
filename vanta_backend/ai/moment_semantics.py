"""ClipMaster's bounded semantic pass. Times here are absolute source seconds."""
from bisect import bisect_left, bisect_right
from collections import Counter
from functools import lru_cache
import re

MAX_DESKTOP_SEGMENTS = 1200  # 300 seconds, up to four ASR segments per second
CATEGORIES = ("story", "funny", "sad", "heartfelt", "dialogue", "epic", "emotional", "unexpected", "insight")
AXES = ("meaning", "humor", "emotion", "integrity", "surprise", "originality", "standalone",
        "retention", "reaction", "visual", "opening", "climax", "ending", "editability")
WEIGHTS = {
    "story": dict(integrity=4, opening=2, climax=3, ending=3),
    "funny": dict(humor=4, surprise=3, reaction=2, climax=2),
    "sad": dict(emotion=4, integrity=3, ending=3),
    "heartfelt": dict(emotion=4, integrity=3, meaning=4),
    "dialogue": dict(standalone=4, opening=2, ending=3),
    "epic": dict(originality=4, visual=3, reaction=2, climax=3),
    "emotional": dict(emotion=4, reaction=3),
    "unexpected": dict(originality=3, surprise=4),
    "insight": dict(meaning=5, standalone=4, originality=3),
}
PATTERNS = {
    "setup": r"однажды|в детстве|помню,? как|был[аи]? (?:такой )?случай|расскажу|как-то раз|когда я был|истори[яю] про|one day|when i was|i remember",
    "context": r"потому что|дело в том|тогда мы|в то время|дело было|because|back then",
    "development": r"потом|дальше|после этого|затем|на следующий|and then|later",
    "conflict": r"однако|проблема|но тут|вдруг|испугал|страшно|потерял|except|suddenly",
    "turn": r"\bоказал[аои](?:сь|ся)|на самом деле|\bи тут (?!(?:стол|у нас|вот|еще)\b)|внезапно|представляешь|вместо|не ожидал|вот это поворот|turns out|instead",
    "resolution": r"в итоге|закончил[ао]|с тех пор|так и жив|в конце концов|в результате|теперь я|так я понял|ever since|finally|in the end",
    "reaction": r"не верю|ничего себе|жесть|капец|офиге|охрене|в смысле|ахаха|хо-хо-хо|вот это да|да ладно|серьезно\?|ахах|обалдеть|no way|oh wow",
    "funny": r"ахах|х[ао]-х[ао]-х[ао]|орнул|кекнул|шутк|смешн|ржу|угар|ирони|перепутал|оговорил|хохот|прикол|пошутил|смеял|joke|hilarious|laugh",
    "sad": r"груст|скучаю|больно вспоминать|(?<!я )\bумер(?:ла|ли)?\b|(?<!до )\bслез(?:ы|а|у|ами|ах)?\b|тоску|больше нет|плака|i miss|heartbroken",
    "heartfelt": r"благодар(?:ен|на|ю)\b|помог мне|поддержал|горжусь|люблю|трогат|ностальг|от всего сердца|до сих пор помню|grateful|proud of",
    "emotional": r"счастлив|в восторге|разочаров|обидно|испугал|мне страшно|нечестно|бесит|боюсь|возмущ|отлегло|радост|я в шоке|terrified|relieved",
    "question": r"\?|чат спрашивает|вопрос из чата|как считаешь|почему ты|что думаешь|what if",
    "dialogue": r"не соглас|возраж|ты же сказал|я считаю|скажи честно|по-твоему|спорим|disagree",
    "epic": r"клатч|затащил|вантап|камбэк|камбек|один против|эйс\b|мировой рекорд|на последней секунде|невероятн[а-я]* побед|баг\b|clutch|1v[345]|world record",
    "insight": r"советую|интересный факт|знаете ли вы|я понял|главное в жизни|секрет в том|мораль|важно понять|my advice|i realized",
    "praise": r"гениальн|шикарн|прекрасн|потрясающ|аплодирую|спасибо огромное|лучший план",
    "contrast": r"ну (?:да|зато)|конечно|никто же|опять|зато|а там|как всегда|ожидаемо",
    "fail": r"(?:ноль|0) (?:кил|фраг)|промазал|слил|врезал|упал|забыл|тупанул|не попал|фейл|опоздал",
    "gameplay": r"флеш[ке]|мид\b|awp|раунд|смок|читер|фраг|спавн|тиммейт|банит|телепорт|затащи",
    "routine": r"убил|килл|фраг|стро[ию]|блок[аи]?|копаю|крафт|лут|перезаря|минус один|фармлю|спавню|killed|building|mining",
}
MATCH = {k: re.compile(v, re.I) for k, v in PATTERNS.items()}
STAGES = ("setup", "context", "development", "conflict", "turn", "resolution", "reaction")
REASONS = dict(story="Есть завязка и развитие рассказа", funny="Возможная шутка с контекстом",
               sad="Личная тема с признаками грусти", heartfelt="Личный рассказ о чувствах",
               dialogue="Вопрос или спор с продолжением", epic="Необычный игровой эпизод",
               emotional="Эмоциональная реплика в контексте", unexpected="Поворот событий",
               insight="Мысль с объяснением")
TOKEN = re.compile(r"[а-яёa-z0-9]+", re.I)


@lru_cache(maxsize=256)
def tags(text):
    text = text.casefold().replace("ё", "е")
    return frozenset(k for k, p in MATCH.items() if p.search(text))


def duration_band(seconds):
    return "short" if seconds < 20 else "regular" if seconds < 60 else "long" if seconds <= 180 else "extended"


def weighted(axes, categories, seconds, preferences=None):
    weights = dict(meaning=3, standalone=3, integrity=2, ending=2)
    for category in categories:
        for name, value in WEIGHTS.get(category, {}).items():
            weights[name] = max(weights.get(name, 1), value)
    # Unknown contributes no points and never increases the remaining weights.
    base = 25 * sum((axes.get(k) or 0)*weights.get(k, 1) for k in AXES) / sum(weights.get(k, 1) for k in AXES)
    prefs = preferences or {}
    bias = sum(prefs.get("category:"+k, 0) for k in categories)/max(1, len(categories))
    delta = 4*bias + 2*prefs.get("duration:"+duration_band(seconds), 0)
    return round(max(0, min(100, base + delta)), 2)


def _sample(rows, limit):
    if len(rows) <= limit:
        return rows
    return [rows[round(i*(len(rows)-1)/(limit-1))] for i in range(limit)]


def _speech(row):
    words = row.get("words") or []
    return dict(start=row["start"], end=row["end"], kind="asr", text=row["text"].strip()[:160],
                **({"speaker": str(row["speaker"])[:32]} if row.get("speaker") else {}),
                **({"words": [words[0].get("start"), words[-1].get("end")]} if words else {}))


def _describe(rows, events, start, end):
    facts, marks, pauses = [], {}, []
    prev = None
    for row in rows:
        obs = _speech(row)
        if prev is not None and row["start"]-prev >= .65:
            pauses.append([prev, row["start"]])
        prev = row["end"]
        for key in tags(row["text"]):
            if key not in marks or key in ("resolution", "reaction"):
                marks[key] = obs
        facts.append(obs)
    # Keep both ends and the plot beats even when a long story needs summarising.
    chosen = [facts[0], facts[-1]] if facts else []
    chosen += [marks[k] for k in STAGES if k in marks]
    chosen += [marks[k] for k in CATEGORIES + ("question",) if k in marks]
    chosen += _sample(facts, 10)
    unique = []
    for obs in chosen:
        if obs not in unique and len(unique) < 12:
            unique.append(obs)
    unique.sort(key=lambda e: e["start"])
    seen = set()
    for event in events:
        kind = event["modality"]
        if kind in seen or kind == "vad" or event["start"] < start or event["end"] > end:
            continue
        label = (event.get("metadata") or {}).get("text") or event.get("label")
        if label and event["start"] < event["end"]:
            seen.add(kind)
            unique.append(dict(kind=kind, start=event["start"], end=event["end"], text=str(label)[:72]))
    for i, obs in enumerate(unique):
        obs["id"] = f"b{i}"
    beats = {k: obs["id"] for k, obs in marks.items() if k in STAGES and "id" in obs}
    return unique, beats, pauses[:6], set(marks), len(facts) > sum(e["kind"] == "asr" for e in unique)


def _local(rows, evidence, beats, flags, pause=False):
    # Irony needs a contradiction. Game vocabulary or praise alone is weak evidence.
    ironic = ("contrast" in flags and
              ("praise" in flags and bool(flags & {"fail", "gameplay"}) or
               "fail" in flags and "gameplay" in flags and
               any(re.search(r"\b(?:я|мне|меня)\b", r["text"], re.I) for r in rows)))
    if ironic:
        flags = flags | {"funny", "turn"}
    words = TOKEN.findall(" ".join(r["text"] for r in rows).casefold())
    unique = len(set(words))
    story = "setup" in beats
    closed = story and "resolution" in beats and int(beats["setup"][1:]) < int(beats["resolution"][1:])
    dialogue = "question" in flags and len(rows) > 1 and "?" not in rows[-1]["text"]
    emotional = flags & {"sad", "heartfelt", "emotional"}
    twist = "turn" in flags
    dispute = "dialogue" in flags
    flags = flags | ({"dialogue"} if dialogue else set()) | ({"story"} if story else set())
    cats = [k for k in CATEGORIES if k in flags or k == "unexpected" and twist]
    kinds = {e["kind"] for e in evidence}
    visual = bool(kinds & {"scene", "visual", "ocr", "game"})
    reaction = "reaction" in flags
    developed = bool(flags & {"context", "development", "conflict"})
    dense = unique >= 8 and unique / max(1, len(words)) >= .32
    complete = bool(rows and re.search(r'[.!?…]["»]?\s*$', rows[-1]["text"])) and not rows[-1]["text"].rstrip().endswith(("...", "…", "?"))
    # Long narratives can repeat names and settings, but still need distinct
    # utterances and an ordered ending. Repeated chat and shouts cannot qualify.
    if closed and len(rows) >= 8 and unique >= 20 and (twist or emotional or developed):
        dense |= len({re.sub(r"\d+", "", r["text"].casefold()) for r in rows}) >= 4
    if rows and pause and not re.search(r"(?:[?…,:-]|\.\.\.|\b(?:и|а|но|или|чтобы|что|как|в|на|с|из|это))\s*$", rows[-1]["text"], re.I):
        complete = True
    exchange = len(rows) >= 3 and reaction and bool(flags & {"gameplay", "fail", "conflict"})
    # A fear exclamation may match both conflict and emotion. Count the
    # development only when a different utterance supports it.
    emotional_context = any(
        tags(r["text"]) & {"development","context","turn","insight","resolution"}
        or ("conflict" in tags(r["text"]) and not tags(r["text"]) & emotional)
        for r in rows)
    response = dialogue and any("question" in tags(r["text"]) and
        any(tags(t["text"]) & {"reaction","turn","context","dialogue","emotional","funny"}
            for t in rows[j+1:j+3]) for j,r in enumerate(rows[:-1]))
    if not closed and not ironic and not visual and not dispute and not response and "dialogue" in cats:
        cats.remove("dialogue")
    value = (closed and (developed or twist or emotional) or
             emotional and (emotional_context or exchange) or
             "funny" in flags and (twist or reaction or dialogue) or
             response and (twist or dispute or "context" in flags or (reaction and bool(emotional or "fail" in flags))) or
             "epic" in flags and (twist or reaction) and visual or
             "insight" in flags and developed or twist and (reaction or (developed and visual)))
    reason = None
    if pause and not closed and not ironic and not visual and not response and not twist and not exchange and not emotional_context:
        value = False
    if not dense or not cats or not value:
        reason = "Недостаточно смысловых признаков, рутина или повтор"
    if (story and not closed) or not complete or len(rows) < 2:
        reason = "Не подтверждены завязка и завершение мысли"
    if "routine" in flags and not (closed or emotional or "funny" in flags or "epic" in flags or "insight" in flags):
        reason = "Рутинные игровые действия"
    axes = dict(meaning=3 if value else 1, humor=3 if "funny" in flags else None,
                emotion=3 if emotional else None, integrity=4 if closed else 2 if complete else 1,
                surprise=3 if twist else None, originality=2 if twist or "epic" in flags else None,
                standalone=3 if complete and dense else 1, retention=3 if twist and complete else 2,
                reaction=2 if reaction else None, visual=2 if visual else None,
                opening=3 if story or dialogue else 2, climax=3 if twist else 2 if closed else None,
                ending=3 if complete else 1, editability=3 if complete and len(rows) > 1 else 1)
    return cats, axes, reason


def discover(segments, events, seeds, duration, limit, preferences, check, categories=None):
    """Scan all ASR, including low-energy regions absent from detector top-k."""
    rows = sorted((r for r in segments if r.get("text", "").strip() and 0 <= r["start"] < r["end"] <= duration),
                  key=lambda r: r["start"])
    starts = [r["start"] for r in rows]
    events = sorted(events, key=lambda e: e["start"])
    times = [e["start"] for e in events]
    pool, dropped = {}, Counter()

    def offer(lo, hi, seed=None, narrative=False, resolved=False):
        a, b = max(0, lo-.18), min(duration, hi+.38)
        if narrative and hi-lo <= 300 and b-a > 300:
            a,b = lo,hi
        # Padding must not pull the next unrelated sentence into the story.
        k = bisect_left(starts, hi)
        if k < len(rows):
            b = min(b, starts[k])
        k = bisect_left(starts, lo)
        if k and rows[k-1]["end"] <= lo:
            a = max(a, rows[k-1]["end"])
        i = bisect_left(starts, a)
        while i and rows[i-1]["end"] > a:
            i -= 1
            a = rows[i]["start"]
        j = bisect_left(starts, b)
        while j and rows[j-1]["end"] > b:
            b = rows[j-1]["end"]
            j = bisect_left(starts, b)
        a, b = round(a, 3), round(b, 3)
        if b-a < 1 or b-a > 300 or ((a, b) in pool and not narrative) or j-i > MAX_DESKTOP_SEGMENTS:
            return
        part = rows[i:j]
        nearby = events[bisect_left(times, a):bisect_left(times, b)]
        evidence, beats, pauses, flags, sampled = _describe(part, nearby, a, b)
        if not evidence:
            return
        pause = (starts[j] if j < len(rows) else duration) - b >= .45
        cats, axes, rejection = _local(part, evidence, beats, flags, pause)
        if narrative and not resolved:
            rejection = "Нет подтверждённой развязки"
        if (not narrative and any(y-x > 12 for x, y in pauses)
                and not any(e["kind"] in {"ocr", "game"} for e in evidence)):
            rejection = "Длинная пауза без подтверждённого события"
        if rejection:
            dropped[rejection] += 1
        score = weighted(axes, cats, b-a, preferences)
        text = " ".join(r["text"] for r in part)
        participants = list(dict.fromkeys(e["speaker"] for e in evidence if "speaker" in e))[:5]
        topics = Counter(w for w in TOKEN.findall(text.casefold()) if len(w) >= 6).most_common(4)
        context = dict(participants=participants, topics=[w for w, _ in topics],
                       before=rows[i-1]["text"][-96:] if i else "", after=rows[j]["text"][:96] if j < len(rows) else "",
                       open_story="setup" in beats and "resolution" not in beats, sampled=sampled)
        hint = min(3, len({e["kind"] for e in evidence} - {"asr"}))
        priority = score + 5*narrative + hint - 25*bool(rejection)
        if not part and {"ocr", "game"}.intersection(e["kind"] for e in evidence):
            priority += 25  # Seek visual verification, never qualify on OCR alone.
        if categories and set(categories).intersection(cats):
            priority += 100
        if resolved and not rejection:
            priority += 200  # preserve complete arcs through bounded pool eviction
        item = dict(start=a, end=b, score=score, cm_score=score, categories=cats, axes=axes, evidence=evidence,
                    closed_arc=bool(resolved and not rejection), beats=beats, pauses=pauses, context=context, text=text[:650], local_reject=rejection,
                    priority=priority, game=(seed or {}).get("game", "auto"))
        if seed and seed.get("_tile"):
            item.update(_tile=seed["_tile"], tile_time=(seed["start"]+seed["end"])/2)
        pool[a, b] = item
        if len(pool) > limit*8:
            del pool[min(pool, key=lambda key: pool[key]["priority"])]

    # Bounded nested threads. Use lexical overlap for a return to a named
    # subject, falling back to the most recently introduced thread.
    opened = []
    def terms(row):
        return {w[:5] for w in TOKEN.findall(row["text"].lower()) if len(w)>=4
                and w[:5] not in {"потом","итоге","однаж","когда","истор","расск","вдруг","оказа"}}

    for i, row in enumerate(rows):
        if i % 64 == 0:
            check()
        flags = tags(row["text"])
        while opened and (row["end"]-starts[opened[0]] > 300 or row["start"]-rows[i-1]["end"] > 30):
            offer(starts[opened.pop(0)], rows[i-1]["end"], narrative=True)
        if "setup" in flags and not (opened and "reaction" in flags):
            opened.append(i)
            opened = opened[-8:]
        if opened and i > opened[-1] and "resolution" in flags:
            subject = terms(row)
            first = max(opened, key=lambda n: (len(subject & terms(rows[n])), n))
            opened.remove(first)
            last = i
            for nxt in rows[i+1:i+4]:
                if nxt["end"]-starts[first] > 300 or ("setup" in tags(nxt["text"]) and "heartfelt" not in tags(nxt["text"])) or nxt["start"]-rows[last]["end"] > 5 or not (
                        tags(nxt["text"]) & {"reaction", "sad", "heartfelt", "emotional", "funny"}
                        or not rows[last]["text"].rstrip().endswith((".", "!", "?"))):
                    break
                last += 1
            offer(starts[first], rows[last]["end"], narrative=True, resolved=True)
        if flags - {"routine", "development", "context"} or i % 6 == 0:
            left = opened[-1] if opened else max(0, i-2)
            right = min(len(rows)-1, i+2)
            if not opened:
                for k in range(i, left, -1):
                    if rows[k]["start"]-rows[k-1]["end"] > 12:
                        left = k
                        break
            for k in range(i+1, right+1):
                if rows[k]["start"] - rows[k-1]["end"] > 8:
                    right = k-1
                    break
            offer(starts[left], rows[right]["end"])
    for first in opened:
        offer(starts[first], rows[-1]["end"], narrative=True)
    for seed in seeds:
        check()
        offer(seed["start"], seed["end"], seed)
    batch = []
    for item in sorted(pool.values(), key=lambda c: -c["priority"]):
        if any(not distinct_arcs(item,c) and min(item["end"], c["end"])-max(item["start"], c["start"]) >
               .55*min(item["end"]-item["start"], c["end"]-c["start"]) for c in batch):
            continue
        if "_tile" not in item:
            near = next((s for s in seeds if s.get("_tile") and
                         item["start"] <= (s["start"]+s["end"])/2 < item["end"]), None)
            if near:
                item.update(_tile=near["_tile"], tile_time=(near["start"]+near["end"])/2)
        item["cand_id"] = f"c{len(batch)}"
        batch.append(item)
        if len(batch) == limit:
            break
    return batch, dict(dropped)


def distinct_arcs(a,b):
    return (a.get("closed_arc") and b.get("closed_arc")
            and abs(a["start"]-b["start"]) > 1 and abs(a["end"]-b["end"]) > 1)


def director(categories, preferences):
    calm = bool(set(categories) & {"sad", "heartfelt"})
    primary = "calm" if calm else categories[0]
    pace = {"calm": "slow", "epic": "fast", "funny": "accent", "unexpected": "accent",
            "emotional": "accent"}.get(primary, "natural")
    if not calm and preferences.get("pace:"+pace, 0) < -.15:
        pace = "natural"
    accent = pace in ("fast", "accent")
    reason = {"calm": "Сохранить интонацию и паузы, исключить резкие эффекты.",
              "story": "Сохранить ход рассказа от завязки до развязки.",
              "dialogue": "Оставить порядок реплик, перебивания и ответы.",
              "funny": "Сохранить паузу перед шуткой и последующую реакцию.",
              "epic": "Сохранить игровой обзор и выделить решающее событие.",
              "emotional": "Сохранить естественную реакцию и интонацию.",
              "unexpected": "Не раскрывать поворот заранее."}.get(primary, "Оставить объяснение мысли целиком.")
    return dict(style=primary, pace=pace, reason=reason,
                zoom=accent and primary != "epic" and preferences.get("zoom:on", 0) >= 0,
                sfx=accent and preferences.get("sfx:on", 0) >= 0,
                stickers=accent and preferences.get("stickers:on", 0) >= 0)


def valid_evaluation(item, ev):
    if not isinstance(ev, dict) or type(ev.get("reject")) is not bool:
        return False
    if ev["reject"]:
        return True
    cats, refs, scores = ev.get("categories"), ev.get("refs"), ev.get("scores")
    ids = {e["id"] for e in item["evidence"]}
    return bool(isinstance(cats, list) and 1 <= len(cats) <= 5 and all(k in CATEGORIES for k in cats)
                and isinstance(refs, list) and 1 <= len(refs) <= 6 and all(type(k) is str and k in ids for k in refs)
                and len(set(refs)) == len(refs)
                and isinstance(scores, list) and len(scores) == len(AXES)
                and all(v is None or type(v) is int and 0 <= v <= 4 for v in scores)
                and all(isinstance(ev.get(k), str) and ev[k].strip() for k in ("reason", "title")))


def finalize(item, ev, preferences):
    """Apply the same gates before allowing any preference to influence order."""
    c = dict(item)
    facts, beats = c["evidence"], c["beats"]
    cats, axes = c["categories"], c["axes"]
    rejected = c.pop("local_reject")
    c.pop("priority")
    speech = [e for e in facts if e["kind"] == "asr"]
    if ev is not None:
        if not valid_evaluation(c, ev) or ev["reject"]:
            return None, str(ev.get("reason") or "Нет подтверждения при смысловой проверке")[:200]
        cats = list(dict.fromkeys(ev["categories"]))
        axes = dict(zip(AXES, ev["scores"]))
        cited = [e for e in facts if e["id"] in ev["refs"]]
        grounded = [e for e in cited if e["kind"] in ("asr", "game", "ocr", "scene", "visual")]
        if len(grounded) < 2 or not (any(e["kind"] == "asr" for e in grounded)
                                     or c.get("image_seen") and any(e["kind"] in ("ocr", "game") for e in grounded)):
            return None, "Мало независимых наблюдений"
        if "story" in cats and (not speech or speech[0] not in cited or speech[-1] not in cited):
            return None, "Не подтверждены начало и финал истории"
        if not c.get("image_seen") and not any(e["kind"] in ("game", "scene", "visual", "ocr") for e in cited):
            axes["visual"] = None
        title, reason = ev["title"][:60], ev["reason"][:240]
        c["sfx_hint"] = str(ev.get("sfx_hint") or "none")[:12]
        c["subtitle_preset"] = str(ev.get("subtitle_preset") or "")[:48]
        if set(cats) <= {"epic", "unexpected", "emotional"} and "routine" in tags(c["text"]) and (
                (axes["originality"] or 0) < 3 or (axes["climax"] or 0) < 3):
            return None, "Не подтверждена уникальность игрового события"
    elif rejected:
        return None, rejected
    else:
        cited = facts
        title, reason = speech[0]["text"][:60], REASONS[cats[0]]
        if "story" in cats:
            reason += " и развязка"
        reason += f" · {speech[0]['start']:.1f}–{speech[-1]['end']:.1f} с"
    if min(axes[k] or 0 for k in ("meaning", "standalone", "ending", "integrity")) < 2:
        return None, "Недостаточно смысла или контекста"
    if max(axes[k] or 0 for k in ("humor", "emotion", "surprise", "originality", "integrity", "meaning")) < 3:
        return None, "Нет выраженной смысловой ценности"
    ids = [e["id"] for e in cited]
    focus = next((beats[k] for k in ("turn", "resolution", "reaction") if beats.get(k) in ids), None)
    key = next((e for e in cited if e["id"] == focus), cited[-1])
    proofs = {}
    for axis, value in axes.items():
        if value is None:
            continue
        if axis in ("opening", "ending") and speech:
            proofs[axis] = [speech[0 if axis == "opening" else -1]["id"]]
        elif axis in ("climax", "surprise", "reaction") and focus in ids:
            proofs[axis] = [focus]
        elif axis == "visual":
            proofs[axis] = [e["id"] for e in facts if e["kind"] in ("ocr", "visual", "scene", "game", "image")]
            if not proofs[axis]:
                axes[axis] = None
        else:
            proofs[axis] = _sample(ids, 4)
    score = weighted(axes, cats, c["end"]-c["start"], preferences)
    confidence = "medium" if ev and not c["context"]["sampled"] and len(cited) >= 2 else "low"
    if confidence == "medium" and c.get("image_seen") and c.get("audio_seen") and len(cited) >= 3:
        confidence = "high"
    decision = director(cats, preferences)
    c.update(title=title, category=cats[0], moment_category=cats[0], categories=cats,
             axes=axes, axis_evidence=proofs, reason=reason, explanation=reason, reasons=[reason],
             score=score, cm_score=score, confidence=confidence, director=decision,
             accent_id=focus, accent_sec=key["start"], analysis_version="2.0", origin="model" if ev else "local")
    return c, None


def preference_profile(rows):
    """Recent distinct rated moments only. No raw comments, IDs or transcripts leave this layer."""
    totals, counts = Counter(), Counter()
    seen = set()
    for row in rows[:200]:
        data = (row.get("features") or {}).get("v2")
        if not isinstance(data, dict):
            continue
        key = (row["project_id"], data.get("start_ms", row["clip_id"]))
        for group, axis in (("content", "interest"), ("editing", "editing_score")):
            value = data.get(axis)
            if value is None or (key, group) in seen:
                continue
            seen.add((key, group))
            for feature in set(data.get(group, [])):
                reason = set(data.get("reasons", []))
                if group == "editing" and value < 3:
                    targets = set()
                    if "Плохие субтитры" in reason:
                        targets.add("subtitle")
                    if "Слишком много эффектов" in reason:
                        targets.update(("zoom", "sfx", "stickers", "pace"))
                    if "Неудачное кадрирование" in reason:
                        targets.add("zoom")
                    if targets and feature.split(":")[0] not in targets:
                        continue
                if group == "content" and "Неподходящая длительность" in reason and value < 3 and not feature.startswith("duration:"):
                    continue
                totals[feature] += (value-3)/2
                counts[feature] += 1
    return {k: round(totals[k]/(counts[k]+6), 3) for k in sorted(counts) if counts[k] >= 3}


FEEDBACK_REASONS = (
    "Очень смешно", "Интересная история", "Сильные эмоции", "Хороший диалог", "Необычная ситуация",
    "Красивый монтаж", "Скучный момент", "Потерян контекст", "Обрезана концовка",
    "Слишком много эффектов", "Неудачное кадрирование", "Плохие субтитры", "Неподходящая длительность",
)


def edit_features(plan, direction):
    layers = plan.get("layers", [])
    shots = (plan.get("framing") or {}).get("composition_segments") or []
    features = []
    if direction.get("pace"):
        features.append("pace:"+direction["pace"])
    if plan.get("add_subtitles") and plan.get("subtitle_preset"):
        features.append("subtitle:"+plan["subtitle_preset"])
    features.extend("banner:"+x["preset"] for x in layers if x["kind"] == "banner")
    if plan.get("add_zoom") or (plan.get("game_zoom") or 1) > 1 or any(x["game_zoom"] > 1 for x in shots):
        features.append("zoom:on")
    if any(x["kind"] == "sticker" for x in layers):
        features.append("stickers:on")
    if (plan.get("mix") or {}).get("cues"):
        features.append("sfx:on")
    return features
