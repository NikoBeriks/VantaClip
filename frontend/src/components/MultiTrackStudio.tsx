import { useEffect, useState } from 'react'
import { api, mediaUrl, clipUrl } from '../api'
import { ClipItem, MomentItem, OverlayLayer, StreamerProfile, UserTemplate } from '../types'
import { OverlayCanvas, clampToSafeZone, isLayerOutsideSafeZone } from './OverlayCanvas'
import { BannerItem, StickerItem, VisualStudioLibrary } from './VisualStudioLibrary'
import { FreeformRegion, NormRect } from './FreeformLayoutEditor'

interface Props {
  projectId: string | null
  initialMoment: MomentItem | null
  initialClip?: ClipItem | null
}

interface EditState {
  title: string
  start_time: number
  end_time: number
  aspect: '9:16' | '16:9' | '1:1' | '4:5'
  layout: string
  split_ratio: number
  template: string
  subtitle_preset: string
  subtitle_scale: number
  transition: string
  sfx_style: string
  safe_zone_platform: 'tiktok' | 'shorts' | 'reels' | 'none'
  volume_gain: number
  normalize_audio: boolean
  denoise_audio: boolean
  overlays: OverlayLayer[]
  banners: BannerItem[]
  stickers: StickerItem[]
  cut_ranges: [number, number][]
  cam1_crop?: NormRect
  cam2_crop?: NormRect
  custom_regions?: FreeformRegion[]
}

function makeDefaultLayer(role: string, text: string, y = 0.14): OverlayLayer {
  return {
    id: `lyr_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
    kind: 'text',
    role,
    text,
    x: 0.08,
    y,
    width: 0.44,
    font_family: 'Segoe UI',
    font_size: 36,
    color: '#F4F6FA',
    opacity: 0.96,
    stroke_color: '#080A0E',
    stroke_width: 2,
    shadow_enabled: true,
    shadow_color: '#000000',
    shadow_blur: 6,
    glow_enabled: false,
    glow_color: '#C8D2E2',
    bg_enabled: true,
    bg_color: '#0D1017',
    bg_opacity: 0.76,
    bg_radius: 14,
    letter_spacing: 0,
    align: 'left',
    rotation: 0,
    z_index: 20,
    animation: 'fade_in',
    timing_mode: 'full',
    start_sec: 0,
    duration_sec: 4,
    fade_out_sec: 0.35,
    period_sec: 10,
    visible: true,
  }
}

export function MultiTrackStudio({ projectId, initialMoment, initialClip }: Props) {
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activeClipId, setActiveClipId] = useState<string | null>(null)
  const [activeVersion, setActiveVersion] = useState<number | null>(null)
  const [templates, setTemplates] = useState<UserTemplate[]>([])
  const [profile, setProfile] = useState<StreamerProfile | null>(null)
  const [meta, setMeta] = useState<any>(null)
  const [selectedLayerId, setSelectedLayerId] = useState<string | null>(null)
  const [showSafeZones, setShowSafeZones] = useState(true)
  const [cutStart, setCutStart] = useState(5)
  const [cutEnd, setCutEnd] = useState(8)
  const [aiCmd, setAiCmd] = useState('')

  const [state, setState] = useState<EditState>({
    title: 'Новый клип',
    start_time: 0,
    end_time: 28,
    aspect: '9:16',
    layout: 'blur_backdrop',
    split_ratio: 0.35,
    template: 'vanta_obsidian',
    subtitle_preset: 'viral_white_yellow',
    subtitle_scale: 1.0,
    transition: 'none',
    sfx_style: 'none',
    safe_zone_platform: 'tiktok',
    volume_gain: 1.0,
    normalize_audio: true,
    denoise_audio: false,
    overlays: [],
    banners: [],
    stickers: [],
    cut_ranges: [],
  })
  const [undoStack, setUndoStack] = useState<EditState[]>([])
  const [redoStack, setRedoStack] = useState<EditState[]>([])
  const [removeSilence, setRemoveSilence] = useState(false)
  const [addSubtitles, setAddSubtitles] = useState(true)
  const [addZoom, setAddZoom] = useState(false)
  const [censorProfanity, setCensorProfanity] = useState(false)
  const [customSubText, setCustomSubText] = useState('')
  const [busy, setBusy] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')
  const [qcInfo, setQcInfo] = useState<any>(null)
  const [previewPath, setPreviewPath] = useState<string | null>(null)

  useEffect(() => {
    Promise.all([api.templates(), api.profile(), api.brandingMeta()])
      .then(([tRes, pRes, mRes]) => {
        setTemplates(tRes.templates || [])
        setProfile(pRes.profile)
        setMeta(mRes)
      })
      .catch(() => {})
  }, [])

  const applyClipToEditor = (c: ClipItem, fallbackVideo?: string | null) => {
    const tl = c.timeline || {}
    setActiveClipId(c.id)
    setActiveVersion(typeof tl.native_version === 'number' ? tl.native_version : null)
    setState({
      title: c.title,
      start_time: c.start_time,
      end_time: c.end_time,
      aspect: (c.aspect as any) || '9:16',
      layout: c.layout || 'blur_backdrop',
      split_ratio: Number(tl.split_ratio ?? 0.35),
      template: tl.template || 'vanta_obsidian',
      subtitle_preset: tl.subtitle_preset || 'viral_white_yellow',
      subtitle_scale: Number(tl.subtitle_scale ?? 1.0),
      transition: tl.transition || 'none',
      sfx_style: tl.sfx_style || 'none',
      safe_zone_platform: tl.safe_zone_platform || 'tiktok',
      volume_gain: Number(tl.volume_gain ?? 1.0),
      normalize_audio: tl.normalize_audio !== false,
      denoise_audio: Boolean(tl.denoise_audio),
      overlays: Array.isArray(tl.overlays) ? tl.overlays : [],
      banners: Array.isArray(tl.banners) ? tl.banners : [],
      stickers: Array.isArray(tl.stickers) ? tl.stickers : [],
      cut_ranges: Array.isArray(tl.cut_ranges) ? tl.cut_ranges : [],
      cam1_crop: tl.cam1_crop || undefined,
      cam2_crop: tl.cam2_crop || undefined,
      custom_regions: Array.isArray(tl.custom_regions) ? tl.custom_regions : undefined,
    })
    setRemoveSilence(Boolean(tl.remove_silence))
    setAddSubtitles(tl.add_subtitles !== false)
    setAddZoom(Boolean(tl.add_zoom))
    setPreviewPath(c.export_path ? clipUrl(c.id)+'/video' : fallbackVideo ? mediaUrl(fallbackVideo) : null)
  }

  const loadClips = async () => {
    const pid = initialClip?.project_id || projectId
    if (!pid) return
    const r = await api.projectDetail(pid)
    setClips(r.clips || [])
    if (initialClip) {
      applyClipToEditor(initialClip, r.project?.video_path)
    } else if (r.clips?.length && !activeClipId) {
      applyClipToEditor(r.clips[0], r.project?.video_path)
    } else if (r.project?.video_path && !previewPath) {
      setPreviewPath(mediaUrl(r.project.video_path))
    }
  }

  useEffect(() => {
    loadClips().catch(() => {})
  }, [projectId, initialClip])

  useEffect(() => {
    if (initialMoment) {
      const defTpl = templates.find((t) => t.id === (profile?.default_template_id || 'vanta_obsidian'))
      pushState({
        ...state,
        title: initialMoment.title,
        start_time: initialMoment.start,
        end_time: initialMoment.end,
        overlays: defTpl?.overlays?.length ? defTpl.overlays : state.overlays,
      })
      setCustomSubText(initialMoment.text || '')
      setActiveClipId(null)
    }
  }, [initialMoment])

  const pushState = (next: EditState) => {
    setUndoStack((u) => [...u.slice(-24), state])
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

  const applyTemplate = (tplId: string) => {
    const tpl = templates.find((t) => t.id === tplId)
    if (!tpl) return
    pushState({
      ...state,
      template: tpl.id,
      aspect: tpl.aspect,
      layout: tpl.layout,
      subtitle_preset: tpl.subtitle_preset,
      subtitle_scale: tpl.subtitle_scale ?? 1.0,
      transition: tpl.transition,
      sfx_style: tpl.sfx_style,
      safe_zone_platform: tpl.safe_zone_platform,
      normalize_audio: tpl.normalize_audio,
      denoise_audio: tpl.denoise_audio,
      overlays: tpl.overlays ? JSON.parse(JSON.stringify(tpl.overlays)) : [],
    })
    setAddZoom(tpl.add_zoom)
    setRemoveSilence(tpl.remove_silence)
    setStatusMsg(`Применён шаблон «${tpl.name}»`)
  }

  const updateLayer = (id: string, patch: Partial<OverlayLayer>) => {
    setState((prev) => ({
      ...prev,
      overlays: prev.overlays.map((l) => (l.id === id ? { ...l, ...patch } : l)),
    }))
  }

  const addTextLayer = (role: string, defaultText: string) => {
    const lyr = makeDefaultLayer(role, defaultText, 0.14 + (state.overlays.length % 4) * 0.08)
    pushState({ ...state, overlays: [...state.overlays, lyr] })
    setSelectedLayerId(lyr.id)
  }

  const uploadImageOverlay = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    const r = await api.uploadAsset(f)
    const lyr: OverlayLayer = {
      ...makeDefaultLayer('logo', '', 0.14),
      kind: 'image',
      image_path: r.path,
      width: 0.16,
      bg_enabled: false,
    }
    pushState({ ...state, overlays: [...state.overlays, lyr] })
    setSelectedLayerId(lyr.id)
    setStatusMsg(`Добавлено PNG-изображение: ${r.filename}`)
  }

  const duplicateSelected = () => {
    const src = state.overlays.find((l) => l.id === selectedLayerId)
    if (!src) return
    const copy: OverlayLayer = {
      ...JSON.parse(JSON.stringify(src)),
      id: `lyr_${Date.now()}`,
      x: Math.min(0.8, src.x + 0.04),
      y: Math.min(0.8, src.y + 0.04),
    }
    pushState({ ...state, overlays: [...state.overlays, copy] })
    setSelectedLayerId(copy.id)
  }

  const deleteSelected = () => {
    if (!selectedLayerId) return
    pushState({ ...state, overlays: state.overlays.filter((l) => l.id !== selectedLayerId) })
    setSelectedLayerId(null)
  }

  const saveAsTemplate = async (setDefault = true) => {
    const name = window.prompt('Название пользовательского шаблона:', `Мой стиль (${state.title.slice(0, 18) || 'VANTA'})`)
    if (!name || !name.trim()) return
    setBusy(true)
    try {
      const saved = await api.saveTemplate({
        name: name.trim(),
        description: `Создано из редактора (${state.overlays.length} слоёв оформления)`,
        aspect: state.aspect,
        layout: state.layout,
        subtitle_preset: state.subtitle_preset,
        subtitle_scale: state.subtitle_scale,
        transition: state.transition,
        sfx_style: state.sfx_style,
        add_zoom: addZoom,
        remove_silence: removeSilence,
        normalize_audio: state.normalize_audio,
        denoise_audio: state.denoise_audio,
        composition_mode: profile?.edit_style || 'auto',
        safe_zone_platform: state.safe_zone_platform,
        overlays: state.overlays,
      } as any)
      if (setDefault && saved?.template?.id) {
        await api.saveProfile({ default_template_id: saved.template.id, auto_apply_profile: true })
      }
      const [tRes, pRes] = await Promise.all([api.templates(), api.profile()])
      setTemplates(tRes.templates || [])
      setProfile(pRes.profile)
      if (saved?.template?.id) {
        setState((prev) => ({ ...prev, template: saved.template.id }))
      }
      setStatusMsg(`Шаблон «${saved.template.name}» сохранён и назначен по умолчанию для следующих нарезок.`)
    } catch (err: any) {
      setStatusMsg(`Ошибка сохранения шаблона: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const buildCustomSubtitles = () => {
    if (!customSubText.trim()) return undefined
    const lines = customSubText.split(/\n+/).map((s) => s.trim()).filter(Boolean)
    if (!lines.length) return undefined
    const dur = Math.max(2, state.end_time - state.start_time)
    const step = dur / lines.length
    return lines.map((txt, idx) => ({
      start: state.start_time + idx * step,
      end: state.start_time + (idx + 1) * step,
      text: txt,
    }))
  }

  const saveAndExport = async () => {
    const pid = initialClip?.project_id || projectId
    if (!pid) {
      setStatusMsg('Сначала выберите трансляцию или клип.')
      return
    }
    setBusy(true)
    setStatusMsg('Сохранение и рендеринг MP4 (NVENC + WYSIWYG оформление)...')
    try {
      const saved = await api.saveClip({
        project_id: pid,
        clip_id: activeClipId,
        expected_version: activeVersion,
        title: state.title,
        start_time: state.start_time,
        end_time: state.end_time,
        aspect: state.aspect,
        layout: state.layout,
        timeline: {
          template: state.template,
          subtitle_preset: state.subtitle_preset,
          subtitle_scale: state.subtitle_scale,
          transition: state.transition,
          sfx_style: state.sfx_style,
          safe_zone_platform: state.safe_zone_platform,
          volume_gain: state.volume_gain,
          normalize_audio: state.normalize_audio,
          denoise_audio: state.denoise_audio,
          overlays: state.overlays,
          banners: state.banners,
          stickers: state.stickers,
          split_ratio: state.split_ratio,
          cam1_crop: state.cam1_crop,
          cam2_crop: state.cam2_crop,
          custom_regions: state.custom_regions,
          cut_ranges: state.cut_ranges,
          remove_silence: removeSilence,
          add_subtitles: addSubtitles,
          add_zoom: addZoom,
        },
      })
      const cid = saved.clip.id
      setActiveClipId(cid)
      setActiveVersion(typeof saved.clip.timeline?.native_version === 'number' ? saved.clip.timeline.native_version : null)
      const res = await api.renderClip(cid, {
        aspect: state.aspect,
        layout: state.layout,
        split_ratio: state.split_ratio,
        remove_silence: removeSilence,
        add_subtitles: addSubtitles,
        add_zoom: addZoom,
        add_sfx: state.sfx_style !== 'none',
        subtitle_preset: state.subtitle_preset,
        subtitle_scale: state.subtitle_scale,
        transition: state.transition,
        sfx_style: state.sfx_style,
        censor_profanity: censorProfanity,
        template: state.template,
        custom_subtitles: buildCustomSubtitles(),
        overlays: state.overlays,
        banners: state.banners,
        cam1_crop: state.cam1_crop,
        cam2_crop: state.cam2_crop,
        custom_regions: state.custom_regions,
        stickers: state.stickers,
        safe_zone_platform: state.safe_zone_platform,
        normalize_audio: state.normalize_audio,
        denoise_audio: state.denoise_audio,
        volume_gain: state.volume_gain,
        cut_ranges: state.cut_ranges,
      })
      setPreviewPath(clipUrl(res.clip.id)+'/video?rev='+Date.now())
      setQcInfo(res.qc)
      setStatusMsg(`Готово! Экспорт (${res.render.encoder}, слоёв: ${res.render.overlays_rendered}) -> ${res.clip.export_path}`)
      await loadClips()
    } catch (err: any) {
      setStatusMsg(`Ошибка экспорта: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const runQuickAiEdit = async () => {
    const pid = initialClip?.project_id || projectId
    if (!pid || !aiCmd.trim()) return
    setBusy(true)
    setStatusMsg('ИИ-монтажёр применяет команду...')
    try {
      const r = await api.runAgent(aiCmd.trim(), pid)
      setStatusMsg(r.reply || 'Команда выполнена.')
      setAiCmd('')
      await loadClips()
    } finally {
      setBusy(false)
    }
  }

  const selectedLayer = state.overlays.find((l) => l.id === selectedLayerId) || null
  const outsideWarning =
    selectedLayer && state.aspect === '9:16' && state.safe_zone_platform !== 'none'
      ? isLayerOutsideSafeZone(selectedLayer, state.safe_zone_platform)
      : false

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="hero-banner" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          <div className="page-title">Редактор клипа & Визуальное оформление</div>
          <div className="page-sub">
            Перетаскивайте текст и логотипы прямо поверх предпросмотра. Итоговый MP4 точно соответствует предпросмотру.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn" disabled={!undoStack.length} onClick={undo}>↶ Отменить</button>
          <button className="btn" disabled={!redoStack.length} onClick={redo}>↷ Повторить</button>
          <button className="btn" disabled={busy} onClick={() => saveAsTemplate(true)}>★ Сохранить как шаблон</button>
          <button className="btn primary" disabled={busy} onClick={saveAndExport}>
            {busy ? 'Рендеринг...' : 'Экспорт MP4'}
          </button>
        </div>
      </div>

      {statusMsg && <div className="card" style={{ padding: '10px 14px', fontSize: 12, color: 'var(--platinum)' }}>{statusMsg}</div>}
      {qcInfo && (
        <div className={`badge ${qcInfo.ok ? 'ok' : ''}`} style={{ alignSelf: 'flex-start' }}>
          QC: {qcInfo.ok ? `OK · ${qcInfo.probe?.width}x${qcInfo.probe?.height} · ${qcInfo.mean_volume_db} dB · bt709` : (qcInfo.issues || []).join('; ')}
        </div>
      )}

      <div className="grid-2" style={{ gridTemplateColumns: '380px 1fr', alignItems: 'start' }}>
        {/* Left: Interactive WYSIWYG Preview Canvas */}
        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12, alignItems: 'center' }}>
          <div style={{ width: '100%', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <select
              className="select"
              style={{ width: 150, padding: '6px 8px', fontSize: 12 }}
              value={state.safe_zone_platform}
              onChange={(e) => pushState({ ...state, safe_zone_platform: e.target.value as any })}
            >
              <option value="tiktok">Safe Zone: TikTok</option>
              <option value="shorts">Safe Zone: Shorts</option>
              <option value="reels">Safe Zone: Reels</option>
              <option value="none">Без Safe Zone</option>
            </select>
            <label style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 5 }}>
              <input type="checkbox" checked={showSafeZones} onChange={(e) => setShowSafeZones(e.target.checked)} />
              Сетка зон
            </label>
          </div>

          <OverlayCanvas
            videoUrl={previewPath}
            aspect={state.aspect}
            overlays={state.overlays}
            selectedId={selectedLayerId}
            onSelect={setSelectedLayerId}
            onChangeLayer={updateLayer}
            safeZonePlatform={state.safe_zone_platform}
            showSafeZones={showSafeZones}
            profileTwitch={profile?.twitch_nick}
            subtitlePreviewText={addSubtitles ? (customSubText.split('\n')[0] || 'Субтитры с подсветкой слов') : undefined}
            subtitleScale={state.subtitle_scale}
          />

          <div style={{ width: '100%', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button className="btn" style={{ fontSize: 11, padding: '6px 8px' }} onClick={() => addTextLayer('twitch', 'Twitch: {twitch}')}>+ Ник Twitch</button>
            <button className="btn" style={{ fontSize: 11, padding: '6px 8px' }} onClick={() => addTextLayer('custom', 'Новый текст')}>+ Текст</button>
            <button className="btn" style={{ fontSize: 11, padding: '6px 8px' }} onClick={() => addTextLayer('cta', 'Подпишись на стримы!')}>+ Призыв</button>
            <label className="btn" style={{ fontSize: 11, padding: '6px 8px', cursor: 'pointer' }}>
              + PNG Лого
              <input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={uploadImageOverlay} />
            </label>
          </div>
        </div>

        {/* Right: Controls */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {/* Clip basics & Template */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="grid-2">
              <div>
                <label className="label">Название клипа</label>
                <input className="input" value={state.title} onChange={(e) => setState({ ...state, title: e.target.value })} />
              </div>
              <div>
                <label className="label">Применить шаблон</label>
                <select className="select" value={state.template} onChange={(e) => applyTemplate(e.target.value)}>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid-4">
              <div>
                <label className="label">Начало (сек)</label>
                <input className="input" type="number" step="0.5" value={state.start_time} onChange={(e) => pushState({ ...state, start_time: Number(e.target.value) })} />
              </div>
              <div>
                <label className="label">Конец (сек)</label>
                <input className="input" type="number" step="0.5" value={state.end_time} onChange={(e) => pushState({ ...state, end_time: Number(e.target.value) })} />
              </div>
              <div>
                <label className="label">Формат</label>
                <select className="select" value={state.aspect} onChange={(e) => pushState({ ...state, aspect: e.target.value as any })}>
                  <option value="9:16">9:16</option>
                  <option value="16:9">16:9</option>
                  <option value="1:1">1:1</option>
                </select>
              </div>
              <div>
                <label className="label">Кадрирование</label>
                <select className="select" value={state.layout} onChange={(e) => pushState({ ...state, layout: e.target.value as any })}>
                  <option value="split">Split (Вебка + Игра)</option>
                  <option value="blur">Blur-Fill (HUD)</option>
                  <option value="face_track">Face Track</option>
                  <option value="full">Полный кадр</option>
                </select>
              </div>
            </div>

            {/* Cut unwanted fragment */}
            <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end', flexWrap: 'wrap' }}>
              <div style={{ width: 110 }}>
                <label className="label">Вырезать с (с)</label>
                <input className="input" type="number" step="0.5" value={cutStart} onChange={(e) => setCutStart(Number(e.target.value))} />
              </div>
              <div style={{ width: 110 }}>
                <label className="label">по (с)</label>
                <input className="input" type="number" step="0.5" value={cutEnd} onChange={(e) => setCutEnd(Number(e.target.value))} />
              </div>
              <button
                className="btn"
                style={{ fontSize: 12 }}
                onClick={() => {
                  if (cutEnd > cutStart) pushState({ ...state, cut_ranges: [...state.cut_ranges, [cutStart, cutEnd]] })
                }}
              >
                ✂ Вырезать фрагмент
              </button>
              {state.cut_ranges.map((c, idx) => (
                <span key={idx} className="badge" style={{ cursor: 'pointer' }} onClick={() => pushState({ ...state, cut_ranges: state.cut_ranges.filter((_, i) => i !== idx) })}>
                  Вырез {c[0]}–{c[1]}с ×
                </span>
              ))}
            </div>
          </div>

          {/* Selected Overlay Layer Inspector */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div style={{ fontWeight: 700, fontSize: 14 }}>Текстовые и графические слои ({state.overlays.length})</div>
              {selectedLayer && (
                <div style={{ display: 'flex', gap: 6 }}>
                  {outsideWarning && (
                    <button
                      className="btn primary"
                      style={{ fontSize: 11, padding: '4px 8px' }}
                      onClick={() => updateLayer(selectedLayer.id, clampToSafeZone(selectedLayer, state.safe_zone_platform))}
                    >
                      В безопасную зону
                    </button>
                  )}
                  <button className="btn" style={{ fontSize: 11, padding: '4px 8px' }} onClick={() => updateLayer(selectedLayer.id, { z_index: (selectedLayer.z_index || 10) + 5 })}>Слой ↑</button>
                  <button className="btn" style={{ fontSize: 11, padding: '4px 8px' }} onClick={() => updateLayer(selectedLayer.id, { z_index: Math.max(1, (selectedLayer.z_index || 10) - 5) })}>Слой ↓</button>
                  <button className="btn" style={{ fontSize: 11, padding: '4px 8px' }} onClick={duplicateSelected}>Дубль</button>
                  <button className="btn" style={{ fontSize: 11, padding: '4px 8px', color: 'var(--err)' }} onClick={deleteSelected}>Удалить</button>
                </div>
              )}
            </div>

            {state.overlays.length > 0 && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {state.overlays.map((l) => (
                  <button
                    key={l.id}
                    className={`btn ${l.id === selectedLayerId ? 'primary' : ''}`}
                    style={{ fontSize: 11, padding: '4px 9px' }}
                    onClick={() => setSelectedLayerId(l.id)}
                  >
                    {l.kind === 'image' ? '🖼 Логотип' : (l.text || 'Текст').slice(0, 22)}
                  </button>
                ))}
              </div>
            )}

            {selectedLayer ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {selectedLayer.kind === 'text' && (
                  <div className="grid-2">
                    <div>
                      <label className="label">Текст надписи</label>
                      <input className="input" value={selectedLayer.text} onChange={(e) => updateLayer(selectedLayer.id, { text: e.target.value })} />
                    </div>
                    <div>
                      <label className="label">Шрифт</label>
                      <select className="select" value={selectedLayer.font_family} onChange={(e) => updateLayer(selectedLayer.id, { font_family: e.target.value })}>
                        {(meta?.fonts || ['Segoe UI', 'Arial', 'Impact']).map((f: string) => (
                          <option key={f} value={f}>{f}</option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}

                <div className="grid-4">
                  {selectedLayer.kind === 'image' ? (
                    <div>
                      <label className="label">Ширина лого ({Math.round(selectedLayer.width * 100)}%)</label>
                      <input type="range" min={0.08} max={0.65} step={0.02} value={selectedLayer.width} onChange={(e) => updateLayer(selectedLayer.id, { width: Number(e.target.value) })} style={{ width: '100%' }} />
                    </div>
                  ) : (
                    <div>
                      <label className="label">Размер ({selectedLayer.font_size})</label>
                      <input type="range" min={18} max={84} value={selectedLayer.font_size} onChange={(e) => updateLayer(selectedLayer.id, { font_size: Number(e.target.value) })} style={{ width: '100%' }} />
                    </div>
                  )}
                  <div>
                    <label className="label">Прозрачность ({Math.round(selectedLayer.opacity * 100)}%)</label>
                    <input type="range" min={0.1} max={1} step={0.05} value={selectedLayer.opacity} onChange={(e) => updateLayer(selectedLayer.id, { opacity: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                  <div>
                    <label className="label">Толщина обводки ({selectedLayer.stroke_width}px)</label>
                    <input type="range" min={0} max={10} value={selectedLayer.stroke_width} onChange={(e) => updateLayer(selectedLayer.id, { stroke_width: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                  <div>
                    <label className="label">Поворот ({selectedLayer.rotation}°)</label>
                    <input type="range" min={-30} max={30} value={selectedLayer.rotation} onChange={(e) => updateLayer(selectedLayer.id, { rotation: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                </div>

                <div className="grid-4">
                  <div>
                    <label className="label">Цвет текста</label>
                    <input type="color" className="input" style={{ height: 34, padding: 2 }} value={selectedLayer.color} onChange={(e) => updateLayer(selectedLayer.id, { color: e.target.value })} />
                  </div>
                  <div>
                    <label className="label">Цвет обводки</label>
                    <input type="color" className="input" style={{ height: 34, padding: 2 }} value={selectedLayer.stroke_color} onChange={(e) => updateLayer(selectedLayer.id, { stroke_color: e.target.value })} />
                  </div>
                  <div>
                    <label className="label">Цвет фона</label>
                    <input type="color" className="input" style={{ height: 34, padding: 2 }} value={selectedLayer.bg_color} onChange={(e) => updateLayer(selectedLayer.id, { bg_color: e.target.value })} />
                  </div>
                  <div>
                    <label className="label">Скругление ({selectedLayer.bg_radius})</label>
                    <input type="range" min={0} max={32} value={selectedLayer.bg_radius} onChange={(e) => updateLayer(selectedLayer.id, { bg_radius: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                </div>

                <div className="grid-3">
                  <div>
                    <label className="label">Анимация</label>
                    <select className="select" value={selectedLayer.animation} onChange={(e) => updateLayer(selectedLayer.id, { animation: e.target.value })}>
                      {Object.entries(meta?.animations || { fade_in: 'Плавное появление' }).map(([k, v]) => (
                        <option key={k} value={k}>{String(v)}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="label">Режим показа</label>
                    <select className="select" value={selectedLayer.timing_mode} onChange={(e) => updateLayer(selectedLayer.id, { timing_mode: e.target.value })}>
                      {Object.entries(meta?.timing_modes || { full: 'Весь клип' }).map(([k, v]) => (
                        <option key={k} value={k}>{String(v)}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="label">Выравнивание</label>
                    <select className="select" value={selectedLayer.align} onChange={(e) => updateLayer(selectedLayer.id, { align: e.target.value as any })}>
                      <option value="left">По левому краю</option>
                      <option value="center">По центру</option>
                      <option value="right">По правому краю</option>
                    </select>
                  </div>
                </div>

                <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12 }}>
                  <label><input type="checkbox" checked={selectedLayer.bg_enabled} onChange={(e) => updateLayer(selectedLayer.id, { bg_enabled: e.target.checked })} /> Фон</label>
                  <label><input type="checkbox" checked={selectedLayer.shadow_enabled} onChange={(e) => updateLayer(selectedLayer.id, { shadow_enabled: e.target.checked })} /> Тень</label>
                  <label><input type="checkbox" checked={selectedLayer.glow_enabled} onChange={(e) => updateLayer(selectedLayer.id, { glow_enabled: e.target.checked })} /> Свечение</label>
                </div>
              </div>
            ) : (
              <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                Нажмите на слой на видео или добавьте новый (+ Ник Twitch, + Текст, + PNG Лого).
              </div>
            )}
          </div>

          {/* Subtitles, Audio & Effects */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="grid-4">
              <div>
                <label className="label">Стиль субтитров</label>
                <select className="select" value={state.subtitle_preset} onChange={(e) => pushState({ ...state, subtitle_preset: e.target.value })}>
                  <option value="obsidian_minimal">VANTA Obsidian</option>
                  <option value="karaoke_gold">Karaoke Gold</option>
                  <option value="cyber_pop">Cyber Pop</option>
                  <option value="neon_bounce">Neon Bounce</option>
                  <option value="box_highlight">Box Highlight</option>
                </select>
              </div>
              <div>
                <label className="label">Размер субтитров ({Math.round(state.subtitle_scale * 100)}%)</label>
                <input type="range" min={0.75} max={1.55} step={0.05} value={state.subtitle_scale} onChange={(e) => setState({ ...state, subtitle_scale: Number(e.target.value) })} style={{ width: '100%' }} />
              </div>
              <div>
                <label className="label">Переход</label>
                <select className="select" value={state.transition} onChange={(e) => pushState({ ...state, transition: e.target.value })}>
                  <option value="fade">Fade</option>
                  <option value="flash">Flash</option>
                  <option value="none">Нет</option>
                </select>
              </div>
              <div>
                <label className="label">SFX</label>
                <select className="select" value={state.sfx_style} onChange={(e) => pushState({ ...state, sfx_style: e.target.value })}>
                  <option value="whoosh">Whoosh</option>
                  <option value="pop">Pop</option>
                  <option value="impact">Impact</option>
                  <option value="riser">Riser</option>
                  <option value="ding">Ding</option>
                  <option value="none">Без SFX</option>
                </select>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12, alignItems: 'center' }}>
              <label><input type="checkbox" checked={addSubtitles} onChange={(e) => setAddSubtitles(e.target.checked)} /> Субтитры</label>
              <label><input type="checkbox" checked={removeSilence} onChange={(e) => setRemoveSilence(e.target.checked)} /> Удалять паузы</label>
              <label><input type="checkbox" checked={addZoom} onChange={(e) => setAddZoom(e.target.checked)} /> Динамический зум</label>
              <label><input type="checkbox" checked={censorProfanity} onChange={(e) => setCensorProfanity(e.target.checked)} /> Цензура мата</label>
              <label><input type="checkbox" checked={state.normalize_audio} onChange={(e) => setState({ ...state, normalize_audio: e.target.checked })} /> Нормализация звука</label>
              <label><input type="checkbox" checked={state.denoise_audio} onChange={(e) => setState({ ...state, denoise_audio: e.target.checked })} /> Шумоподавление</label>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                Громкость: {Math.round(state.volume_gain * 100)}%
                <input type="range" min={0.4} max={2.0} step={0.1} value={state.volume_gain} onChange={(e) => setState({ ...state, volume_gain: Number(e.target.value) })} style={{ width: 80 }} />
              </span>
            </div>

            <div>
              <label className="label">Ручная правка текста субтитров (необязательно, по строкам)</label>
              <textarea className="textarea" rows={2} value={customSubText} onChange={(e) => setCustomSubText(e.target.value)} placeholder="Оставьте пустым для автоматических субтитров Whisper с пословной подсветкой" />
            </div>

            {/* Inline AI Re-edit bar */}
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                className="input"
                placeholder="Команда ИИ-монтажёру: например «Сделай субтитры крупнее и добавь мой ник Twitch»"
                value={aiCmd}
                onChange={(e) => setAiCmd(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && runQuickAiEdit()}
              />
              <button className="btn" disabled={busy || !aiCmd.trim()} onClick={runQuickAiEdit}>
                Повторный монтаж ИИ
              </button>
            </div>
          </div>

          {clips.length > 0 && (
            <div className="card" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <span style={{ fontSize: 12, color: 'var(--muted)' }}>Клипы проекта:</span>
              {clips.map((c) => (
                <button
                  key={c.id}
                  className={`btn ${c.id === activeClipId ? 'primary' : ''}`}
                  style={{ fontSize: 11, padding: '5px 9px' }}
                  onClick={() => applyClipToEditor(c)}
                >
                  {c.title.slice(0, 26)}
                </button>
              ))}
            </div>
          )}

          <VisualStudioLibrary
            aspect={state.aspect}
            layout={state.layout}
            splitRatio={state.split_ratio}
            subtitlePreset={state.subtitle_preset}
            banners={state.banners}
            stickers={state.stickers}
            onSelectAspect={(a) => pushState({ ...state, aspect: a })}
            onSelectLayout={(l) => pushState({ ...state, layout: l })}
            onChangeSplitRatio={(r) => setState((prev) => ({ ...prev, split_ratio: r }))}
            onSelectSubtitlePreset={(p) => pushState({ ...state, subtitle_preset: p })}
            onAddBanner={(b) => pushState({ ...state, banners: [...state.banners, b] })}
            onUpdateBanners={(bnrs) => pushState({ ...state, banners: bnrs })}
            onAddSticker={(s) => pushState({ ...state, stickers: [...state.stickers, s] })}
            onUpdateStickers={(stks) => pushState({ ...state, stickers: stks })}
            cam1Crop={state.cam1_crop}
            cam2Crop={state.cam2_crop}
            customRegions={state.custom_regions}
            onChangeCam1Crop={(r) => setState((prev) => ({ ...prev, cam1_crop: r }))}
            onChangeCam2Crop={(r) => setState((prev) => ({ ...prev, cam2_crop: r }))}
            onChangeCustomRegions={(regs) => setState((prev) => ({ ...prev, custom_regions: regs }))}
            onApplyDirectorMode={async (mode) => {
              try {
                const res = await api.studioDirectorPlan({
                  mode,
                  aspect: state.aspect,
                  template_id: state.template,
                  moment: initialMoment || { title: state.title, game: 'auto', moment_category: 'humor' },
                })
                if (res?.plan) {
                  const pl = res.plan
                  pushState({
                    ...state,
                    layout: pl.layout_id || state.layout,
                    subtitle_preset: pl.subtitle_preset || state.subtitle_preset,
                    transition: pl.transition || 'none',
                    sfx_style: pl.sfx_style || 'none',
                    banners: pl.banners || [],
                    stickers: pl.stickers || [],
                  })
                  setRemoveSilence(Boolean(pl.remove_silence))
                  setAddZoom(Boolean(pl.add_zoom))
                  setStatusMsg(pl.plan_reason || 'AI Director 2.0 применил оформление')
                }
              } catch (err: any) {
                setStatusMsg(err?.message || 'Ошибка AI Director 2.0')
              }
            }}
          />
        </div>
      </div>
    </div>
  )
}
