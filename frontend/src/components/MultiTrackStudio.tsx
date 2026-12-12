import { useEffect, useMemo, useState } from 'react'
import { api, clipUrl, projectSourceUrl } from '../api'
import { ClipItem, MomentItem, OverlayLayer, StreamerProfile, UserTemplate } from '../types'
import {
  OverlayCanvas,
  SelectedCanvasItem,
  SubtitleStyleMeta,
  TranscriptSegment,
  clampToSafeZone,
  isLayerOutsideSafeZone,
} from './OverlayCanvas'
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

function normalizeBanner(b: any, idx: number, fallbackNick: string): BannerItem {
  return {
    id: String(b.id || `bnr_${idx}_${b.preset || 'twitch'}`),
    platform: String(b.platform || 'twitch'),
    preset: String(b.preset || 'twitch_purple_white'),
    nick: String(b.nick || fallbackNick || 'diinjka'),
    custom_text: String(b.custom_text || ''),
    x: Number(b.x ?? 0.5),
    y: Number(b.y ?? 0.21),
    scale: Number(b.scale ?? 1.0),
    opacity: Number(b.opacity ?? 0.98),
    timing_mode: String(b.timing_mode || 'full'),
    start_sec: Number(b.start_sec ?? 0),
    duration_sec: Number(b.duration_sec ?? 999),
    animation: String(b.animation || 'fade_in'),
    visible: b.visible !== false,
    z_index: Number(b.z_index ?? 20),
  }
}

function normalizeSticker(s: any, idx: number): StickerItem {
  return {
    id: String(s.id || `stk_${idx}_${s.sticker_id || 'item'}`),
    sticker_id: String(s.sticker_id || ''),
    name: String(s.name || s.sticker_id || 'Стикер'),
    asset_path: s.asset_path,
    effect: String(s.effect || 'pop'),
    x: Number(s.x ?? 0.8),
    y: Number(s.y ?? 0.22),
    scale: Number(s.scale ?? 0.85),
    opacity: Number(s.opacity ?? 0.96),
    delay: Number(s.delay ?? 0.4),
    duration: Number(s.duration ?? 4.0),
    loop: s.loop !== false,
    z_index: Number(s.z_index ?? 25),
    visible: s.visible !== false,
  }
}

export function MultiTrackStudio({ projectId, initialMoment, initialClip }: Props) {
  const [clips, setClips] = useState<ClipItem[]>([])
  const [activeClipId, setActiveClipId] = useState<string | null>(null)
  const [activeVersion, setActiveVersion] = useState<number | null>(null)
  const [activeExportPath, setActiveExportPath] = useState<string | null>(null)
  const [sourceAvailable, setSourceAvailable] = useState<boolean>(false)
  const [previewMode, setPreviewMode] = useState<'source' | 'export'>('source')
  const [exportRev, setExportRev] = useState<number>(Date.now())
  const [transcriptSegments, setTranscriptSegments] = useState<TranscriptSegment[]>([])
  const [templates, setTemplates] = useState<UserTemplate[]>([])
  const [profile, setProfile] = useState<StreamerProfile | null>(null)
  const [meta, setMeta] = useState<any>(null)
  const [studioCatalog, setStudioCatalog] = useState<any>(null)
  const [selectedItem, setSelectedItem] = useState<SelectedCanvasItem>(null)
  const [showSafeZones, setShowSafeZones] = useState(true)
  const [cutStart, setCutStart] = useState(5)
  const [cutEnd, setCutEnd] = useState(8)
  const [aiCmd, setAiCmd] = useState('')
  const [dirty, setDirty] = useState(false)

  const [state, setState] = useState<EditState>({
    title: 'Новый клип',
    start_time: 0,
    end_time: 28,
    aspect: '9:16',
    layout: 'blur_backdrop',
    split_ratio: 0.35,
    template: 'vanta_obsidian',
    subtitle_preset: 'active_word_pill',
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
  const [saving, setSaving] = useState(false)
  const [statusMsg, setStatusMsg] = useState('')
  const [qcInfo, setQcInfo] = useState<any>(null)

  const effectiveProjectId = initialClip?.project_id || projectId

  useEffect(() => {
    Promise.all([api.templates(), api.profile(), api.brandingMeta(), api.studioCatalog()])
      .then(([tRes, pRes, mRes, cRes]) => {
        setTemplates(tRes.templates || [])
        setProfile(pRes.profile)
        setMeta(mRes)
        setStudioCatalog(cRes)
      })
      .catch(() => {})
  }, [])

  const applyClipToEditor = (c: ClipItem, hasSource: boolean) => {
    const tl = c.timeline || {}
    const nick = String(profile?.twitch_nick || 'diinjka').replace(/^@/, '')
    setActiveClipId(c.id)
    setActiveVersion(typeof tl.native_version === 'number' ? tl.native_version : null)
    setActiveExportPath(c.export_path || null)
    setState({
      title: c.title,
      start_time: c.start_time,
      end_time: c.end_time,
      aspect: (c.aspect as any) || '9:16',
      layout: c.layout || 'blur_backdrop',
      split_ratio: Number(tl.split_ratio ?? 0.35),
      template: tl.template || 'vanta_obsidian',
      subtitle_preset: tl.subtitle_preset || 'active_word_pill',
      subtitle_scale: Number(tl.subtitle_scale ?? 1.0),
      transition: tl.transition || 'none',
      sfx_style: tl.sfx_style || 'none',
      safe_zone_platform: tl.safe_zone_platform || 'tiktok',
      volume_gain: Number(tl.volume_gain ?? 1.0),
      normalize_audio: tl.normalize_audio !== false,
      denoise_audio: Boolean(tl.denoise_audio),
      overlays: Array.isArray(tl.overlays) ? tl.overlays : [],
      banners: Array.isArray(tl.banners) ? tl.banners.map((b: any, i: number) => normalizeBanner(b, i, nick)) : [],
      stickers: Array.isArray(tl.stickers) ? tl.stickers.map((s: any, i: number) => normalizeSticker(s, i)) : [],
      cut_ranges: Array.isArray(tl.cut_ranges) ? tl.cut_ranges : [],
      cam1_crop: tl.cam1_crop || undefined,
      cam2_crop: tl.cam2_crop || undefined,
      custom_regions: Array.isArray(tl.custom_regions) ? tl.custom_regions : undefined,
    })
    setRemoveSilence(Boolean(tl.remove_silence))
    setAddSubtitles(tl.add_subtitles !== false)
    setAddZoom(Boolean(tl.add_zoom))
    setUndoStack([])
    setRedoStack([])
    setSelectedItem(null)
    setDirty(false)
    setPreviewMode(hasSource ? 'source' : 'export')
  }

  const loadClips = async (preserveSelection = false) => {
    const pid = effectiveProjectId
    if (!pid) return
    const r = await api.projectDetail(pid)
    const hasSrc = Boolean(r.source_available)
    setSourceAvailable(hasSrc)
    setTranscriptSegments(Array.isArray(r.transcript) ? r.transcript : [])
    setClips(r.clips || [])
    if (preserveSelection && activeClipId) {
      const updated = (r.clips || []).find((x: ClipItem) => x.id === activeClipId)
      if (updated) {
        setActiveExportPath(updated.export_path || null)
        setActiveVersion(typeof updated.timeline?.native_version === 'number' ? updated.timeline.native_version : null)
      }
      return
    }
    if (initialClip) {
      const fresh = (r.clips || []).find((x: ClipItem) => x.id === initialClip.id) || initialClip
      applyClipToEditor(fresh, hasSrc)
    } else if (r.clips?.length && !activeClipId) {
      applyClipToEditor(r.clips[0], hasSrc)
    } else {
      setPreviewMode(hasSrc ? 'source' : 'export')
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
      setActiveExportPath(null)
      if (sourceAvailable) setPreviewMode('source')
    }
  }, [initialMoment])

  const pushState = (next: EditState) => {
    setUndoStack((u) => [...u.slice(-29), state])
    setRedoStack([])
    setState(next)
    setDirty(true)
  }

  const patchState = (updater: (prev: EditState) => EditState) => {
    setState(updater)
    setDirty(true)
  }

  const undo = () => {
    if (!undoStack.length) return
    const prev = undoStack[undoStack.length - 1]
    setUndoStack((u) => u.slice(0, -1))
    setRedoStack((r) => [...r, state])
    setState(prev)
    setDirty(true)
  }

  const redo = () => {
    if (!redoStack.length) return
    const next = redoStack[redoStack.length - 1]
    setRedoStack((r) => r.slice(0, -1))
    setUndoStack((u) => [...u, state])
    setState(next)
    setDirty(true)
  }

  const resetStyling = () => {
    pushState({
      ...state,
      layout: 'blur_backdrop',
      subtitle_preset: 'active_word_pill',
      subtitle_scale: 1.0,
      transition: 'none',
      sfx_style: 'none',
      overlays: [],
      banners: [],
      stickers: [],
    })
    setSelectedItem(null)
    setStatusMsg('Оформление сброшено к базовым настройкам. Нажмите «Сохранить» или «Применить и отрендерить MP4».')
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
    patchState((prev) => ({
      ...prev,
      overlays: prev.overlays.map((l) => (l.id === id ? { ...l, ...patch } : l)),
    }))
  }

  const updateBanner = (id: string, patch: Partial<BannerItem>) => {
    patchState((prev) => ({
      ...prev,
      banners: prev.banners.map((b) => (b.id === id ? { ...b, ...patch } : b)),
    }))
  }

  const updateSticker = (id: string, patch: Partial<StickerItem>) => {
    patchState((prev) => ({
      ...prev,
      stickers: prev.stickers.map((s) => (s.id === id ? { ...s, ...patch } : s)),
    }))
  }

  const addTextLayer = (role: string, defaultText: string) => {
    const lyr = makeDefaultLayer(role, defaultText, 0.14 + (state.overlays.length % 4) * 0.08)
    pushState({ ...state, overlays: [...state.overlays, lyr] })
    setSelectedItem({ kind: 'overlay', id: lyr.id })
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
    setSelectedItem({ kind: 'overlay', id: lyr.id })
    setStatusMsg(`Добавлено PNG-изображение: ${r.filename}`)
  }

  const duplicateSelected = () => {
    if (!selectedItem) return
    if (selectedItem.kind === 'overlay') {
      const src = state.overlays.find((l) => l.id === selectedItem.id)
      if (!src) return
      const copy: OverlayLayer = {
        ...JSON.parse(JSON.stringify(src)),
        id: `lyr_${Date.now()}`,
        x: Math.min(0.8, src.x + 0.04),
        y: Math.min(0.8, src.y + 0.04),
      }
      pushState({ ...state, overlays: [...state.overlays, copy] })
      setSelectedItem({ kind: 'overlay', id: copy.id })
    } else if (selectedItem.kind === 'banner') {
      const src = state.banners.find((b) => b.id === selectedItem.id)
      if (!src) return
      const copy: BannerItem = { ...src, id: `bnr_${Date.now()}`, y: Math.min(0.85, src.y + 0.08) }
      pushState({ ...state, banners: [...state.banners, copy] })
      setSelectedItem({ kind: 'banner', id: copy.id })
    } else if (selectedItem.kind === 'sticker') {
      const src = state.stickers.find((s) => s.id === selectedItem.id)
      if (!src) return
      const copy: StickerItem = { ...src, id: `stk_${Date.now()}`, x: Math.max(0.1, src.x - 0.08) }
      pushState({ ...state, stickers: [...state.stickers, copy] })
      setSelectedItem({ kind: 'sticker', id: copy.id })
    }
  }

  const deleteSelected = () => {
    if (!selectedItem) return
    if (selectedItem.kind === 'overlay') {
      pushState({ ...state, overlays: state.overlays.filter((l) => l.id !== selectedItem.id) })
    } else if (selectedItem.kind === 'banner') {
      pushState({ ...state, banners: state.banners.filter((b) => b.id !== selectedItem.id) })
    } else if (selectedItem.kind === 'sticker') {
      pushState({ ...state, stickers: state.stickers.filter((s) => s.id !== selectedItem.id) })
    }
    setSelectedItem(null)
  }

  const saveAsTemplate = async (setDefault = true) => {
    const name = window.prompt('Название пользовательского шаблона:', `Мой стиль (${state.title.slice(0, 18) || 'VANTA'})`)
    if (!name || !name.trim()) return
    setBusy(true)
    try {
      const saved = await api.saveTemplate({
        name: name.trim(),
        description: `Создано из редактора (${state.overlays.length + state.banners.length + state.stickers.length} слоёв)`,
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
      setStatusMsg(`Шаблон «${saved.template.name}» сохранён и назначен по умолчанию.`)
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

  const persistClipPlan = async (): Promise<string | null> => {
    const pid = effectiveProjectId
    if (!pid) {
      setStatusMsg('Сначала выберите трансляцию или клип.')
      return null
    }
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
        custom_subtitles: buildCustomSubtitles(),
      },
    })
    const cid = saved.clip.id
    setActiveClipId(cid)
    setActiveVersion(typeof saved.clip.timeline?.native_version === 'number' ? saved.clip.timeline.native_version : null)
    setDirty(false)
    return cid
  }

  const saveChangesOnly = async () => {
    setSaving(true)
    setStatusMsg('Сохранение плана монтажа...')
    try {
      const cid = await persistClipPlan()
      if (cid) {
        setStatusMsg('Изменения сохранены в проект. Для записи нового MP4 нажмите «Применить и отрендерить MP4».')
        await loadClips(true)
      }
    } catch (err: any) {
      setStatusMsg(`Ошибка сохранения: ${err.message}`)
    } finally {
      setSaving(false)
    }
  }

  const saveAndExport = async () => {
    if (!sourceAvailable) {
      setStatusMsg('Исходное видео проекта удалено после завершения проекта. Повторный рендер невозможен.')
      return
    }
    setBusy(true)
    setStatusMsg('Сохранение плана и финальный рендеринг MP4 (NVENC + WYSIWYG оформление)...')
    try {
      const cid = await persistClipPlan()
      if (!cid) return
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
      setActiveExportPath(res.clip.export_path || null)
      setExportRev(Date.now())
      setQcInfo(res.qc)
      setPreviewMode('export')
      setStatusMsg(`Готово! Финальный MP4 (${res.render.encoder}, слоёв: ${res.render.overlays_rendered}) -> ${res.clip.export_path}`)
      await loadClips(true)
    } catch (err: any) {
      setStatusMsg(`Ошибка экспорта: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const runQuickAiEdit = async () => {
    const pid = effectiveProjectId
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

  const subtitleStyles: SubtitleStyleMeta[] = studioCatalog?.subtitle_styles || []
  const currentSubtitleMeta = useMemo(
    () => subtitleStyles.find((s) => s.id === state.subtitle_preset) || null,
    [subtitleStyles, state.subtitle_preset],
  )
  const layoutList = studioCatalog?.layouts || []
  const motionEffects = studioCatalog?.motion_effects || []
  const bannerPresets = studioCatalog?.banner_presets || []

  const selectedLayer = selectedItem?.kind === 'overlay' ? state.overlays.find((l) => l.id === selectedItem.id) || null : null
  const selectedBanner = selectedItem?.kind === 'banner' ? state.banners.find((b) => b.id === selectedItem.id) || null : null
  const selectedSticker = selectedItem?.kind === 'sticker' ? state.stickers.find((s) => s.id === selectedItem.id) || null : null

  const outsideWarning =
    selectedLayer && state.aspect === '9:16' && state.safe_zone_platform !== 'none'
      ? isLayerOutsideSafeZone(selectedLayer, state.safe_zone_platform)
      : false

  // Unified layer list for Layer Panel (highest z_index on top)
  const unifiedLayers = useMemo(() => {
    const items: { kind: 'overlay' | 'banner' | 'sticker'; id: string; label: string; z: number; visible: boolean; badge: string }[] = []
    state.banners.forEach((b) =>
      items.push({ kind: 'banner', id: b.id, label: `${b.platform.toUpperCase()}: @${b.nick}`, z: b.z_index || 20, visible: b.visible !== false, badge: 'Баннер' }),
    )
    state.stickers.forEach((s) =>
      items.push({ kind: 'sticker', id: s.id, label: s.name || s.sticker_id, z: s.z_index || 25, visible: s.visible !== false, badge: 'Стикер' }),
    )
    state.overlays.forEach((o) =>
      items.push({ kind: 'overlay', id: o.id, label: o.kind === 'image' ? 'PNG Логотип' : (o.text || 'Текст').slice(0, 24), z: o.z_index || 10, visible: o.visible !== false, badge: o.kind === 'image' ? 'PNG' : 'Текст' }),
    )
    return items.sort((a, b) => b.z - a.z)
  }, [state.banners, state.stickers, state.overlays])

  const activeVideoUrl =
    previewMode === 'source' && sourceAvailable && effectiveProjectId
      ? projectSourceUrl(effectiveProjectId)
      : activeClipId && activeExportPath
        ? `${clipUrl(activeClipId)}/video?rev=${exportRev}`
        : null

  const isCleanSourceActive = previewMode === 'source' && sourceAvailable && Boolean(effectiveProjectId)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Top Toolbar */}
      <div className="hero-banner" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <div className="page-title">Редактор клипа & Визуальное оформление</div>
            <span
              data-testid="unsaved-indicator"
              className="badge"
              style={{
                background: dirty ? 'rgba(245,158,11,0.18)' : 'rgba(16,185,129,0.16)',
                color: dirty ? '#fbbf24' : '#34d399',
                borderColor: dirty ? 'rgba(245,158,11,0.5)' : 'rgba(16,185,129,0.45)',
              }}
            >
              {dirty ? '● Несохранённые изменения' : '✓ Сохранено'}
            </span>
          </div>
          <div className="page-sub">
            Изменения макета, субтитров, баннеров и стикеров видны сразу поверх видео. Нажмите «Применить и отрендерить MP4» для финального экспорта.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <button className="btn" disabled={!undoStack.length} onClick={undo} title="Отменить">↶ Отменить</button>
          <button className="btn" disabled={!redoStack.length} onClick={redo} title="Повторить">↷ Повторить</button>
          <button className="btn" disabled={busy || saving} onClick={resetStyling}>↺ Сбросить</button>
          <button className="btn" disabled={busy || saving} onClick={() => saveAsTemplate(true)}>★ Шаблон</button>
          <button className="btn" disabled={busy || saving} onClick={saveChangesOnly} data-testid="btn-save-clip">
            {saving ? 'Сохранение...' : '💾 Сохранить'}
          </button>
          <button className="btn primary" disabled={busy || saving || !sourceAvailable} onClick={saveAndExport} data-testid="btn-render-clip">
            {busy ? 'Рендеринг MP4...' : '▶ Применить и отрендерить MP4'}
          </button>
        </div>
      </div>

      {!sourceAvailable && activeClipId && (
        <div className="card" style={{ padding: '10px 14px', fontSize: 12, color: '#fbbf24', borderColor: 'rgba(245,158,11,0.45)' }}>
          Исходное видео проекта удалено (проект завершён или находится в архиве). Показан готовый MP4 со встроенным оформлением — повторный рендер недоступен без исходника.
        </div>
      )}

      {statusMsg && <div className="card" style={{ padding: '10px 14px', fontSize: 12, color: 'var(--platinum)' }}>{statusMsg}</div>}
      {qcInfo && (
        <div className={`badge ${qcInfo.ok ? 'ok' : ''}`} style={{ alignSelf: 'flex-start' }}>
          QC: {qcInfo.ok ? `OK · ${qcInfo.probe?.width}x${qcInfo.probe?.height} · ${qcInfo.mean_volume_db} dB · bt709` : (qcInfo.issues || []).join('; ')}
        </div>
      )}

      <div className="grid-2" style={{ gridTemplateColumns: 'minmax(340px, 430px) 1fr', alignItems: 'start', gap: 16 }}>
        {/* Left: STICKY Interactive WYSIWYG Preview Canvas + Compact Layer Panel */}
        <div style={{ position: 'sticky', top: 12, display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10, alignItems: 'center' }}>
            {/* Live Preview vs Exported MP4 switcher */}
            <div style={{ width: '100%', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <div style={{ display: 'flex', gap: 4 }}>
                <button
                  type="button"
                  className={`btn ${previewMode === 'source' ? 'primary' : ''}`}
                  disabled={!sourceAvailable}
                  style={{ fontSize: 11, padding: '4px 8px' }}
                  onClick={() => setPreviewMode('source')}
                >
                  Живой предпросмотр
                </button>
                <button
                  type="button"
                  className={`btn ${previewMode === 'export' ? 'primary' : ''}`}
                  disabled={!activeExportPath}
                  style={{ fontSize: 11, padding: '4px 8px' }}
                  onClick={() => setPreviewMode('export')}
                >
                  Готовый MP4
                </button>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <select
                  className="select"
                  style={{ width: 118, padding: '4px 6px', fontSize: 11 }}
                  value={state.safe_zone_platform}
                  onChange={(e) => pushState({ ...state, safe_zone_platform: e.target.value as any })}
                >
                  <option value="tiktok">TikTok Zone</option>
                  <option value="shorts">Shorts Zone</option>
                  <option value="reels">Reels Zone</option>
                  <option value="none">Без зон</option>
                </select>
                <label style={{ fontSize: 11, display: 'flex', alignItems: 'center', gap: 4 }}>
                  <input type="checkbox" checked={showSafeZones} onChange={(e) => setShowSafeZones(e.target.checked)} />
                  Сетка
                </label>
              </div>
            </div>

            <OverlayCanvas
              videoUrl={activeVideoUrl}
              isCleanSource={isCleanSourceActive}
              startTime={state.start_time}
              endTime={state.end_time}
              aspect={state.aspect}
              layout={state.layout}
              splitRatio={state.split_ratio}
              cam1Crop={state.cam1_crop}
              customRegions={state.custom_regions}
              overlays={state.overlays}
              banners={state.banners}
              stickers={state.stickers}
              selectedItem={selectedItem}
              onSelectItem={setSelectedItem}
              onChangeLayer={updateLayer}
              onChangeBanner={updateBanner}
              onChangeSticker={updateSticker}
              safeZonePlatform={state.safe_zone_platform}
              showSafeZones={showSafeZones}
              profileTwitch={profile?.twitch_nick}
              showSubtitles={addSubtitles}
              subtitlePreset={state.subtitle_preset}
              subtitleStyleMeta={currentSubtitleMeta}
              subtitlePreviewText={customSubText.trim() ? customSubText.split('\n')[0] : undefined}
              subtitleScale={state.subtitle_scale}
              transcriptSegments={transcriptSegments}
              hideLiveOverlays={previewMode === 'export'}
            />

            <div style={{ width: '100%', display: 'flex', gap: 5, flexWrap: 'wrap', justifyContent: 'center' }}>
              <button className="btn" style={{ fontSize: 11, padding: '5px 8px' }} onClick={() => addTextLayer('twitch', 'Twitch: {twitch}')}>+ Ник</button>
              <button className="btn" style={{ fontSize: 11, padding: '5px 8px' }} onClick={() => addTextLayer('custom', 'Новый текст')}>+ Текст</button>
              <button className="btn" style={{ fontSize: 11, padding: '5px 8px' }} onClick={() => addTextLayer('cta', 'Подпишись на стримы!')}>+ Призыв</button>
              <label className="btn" style={{ fontSize: 11, padding: '5px 8px', cursor: 'pointer' }}>
                + PNG Лого
                <input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={uploadImageOverlay} />
              </label>
            </div>
          </div>

          {/* Compact Unified Layers Panel */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: 13 }}>Слои оформления ({unifiedLayers.length + (addSubtitles ? 1 : 0)})</strong>
              {selectedItem && (
                <div style={{ display: 'flex', gap: 4 }}>
                  <button className="btn" style={{ fontSize: 10, padding: '2px 6px' }} onClick={duplicateSelected}>Дубль</button>
                  <button className="btn" style={{ fontSize: 10, padding: '2px 6px', color: 'var(--err)' }} onClick={deleteSelected}>Удалить</button>
                </div>
              )}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 165, overflowY: 'auto' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '4px 8px', borderRadius: 6, background: 'rgba(255,255,255,0.03)', fontSize: 11 }}>
                <span>Aa Субтитры ({currentSubtitleMeta?.label || state.subtitle_preset})</span>
                <input type="checkbox" checked={addSubtitles} onChange={(e) => { setAddSubtitles(e.target.checked); setDirty(true) }} title="Вкл/выкл субтитры" />
              </div>
              {unifiedLayers.map((item) => {
                const isSel = selectedItem?.kind === item.kind && selectedItem.id === item.id
                return (
                  <div
                    key={`${item.kind}_${item.id}`}
                    onClick={() => setSelectedItem({ kind: item.kind, id: item.id })}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 6,
                      padding: '4px 8px',
                      borderRadius: 6,
                      cursor: 'pointer',
                      fontSize: 11,
                      background: isSel ? 'rgba(145,70,255,0.22)' : 'rgba(255,255,255,0.03)',
                      border: isSel ? '1px solid rgba(145,70,255,0.7)' : '1px solid transparent',
                    }}
                  >
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      <span className="badge" style={{ fontSize: 9, padding: '1px 4px', marginRight: 5 }}>{item.badge}</span>
                      {item.label}
                    </span>
                    <input
                      type="checkbox"
                      checked={item.visible}
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) => {
                        if (item.kind === 'banner') updateBanner(item.id, { visible: e.target.checked })
                        else if (item.kind === 'sticker') updateSticker(item.id, { visible: e.target.checked })
                        else updateLayer(item.id, { visible: e.target.checked })
                      }}
                      title="Показать/скрыть слой"
                    />
                  </div>
                )
              })}
            </div>
          </div>
        </div>

        {/* Right: Controls */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {/* Visual Studio Library (Moved to TOP for immediate access!) */}
          <VisualStudioLibrary
            aspect={state.aspect}
            layout={state.layout}
            splitRatio={state.split_ratio}
            subtitlePreset={state.subtitle_preset}
            banners={state.banners}
            stickers={state.stickers}
            onSelectAspect={(a) => pushState({ ...state, aspect: a })}
            onSelectLayout={(l) => pushState({ ...state, layout: l })}
            onChangeSplitRatio={(r) => patchState((prev) => ({ ...prev, split_ratio: r }))}
            onSelectSubtitlePreset={(p) => pushState({ ...state, subtitle_preset: p })}
            onAddBanner={(b) => {
              pushState({ ...state, banners: [...state.banners, b] })
              setSelectedItem({ kind: 'banner', id: b.id })
              if (sourceAvailable) setPreviewMode('source')
            }}
            onUpdateBanners={(bnrs) => pushState({ ...state, banners: bnrs })}
            onAddSticker={(s) => {
              pushState({ ...state, stickers: [...state.stickers, s] })
              setSelectedItem({ kind: 'sticker', id: s.id })
              if (sourceAvailable) setPreviewMode('source')
            }}
            onUpdateStickers={(stks) => pushState({ ...state, stickers: stks })}
            cam1Crop={state.cam1_crop}
            cam2Crop={state.cam2_crop}
            customRegions={state.custom_regions}
            onChangeCam1Crop={(r) => patchState((prev) => ({ ...prev, cam1_crop: r }))}
            onChangeCam2Crop={(r) => patchState((prev) => ({ ...prev, cam2_crop: r }))}
            onChangeCustomRegions={(regs) => patchState((prev) => ({ ...prev, custom_regions: regs }))}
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
                  const nick = String(profile?.twitch_nick || 'diinjka').replace(/^@/, '')
                  pushState({
                    ...state,
                    layout: pl.layout_id || state.layout,
                    subtitle_preset: pl.subtitle_preset || state.subtitle_preset,
                    transition: pl.transition || 'none',
                    sfx_style: pl.sfx_style || 'none',
                    banners: (pl.banners || []).map((b: any, i: number) => normalizeBanner(b, i, nick)),
                    stickers: (pl.stickers || []).map((s: any, i: number) => normalizeSticker(s, i)),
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

          {/* Selected Element Inspector (Banner / Sticker / Overlay) */}
          {(selectedBanner || selectedSticker || selectedLayer) && (
            <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div style={{ fontWeight: 700, fontSize: 14 }}>
                  {selectedBanner ? `Свойства баннера (${selectedBanner.preset})` : selectedSticker ? `Свойства стикера (${selectedSticker.name || selectedSticker.sticker_id})` : 'Свойства слоя'}
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  {outsideWarning && selectedLayer && (
                    <button className="btn primary" style={{ fontSize: 11, padding: '4px 8px' }} onClick={() => updateLayer(selectedLayer.id, clampToSafeZone(selectedLayer, state.safe_zone_platform))}>
                      В безопасную зону
                    </button>
                  )}
                  <button
                    className="btn"
                    style={{ fontSize: 11, padding: '4px 8px' }}
                    onClick={() => {
                      if (selectedBanner) updateBanner(selectedBanner.id, { z_index: (selectedBanner.z_index || 20) + 5 })
                      else if (selectedSticker) updateSticker(selectedSticker.id, { z_index: (selectedSticker.z_index || 25) + 5 })
                      else if (selectedLayer) updateLayer(selectedLayer.id, { z_index: (selectedLayer.z_index || 10) + 5 })
                    }}
                  >
                    Слой ↑
                  </button>
                  <button
                    className="btn"
                    style={{ fontSize: 11, padding: '4px 8px' }}
                    onClick={() => {
                      if (selectedBanner) updateBanner(selectedBanner.id, { z_index: Math.max(1, (selectedBanner.z_index || 20) - 5) })
                      else if (selectedSticker) updateSticker(selectedSticker.id, { z_index: Math.max(1, (selectedSticker.z_index || 25) - 5) })
                      else if (selectedLayer) updateLayer(selectedLayer.id, { z_index: Math.max(1, (selectedLayer.z_index || 10) - 5) })
                    }}
                  >
                    Слой ↓
                  </button>
                  <button className="btn" style={{ fontSize: 11, padding: '4px 8px', color: 'var(--err)' }} onClick={deleteSelected}>Удалить</button>
                </div>
              </div>

              {selectedBanner && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="grid-3">
                    <div>
                      <label className="label">Никнейм</label>
                      <input className="input" value={selectedBanner.nick} onChange={(e) => updateBanner(selectedBanner.id, { nick: e.target.value })} />
                    </div>
                    <div>
                      <label className="label">Стиль баннера</label>
                      <select className="select" value={selectedBanner.preset} onChange={(e) => {
                        const bp = bannerPresets.find((x: any) => x.id === e.target.value)
                        updateBanner(selectedBanner.id, { preset: e.target.value, platform: bp?.platform || selectedBanner.platform })
                      }}>
                        {bannerPresets.map((bp: any) => (
                          <option key={bp.id} value={bp.id}>{bp.name}</option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="label">Анимация</label>
                      <select className="select" value={selectedBanner.animation} onChange={(e) => updateBanner(selectedBanner.id, { animation: e.target.value })}>
                        <option value="fade_in">Плавное появление</option>
                        <option value="ease_out_slide">Выезд (Ease-Out)</option>
                        <option value="spring_pop">Пружинный поп</option>
                        <option value="none">Без анимации</option>
                      </select>
                    </div>
                  </div>
                  <div className="grid-4">
                    <div>
                      <label className="label">Масштаб ({Math.round(selectedBanner.scale * 100)}%)</label>
                      <input type="range" min={0.6} max={1.5} step={0.05} value={selectedBanner.scale} onChange={(e) => updateBanner(selectedBanner.id, { scale: Number(e.target.value) })} style={{ width: '100%' }} />
                    </div>
                    <div>
                      <label className="label">Прозрачность ({Math.round(selectedBanner.opacity * 100)}%)</label>
                      <input type="range" min={0.2} max={1.0} step={0.05} value={selectedBanner.opacity} onChange={(e) => updateBanner(selectedBanner.id, { opacity: Number(e.target.value) })} style={{ width: '100%' }} />
                    </div>
                    <div>
                      <label className="label">Старт (сек)</label>
                      <input type="number" className="input" step={0.5} min={0} value={selectedBanner.start_sec} onChange={(e) => updateBanner(selectedBanner.id, { timing_mode: 'custom', start_sec: Number(e.target.value) })} />
                    </div>
                    <div>
                      <label className="label">Длительность (сек)</label>
                      <input type="number" className="input" step={0.5} min={0.5} value={selectedBanner.duration_sec} onChange={(e) => updateBanner(selectedBanner.id, { timing_mode: Number(e.target.value) >= 900 ? 'full' : 'custom', duration_sec: Number(e.target.value) })} />
                    </div>
                  </div>
                </div>
              )}

              {selectedSticker && (
                <div className="grid-4">
                  <div>
                    <label className="label">Эффект Motion</label>
                    <select className="select" value={selectedSticker.effect} onChange={(e) => updateSticker(selectedSticker.id, { effect: e.target.value })}>
                      {motionEffects.map((ef: any) => (
                        <option key={ef.id} value={ef.id}>{ef.label}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="label">Масштаб ({Math.round(selectedSticker.scale * 100)}%)</label>
                    <input type="range" min={0.4} max={1.6} step={0.05} value={selectedSticker.scale} onChange={(e) => updateSticker(selectedSticker.id, { scale: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                  <div>
                    <label className="label">Прозрачность ({Math.round(selectedSticker.opacity * 100)}%)</label>
                    <input type="range" min={0.2} max={1.0} step={0.05} value={selectedSticker.opacity} onChange={(e) => updateSticker(selectedSticker.id, { opacity: Number(e.target.value) })} style={{ width: '100%' }} />
                  </div>
                  <div>
                    <label className="label">Старт / Длит. (с)</label>
                    <div style={{ display: 'flex', gap: 4 }}>
                      <input type="number" className="input" step={0.2} min={0} value={selectedSticker.delay} onChange={(e) => updateSticker(selectedSticker.id, { delay: Number(e.target.value) })} />
                      <input type="number" className="input" step={0.5} min={0.5} value={selectedSticker.duration} onChange={(e) => updateSticker(selectedSticker.id, { duration: Number(e.target.value) })} />
                    </div>
                  </div>
                </div>
              )}

              {selectedLayer && (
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
                      <label className="label">Обводка ({selectedLayer.stroke_width}px)</label>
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
              )}
            </div>
          )}

          {/* Clip basics & Template */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="grid-2">
              <div>
                <label className="label">Название клипа</label>
                <input className="input" value={state.title} onChange={(e) => patchState((prev) => ({ ...prev, title: e.target.value }))} />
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
                  <option value="4:5">4:5</option>
                </select>
              </div>
              <div>
                <label className="label">Макет (9)</label>
                <select className="select" value={state.layout} onChange={(e) => pushState({ ...state, layout: e.target.value })}>
                  {(layoutList.length ? layoutList : [
                    { id: 'blur_backdrop', name: 'Blur Backdrop' },
                    { id: 'fit_16_9', name: 'Fit 16:9' },
                    { id: 'fullscreen', name: 'Fullscreen' },
                    { id: 'top_cam', name: 'Top Cam' },
                  ]).map((l: any) => (
                    <option key={l.id} value={l.id}>{l.name}</option>
                  ))}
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

          {/* Subtitles, Audio & Effects */}
          <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="grid-4">
              <div>
                <label className="label">Стиль субтитров (12+)</label>
                <select className="select" value={state.subtitle_preset} onChange={(e) => pushState({ ...state, subtitle_preset: e.target.value })}>
                  {(subtitleStyles.length ? subtitleStyles : [
                    { id: 'active_word_pill', label: 'Active Pill Purple (Pro)' },
                    { id: 'viral_white_yellow', label: 'Viral White + Yellow' },
                    { id: 'competitor_clean_bold', label: 'Clean Bold' },
                  ]).map((st) => (
                    <option key={st.id} value={st.id}>{st.label}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="label">Размер субтитров ({Math.round(state.subtitle_scale * 100)}%)</label>
                <input type="range" min={0.75} max={1.55} step={0.05} value={state.subtitle_scale} onChange={(e) => patchState((prev) => ({ ...prev, subtitle_scale: Number(e.target.value) }))} style={{ width: '100%' }} />
              </div>
              <div>
                <label className="label">Переход</label>
                <select className="select" value={state.transition} onChange={(e) => pushState({ ...state, transition: e.target.value })}>
                  <option value="none">Нет</option>
                  <option value="fade">Fade</option>
                </select>
              </div>
              <div>
                <label className="label">SFX</label>
                <select className="select" value={state.sfx_style} onChange={(e) => pushState({ ...state, sfx_style: e.target.value })}>
                  <option value="none">Без SFX</option>
                  <option value="whoosh">Whoosh</option>
                  <option value="pop">Pop</option>
                  <option value="impact">Impact</option>
                  <option value="riser">Riser</option>
                  <option value="ding">Ding</option>
                </select>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12, alignItems: 'center' }}>
              <label><input type="checkbox" checked={addSubtitles} onChange={(e) => { setAddSubtitles(e.target.checked); setDirty(true) }} /> Субтитры</label>
              <label><input type="checkbox" checked={removeSilence} onChange={(e) => { setRemoveSilence(e.target.checked); setDirty(true) }} /> Удалять паузы</label>
              <label><input type="checkbox" checked={addZoom} onChange={(e) => { setAddZoom(e.target.checked); setDirty(true) }} /> Динамический зум</label>
              <label><input type="checkbox" checked={censorProfanity} onChange={(e) => { setCensorProfanity(e.target.checked); setDirty(true) }} /> Цензура мата</label>
              <label><input type="checkbox" checked={state.normalize_audio} onChange={(e) => patchState((prev) => ({ ...prev, normalize_audio: e.target.checked }))} /> Нормализация звука</label>
              <label><input type="checkbox" checked={state.denoise_audio} onChange={(e) => patchState((prev) => ({ ...prev, denoise_audio: e.target.checked }))} /> Шумоподавление</label>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                Громкость: {Math.round(state.volume_gain * 100)}%
                <input type="range" min={0.4} max={2.0} step={0.1} value={state.volume_gain} onChange={(e) => patchState((prev) => ({ ...prev, volume_gain: Number(e.target.value) }))} style={{ width: 80 }} />
              </span>
            </div>

            <div>
              <label className="label">Ручная правка текста субтитров (необязательно, по строкам)</label>
              <textarea className="textarea" rows={2} value={customSubText} onChange={(e) => { setCustomSubText(e.target.value); setDirty(true) }} placeholder="Оставьте пустым для автоматических субтитров Whisper с пословной подсветкой" />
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
                  onClick={() => applyClipToEditor(c, sourceAvailable)}
                >
                  {c.title.slice(0, 26)}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
