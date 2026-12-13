import { useEffect, useState } from 'react'
import { categories, MomentFeedback, Preferences, useFeedback } from './MomentFeedback'
import { api } from '../api'
import { MomentItem, ProjectItem } from '../types'

interface Props {
  projectId: string | null
  onSelectProject: (id: string) => void
  onOpenInStudio: (moment: MomentItem) => void
}

const BREAKDOWN_LABELS: Record<string, string> = {
  meaning: 'Смысл', humor: 'Юмор', emotion: 'Эмоции', integrity: 'Целостность', surprise: 'Неожиданность',
  originality: 'Оригинальность', standalone: 'Понятность', retention: 'Удержание', reaction: 'Реакция',
  visual: 'Изображение', opening: 'Начало', climax: 'Кульминация', ending: 'Финал', editability: 'Монтаж',
  dialogue_context: 'Диалог',
  humor_sarcasm: 'Юмор / Сарказм',
  emotion_reaction: 'Эмоции',
  unexpectedness: 'Неожиданность',
  viewer_reaction: 'Чат',
  game_events: 'Игра',
  completeness: 'Завершённость',
  retention_potential: 'Удержание',
  hook_and_outro: 'Хук / Финал',
}

function fmtSec(s: number): string {
  const m = Math.floor(s / 60)
  const r = Math.floor(s % 60)
  return `${m}:${String(r).padStart(2, '0')}`
}

export function AnalyzerMoments({ projectId, onSelectProject, onOpenInStudio }: Props) {
  const [projects, setProjects] = useState<ProjectItem[]>([])
  const [detail, setDetail] = useState<any>(null)
  const [query, setQuery] = useState('')
  const [searchHits, setSearchHits] = useState<MomentItem[] | null>(null)
  const [selectedIdx, setSelectedIdx] = useState<number[]>([])
  const [batchAspect, setBatchAspect] = useState('9:16')
  const [batchMsg, setBatchMsg] = useState('')
  const [cmConsentCloud, setCmConsentCloud] = useState(false)
  const history = useFeedback()
  const [category, setCategory] = useState('')
  const [audio, setAudio] = useState(false)
  const [momentRatings, setMomentRatings] = useState<Record<number, 1 | -1>>({})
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
    setSelectedIdx([])
  }

  useEffect(() => {
    setSearchHits(null)
    setMomentRatings({})
    setDetail(null)
    if (projectId) loadDetail(projectId)
  }, [projectId])

  const runSearch = async () => {
    if (!projectId || !query.trim()) return
    setBusy(true)
    try {
      const r = await api.searchProject(projectId, query)
      setSearchHits(r.hits || [])
      setSelectedIdx([])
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

  const runClipMasterOnProject = async () => {
    if (!projectId) return
    setBusy(true)
    setBatchMsg('Запуск ClipMaster 1.4 (анализ всего стрима → монтаж → Visual QC)...')
    try {
      const r = await api.clipmasterAuto({
        project_id: projectId,
        aspect: (batchAspect as '9:16' | '16:9' | '1:1') || '9:16',
        max_clips: 3,
        categories: category ? [category] : [],
        include_audio: audio && cmConsentCloud,
        consent_cloud_text: cmConsentCloud,
        consent_cloud_media: cmConsentCloud,
        enable_captions: true,
        enable_sfx: true,
        enable_dynamic_framing: true,
        auto_render: true,
      })
      setBatchMsg(`ClipMaster запущен (задача ${r.job_id}). Прогресс отображается на вкладке «Главная».`)
    } catch (e: any) {
      setBatchMsg(`Ошибка ClipMaster: ${e?.message}`)
    } finally {
      setBusy(false)
    }
  }

  const all: MomentItem[] = searchHits ?? detail?.project?.moments ?? []
  const moments = category ? all.filter(m => m.categories?.includes(category)) : all
  const heatmap: any[] = detail?.heatmap || []

  const toggleSelect = (i: number) => {
    setSelectedIdx((prev) => (prev.includes(i) ? prev.filter((x) => x !== i) : [...prev, i]))
  }

  const runBatchExport = async () => {
    if (!projectId || !selectedIdx.length) return
    setBusy(true)
    setBatchMsg(`Пакетный экспорт ${selectedIdx.length} клипов (NVENC)...`)
    try {
      const chosen = selectedIdx.map((i) => moments[i]).filter(Boolean)
      const r = await api.batchRender(projectId, {
        moments: chosen,
        aspect: batchAspect,
        template: 'vanta_obsidian',
      })
      setBatchMsg(`Готово! Смонтировано клипов: ${r.count}. Откройте «Студию и экспорт».`)
      setSelectedIdx([])
    } catch (e: any) {
      setBatchMsg(`Ошибка пакетного экспорта: ${e?.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <div className="card row" style={{ justifyContent: 'space-between' }}>
        <div className="row">
          <label style={{ color: 'var(--platinum-2)' }}>
            Стрим:&nbsp;
            <select value={projectId || ''} onChange={(e) => onSelectProject(e.target.value)}>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title} ({Math.round((p.duration || 0) / 60)} мин)
                </option>
              ))}
            </select>
          </label>
          <button className="secondary" disabled={!projectId || busy} onClick={reanalyze}>
            Переанализировать
          </button>
          <button
            className="primary"
            disabled={!projectId || busy}
            onClick={runClipMasterOnProject}
            title="Запустить ClipMaster 1.4 для автоматического отбора, монтажа и Visual QC"
          >
            ✦ ClipMaster 1.4
          </button>
          <label className="row" style={{ gap: 5, fontSize: 12, color: 'var(--muted)' }} title="Разрешить отправку транскрипта и кадров в Gemini/OpenRouter (Free Only)">
            <input type="checkbox" checked={cmConsentCloud} onChange={(e) => setCmConsentCloud(e.target.checked)} />
            Текст и кадры (Free Only)
          </label>
          {cmConsentCloud && <label><input type="checkbox" checked={audio} onChange={e => setAudio(e.target.checked)} />
            Разрешаю до двух аудиофрагментов по 12 с из полной записи</label>}
        </div>

        <div className="row">
          <select aria-label="Категория для списка и запуска ClipMaster" value={category}
            onChange={e => { setCategory(e.target.value); setSelectedIdx([]); setMomentRatings({}) }}>
            <option value="">Авто · все категории</option>
            {Object.entries(categories).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
          <input
            placeholder="Найти момент: юмор, сарказм, крипер, клатч..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') runSearch()
            }}
            style={{ width: 310 }}
          />
          <button className="primary" disabled={!projectId || busy || !query.trim()} onClick={runSearch}>
            Найти
          </button>
          {searchHits && (
            <button className="secondary" onClick={() => { setSearchHits(null); setSelectedIdx([]) }}>
              Сброс
            </button>
          )}
        </div>
      </div>

      <Preferences history={history} />
      {heatmap.length > 0 && (
        <div className="card">
          <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
            <h3 style={{ margin: 0 }}>Карта активности стрима (Речь + Чат)</h3>
            <span className="mono" style={{ color: 'var(--muted)' }}>
              {heatmap.length} интервалов по 10с
            </span>
          </div>
          <div className="heatmap-bar">
            {heatmap.slice(0, 180).map((b, i) => (
              <div
                key={i}
                className={`heat-col ${b.combined > 0.6 ? 'hot' : ''}`}
                style={{ height: `${Math.max(8, Math.round((b.combined || 0) * 100))}%` }}
                title={`${fmtSec(b.time)} | audio=${b.audio} chat=${b.chat}`}
              />
            ))}
          </div>
        </div>
      )}

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>
            {searchHits ? `Результаты поиска (${moments.length})` : `Лучшие моменты (${moments.length})`}
          </h3>
          {selectedIdx.length > 0 && (
            <div className="row">
              <select value={batchAspect} onChange={(e) => setBatchAspect(e.target.value)}>
                <option value="9:16">9:16 Вертикальный</option>
                <option value="16:9">16:9 Горизонтальный</option>
                <option value="1:1">1:1 Квадрат</option>
              </select>
              <button className="primary" disabled={busy} onClick={runBatchExport}>
                Экспортировать выбранные ({selectedIdx.length})
              </button>
            </div>
          )}
        </div>
        {batchMsg && <p className="mono" style={{ color: 'var(--ok)', marginTop: 0 }}>{batchMsg}</p>}
        {moments.length === 0 && (
          <p style={{ color: 'var(--muted)' }}>Моменты не найдены или выберите обработанный стрим.</p>
        )}

        {moments.map((m, i) => (
          <div key={m.start + "-" + m.end} className="sub-card">
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <label className="row" style={{ gap: 8, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={selectedIdx.includes(i)}
                  onChange={() => toggleSelect(i)}
                />
                <strong style={{ fontSize: 15 }}>{m.title}</strong>
              </label>
              <div className="row">
                <span className="badge ok">VANTA Score {m.score}</span>
                {m.game && <span className="badge">{m.game.toUpperCase()}</span>}
                <span className="mono" style={{ color: 'var(--platinum-2)' }}>
                  {fmtSec(m.start)} – {fmtSec(m.end)} ({Math.round(m.end - m.start)}с)
                </span>
              </div>
            </div>

            {m.categories && <div className="row" style={{ flexWrap: 'wrap', marginTop: 8 }}>
              {m.categories.map((k, j) => <span className={j ? 'badge' : 'badge warn'} key={k}>{categories[k] || k}</span>)}
              {m.confidence && <span className="mono">Уверенность · {{ low: 'низкая', medium: 'средняя', high: 'высокая' }[m.confidence]}</span>}
            </div>}
            {m.director && <p>Монтаж · {m.director.reason}</p>}
            {m.explanation && (
              <p style={{ color: 'var(--gold)', margin: '8px 0 4px', fontSize: 13 }}>
                ✦ {m.explanation}
              </p>
            )}
            <p style={{ color: 'var(--muted)', margin: '4px 0 8px', lineHeight: 1.45 }}>{m.text}</p>

            {m.axes && <details>
              <summary style={{ cursor: 'pointer' }}>События и обоснование отбора</summary>
              {m.evidence?.map(e => <p key={e.id} style={{ overflowWrap: 'anywhere' }}>
                <span className="mono">{fmtSec(e.start)}–{fmtSec(e.end)} · {e.id} · {e.kind}</span> {e.text}
              </p>)}
              <p>Оценки по шкале 0–4. Прочерк означает, что данных недостаточно.</p>
              <div className="score-grid">
                {Object.entries(m.axes).map(([k, value]) => <div key={k} className="score-chip">
                  <span>{BREAKDOWN_LABELS[k] || k}</span>
                  <strong>{value ?? '—'}</strong>
                  <small>{m.axis_evidence?.[k]?.join(', ')}</small>
                </div>)}
              </div>
            </details>}
            {m.categories && projectId && !searchHits && <MomentFeedback history={history} project={projectId}
              id={'moment_' + projectId + '_' + Math.round(m.start * 1000)} start={Math.round(m.start * 1000)} />}
            {m.score_breakdown && (
              <div className="score-grid">
                {Object.entries(m.score_breakdown).slice(0, 6).map(([k, v]) => (
                  <div key={k} className="score-chip">
                    <span>{BREAKDOWN_LABELS[k] || k}</span>
                    <strong className="mono">{Math.round(v)}</strong>
                  </div>
                ))}
              </div>
            )}

            <div className="row" style={{ justifyContent: 'space-between', marginTop: 10 }}>
              <div className="row">
                {!m.axes && (m.reasons || []).map((r, ri) => (
                  <span key={ri} className="badge warn">{r}</span>
                ))}
              </div>
              <div className="row" style={{ gap: 6 }}>
                {!m.axes && <><button
                  className={momentRatings[i] === 1 ? 'primary' : 'secondary'}
                  style={{ padding: '6px 10px' }}
                  title="Нравится момент (обучить VANTA)"
                  onClick={async () => {
                    await api.rateClip(`moment_${projectId}_${Math.round(m.start)}`, 1, projectId, (m as any).features)
                    setMomentRatings((prev) => ({ ...prev, [i]: 1 }))
                    setBatchMsg('👍 Предпочтение сохранено для будущего ранжирования.')
                  }}
                >
                  👍
                </button>
                <button
                  className={momentRatings[i] === -1 ? 'primary' : 'secondary'}
                  style={{ padding: '6px 10px' }}
                  title="Не нравится момент (обучить VANTA)"
                  onClick={async () => {
                    await api.rateClip(`moment_${projectId}_${Math.round(m.start)}`, -1, projectId, (m as any).features)
                    setMomentRatings((prev) => ({ ...prev, [i]: -1 }))
                    setBatchMsg('👎 Предпочтение сохранено — похожие моменты будут понижаться.')
                  }}
                >
                  👎
                </button></>}
                <button className="primary" onClick={() => onOpenInStudio(m)}>
                  Открыть в редакторе
                </button>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
