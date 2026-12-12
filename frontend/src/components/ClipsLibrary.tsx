import { useEffect, useState } from 'react'
import { useFeedback, MomentFeedback } from './MomentFeedback'
import { ClipPlayer } from './ClipPlayer'
import { api, clipUrl } from '../api'
import { ClipItem } from '../types'

interface Props {
  filter: string | null
  clearFilter: () => void
  onOpenClipInEditor: (clip: ClipItem) => void
}

export function ClipsLibrary({ filter, clearFilter, onOpenClipInEditor }: Props) {
  const history = useFeedback()
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activePreview, setActivePreview] = useState<ClipItem | null>(null)
  const [qcMap, setQcMap] = useState<Record<string, any>>({})
  const [ratings, setRatings] = useState<Record<string, 1 | -1>>({})
  const [msg, setMsg] = useState('')

  const [query, setQuery] = useState('')
  const [aspect, setAspect] = useState('')
  const [order, setOrder] = useState('date')
  const visible = clips.filter(c => (!filter || filter === c.project_id) && c.export_path && (!aspect || c.aspect === aspect)
    && (c.title + ' ' + c.project_title).toLowerCase().includes(query.toLowerCase()))
  if (order === 'title') visible.sort((a,b) => a.title.localeCompare(b.title))
  if (order === 'duration') visible.sort((a,b) => (b.end_time - b.start_time) - (a.end_time - a.start_time))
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
        <select aria-label="Формат" value={aspect} onChange={e => setAspect(e.target.value)}>
          <option value="">Все форматы</option>{['9:16','16:9','1:1','4:5'].map(x => <option key={x}>{x}</option>)}
        </select>
        <select aria-label="Сортировка" value={order} onChange={e => setOrder(e.target.value)}>
          <option value="date">Сначала новые</option><option value="title">По названию</option><option value="duration">По длительности</option>
        </select>
      </div>
      {msg && <div className="badge">{msg}</div>}

      {activePreview?.export_path && (
        <div className="card" style={{ display: 'flex', gap: 18, alignItems: 'center', flexWrap: 'wrap' }}>
          <ClipPlayer key={activePreview.id} id={activePreview.id} />
          <div style={{ flex: 1, minWidth: 240, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 700, fontSize: 16 }}>{activePreview.title}</div>
            <div className="mono" style={{ fontSize: 12, color: 'var(--muted)' }}>
              {activePreview.aspect} · {activePreview.layout} · {(activePreview.end_time - activePreview.start_time).toFixed(1)}s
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
          Нет готовых клипов с такими параметрами.
        </div>
      ) : (
        <div className="grid-3">
          {visible.map((c) => {
            const qc = qcMap[c.id]
            return (
              <div key={c.id} className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {c.thumbnail_path ? (
                  <img
                    src={clipUrl(c.id) + '/thumbnail'} loading="lazy"
                    alt={c.title}
                    style={{ width: '100%', height: 150, objectFit: 'cover', borderRadius: 8, cursor: 'pointer' }}
                    onClick={() => show(c)}
                  />
                ) : (
                  <div
                    onClick={() => show(c)}
                    style={{ height: 150, borderRadius: 8, background: 'var(--obsidian-3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', cursor: 'pointer' }}
                  >
                    MP4 Превью
                  </div>
                )}
                <div style={{ fontWeight: 700, fontSize: 14 }}>{c.title}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  {c.project_title || c.project_id} · {c.aspect} · {(c.end_time - c.start_time).toFixed(1)}s
                </div>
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
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => runQc(c.id)}>
                    QC
                  </button>
                  <button onClick={() => action(c.id,'export')}>Экспорт
                  </button>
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
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px', color: 'var(--err)' }} onClick={() => delClip(c.id)}>
                    Удалить
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
