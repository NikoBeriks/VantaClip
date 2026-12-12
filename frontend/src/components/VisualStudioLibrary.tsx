import { useEffect, useState } from 'react'
import { api } from '../api'
import { FreeformLayoutEditor, FreeformRegion, NormRect } from './FreeformLayoutEditor'

export interface BannerItem {
  id: string
  platform: string
  preset: string
  nick: string
  custom_text?: string
  x: number
  y: number
  scale: number
  opacity: number
  timing_mode: string
  start_sec: number
  duration_sec: number
  animation: string
  visible: boolean
  z_index: number
}

export interface StickerItem {
  id: string
  sticker_id: string
  name?: string
  asset_path?: string
  effect: string
  x: number
  y: number
  scale: number
  opacity: number
  delay: number
  duration: number
  loop: boolean
  z_index: number
  visible: boolean
}

interface Props {
  aspect: string
  layout: string
  splitRatio: number
  subtitlePreset: string
  banners: BannerItem[]
  stickers: StickerItem[]
  onSelectAspect: (aspect: '9:16' | '16:9' | '1:1' | '4:5') => void
  onSelectLayout: (layoutId: string) => void
  onChangeSplitRatio: (ratio: number) => void
  onSelectSubtitlePreset: (presetId: string) => void
  onAddBanner: (banner: BannerItem) => void
  onUpdateBanners: (banners: BannerItem[]) => void
  onAddSticker: (sticker: StickerItem) => void
  onUpdateStickers: (stickers: StickerItem[]) => void
  onApplyDirectorMode: (mode: 'auto' | 'template' | 'manual') => void
  cam1Crop?: NormRect
  cam2Crop?: NormRect
  customRegions?: FreeformRegion[]
  onChangeCam1Crop?: (r: NormRect) => void
  onChangeCam2Crop?: (r: NormRect) => void
  onChangeCustomRegions?: (regs: FreeformRegion[]) => void
}

type LibTab = 'layouts' | 'captions' | 'banners' | 'stickers'

function LayoutSchematic({ id }: { id: string }) {
  const boxStyle = {
    width: 38,
    height: 62,
    borderRadius: 6,
    background: '#090B10',
    border: '1px solid rgba(255,255,255,0.16)',
    position: 'relative' as const,
    overflow: 'hidden' as const,
    flexShrink: 0,
  }
  const game = { background: 'rgba(145,70,255,0.34)', border: '1px solid rgba(145,70,255,0.75)' }
  const cam = { background: 'rgba(232,238,248,0.26)', border: '1px solid rgba(232,238,248,0.75)' }

  if (id === 'fullscreen') {
    return <div style={boxStyle}><div style={{ ...game, position: 'absolute', inset: 2, borderRadius: 4 }} /></div>
  }
  if (id === 'fit_16_9') {
    return (
      <div style={boxStyle}>
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 20, height: 22, borderRadius: 2 }} />
      </div>
    )
  }
  if (id === 'blur_backdrop') {
    return (
      <div style={{ ...boxStyle, background: 'linear-gradient(180deg,#1d1730,#0d1018,#1d1730)' }}>
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 20, height: 22, borderRadius: 2 }} />
      </div>
    )
  }
  if (id === 'circle_cam') {
    return (
      <div style={boxStyle}>
        <div style={{ ...game, position: 'absolute', inset: 2, borderRadius: 4 }} />
        <div style={{ ...cam, position: 'absolute', right: 4, top: 7, width: 14, height: 14, borderRadius: '50%' }} />
      </div>
    )
  }
  if (id === 'top_cam') {
    return (
      <div style={boxStyle}>
        <div style={{ ...cam, position: 'absolute', left: 2, right: 2, top: 2, height: 20, borderRadius: 3 }} />
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 24, bottom: 2, borderRadius: 3 }} />
      </div>
    )
  }
  if (id === 'bottom_cam') {
    return (
      <div style={boxStyle}>
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 2, height: 36, borderRadius: 3 }} />
        <div style={{ ...cam, position: 'absolute', left: 2, right: 2, top: 40, bottom: 2, borderRadius: 3 }} />
      </div>
    )
  }
  if (id === 'fixed_split') {
    return (
      <div style={boxStyle}>
        <div style={{ ...cam, position: 'absolute', left: 2, right: 2, top: 2, height: 27, borderRadius: 3 }} />
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 31, bottom: 2, borderRadius: 3 }} />
      </div>
    )
  }
  if (id === 'dual_cam') {
    return (
      <div style={boxStyle}>
        <div style={{ ...cam, position: 'absolute', left: 2, width: 16, top: 2, height: 20, borderRadius: 3 }} />
        <div style={{ ...cam, position: 'absolute', right: 2, width: 16, top: 2, height: 20, borderRadius: 3 }} />
        <div style={{ ...game, position: 'absolute', left: 2, right: 2, top: 24, bottom: 2, borderRadius: 3 }} />
      </div>
    )
  }
  return (
    <div style={boxStyle}>
      <div style={{ ...game, position: 'absolute', left: 4, right: 4, top: 15, height: 22, borderRadius: 3, borderStyle: 'dashed' }} />
      <div style={{ ...cam, position: 'absolute', left: 6, width: 12, bottom: 6, height: 12, borderRadius: 3 }} />
    </div>
  )
}

export function VisualStudioLibrary({
  aspect,
  layout,
  splitRatio,
  subtitlePreset,
  banners,
  stickers,
  onSelectAspect,
  onSelectLayout,
  onChangeSplitRatio,
  onSelectSubtitlePreset,
  onAddBanner,
  onUpdateBanners,
  onAddSticker,
  onUpdateStickers,
  onApplyDirectorMode,
  cam1Crop,
  cam2Crop,
  customRegions,
  onChangeCam1Crop,
  onChangeCam2Crop,
  onChangeCustomRegions,
}: Props) {
  const [localCam1, setLocalCam1] = useState<NormRect>({ x: 0.02, y: 0.64, w: 0.30, h: 0.34 })
  const [localCam2, setLocalCam2] = useState<NormRect>({ x: 0.68, y: 0.64, w: 0.30, h: 0.34 })
  const [localRegs, setLocalRegs] = useState<FreeformRegion[]>([
    { id: 'game', label: 'Игра', x: 0.04, y: 0.28, w: 0.92, h: 0.36, fit: 'contain' },
  ])
  const [tab, setTab] = useState<LibTab>('layouts')
  const [catalog, setCatalog] = useState<any>(null)
  const [bannerPlatform, setBannerPlatform] = useState<string>('twitch')
  const [stickerCat, setStickerCat] = useState<string>('twitch')
  const [selectedEffect, setSelectedEffect] = useState<string>('pop')
  const [customLayoutName, setCustomLayoutName] = useState('')
  const [msg, setMsg] = useState('')

  const reloadCatalog = () => {
    api.studioCatalog().then(setCatalog).catch(() => {})
  }

  useEffect(() => {
    reloadCatalog()
  }, [])

  const profileNick = String(catalog?.profile?.twitch_nick || 'diinjka').replace(/^@/, '')

  const handleSaveCustomLayout = async () => {
    if (!customLayoutName.trim()) return
    await api.saveStudioLayout({
      name: customLayoutName.trim(),
      base_layout: layout,
      aspect,
      split_ratio: splitRatio,
    })
    setCustomLayoutName('')
    setMsg('Макет сохранён')
    reloadCatalog()
  }

  const handleUploadSticker = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    try {
      const res = await api.uploadSticker(f)
      if (res?.sticker) {
        onAddSticker({
          id: `stk_${Date.now()}`,
          sticker_id: res.sticker.id,
          name: res.sticker.name,
          asset_path: res.sticker.asset_path,
          effect: selectedEffect,
          x: 0.80,
          y: 0.22,
          scale: 0.85,
          opacity: 0.96,
          delay: 0.4,
          duration: 4.0,
          loop: true,
          z_index: 25,
          visible: true,
        })
        setMsg(`Стикер загружен: ${res.sticker.name}`)
        reloadCatalog()
      }
    } catch (err: any) {
      setMsg(err?.message || 'Ошибка загрузки стикера')
    }
  }

  const layouts = catalog?.layouts || []
  const customLayouts = catalog?.custom_layouts || []
  const subtitleStyles = catalog?.subtitle_styles || []
  const bannerPresets = (catalog?.banner_presets || []).filter(
    (b: any) => bannerPlatform === 'all' || b.platform === bannerPlatform
  )
  const stickerCats = catalog?.sticker_categories || []
  const allStickers = (catalog?.stickers || []).filter((s: any) => s.category === stickerCat)
  const motionEffects = catalog?.motion_effects || []

  return (
    <div className="panel" style={{ marginTop: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 15, color: 'var(--platinum)' }}>
            VANTA Visual Studio 1.4.0-rc.3-dev
          </div>
          <div style={{ fontSize: 12, color: 'var(--muted)' }}>
            Макеты, Smart Captions, Баннеры с ником и Motion Studio — единая модель для предпросмотра и экспорта
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <button className="btn primary" onClick={() => onApplyDirectorMode('auto')}>
            ✦ Автооформление (AI Director 2.0)
          </button>
          <button className="btn" onClick={() => onApplyDirectorMode('template')}>
            По шаблону
          </button>
        </div>
      </div>

      {/* Mode / Library Tabs */}
      <div style={{ display: 'flex', gap: 6, marginBottom: 12, flexWrap: 'wrap' }}>
        {([
          ['layouts', '▣ Макеты (9)'],
          ['captions', 'Aa Субтитры (12)'],
          ['banners', '◈ Баннеры (24)'],
          ['stickers', '✦ Стикеры и Motion'],
        ] as [LibTab, string][]).map(([id, lbl]) => (
          <button
            key={id}
            className={`btn ${tab === id ? 'primary' : ''}`}
            onClick={() => setTab(id)}
          >
            {lbl}
          </button>
        ))}
      </div>

      {msg && <div style={{ fontSize: 12, color: '#9de0b5', marginBottom: 8 }}>{msg}</div>}

      {/* TAB 1: LAYOUT STUDIO */}
      {tab === 'layouts' && (
        <div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>Формат экспорта:</span>
            {(['9:16', '16:9', '1:1', '4:5'] as const).map((fmt) => (
              <button
                key={fmt}
                className={`btn ${aspect === fmt ? 'primary' : ''}`}
                style={{ padding: '4px 10px', fontSize: 12 }}
                onClick={() => onSelectAspect(fmt)}
              >
                {fmt}
              </button>
            ))}
            {['top_cam', 'bottom_cam', 'fixed_split', 'dual_cam'].includes(layout) && (
              <label style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 6, marginLeft: 8 }}>
                Разделение: {Math.round(splitRatio * 100)}%
                <input
                  type="range"
                  min={0.22}
                  max={0.75}
                  step={0.01}
                  value={splitRatio}
                  onChange={(e) => onChangeSplitRatio(Number(e.target.value))}
                />
              </label>
            )}
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(195px, 1fr))', gap: 8 }}>
            {layouts.map((l: any) => (
              <button
                key={l.id}
                onClick={() => onSelectLayout(l.id)}
                style={{
                  display: 'flex',
                  gap: 10,
                  alignItems: 'center',
                  textAlign: 'left',
                  padding: 8,
                  borderRadius: 10,
                  cursor: 'pointer',
                  background: layout === l.id ? 'rgba(145,70,255,0.16)' : 'rgba(255,255,255,0.03)',
                  border: layout === l.id ? '1px solid rgba(145,70,255,0.8)' : '1px solid rgba(255,255,255,0.09)',
                  color: 'var(--text)',
                }}
              >
                <LayoutSchematic id={l.id} />
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{l.name}</div>
                  <div style={{ fontSize: 11, color: 'var(--muted)', lineHeight: 1.3 }}>{l.description}</div>
                </div>
              </button>
            ))}
          </div>

          <FreeformLayoutEditor
            layout={layout}
            aspect={aspect}
            cam1Crop={cam1Crop || localCam1}
            cam2Crop={cam2Crop || localCam2}
            regions={customRegions || localRegs}
            onChangeCam1Crop={(r) => {
              setLocalCam1(r)
              onChangeCam1Crop?.(r)
            }}
            onChangeCam2Crop={(r) => {
              setLocalCam2(r)
              onChangeCam2Crop?.(r)
            }}
            onChangeRegions={(regs) => {
              setLocalRegs(regs)
              onChangeCustomRegions?.(regs)
            }}
          />

          <div style={{ display: 'flex', gap: 8, marginTop: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <input
              className="input"
              style={{ maxWidth: 220 }}
              placeholder="Название своего макета..."
              value={customLayoutName}
              onChange={(e) => setCustomLayoutName(e.target.value)}
            />
            <button className="btn" onClick={handleSaveCustomLayout}>
              Сохранить макет
            </button>
            {customLayouts.map((cl: any) => (
              <span key={cl.id} className="badge" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                <span style={{ cursor: 'pointer' }} onClick={() => onSelectLayout(cl.base_layout)}>{cl.name}</span>
                <button
                  style={{ background: 'none', border: 'none', color: '#f88', cursor: 'pointer', padding: 0 }}
                  onClick={() => api.deleteStudioLayout(cl.id).then(reloadCatalog)}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* TAB 2: SMART CAPTIONS (12 STYLES) */}
      {tab === 'captions' && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(185px, 1fr))', gap: 8 }}>
          {subtitleStyles.map((st: any) => {
            const css = st.preview_css || {}
            const active = subtitlePreset === st.id
            return (
              <button
                key={st.id}
                onClick={() => onSelectSubtitlePreset(st.id)}
                style={{
                  padding: 10,
                  borderRadius: 10,
                  cursor: 'pointer',
                  textAlign: 'left',
                  background: active ? 'rgba(145,70,255,0.16)' : 'rgba(255,255,255,0.03)',
                  border: active ? '1px solid rgba(145,70,255,0.85)' : '1px solid rgba(255,255,255,0.09)',
                  color: 'var(--text)',
                }}
              >
                <div
                  style={{
                    background: css.bg || '#0D1016',
                    borderRadius: 6,
                    padding: '10px 6px',
                    textAlign: 'center',
                    marginBottom: 6,
                    fontWeight: 900,
                    fontSize: 13,
                    letterSpacing: 0.4,
                    textTransform: css.uppercase ? 'uppercase' : 'none',
                    textShadow: `0 2px 4px ${css.stroke || '#000'}`,
                  }}
                >
                  <span style={{ color: css.text || '#fff' }}>ЭТО </span>
                  <span style={{ color: css.highlight || '#FFE600' }}>ТОП</span>
                  <span style={{ color: css.text || '#fff' }}> КЛИП</span>
                </div>
                <div style={{ fontWeight: 600, fontSize: 12 }}>{st.label}</div>
                <div style={{ fontSize: 10, color: 'var(--muted)' }}>{st.font}</div>
              </button>
            )
          })}
        </div>
      )}

      {/* TAB 3: SOCIAL BANNERS */}
      {tab === 'banners' && (
        <div>
          <div style={{ display: 'flex', gap: 6, marginBottom: 10, flexWrap: 'wrap', alignItems: 'center' }}>
            {(['twitch', 'tiktok', 'youtube', 'telegram', 'instagram', 'all'] as const).map((pl) => (
              <button
                key={pl}
                className={`btn ${bannerPlatform === pl ? 'primary' : ''}`}
                style={{ padding: '4px 10px', fontSize: 12, textTransform: 'capitalize' }}
                onClick={() => setBannerPlatform(pl)}
              >
                {pl === 'all' ? 'Все' : pl}
              </button>
            ))}
            <button
              className="btn primary"
              style={{ padding: '4px 10px', fontSize: 12, marginLeft: 'auto' }}
              onClick={async () => {
                try {
                  const res = await fetch(
                    `/api/studio/banners/rotating?layout_id=${encodeURIComponent(layout)}&aspect=${encodeURIComponent(aspect)}&clip_dur=30`,
                  )
                  const data = await res.json()
                  if (Array.isArray(data.banners) && data.banners.length > 0) {
                    onUpdateBanners(data.banners)
                    setMsg(`Добавлено авточередование баннеров из профиля (${data.banners.length} слотов)`)
                  } else {
                    setMsg('В профиле не указаны ники Twitch / TikTok / Telegram')
                  }
                } catch {
                  setMsg('Не удалось загрузить ротацию баннеров')
                }
              }}
            >
              Авточередование Twitch / TikTok / Telegram
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(185px, 1fr))', gap: 8 }}>
            {bannerPresets.map((bp: any) => (
              <button
                key={bp.id}
                onClick={() =>
                  onAddBanner({
                    id: `bnr_${Date.now()}`,
                    platform: bp.platform,
                    preset: bp.id,
                    nick: profileNick,
                    x: 0.5,
                    y: layout === 'fit_16_9' || layout === 'blur_backdrop' ? 0.225 : 0.135,
                    scale: 1.0,
                    opacity: 0.98,
                    timing_mode: 'full',
                    start_sec: 0,
                    duration_sec: 999,
                    animation: 'fade_in',
                    visible: true,
                    z_index: 20,
                  })
                }
                style={{
                  padding: 8,
                  borderRadius: 10,
                  cursor: 'pointer',
                  background: 'rgba(255,255,255,0.03)',
                  border: '1px solid rgba(255,255,255,0.09)',
                  color: 'var(--text)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <img
                  src={`/api/studio/banners/preview/${encodeURIComponent(bp.id)}?nick=${encodeURIComponent(profileNick)}`}
                  alt={bp.name}
                  style={{ maxWidth: '100%', height: 42, objectFit: 'contain' }}
                />
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>{bp.name}</div>
              </button>
            ))}
          </div>

          {banners.length > 0 && (
            <div style={{ marginTop: 10, borderTop: '1px solid rgba(255,255,255,0.08)', paddingTop: 8 }}>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Активные баннеры ({banners.length}):</div>
              {banners.map((b, idx) => (
                <div key={b.id} style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6, flexWrap: 'wrap' }}>
                  <span className="badge">{b.preset}</span>
                  <input
                    className="input"
                    style={{ maxWidth: 140 }}
                    value={b.nick}
                    onChange={(e) => {
                      const next = [...banners]
                      next[idx] = { ...b, nick: e.target.value }
                      onUpdateBanners(next)
                    }}
                  />
                  <label style={{ fontSize: 11 }}>
                    Y: {Math.round(b.y * 100)}%
                    <input
                      type="range"
                      min={0.08}
                      max={0.85}
                      step={0.01}
                      value={b.y}
                      onChange={(e) => {
                        const next = [...banners]
                        next[idx] = { ...b, y: Number(e.target.value) }
                        onUpdateBanners(next)
                      }}
                    />
                  </label>
                  <button
                    className="btn"
                    style={{ padding: '2px 8px', fontSize: 11 }}
                    onClick={() => onUpdateBanners(banners.filter((x) => x.id !== b.id))}
                  >
                    Удалить
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 4: MOTION STUDIO STICKERS */}
      {tab === 'stickers' && (
        <div>
          <div style={{ display: 'flex', gap: 6, marginBottom: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            {stickerCats.map((c: any) => (
              <button
                key={c.id}
                className={`btn ${stickerCat === c.id ? 'primary' : ''}`}
                style={{ padding: '4px 9px', fontSize: 12 }}
                onClick={() => setStickerCat(c.id)}
              >
                {c.label}
              </button>
            ))}
            <label className="btn" style={{ padding: '4px 10px', fontSize: 12, cursor: 'pointer' }}>
              + Импорт (PNG/GIF/WebP/WebM)
              <input
                type="file"
                accept=".png,.jpg,.jpeg,.gif,.apng,.webp,.webm"
                style={{ display: 'none' }}
                onChange={handleUploadSticker}
              />
            </label>
          </div>

          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 10 }}>
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>Эффект анимации (12):</span>
            <select
              className="select"
              style={{ maxWidth: 200 }}
              value={selectedEffect}
              onChange={(e) => setSelectedEffect(e.target.value)}
            >
              {motionEffects.map((ef: any) => (
                <option key={ef.id} value={ef.id}>{ef.label}</option>
              ))}
            </select>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(125px, 1fr))', gap: 8 }}>
            {allStickers.map((st: any) => (
              <button
                key={st.id}
                onClick={() =>
                  onAddSticker({
                    id: `stk_${Date.now()}`,
                    sticker_id: st.id,
                    name: st.name,
                    asset_path: st.asset_path,
                    effect: st.default_effect || selectedEffect,
                    x: 0.80,
                    y: layout === 'fit_16_9' || layout === 'blur_backdrop' ? 0.225 : 0.15,
                    scale: 0.82,
                    opacity: 0.96,
                    delay: 0.8,
                    duration: 3.5,
                    loop: true,
                    z_index: 25,
                    visible: true,
                  })
                }
                style={{
                  padding: 8,
                  borderRadius: 10,
                  cursor: 'pointer',
                  background: 'rgba(255,255,255,0.03)',
                  border: '1px solid rgba(255,255,255,0.09)',
                  color: 'var(--text)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 4,
                }}
              >
                {st.asset_path ? (
                  <div style={{ height: 56, display: 'flex', alignItems: 'center', fontSize: 11 }}>{st.name}</div>
                ) : (
                  <img
                    src={`/api/studio/stickers/preview/${encodeURIComponent(st.id)}`}
                    alt={st.name}
                    style={{ width: 56, height: 56, objectFit: 'contain' }}
                  />
                )}
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>{st.name}</div>
              </button>
            ))}
          </div>

          {stickers.length > 0 && (
            <div style={{ marginTop: 10, borderTop: '1px solid rgba(255,255,255,0.08)', paddingTop: 8 }}>
              <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Стикеры на клипе ({stickers.length}):</div>
              {stickers.map((s, idx) => (
                <div key={s.id} style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6, flexWrap: 'wrap' }}>
                  <span className="badge">{s.name || s.sticker_id}</span>
                  <select
                    className="select"
                    style={{ maxWidth: 140 }}
                    value={s.effect}
                    onChange={(e) => {
                      const next = [...stickers]
                      next[idx] = { ...s, effect: e.target.value }
                      onUpdateStickers(next)
                    }}
                  >
                    {motionEffects.map((ef: any) => (
                      <option key={ef.id} value={ef.id}>{ef.label}</option>
                    ))}
                  </select>
                  <button
                    className="btn"
                    style={{ padding: '2px 8px', fontSize: 11 }}
                    onClick={() => onUpdateStickers(stickers.filter((x) => x.id !== s.id))}
                  >
                    Удалить
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
