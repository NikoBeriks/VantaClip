import { useEffect, useState } from 'react'
import { api, mediaUrl } from '../api'
import { ClipItem } from '../types'

interface Props {
  onOpenClipInEditor: (clip: ClipItem) => void
}

export function ClipsLibrary({ onOpenClipInEditor }: Props) {
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activePreview, setActivePreview] = useState<ClipItem | null>(null)
  const [qcMap, setQcMap] = useState<Record<string, any>>({})
  const [ratings, setRatings] = useState<Record<string, 1 | -1>>({})
  const [msg, setMsg] = useState('')

  const load = async () => {
    const r = await api.allClips()
    setClips(r.clips || [])
  }

  useEffect(() => {
    load().catch(() => {})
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
    await api.deleteClip(id)
    if (activePreview?.id === id) setActivePreview(null)
    await load()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="hero-banner">
        <div className="page-title">Мои клипы</div>
        <div className="page-sub">
          Все готовые MP4 ролики без обязательных водяных знаков. Предпросмотр, контроль качества (QC), отправка в Telegram и переход в редактор.
        </div>
      </div>

      {msg && <div className="badge">{msg}</div>}

      {activePreview?.export_path && (
        <div className="card" style={{ display: 'flex', gap: 18, alignItems: 'center', flexWrap: 'wrap' }}>
          <video
            src={mediaUrl(activePreview.export_path)}
            controls
            autoPlay
            style={{ width: 260, maxHeight: 460, borderRadius: 12, background: '#000' }}
          />
          <div style={{ flex: 1, minWidth: 240, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 700, fontSize: 16 }}>{activePreview.title}</div>
            <div className="mono" style={{ fontSize: 12, color: 'var(--muted)' }}>
              {activePreview.aspect} · {activePreview.layout} · {(activePreview.end_time - activePreview.start_time).toFixed(1)}s
            </div>
            <div className="mono" style={{ fontSize: 11, color: 'var(--muted)', wordBreak: 'break-all' }}>
              {activePreview.export_path}
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button className="btn primary" onClick={() => onOpenClipInEditor(activePreview)}>Открыть в Редакторе</button>
              <button className="btn" onClick={() => runQc(activePreview.id)}>Проверить QC</button>
              <button className="btn" onClick={() => sendTg(activePreview.id)}>В Telegram</button>
              <button className="btn" onClick={() => setActivePreview(null)}>Закрыть превью</button>
            </div>
          </div>
        </div>
      )}

      {clips.length === 0 ? (
        <div className="card" style={{ color: 'var(--muted)' }}>
          Пока нет готовых клипов. Вставьте ссылку Twitch на Главной или смонтируйте момент в разделе Трансляции.
        </div>
      ) : (
        <div className="grid-3">
          {clips.map((c) => {
            const qc = qcMap[c.id]
            return (
              <div key={c.id} className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {c.thumbnail_path ? (
                  <img
                    src={mediaUrl(c.thumbnail_path)}
                    alt={c.title}
                    style={{ width: '100%', height: 150, objectFit: 'cover', borderRadius: 8, cursor: 'pointer' }}
                    onClick={() => setActivePreview(c)}
                  />
                ) : (
                  <div
                    onClick={() => setActivePreview(c)}
                    style={{ height: 150, borderRadius: 8, background: 'var(--obsidian-3)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', cursor: 'pointer' }}
                  >
                    MP4 Превью
                  </div>
                )}
                <div style={{ fontWeight: 700, fontSize: 14 }}>{c.title}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  {c.project_title || c.project_id} · {c.aspect} · {(c.end_time - c.start_time).toFixed(1)}s
                </div>
                {qc && (
                  <div className={`badge ${qc.ok ? 'ok' : ''}`}>
                    {qc.ok ? `QC OK · ${qc.mean_volume_db} dB` : `QC: ${(qc.issues || []).join(', ')}`}
                  </div>
                )}
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 'auto' }}>
                  {c.export_path && (
                    <button className="btn primary" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => setActivePreview(c)}>
                      Смотреть
                    </button>
                  )}
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => onOpenClipInEditor(c)}>
                    Редактор
                  </button>
                  <button className="btn" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => runQc(c.id)}>
                    QC
                  </button>
                  <button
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
                  </button>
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
