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
  const [useClipMaster, setUseClipMaster] = useState(true)
  const [cmAspect, setCmAspect] = useState<'9:16' | '16:9' | '1:1'>('9:16')
  const [cmMaxClips, setCmMaxClips] = useState(3)
  const [cmConsentCloud, setCmConsentCloud] = useState(false)
  const [cmCaptions, setCmCaptions] = useState(true)
  const [cmSfx, setCmSfx] = useState(true)
  const [cmBrand, setCmBrand] = useState(false)
  const [cmDynamic, setCmDynamic] = useState(true)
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
      if (useClipMaster) {
        for (const src of clean) {
          await api.clipmasterAuto({
            source_url: src,
            aspect: cmAspect,
            max_clips: cmMaxClips,
            consent_cloud_text: cmConsentCloud,
            consent_cloud_media: cmConsentCloud,
            enable_captions: cmCaptions,
            enable_sfx: cmSfx,
            enable_brand: cmBrand,
            enable_dynamic_framing: cmDynamic,
            auto_render: autoRender,
          })
        }
      } else {
        await api.importSources({
          sources: clean,
          game_hint: gameHint,
          auto_render: autoRender,
        })
      }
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
            {busy ? 'Запуск...' : useClipMaster ? 'Запустить ClipMaster' : 'Обработать стрим'}
          </button>
        </div>

        <div className="row" style={{ marginTop: 14, justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div className="row" style={{ flexWrap: 'wrap', gap: 12 }}>
            <div className="row" style={{ gap: 6 }}>
              <button
                className={useClipMaster ? 'primary' : 'secondary'}
                onClick={() => setUseClipMaster(true)}
                title="Мультимодальный анализ всего стрима, профессиональный монтаж и Visual QC"
              >
                ✦ ClipMaster 1.3
              </button>
              <button
                className={!useClipMaster ? 'primary' : 'secondary'}
                onClick={() => setUseClipMaster(false)}
                title="Классический пайплайн VANTA 1.2"
              >
                Классический 1.2
              </button>
            </div>
            {useClipMaster ? (
              <>
                <label style={{ color: 'var(--platinum-2)', fontSize: 13 }}>
                  Формат:&nbsp;
                  <select value={cmAspect} onChange={(e) => setCmAspect(e.target.value as '9:16' | '16:9' | '1:1')}>
                    <option value="9:16">9:16 Shorts/TikTok</option>
                    <option value="16:9">16:9 YouTube</option>
                    <option value="1:1">1:1 Квадрат</option>
                  </select>
                </label>
                <label style={{ color: 'var(--platinum-2)', fontSize: 13 }}>
                  Клипов:&nbsp;
                  <select value={cmMaxClips} onChange={(e) => setCmMaxClips(Number(e.target.value))}>
                    {[1, 2, 3, 4, 5, 6].map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </label>
              </>
            ) : (
              <label style={{ color: 'var(--platinum-2)', fontSize: 13 }}>
                Игра:&nbsp;
                <select value={gameHint} onChange={(e) => setGameHint(e.target.value)}>
                  <option value="auto">Автоопределение</option>
                  <option value="minecraft">Minecraft</option>
                  <option value="cs2">CS2 / Counter-Strike</option>
                </select>
              </label>
            )}
            <label className="row" style={{ gap: 6, color: 'var(--platinum-2)', fontSize: 13 }}>
              <input type="checkbox" checked={autoRender} onChange={(e) => setAutoRender(e.target.checked)} />
              Автомонтаж + Visual QC
            </label>
          </div>
          <button className="secondary" onClick={() => setShowAdvanced((v) => !v)}>
            {showAdvanced ? 'Скрыть пакетный импорт' : 'Пакетный / локальный импорт'}
          </button>
        </div>

        {useClipMaster && (
          <div className="row" style={{ marginTop: 10, gap: 14, flexWrap: 'wrap', fontSize: 12, color: 'var(--muted)' }}>
            <label className="row" style={{ gap: 5 }}>
              <input type="checkbox" checked={cmCaptions} onChange={(e) => setCmCaptions(e.target.checked)} />
              Субтитры ASR
            </label>
            <label className="row" style={{ gap: 5 }}>
              <input type="checkbox" checked={cmSfx} onChange={(e) => setCmSfx(e.target.checked)} />
              SFX акценты
            </label>
            <label className="row" style={{ gap: 5 }}>
              <input type="checkbox" checked={cmDynamic} onChange={(e) => setCmDynamic(e.target.checked)} />
              Динамическое кадрирование
            </label>
            <label className="row" style={{ gap: 5 }}>
              <input type="checkbox" checked={cmBrand} onChange={(e) => setCmBrand(e.target.checked)} />
              Брендинг профиля
            </label>
            <label className="row" style={{ gap: 5, color: 'var(--platinum-2)' }}>
              <input type="checkbox" checked={cmConsentCloud} onChange={(e) => setCmConsentCloud(e.target.checked)} />
              Согласие на передачу текста и кадров в Gemini/OpenRouter (Free Only)
            </label>
          </div>
        )}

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
                  {(j.status === 'running' || j.status === 'queued') && (
                    <button className="secondary" onClick={() => api.cancelJob(j.id).then(refresh)}>
                      Отменить
                    </button>
                  )}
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
