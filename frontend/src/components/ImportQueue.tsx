import { useEffect, useState } from 'react'
import { api } from '../api'
import { JobItem, ProjectItem } from '../types'

interface Props {
  onSelectProject: (projectId: string) => void
}

export function ImportQueue({ onSelectProject }: Props) {
  const [quickUrl, setQuickUrl] = useState('')
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [batchText, setBatchText] = useState('')
  const [gameHint, setGameHint] = useState('auto')
  const [autoRender, setAutoRender] = useState(true)
  const [jobs, setJobs] = useState<JobItem[]>([])
  const [projects, setProjects] = useState<ProjectItem[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const refresh = async () => {
    try {
      const [jr, pr] = await Promise.all([api.jobs(), api.projects()])
      setJobs(jr.jobs || [])
      setProjects(pr.projects || [])
    } catch {
      // ignore transient poll errors
    }
  }

  useEffect(() => {
    refresh()
    const id = setInterval(refresh, 2500)
    return () => clearInterval(id)
  }, [])

  const submitSources = async (sources: string[]) => {
    const clean = sources.map((s) => s.trim()).filter(Boolean)
    if (!clean.length) return
    setBusy(true)
    setErr('')
    try {
      await api.importSources({
        sources: clean,
        game_hint: gameHint,
        auto_render: autoRender,
      })
      setQuickUrl('')
      setBatchText('')
      await refresh()
    } catch (e: any) {
      setErr(e?.message || 'Ошибка запуска обработки')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <div className="hero-card">
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div>
            <h1 className="hero-title">Автоматическая нарезка стрима в один клик</h1>
            <p style={{ color: 'var(--muted)', margin: 0 }}>
              Вставьте ссылку на запись Twitch — VANTA Clips скачает видео и чат, распознает русскую речь на GPU,
              найдёт смешные и яркие моменты и соберёт готовые вертикальные клипы без водяных знаков.
            </p>
          </div>
          <span className="badge ok">100% Авто-цикл</span>
        </div>

        <div className="hero-input-row">
          <input
            placeholder="https://www.twitch.tv/videos/2953980180"
            value={quickUrl}
            onChange={(e) => setQuickUrl(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && quickUrl.trim()) submitSources([quickUrl])
            }}
          />
          <button
            className="primary"
            disabled={busy || !quickUrl.trim()}
            onClick={() => submitSources([quickUrl])}
          >
            {busy ? 'Запуск...' : 'Обработать стрим'}
          </button>
        </div>

        <div className="row" style={{ marginTop: 14, justifyContent: 'space-between' }}>
          <div className="row">
            <label style={{ color: 'var(--platinum-2)', fontSize: 13 }}>
              Игра:&nbsp;
              <select value={gameHint} onChange={(e) => setGameHint(e.target.value)}>
                <option value="auto">Автоопределение</option>
                <option value="minecraft">Minecraft</option>
                <option value="cs2">CS2 / Counter-Strike</option>
              </select>
            </label>
            <label className="row" style={{ gap: 6, color: 'var(--platinum-2)', fontSize: 13 }}>
              <input type="checkbox" checked={autoRender} onChange={(e) => setAutoRender(e.target.checked)} />
              Автоматически смонтировать топ-клипы (9:16)
            </label>
          </div>
          <button className="secondary" onClick={() => setShowAdvanced((v) => !v)}>
            {showAdvanced ? 'Скрыть пакетный импорт' : 'Пакетный / локальный импорт'}
          </button>
        </div>

        {showAdvanced && (
          <div style={{ marginTop: 14, paddingTop: 14, borderTop: '1px solid var(--border)' }}>
            <textarea
              rows={3}
              placeholder="Несколько ссылок Twitch/YouTube/Kick или пути к локальным MP4 (по одной на строку)..."
              value={batchText}
              onChange={(e) => setBatchText(e.target.value)}
            />
            <div className="row" style={{ marginTop: 10 }}>
              <button
                className="primary"
                disabled={busy || !batchText.trim()}
                onClick={() => submitSources(batchText.split(/\r?\n/))}
              >
                Запустить пакет ({batchText.split(/\r?\n/).filter((s) => s.trim()).length})
              </button>
            </div>
          </div>
        )}
        {err && <p style={{ color: 'var(--err)', marginBottom: 0 }}>{err}</p>}
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="row" style={{ justifyContent: 'space-between', marginBottom: 10 }}>
            <h3 style={{ margin: 0 }}>Очередь обработки ({jobs.length})</h3>
            <button className="secondary" onClick={refresh}>Обновить</button>
          </div>
          {jobs.length === 0 && <p style={{ color: 'var(--muted)' }}>Очередь пуста. Вставьте ссылку Twitch выше.</p>}
          {jobs.slice(0, 8).map((j) => (
            <div key={j.id} className="sub-card">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <span className="mono" style={{ maxWidth: '65%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {j.source}
                </span>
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
                      Открыть клипы
                    </button>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>

        <div className="card">
          <h3 style={{ marginTop: 0 }}>Готовые проекты ({projects.length})</h3>
          {projects.length === 0 && <p style={{ color: 'var(--muted)' }}>Обработанные стримы появятся здесь.</p>}
          {projects.slice(0, 8).map((p) => (
            <div key={p.id} className="sub-card">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <strong style={{ maxWidth: '68%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {p.title}
                </strong>
                <span className="badge">{Math.round((p.duration || 0) / 60)} мин</span>
              </div>
              <div className="row" style={{ justifyContent: 'space-between', marginTop: 8 }}>
                <span style={{ color: 'var(--muted)', fontSize: 12 }}>
                  Найдено моментов: {p.moments?.length || 0} · {p.game_hint?.toUpperCase() || 'AUTO'}
                </span>
                <button className="primary" onClick={() => onSelectProject(p.id)}>
                  Смотреть моменты
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
