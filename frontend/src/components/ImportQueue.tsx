import { useEffect, useState } from 'react'
import { api } from '../api'
import { JobItem } from '../types'

interface Props {
  onSelectProject: (projectId: string) => void
}

export function ImportQueue({ onSelectProject }: Props) {
  const [sourcesText, setSourcesText] = useState('')
  const [gameHint, setGameHint] = useState('auto')
  const [autoRender, setAutoRender] = useState(true)
  const [startSec, setStartSec] = useState('')
  const [endSec, setEndSec] = useState('')
  const [jobs, setJobs] = useState<JobItem[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const refresh = async () => {
    try {
      const res = await api.jobs()
      setJobs(res.jobs || [])
    } catch {
      // ignore transient poll errors
    }
  }

  useEffect(() => {
    refresh()
    const id = setInterval(refresh, 2000)
    return () => clearInterval(id)
  }, [])

  const submit = async () => {
    const lines = sourcesText
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!lines.length) return
    setBusy(true)
    setErr('')
    try {
      await api.importSources({
        sources: lines,
        game_hint: gameHint,
        auto_render: autoRender,
        start_sec: startSec ? Number(startSec) : null,
        end_sec: endSec ? Number(endSec) : null,
      })
      setSourcesText('')
      await refresh()
    } catch (e: any) {
      setErr(e?.message || 'Ошибка импорта')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <div className="card">
        <h2>Импорт и пакетная очередь</h2>
        <p style={{ color: 'var(--muted)', marginTop: 0 }}>
          Вставьте ссылки на Twitch, YouTube, Kick или локальные пути к видеофайлам (по одной на строку).
        </p>
        <textarea
          rows={4}
          placeholder="https://www.twitch.tv/videos/2953980180&#10;D:\Streams\record.mp4"
          value={sourcesText}
          onChange={(e) => setSourcesText(e.target.value)}
        />
        <div className="row" style={{ marginTop: 12 }}>
          <label>
            Игра:&nbsp;
            <select value={gameHint} onChange={(e) => setGameHint(e.target.value)}>
              <option value="auto">Автоопределение</option>
              <option value="minecraft">Minecraft</option>
              <option value="cs2">CS2 / Counter-Strike</option>
            </select>
          </label>
          <label>
            Старт (сек):&nbsp;
            <input
              type="number"
              style={{ width: 95 }}
              placeholder="0"
              value={startSec}
              onChange={(e) => setStartSec(e.target.value)}
            />
          </label>
          <label>
            Конец (сек):&nbsp;
            <input
              type="number"
              style={{ width: 95 }}
              placeholder="всё"
              value={endSec}
              onChange={(e) => setEndSec(e.target.value)}
            />
          </label>
          <label className="row" style={{ gap: 6 }}>
            <input type="checkbox" checked={autoRender} onChange={(e) => setAutoRender(e.target.checked)} />
            Авто-монтаж лучших клипов
          </label>
          <button className="primary" disabled={busy || !sourcesText.trim()} onClick={submit}>
            {busy ? 'Запуск...' : 'Запустить обработку'}
          </button>
        </div>
        {err && <p style={{ color: 'var(--err)' }}>{err}</p>}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <h3>Очередь задач и восстановление</h3>
          <button className="secondary" onClick={refresh}>Обновить</button>
        </div>
        {jobs.length === 0 && <p style={{ color: 'var(--muted)' }}>Задач пока нет.</p>}
        {jobs.map((j) => (
          <div key={j.id} className="card" style={{ background: 'var(--bg)', marginBottom: 10 }}>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <span className="mono">{j.source}</span>
              <span className={`badge ${j.status === 'completed' ? 'ok' : j.status === 'failed' || j.status === 'interrupted' ? 'err' : 'warn'}`}>
                {j.status} · {j.stage}
              </span>
            </div>
            <div className="progress-bar">
              <div className="progress-fill" style={{ width: `${Math.round((j.progress || 0) * 100)}%` }} />
            </div>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--muted)', fontSize: 12 }}>{j.message || j.error}</span>
              <div className="row">
                {(j.status === 'interrupted' || j.status === 'failed') && (
                  <button className="secondary" onClick={() => api.resumeJob(j.id).then(refresh)}>
                    Возобновить
                  </button>
                )}
                {j.project_id && (
                  <button className="primary" onClick={() => onSelectProject(j.project_id!)}>
                    Открыть проект
                  </button>
                )}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
