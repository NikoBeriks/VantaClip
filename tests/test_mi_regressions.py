from vanta_backend.ai import moment_semantics as mi
from vanta_backend.ai.providers import UnifiedLLMClient, LLMConfig
from vanta_backend.ai.clipmaster_pipeline import _deduplicate_candidates


def accepted(rows):
    items,_=mi.discover([dict(start=a,end=b,text=t) for a,b,t in rows],[],[],330,12,{},lambda:None)
    return [result for c in items if (result:=mi.finalize(c,None,{})[0])]


def test_local_ambiguity_and_provider_truth():
    assert "sad" not in mi.tags("Она слезает, я ржу до слёз")
    assert "sad" in mi.tags("По щекам катятся слёзы")
    availability=UnifiedLLMClient(LLMConfig("cloud","openai","gpt-4o","https://api.openai.com/v1",free_only=True)).is_available()
    assert not availability and availability[0] is False and availability[1]


def test_interleaved_and_dedup():
    stories=accepted([(10,15,"Однажды мы пошли гулять в горы."),(16,19,"Потом забыли карту."),
        (20,25,"Расскажу историю про кота и ключи."),(26,30,"Потом кот спрятался в кухне."),
        (31,35,"В итоге ключи нашлись у кота."),(36,40,"А в горах вдруг появился проводник."),
        (41,46,"В итоге проводник нас вывел к палаткам.")])
    assert len(stories)==2 and any(c["start"]<11 and c["end"]>45 for c in stories)
    tail=dict(start=38,end=46,text="мы пришли",cm_score=99)
    kept,_=_deduplicate_candidates(stories+[tail])
    assert len(kept)==2 and tail not in kept


def test_dense_300_seconds():
    rows=[(10,11,"В детстве мы потеряли билеты на поезд.")]
    rows.extend((t,t+.9,f"Потом спрашивали проводника в вагоне номер {t}.") for t in range(11,308))
    rows.extend([(308,309,"И тут оказалось что они в ботинке!"),(309,310,"В итоге уехали домой все вместе.")])
    assert any(c["start"]==10 and c["end"]==310 for c in accepted(rows))


def test_exact_300_seconds():
    rows=[(10,14,"В детстве мы потеряли билеты на поезд.")]
    rows.extend((t,t+6,f"Потом спрашивали проводника в вагоне номер {t}.") for t in range(16,292,12))
    rows.extend([(296,300,"И тут оказалось что они в ботинке!"),(304,310,"В итоге уехали домой все вместе.")])
    assert any(c["start"]==10 and c["end"]==310 for c in accepted(rows))
