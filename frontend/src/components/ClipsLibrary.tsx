import { useEffect, useState } from 'react'
import { useFeedback, MomentFeedback, Preferences, categories as filters } from './MomentFeedback'
import { ClipPlayer } from './ClipPlayer'
import { api, clipUrl } from '../api'
import { ClipItem } from '../types'

interface Props {
  filter: string | null
  clearFilter: () => void
  onOpenClipInEditor: (clip: ClipItem) => void
}
const categories:Record<string,string>={story:'История',sad:'Грустный момент',heartfelt:'Душевный момент',dialogue:'Диалог',
  funny_dialogue:'Смешной диалог',funny:'Юмор',epic:'Эпизод игры',insight:'Наблюдение',game_clutch:'Решающий момент',
  emotional_reaction:'Реакция',emotional:'Эмоции',unexpected:'Неожиданность',sarcasm:'Сарказм',provocation:'Провокация'}
const category=(c:ClipItem)=>c.timeline?.moment_category||c.timeline?.category||c.timeline?.edit_plan?.moment_category||''
const duration=(c:ClipItem):number=>c.timeline?.native_plan?.segments?.reduce((t:number,s:any)=>t+s.end-s.start,0)??c.end_time-c.start_time

export function ClipsLibrary({ filter, clearFilter, onOpenClipInEditor }: Props) {
  const [missing,setMissing]=useState<Record<string,boolean>>({})
  const history = useFeedback()
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activePreview, setActivePreview] = useState<ClipItem | null>(null)
  const [qcMap, setQcMap] = useState<Record<string, any>>({})
  const [ratings, setRatings] = useState<Record<string, 1 | -1>>({})
  const [msg, setMsg] = useState('')

  const [query, setQuery] = useState('')
  const [aspect, setAspect] = useState('')
  const [order, setOrder] = useState('date')
  const [kind,setKind]=useState('')
  const visible = clips.filter(c => (!filter || filter === c.project_id) && (!kind||kind===category(c)||c.timeline?.categories?.includes(kind)) && (!aspect || c.aspect === aspect)
    && (c.title + ' ' + c.project_title+' '+(c.timeline?.author?.login||'')).toLowerCase().includes(query.toLowerCase()))
  if (order === 'title') visible.sort((a,b) => a.title.localeCompare(b.title))
  if (order === 'duration') visible.sort((a,b) => duration(b)-duration(a))
  const show = (c:ClipItem) => { setActivePreview(c); window.scrollTo({top:0}); document.querySelector('.main-area')?.scrollTo({top:0}) }
  const action = (id:string, name:'export'|'open'|'reveal') => api.fileAction(id, name)
    .then(r => setMsg(r.ok && name === 'export' ? 'Копия сохранена' : '')).catch(e => setMsg(e.message))
  const load = async () => {
    const r = await api.allClips()
    setClips(r.clips || [])
  }

  useEffect(() => {
    load().catch(e => setMsg(e.message))
  }, [])

  const runQc = async (id: string) => {
    const r = await api.clipQc(id)
    setQcMap((prev) => ({ ...prev, [id]: r }))
  }

  const sendTg = async (id: string) => {
    try {
      const r = await api.sendTelegram(id)
      setMsg(r.ok ? 'Клип отправлен в Telegram.' : `Telegram: ${r.error || 'ошибка'}`)
    } catch (err: any) {
      setMsg(`Telegram: ${err.message}`)
    }
  }

  const rate = async (c: ClipItem, val: 1 | -1) => {
    await api.rateClip(c.id, val, c.project_id)
    await history.reload()
    setRatings((prev) => ({ ...prev, [c.id]: val }))
    setMsg(val > 0 ? 'Лайк сохранён — VANTA учтёт ваши предпочтения в следующих нарезках.' : 'Дизлайк сохранён — похожие моменты будут понижаться в рейтинге.')
  }

  const delClip = async (id: string) => {
    if (!window.confirm('Удалить запись о клипе из библиотеки? MP4 останется на диске.')) return
    try { await api.deleteClip(id) } catch (e:any) { setMsg(e.message); return }
    if (activePreview?.id === id) setActivePreview(null)
    await load()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="row library-tools">
        <h1>Нарезки</h1>
        {filter && <button onClick={clearFilter}>Все проекты</button>}
        <input aria-label="Поиск" placeholder="Клип или проект" value={query} onChange={e => setQuery(e.target.value)}/>
        <select aria-label="Категория" value={kind} onChange={e=>setKind(e.target.value)}>
          <option value="">Все моменты</option>{Array.from(new Set([...Object.keys(filters),...clips.map(category).filter(Boolean)])).map(k=>
            <option key={k} value={k}>{categories[k]||k}</option>)}</select>
        <select aria-label="Формат" value={aspect} onChange={e => setAspect(e.target.value)}>
          <option value="">Все форматы</option>{['9:16','16:9','1:1','4:5'].map(x => <option key={x}>{x}</option>)}
        </select>
        <select aria-label="Сортировка" value={order} onChange={e => setOrder(e.target.value)}>
          <option value="date">Сначала новые</option><option value="title">По названию</option><option value="duration">По длительности</option>
        </select>
      </div>
      <Preferences history={history}/>
      {msg && <div className="badge">{msg}</div>}

      {activePreview?.export_path && (
        <div className="card" style={{ display: 'flex', gap: 18, alignItems: 'center', flexWrap: 'wrap' }}>
          <ClipPlayer key={activePreview.id} id={activePreview.id} />
          <div style={{ flex: 1, minWidth: 240, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 700, fontSize: 16 }}>{activePreview.title}</div>
            <div className="mono" style={{ fontSize: 12, color: 'var(--muted)' }}>
              {activePreview.aspect} · {duration(activePreview).toFixed(1)} с
            </div>
            <div className="mono" style={{ fontSize: 11, color: 'var(--muted)', wordBreak: 'break-all' }}>
              {activePreview.export_path}
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="primary" onClick={() => action(activePreview.id,'export')}>Экспорт</button>
              <button onClick={() => action(activePreview.id,'open')}>Открыть файл</button>
              <button onClick={() => action(activePreview.id,'reveal')}>Проводник</button>
              <button className="btn" onClick={() => onOpenClipInEditor(activePreview)}>Открыть в Редакторе</button>
              <button className="btn" onClick={() => runQc(activePreview.id)}>Проверить QC</button>
              <button className="btn" onClick={() => sendTg(activePreview.id)}>В Telegram</button>
              <button className="btn" onClick={() => setActivePreview(null)}>Закрыть превью</button>
            </div>
          </div>
        </div>
      )}

      {visible.length === 0 ? (
        <div className="card" style={{ color: 'var(--muted)' }}>
          Нет клипов с такими параметрами.
        </div>
      ) : (
        <div className="grid-3">
          {visible.map((c) => {
            const qc = qcMap[c.id]
            const stale=!!c.timeline?.editor_document&&c.timeline?.native_version!==c.timeline?.export_version
            const status=c.timeline?.studio_status
            return (
              <div key={c.id} className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {c.thumbnail_path && !missing[c.id] ? (
                  <img
                    src={clipUrl(c.id) + '/thumbnail'} loading="lazy"
                    alt={c.title} onError={()=>setMissing(prev=>({...prev,[c.id]:true}))}
                    style={{ width: '100%', height: 150, objectFit: 'cover', borderRadius: 8, cursor: 'pointer' }}
                    onClick={() => c.export_path?show(c):onOpenClipInEditor(c)}
                  />
                ) : (
                  <div
                    onClick={() => c.export_path?show(c):onOpenClipInEditor(c)}
                    style={{ height: 150, borderRadius: 8, background: 'var(--obsidian-3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', cursor: 'pointer' }}
                  >
                    ▶　{c.export_path?'Смотреть MP4':'Открыть монтаж'}
                  </div>
                )}
                <div style={{ fontWeight: 700, fontSize: 14 }}>{c.title}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  {c.timeline?.author?.login||c.project_title||'Автор не указан'} · {c.aspect} · {duration(c).toFixed(1)} с
                </div>
                <small>{categories[category(c)]||category(c)||'Момент'} · {status|| (stale?'Есть правки после экспорта':qc?.ok===false||c.timeline?.review_required?'Требуется просмотр':c.export_path?'Готово':'План')}</small>
                <MomentFeedback history={history} id={c.id} project={c.project_id} />
                {qc && (
                  <div className={`badge ${qc.ok ? 'ok' : ''}`}>
                    {qc.ok ? `QC OK · ${qc.mean_volume_db} dB` : `QC: ${(qc.issues || []).join(', ')}`}
                  </div>
                )}
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 'auto' }}>
                  {c.export_path && (
                    <button className="btn primary" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => show(c)}>
                      Смотреть
                    </button>
                  )}
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => onOpenClipInEditor(c)}>
                    Редактор
                  </button>
                  {c.export_path&&<button onClick={() => stale?onOpenClipInEditor(c):action(c.id,'export')}>{stale?'Экспорт правок…':'Экспорт'}</button>}
                  {!history.profile.ratings[c.id] && <><button
                    className={`btn ${ratings[c.id] === 1 ? 'primary' : ''}`}
                    style={{ fontSize: 11, padding: '6px 9px' }}
                    title="Нравится этот клип"
                    onClick={() => rate(c, 1)}
                  >
                    👍
                  </button>
                  <button
                    className={`btn ${ratings[c.id] === -1 ? 'primary' : ''}`}
                    style={{ fontSize: 11, padding: '6px 9px' }}
                    title="Не нравится этот клип"
                    onClick={() => rate(c, -1)}
                  >
                    👎
                  </button></>}
                </div>
                <details><summary>Подробнее и другие действия</summary>
                  <p>{c.reasons?.join(' · ')} · Оценка {c.score}</p>
                  {c.export_path&&<button onClick={()=>runQc(c.id).catch(e=>setMsg(e.message))}>Проверить качество</button>}
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px', color: 'var(--err)' }} onClick={() => delClip(c.id)}>
                    Удалить
                  </button>
                </details>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
