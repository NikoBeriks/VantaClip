import { useEffect, useState } from 'react'
import { api } from '../api'
import { MomentItem, ProjectItem } from '../types'

interface Props {
  projectId: string | null
  onSelectProject: (id: string) => void
  onOpenInStudio: (moment: MomentItem) => void
}

export function AnalyzerMoments({ projectId, onSelectProject, onOpenInStudio }: Props) {
  const [projects, setProjects] = useState<ProjectItem[]>([])
  const [detail, setDetail] = useState<any>(null)
  const [query, setQuery] = useState('')
  const [searchHits, setSearchHits] = useState<MomentItem[] | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.projects().then((r) => {
      setProjects(r.projects || [])
      if (!projectId && r.projects?.length) {
        onSelectProject(r.projects[0].id)
      }
    })
  }, [])

  const loadDetail = async (id: string) => {
    const r = await api.projectDetail(id)
    setDetail(r)
  }

  useEffect(() => {
    if (projectId) loadDetail(projectId)
  }, [projectId])

  const runSearch = async () => {
    if (!projectId || !query.trim()) return
    setBusy(true)
    try {
      const r = await api.searchProject(projectId, query)
      setSearchHits(r.hits || [])
    } finally {
      setBusy(false)
    }
  }

  const reanalyze = async () => {
    if (!projectId) return
    setBusy(true)
    try {
      await api.analyzeProject(projectId)
      await loadDetail(projectId)
    } finally {
      setBusy(false)
    }
  }

  const moments: MomentItem[] = searchHits ?? detail?.project?.moments ?? []
  const heatmap: any[] = detail?.heatmap || []

  return (
    <div>
      <div className="card row" style={{ justifyContent: 'space-between' }}>
        <div className="row">
          <label>
            Проект:&nbsp;
            <select value={projectId || ''} onChange={(e) => onSelectProject(e.target.value)}>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title} ({Math.round(p.duration || 0)}с)
                </option>
              ))}
            </select>
          </label>
          <button className="secondary" disabled={!projectId || busy} onClick={reanalyze}>
            Переанализировать
          </button>
        </div>

        <div className="row">
          <input
            placeholder="Поиск момента по тексту/событию..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ width: 260 }}
          />
          <button className="primary" disabled={!projectId || busy} onClick={runSearch}>
            Найти
          </button>
          {searchHits && (
            <button className="secondary" onClick={() => setSearchHits(null)}>
              Сброс
            </button>
          )}
        </div>
      </div>

      {heatmap.length > 0 && (
        <div className="card">
          <h3>Тепловая карта активности (Аудио + Чат)</h3>
          <div className="heatmap-bar">
            {heatmap.slice(0, 140).map((b, i) => (
              <div
                key={i}
                className="heat-col"
                style={{
                  height: `${Math.max(8, Math.round((b.combined || 0) * 100))}%`,
                  background: b.combined > 0.65 ? 'var(--accent-2)' : 'var(--accent)',
                }}
                title={`${b.time}s | audio=${b.audio} chat=${b.chat}`}
              />
            ))}
          </div>
        </div>
      )}

      <div className="card">
        <h3>Найденные моменты ({moments.length})</h3>
        {moments.length === 0 && <p style={{ color: 'var(--muted)' }}>Моменты ещё не найдены или выберите обработанный проект.</p>}
        {moments.map((m, i) => (
          <div key={i} className="card" style={{ background: 'var(--bg)', marginBottom: 10 }}>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <strong>{m.title}</strong>
              <div className="row">
                <span className="badge ok">VANTA Score: {m.score}</span>
                {m.game && <span className="badge">{m.game.toUpperCase()}</span>}
                <span className="mono">{m.start.toFixed(1)}s – {m.end.toFixed(1)}s</span>
              </div>
            </div>
            <p style={{ color: 'var(--muted)', margin: '6px 0' }}>{m.text}</p>
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <div className="row">
                {(m.reasons || []).map((r, ri) => (
                  <span key={ri} className="badge warn">{r}</span>
                ))}
              </div>
              <button className="primary" onClick={() => onOpenInStudio(m)}>
                В редактор
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
