import { useEffect, useState } from 'react'
import { api, mediaUrl } from '../api'
import { ClipItem, MomentItem } from '../types'

interface Props {
  projectId: string | null
  initialMoment: MomentItem | null
}

interface EditState {
  title: string
  start_time: number
  end_time: number
  aspect: '9:16' | '16:9' | '1:1'
  layout: 'split' | 'face_track' | 'blur' | 'full'
}

export function MultiTrackStudio({ projectId, initialMoment }: Props) {
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activeClipId, setActiveClipId] = useState<string | null>(null)
  const [state, setState] = useState<EditState>({
    title: 'Новый клип',
    start_time: 0,
    end_time: 25,
    aspect: '9:16',
    layout: 'split',
  })
  const [undoStack, setUndoStack] = useState<EditState[]>([])
  const [redoStack, setRedoStack] = useState<EditState[]>([])
  const [removeSilence, setRemoveSilence] = useState(true)
  const [addSubtitles, setAddSubtitles] = useState(true)
  const [addZoom, setAddZoom] = useState(true)
  const [addSfx, setAddSfx] = useState(true)
  const [busy, setBusy] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')
  const [previewPath, setPreviewPath] = useState<string | null>(null)
  const [thumbPath, setThumbPath] = useState<string | null>(null)

  const loadClips = async () => {
    if (!projectId) return
    const r = await api.projectDetail(projectId)
    setClips(r.clips || [])
    if (r.clips?.length && !activeClipId) {
      const c = r.clips[0]
      setActiveClipId(c.id)
      setState({
        title: c.title,
        start_time: c.start_time,
        end_time: c.end_time,
        aspect: c.aspect || '9:16',
        layout: c.layout || 'split',
      })
      setPreviewPath(c.export_path || r.project?.video_path || null)
      setThumbPath(c.thumbnail_path || null)
    } else if (r.project?.video_path && !previewPath) {
      setPreviewPath(r.project.video_path)
    }
  }

  useEffect(() => {
    loadClips()
  }, [projectId])

  useEffect(() => {
    if (initialMoment) {
      pushState({
        title: initialMoment.title,
        start_time: initialMoment.start,
        end_time: initialMoment.end,
        aspect: state.aspect,
        layout: state.layout,
      })
      setActiveClipId(null)
    }
  }, [initialMoment])

  const pushState = (next: EditState) => {
    setUndoStack((u) => [...u.slice(-20), state])
    setRedoStack([])
    setState(next)
  }

  const undo = () => {
    if (!undoStack.length) return
    const prev = undoStack[undoStack.length - 1]
    setUndoStack((u) => u.slice(0, -1))
    setRedoStack((r) => [...r, state])
    setState(prev)
  }

  const redo = () => {
    if (!redoStack.length) return
    const next = redoStack[redoStack.length - 1]
    setRedoStack((r) => r.slice(0, -1))
    setUndoStack((u) => [...u, state])
    setState(next)
  }

  const saveAndRender = async () => {
    if (!projectId) return
    setBusy(true)
    setStatusMsg('Сохранение и рендер MP4 (NVENC)...')
    try {
      const saved = await api.saveClip({
        project_id: projectId,
        clip_id: activeClipId,
        ...state,
      })
      const cid = saved.clip.id
      setActiveClipId(cid)
      const rendered = await api.renderClip(cid, {
        aspect: state.aspect,
        layout: state.layout,
        remove_silence: removeSilence,
        add_subtitles: addSubtitles,
        add_zoom: addZoom,
        add_sfx: addSfx,
      })
      setPreviewPath(rendered.clip.export_path)
      setThumbPath(rendered.clip.thumbnail_path)
      setStatusMsg(`Готово (${rendered.render.encoder}, ${rendered.clip.aspect})`)
      await loadClips()
    } catch (e: any) {
      setStatusMsg(`Ошибка: ${e?.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid-2">
      <div>
        <div className="card">
          <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
            <h3>Многодорожечная студия</h3>
            <div className="row">
              <button className="secondary" disabled={!undoStack.length} onClick={undo}>↶ Отменить</button>
              <button className="secondary" disabled={!redoStack.length} onClick={redo}>↷ Повтор</button>
            </div>
          </div>

          {previewPath ? (
            <video
              key={previewPath}
              controls
              src={mediaUrl(previewPath)}
              style={{ width: '100%', maxHeight: 360, background: '#000', borderRadius: 8 }}
            />
          ) : (
            <div style={{ padding: 40, textAlign: 'center', color: 'var(--muted)', background: 'var(--bg)', borderRadius: 8 }}>
              Выберите проект или момент для предпросмотра
            </div>
          )}

          <div style={{ marginTop: 14 }}>
            <div className="track-lane">
              <span className="mono">V1 · Видео / Геймплей</span>
              <span className="track-pill">{state.start_time.toFixed(1)}s → {state.end_time.toFixed(1)}s ({state.aspect})</span>
            </div>
            <div className="track-lane">
              <span className="mono">V2 · Facecam / Reframe</span>
              <span className="track-pill">{state.layout}</span>
            </div>
            <div className="track-lane">
              <span className="mono">A1 · Речь + Удаление пауз</span>
              <span className="track-pill">{removeSilence ? 'VAD Trim ON' : 'Original'}</span>
            </div>
            <div className="track-lane">
              <span className="mono">T1 · Анимированные субтитры</span>
              <span className="track-pill">{addSubtitles ? 'ASS Word-Highlight' : 'OFF'}</span>
            </div>
            <div className="track-lane">
              <span className="mono">FX · Зумы + SFX</span>
              <span className="track-pill">{addSfx ? 'Whoosh / Pop' : 'OFF'}</span>
            </div>
          </div>
        </div>
      </div>

      <div>
        <div className="card">
          <h3>Параметры монтажа и экспорта</h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <label>
              Название клипа:
              <input
                style={{ width: '100%', marginTop: 4 }}
                value={state.title}
                onChange={(e) => pushState({ ...state, title: e.target.value })}
              />
            </label>
            <div className="grid-2">
              <label>
                Начало (сек):
                <input
                  type="number"
                  step="0.5"
                  style={{ width: '100%', marginTop: 4 }}
                  value={state.start_time}
                  onChange={(e) => pushState({ ...state, start_time: Number(e.target.value) })}
                />
              </label>
              <label>
                Конец (сек):
                <input
                  type="number"
                  step="0.5"
                  style={{ width: '100%', marginTop: 4 }}
                  value={state.end_time}
                  onChange={(e) => pushState({ ...state, end_time: Number(e.target.value) })}
                />
              </label>
            </div>
            <div className="grid-2">
              <label>
                Формат (Aspect):
                <select
                  style={{ width: '100%', marginTop: 4 }}
                  value={state.aspect}
                  onChange={(e) => pushState({ ...state, aspect: e.target.value as any })}
                >
                  <option value="9:16">9:16 (Shorts / Reels / TikTok)</option>
                  <option value="16:9">16:9 (YouTube)</option>
                  <option value="1:1">1:1 (Квадрат)</option>
                </select>
              </label>
              <label>
                Кадрирование (Layout):
                <select
                  style={{ width: '100%', marginTop: 4 }}
                  value={state.layout}
                  onChange={(e) => pushState({ ...state, layout: e.target.value as any })}
                >
                  <option value="split">Split (Вебка + Игра)</option>
                  <option value="face_track">Умный Face Tracking</option>
                  <option value="blur">Blur-Fill (Размытый фон)</option>
                  <option value="full">Полный кадр</option>
                </select>
              </label>
            </div>

            <div className="row">
              <label><input type="checkbox" checked={removeSilence} onChange={(e) => setRemoveSilence(e.target.checked)} /> Удалять паузы</label>
              <label><input type="checkbox" checked={addSubtitles} onChange={(e) => setAddSubtitles(e.target.checked)} /> Субтитры с подсветкой слов</label>
              <label><input type="checkbox" checked={addZoom} onChange={(e) => setAddZoom(e.target.checked)} /> Зумы</label>
              <label><input type="checkbox" checked={addSfx} onChange={(e) => setAddSfx(e.target.checked)} /> SFX эффекты</label>
            </div>

            <div className="row">
              <button className="primary" disabled={!projectId || busy} onClick={saveAndRender}>
                {busy ? 'Рендеринг...' : 'Экспортировать MP4'}
              </button>
              {activeClipId && (
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() => api.sendTelegram(activeClipId).then((r) => setStatusMsg(r.ok ? 'Отправлено в Telegram!' : r.error))}
                >
                  Отправить в Telegram
                </button>
              )}
            </div>
            {statusMsg && <p className="mono" style={{ color: 'var(--accent)' }}>{statusMsg}</p>}
          </div>
        </div>

        {thumbPath && (
          <div className="card">
            <h3>Сгенерированная обложка</h3>
            <img src={mediaUrl(thumbPath)} alt="Thumbnail" style={{ maxWidth: '100%', maxHeight: 200, borderRadius: 6 }} />
          </div>
        )}

        <div className="card">
          <h3>Экспортированные клипы ({clips.length})</h3>
          {clips.map((c) => (
            <div key={c.id} className="track-lane" style={{ cursor: 'pointer' }} onClick={() => {
              setActiveClipId(c.id)
              setState({ title: c.title, start_time: c.start_time, end_time: c.end_time, aspect: c.aspect, layout: c.layout })
              setPreviewPath(c.export_path || null)
              setThumbPath(c.thumbnail_path || null)
            }}>
              <span>{c.title}</span>
              <span className="badge">{c.aspect} · {c.start_time.toFixed(0)}s-{c.end_time.toFixed(0)}s</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
