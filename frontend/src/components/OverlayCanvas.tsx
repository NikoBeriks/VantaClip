import React, { useEffect, useMemo, useRef, useState } from 'react'
import { mediaUrl } from '../api'
import { OverlayLayer } from '../types'
import { BannerItem, StickerItem } from './VisualStudioLibrary'
import { FreeformRegion, NormRect } from './FreeformLayoutEditor'

interface SafeZoneBounds {
  label: string
  top: number
  bottom: number
  left: number
  right: number
}

const SAFE_BOUNDS: Record<string, SafeZoneBounds> = {
  tiktok: { label: 'TikTok', top: 0.11, bottom: 0.24, left: 0.06, right: 0.17 },
  shorts: { label: 'YouTube Shorts', top: 0.10, bottom: 0.22, left: 0.06, right: 0.16 },
  reels: { label: 'Instagram Reels', top: 0.12, bottom: 0.23, left: 0.06, right: 0.16 },
  none: { label: 'Без ограничений', top: 0.03, bottom: 0.03, left: 0.03, right: 0.03 },
}

export type SelectedCanvasItem = { kind: 'overlay' | 'banner' | 'sticker'; id: string } | null

export interface SubtitleStyleMeta {
  id: string
  label: string
  font?: string
  preview_css?: {
    bg?: string
    text?: string
    highlight?: string
    pill?: string
    stroke?: string
    uppercase?: boolean
  }
}

export interface TranscriptSegment {
  start: number
  end: number
  text: string
  words?: { start: number; end: number; word: string }[]
}

interface Props {
  videoUrl?: string | null
  isCleanSource?: boolean
  startTime?: number
  endTime?: number
  aspect: '9:16' | '16:9' | '1:1' | '4:5'
  layout?: string
  splitRatio?: number
  cam1Crop?: NormRect
  customRegions?: FreeformRegion[]
  overlays: OverlayLayer[]
  banners?: BannerItem[]
  stickers?: StickerItem[]
  selectedItem: SelectedCanvasItem
  onSelectItem: (item: SelectedCanvasItem) => void
  onChangeLayer: (id: string, patch: Partial<OverlayLayer>) => void
  onChangeBanner?: (id: string, patch: Partial<BannerItem>) => void
  onChangeSticker?: (id: string, patch: Partial<StickerItem>) => void
  safeZonePlatform: 'tiktok' | 'shorts' | 'reels' | 'none'
  showSafeZones: boolean
  profileTwitch?: string
  showSubtitles?: boolean
  subtitlePreset?: string
  subtitleStyleMeta?: SubtitleStyleMeta | null
  subtitlePreviewText?: string
  subtitleScale?: number
  transcriptSegments?: TranscriptSegment[]
  hideLiveOverlays?: boolean
}

function hexToRgba(hex: string, alpha = 1): string {
  const clean = (hex || '#0D1017').replace('#', '').trim()
  const full = clean.length === 3 ? clean.split('').map((c) => c + c).join('') : clean.padEnd(6, '0').slice(0, 6)
  const r = parseInt(full.slice(0, 2), 16) || 13
  const g = parseInt(full.slice(2, 4), 16) || 16
  const b = parseInt(full.slice(4, 6), 16) || 23
  const a = Math.max(0, Math.min(1, Number.isFinite(alpha) ? alpha : 0.76))
  return `rgba(${r}, ${g}, ${b}, ${a})`
}

export function isLayerOutsideSafeZone(layer: { x: number; y: number; width?: number; kind?: string }, platform: string): boolean {
  const sz = SAFE_BOUNDS[platform] || SAFE_BOUNDS.tiktok
  const w = layer.width ?? 0.35
  const estH = layer.kind === 'text' ? 0.065 : Math.min(0.18, w * 0.5)
  return (
    layer.x < sz.left - 0.005 ||
    layer.x + Math.min(w, 0.55) > 1 - sz.right + 0.02 ||
    layer.y < sz.top - 0.005 ||
    layer.y + estH > 1 - sz.bottom + 0.01
  )
}

export function clampToSafeZone(layer: { x: number; y: number; width?: number; kind?: string }, platform: string): { x: number; y: number } {
  const sz = SAFE_BOUNDS[platform] || SAFE_BOUNDS.tiktok
  const w = layer.width ?? 0.35
  const estH = layer.kind === 'text' ? 0.07 : Math.min(0.16, w * 0.5)
  const minX = sz.left + 0.01
  const maxX = Math.max(minX, 1 - sz.right - Math.min(w, 0.45) - 0.01)
  const minY = sz.top + 0.01
  const maxY = Math.max(minY, 1 - sz.bottom - estH - 0.01)
  return {
    x: Number(Math.min(Math.max(layer.x, minX), maxX).toFixed(4)),
    y: Number(Math.min(Math.max(layer.y, minY), maxY).toFixed(4)),
  }
}

function isWithinTimeWindow(
  clipTime: number,
  clipDur: number,
  mode: string,
  startSec: number,
  durSec: number,
): boolean {
  if (mode === 'full' || durSec >= 900) return true
  if (mode === 'start_only') return clipTime <= Math.max(1, durSec || 4)
  if (mode === 'end_only') return clipTime >= Math.max(0, clipDur - Math.max(1, durSec || 4))
  return clipTime >= startSec && clipTime <= startSec + Math.max(0.25, durSec)
}

export function OverlayCanvas({
  videoUrl,
  isCleanSource = false,
  startTime = 0,
  endTime = 30,
  aspect,
  layout = 'blur_backdrop',
  splitRatio = 0.35,
  customRegions,
  overlays,
  banners = [],
  stickers = [],
  selectedItem,
  onSelectItem,
  onChangeLayer,
  onChangeBanner,
  onChangeSticker,
  safeZonePlatform,
  showSafeZones,
  profileTwitch,
  showSubtitles = true,
  subtitlePreset = 'active_word_pill',
  subtitleStyleMeta,
  subtitlePreviewText,
  subtitleScale = 1.0,
  transcriptSegments = [],
  hideLiveOverlays = false,
}: Props) {
  const boxRef = useRef<HTMLDivElement | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const bgVideoRef = useRef<HTMLVideoElement | null>(null)
  const [clipTime, setClipTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [dragState, setDragState] = useState<{
    kind: 'overlay' | 'banner' | 'sticker'
    id: string
    startX: number
    startY: number
    origX: number
    origY: number
  } | null>(null)
  const [snapGuideX, setSnapGuideX] = useState<number | null>(null)
  const [snapGuideY, setSnapGuideY] = useState<number | null>(null)

  const clipDur = Math.max(1, endTime - startTime)

  // Seek clean source video to clip startTime when source/startTime changes
  useEffect(() => {
    const v = videoRef.current
    if (!v || !isCleanSource) return
    const seekToStart = () => {
      try {
        if (Math.abs(v.currentTime - startTime) > 0.25) {
          v.currentTime = Math.max(0, startTime)
        }
        setClipTime(0)
      } catch { /* ignore */ }
    }
    if (v.readyState >= 1) seekToStart()
    v.addEventListener('loadedmetadata', seekToStart)
    return () => v.removeEventListener('loadedmetadata', seekToStart)
  }, [videoUrl, isCleanSource, startTime])

  // Sync playhead & clamp to [startTime, endTime] in clean source mode
  const handleTimeUpdate = () => {
    const v = videoRef.current
    if (!v) return
    if (isCleanSource) {
      if (v.currentTime >= endTime) {
        v.pause()
        v.currentTime = startTime
        setClipTime(0)
        setPlaying(false)
        return
      }
      setClipTime(Math.max(0, v.currentTime - startTime))
    } else {
      setClipTime(Math.max(0, v.currentTime))
    }
    if (bgVideoRef.current && Math.abs(bgVideoRef.current.currentTime - v.currentTime) > 0.2) {
      bgVideoRef.current.currentTime = v.currentTime
    }
  }

  const togglePlay = () => {
    const v = videoRef.current
    if (!v) return
    if (v.paused) {
      if (isCleanSource && (v.currentTime < startTime || v.currentTime >= endTime - 0.1)) {
        v.currentTime = startTime
      }
      void v.play()
      if (bgVideoRef.current) {
        bgVideoRef.current.currentTime = v.currentTime
        void bgVideoRef.current.play().catch(() => {})
      }
      setPlaying(true)
    } else {
      v.pause()
      bgVideoRef.current?.pause()
      setPlaying(false)
    }
  }

  const seekClip = (relSec: number) => {
    const v = videoRef.current
    const clamped = Math.max(0, Math.min(clipDur, relSec))
    setClipTime(clamped)
    if (v) {
      const target = isCleanSource ? startTime + clamped : clamped
      v.currentTime = target
      if (bgVideoRef.current) bgVideoRef.current.currentTime = target
    }
  }

  const sz = SAFE_BOUNDS[safeZonePlatform] || SAFE_BOUNDS.tiktok
  const dims =
    aspect === '9:16'
      ? { width: 306, height: 544 }
      : aspect === '4:5'
        ? { width: 320, height: 400 }
        : aspect === '1:1'
          ? { width: 344, height: 344 }
          : { width: 416, height: 234 }

  const resolvePreviewText = (raw: string) => {
    const tw = profileTwitch ? (profileTwitch.startsWith('@') ? profileTwitch : `@${profileTwitch}`) : '@diinjka'
    return (raw || '').replace(/\{twitch\}/g, tw).replace(/\{tiktok\}/g, tw).replace(/\{telegram\}/g, tw)
  }

  const startDrag = (
    e: React.PointerEvent,
    kind: 'overlay' | 'banner' | 'sticker',
    id: string,
    origX: number,
    origY: number,
  ) => {
    e.stopPropagation()
    onSelectItem({ kind, id })
    setDragState({ kind, id, startX: e.clientX, startY: e.clientY, origX, origY })
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    if (!dragState || !boxRef.current) return
    const rect = boxRef.current.getBoundingClientRect()
    const dx = (e.clientX - dragState.startX) / rect.width
    const dy = (e.clientY - dragState.startY) / rect.height
    let nx = Math.max(0.02, Math.min(0.95, dragState.origX + dx))
    let ny = Math.max(0.02, Math.min(0.95, dragState.origY + dy))

    let gx: number | null = null
    let gy: number | null = null
    const snapPointsX = [sz.left + 0.01, 0.5]
    const snapPointsY = [sz.top + 0.01, 0.225, 0.5, 1 - sz.bottom - 0.07]
    for (const sx of snapPointsX) {
      if (Math.abs(nx - sx) < 0.022) {
        nx = sx
        gx = sx
      }
    }
    for (const sy of snapPointsY) {
      if (Math.abs(ny - sy) < 0.022) {
        ny = sy
        gy = sy
      }
    }
    setSnapGuideX(gx)
    setSnapGuideY(gy)
    const patch = { x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) }
    if (dragState.kind === 'overlay') onChangeLayer(dragState.id, patch)
    else if (dragState.kind === 'banner') onChangeBanner?.(dragState.id, patch)
    else if (dragState.kind === 'sticker') onChangeSticker?.(dragState.id, patch)
  }

  const onPointerUp = () => {
    setDragState(null)
    setSnapGuideX(null)
    setSnapGuideY(null)
  }

  // Determine active subtitle words at current clipTime
  const activeSubtitle = useMemo(() => {
    if (!showSubtitles) return null
    const absTime = isCleanSource ? startTime + clipTime : startTime + clipTime
    if (subtitlePreviewText && subtitlePreviewText.trim()) {
      const words = subtitlePreviewText.trim().split(/\s+/).slice(0, 6)
      const activeIdx = words.length > 1 ? Math.floor(clipTime * 2) % words.length : 0
      return { words, activeIdx }
    }
    const matchingSeg = transcriptSegments.find((s) => absTime >= s.start - 0.15 && absTime <= s.end + 0.15)
      || transcriptSegments.find((s) => s.end > startTime && s.start < endTime)
    if (matchingSeg) {
      const ws = matchingSeg.words?.length
        ? matchingSeg.words.slice(0, 6)
        : (matchingSeg.text || '').trim().split(/\s+/).slice(0, 6).map((w, i) => ({
            word: w,
            start: matchingSeg.start + i * 0.35,
            end: matchingSeg.start + (i + 1) * 0.35,
          }))
      if (ws.length) {
        let idx = ws.findIndex((w) => absTime >= w.start && absTime <= w.end)
        if (idx < 0) idx = Math.min(ws.length - 1, Math.floor(clipTime * 2) % ws.length)
        return { words: ws.map((w) => w.word.trim()).filter(Boolean), activeIdx: idx }
      }
    }
    return { words: ['ЭТО', 'ТОП', 'МОМЕНТ'], activeIdx: 1 }
  }, [showSubtitles, subtitlePreviewText, transcriptSegments, startTime, endTime, clipTime, isCleanSource])

  const orderedOverlays = [...overlays]
    .filter((o) => o.visible !== false && isWithinTimeWindow(clipTime, clipDur, o.timing_mode || 'full', o.start_sec || 0, o.duration_sec || 999))
    .sort((a, b) => (a.z_index || 10) - (b.z_index || 10))

  const orderedBanners = [...banners]
    .filter((b) => b.visible !== false && isWithinTimeWindow(clipTime, clipDur, b.timing_mode || 'full', b.start_sec || 0, b.duration_sec || 999))
    .sort((a, b) => (a.z_index || 20) - (b.z_index || 20))

  const orderedStickers = [...stickers]
    .filter((s) => s.visible !== false && (clipTime >= (s.delay || 0) || !playing) && clipTime <= (s.delay || 0) + Math.max(0.5, s.duration || 999))
    .sort((a, b) => (a.z_index || 25) - (b.z_index || 25))

  const scaleFactor = dims.width / (aspect === '16:9' ? 1920 : 1080)
  const subCss = subtitleStyleMeta?.preview_css || {}
  const subBottomPct =
    aspect === '9:16'
      ? layout === 'fit_16_9' || layout === 'blur_backdrop'
        ? 27
        : Math.round((sz.bottom + 0.025) * 100)
      : 8

  // Compute live video presentation style according to selected layout (only in clean source mode)
  const renderVideoStage = () => {
    if (!videoUrl) {
      return (
        <div
          style={{
            width: '100%',
            height: '100%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'var(--muted)',
            fontSize: 12,
            background: 'radial-gradient(circle at 50% 35%, #191f2e 0%, #07080c 75%)',
          }}
        >
          Предпросмотр кадра ({aspect})
        </div>
      )
    }

    // Exported MP4 already has layout + overlays baked in
    if (hideLiveOverlays || !isCleanSource) {
      return (
        <video
          ref={videoRef}
          key={videoUrl}
          preload="metadata"
          src={videoUrl}
          onTimeUpdate={handleTimeUpdate}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          style={{ width: '100%', height: '100%', objectFit: 'contain', display: 'block' }}
        />
      )
    }

    // Live WYSIWYG layout composition over clean source video
    const isPortrait = aspect === '9:16' || aspect === '4:5'
    const effLayout = isPortrait ? layout : 'fullscreen'

    if (effLayout === 'blur_backdrop') {
      return (
        <>
          <video
            ref={bgVideoRef}
            key={`bg_${videoUrl}`}
            src={videoUrl}
            muted
            playsInline
            style={{
              position: 'absolute',
              inset: -16,
              width: 'calc(100% + 32px)',
              height: 'calc(100% + 32px)',
              objectFit: 'cover',
              filter: 'blur(18px) brightness(0.55) saturate(1.15)',
              pointerEvents: 'none',
            }}
          />
          <video
            ref={videoRef}
            key={videoUrl}
            preload="metadata"
            src={videoUrl}
            onTimeUpdate={handleTimeUpdate}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            style={{
              position: 'absolute',
              left: 0,
              top: '34.2%',
              width: '100%',
              height: '31.6%',
              objectFit: 'cover',
              boxShadow: '0 8px 28px rgba(0,0,0,0.65)',
              zIndex: 1,
            }}
          />
        </>
      )
    }

    if (effLayout === 'fit_16_9') {
      return (
        <video
          ref={videoRef}
          key={videoUrl}
          preload="metadata"
          src={videoUrl}
          onTimeUpdate={handleTimeUpdate}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          style={{
            position: 'absolute',
            left: 0,
            top: '34.2%',
            width: '100%',
            height: '31.6%',
            objectFit: 'contain',
            background: '#000',
          }}
        />
      )
    }

    if (effLayout === 'top_cam' || effLayout === 'fixed_split' || effLayout === 'bottom_cam' || effLayout === 'dual_cam') {
      const ratio = Math.max(0.22, Math.min(0.75, effLayout === 'fixed_split' ? 0.5 : splitRatio))
      const camPct = Math.round(ratio * 100)
      const gamePct = 100 - camPct
      const isBottom = effLayout === 'bottom_cam'
      return (
        <>
          <video
            ref={videoRef}
            key={videoUrl}
            preload="metadata"
            src={videoUrl}
            onTimeUpdate={handleTimeUpdate}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            style={{
              position: 'absolute',
              left: 0,
              top: isBottom ? 0 : `${camPct}%`,
              width: '100%',
              height: `${gamePct}%`,
              objectFit: 'cover',
            }}
          />
          <div
            style={{
              position: 'absolute',
              left: 0,
              top: isBottom ? `${gamePct}%` : 0,
              width: '100%',
              height: `${camPct}%`,
              background: 'linear-gradient(135deg, rgba(145,70,255,0.22), rgba(14,17,26,0.88))',
              borderBottom: isBottom ? 'none' : '1.5px solid rgba(255,255,255,0.22)',
              borderTop: isBottom ? '1.5px solid rgba(255,255,255,0.22)' : 'none',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 8,
              pointerEvents: 'none',
              zIndex: 2,
            }}
          >
            {effLayout === 'dual_cam' ? (
              <>
                <span style={{ fontSize: 10, padding: '3px 7px', borderRadius: 6, background: 'rgba(0,0,0,0.55)', color: '#e2e8f0' }}>Камера 1</span>
                <span style={{ fontSize: 10, padding: '3px 7px', borderRadius: 6, background: 'rgba(0,0,0,0.55)', color: '#e2e8f0' }}>Камера 2</span>
              </>
            ) : (
              <span style={{ fontSize: 10, padding: '3px 8px', borderRadius: 6, background: 'rgba(0,0,0,0.55)', color: '#e2e8f0' }}>
                Зона камеры ({camPct}%)
              </span>
            )}
          </div>
        </>
      )
    }

    if (effLayout === 'circle_cam') {
      return (
        <>
          <video
            ref={videoRef}
            key={videoUrl}
            preload="metadata"
            src={videoUrl}
            onTimeUpdate={handleTimeUpdate}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
          />
          <div
            style={{
              position: 'absolute',
              right: 16,
              top: '13%',
              width: 74,
              height: 74,
              borderRadius: '50%',
              border: '2px solid rgba(255,255,255,0.85)',
              background: 'rgba(145,70,255,0.28)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 9,
              color: '#fff',
              pointerEvents: 'none',
              zIndex: 2,
            }}
          >
            Вебка
          </div>
        </>
      )
    }

    if (effLayout === 'freeform' && customRegions?.length) {
      return (
        <>
          <video
            ref={videoRef}
            key={videoUrl}
            preload="metadata"
            src={videoUrl}
            onTimeUpdate={handleTimeUpdate}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            style={{ width: '100%', height: '100%', objectFit: 'contain', opacity: 0.55, display: 'block' }}
          />
          {customRegions.map((reg) => (
            <div
              key={reg.id}
              style={{
                position: 'absolute',
                left: `${reg.x * 100}%`,
                top: `${reg.y * 100}%`,
                width: `${reg.w * 100}%`,
                height: `${reg.h * 100}%`,
                border: '1.5px dashed rgba(145,70,255,0.9)',
                background: 'rgba(145,70,255,0.12)',
                borderRadius: 6,
                pointerEvents: 'none',
                zIndex: 2,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: 10,
                color: '#fff',
              }}
            >
              {reg.label}
            </div>
          ))}
        </>
      )
    }

    // fullscreen default
    return (
      <video
        ref={videoRef}
        key={videoUrl}
        preload="metadata"
        src={videoUrl}
        onTimeUpdate={handleTimeUpdate}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
      />
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, width: '100%' }}>
      <div
        ref={boxRef}
        onClick={() => onSelectItem(null)}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        data-testid="wysiwyg-canvas"
        style={{
          ...dims,
          position: 'relative',
          overflow: 'hidden',
          borderRadius: 14,
          background: '#050608',
          border: '1px solid var(--border-strong)',
          userSelect: 'none',
          boxShadow: '0 16px 40px rgba(0,0,0,0.6)',
        }}
      >
        {renderVideoStage()}

        {/* Safe Zones Guides */}
        {showSafeZones && aspect === '9:16' && safeZonePlatform !== 'none' && (
          <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 4 }}>
            <div style={{ position: 'absolute', top: 0, left: 0, right: 0, height: `${sz.top * 100}%`, background: 'rgba(248,113,113,0.12)', borderBottom: '1px dashed rgba(248,113,113,0.55)' }} />
            <div style={{ position: 'absolute', bottom: 0, left: 0, right: 0, height: `${sz.bottom * 100}%`, background: 'rgba(248,113,113,0.12)', borderTop: '1px dashed rgba(248,113,113,0.55)' }} />
            <div style={{ position: 'absolute', top: `${sz.top * 100}%`, bottom: `${sz.bottom * 100}%`, right: 0, width: `${sz.right * 100}%`, background: 'rgba(248,113,113,0.12)', borderLeft: '1px dashed rgba(248,113,113,0.55)' }} />
            <div style={{ position: 'absolute', top: `${sz.top * 100}%`, bottom: `${sz.bottom * 100}%`, left: 0, width: `${sz.left * 100}%`, background: 'rgba(248,113,113,0.08)', borderRight: '1px dashed rgba(248,113,113,0.4)' }} />
            <div style={{ position: 'absolute', top: 5, left: 7, fontSize: 9, color: '#fca5a5', fontWeight: 700, letterSpacing: '0.06em' }}>
              SAFE ZONE: {sz.label.toUpperCase()}
            </div>
          </div>
        )}

        {/* Snap Alignment Guides */}
        {snapGuideX !== null && (
          <div style={{ position: 'absolute', top: 0, bottom: 0, left: `${snapGuideX * 100}%`, width: 1, background: '#38bdf8', pointerEvents: 'none', zIndex: 95 }} />
        )}
        {snapGuideY !== null && (
          <div style={{ position: 'absolute', left: 0, right: 0, top: `${snapGuideY * 100}%`, height: 1, background: '#38bdf8', pointerEvents: 'none', zIndex: 95 }} />
        )}

        {/* Live Subtitles WYSIWYG Preview (all 12+ presets) */}
        {!hideLiveOverlays && activeSubtitle && (
          <div
            data-testid="wysiwyg-subtitles"
            data-preset={subtitlePreset}
            style={{
              position: 'absolute',
              left: '7%',
              right: '7%',
              bottom: `${subBottomPct}%`,
              textAlign: 'center',
              pointerEvents: 'none',
              zIndex: 12,
              lineHeight: 1.25,
            }}
          >
            <div
              style={{
                display: 'inline-flex',
                flexWrap: 'wrap',
                justifyContent: 'center',
                alignItems: 'center',
                gap: 4,
                padding: subCss.pill ? '2px 4px' : '3px 8px',
                borderRadius: 6,
                background: subCss.pill ? 'transparent' : (subtitlePreset === 'box_highlight' ? 'rgba(8,10,14,0.78)' : 'transparent'),
                fontFamily: subtitleStyleMeta?.font || 'Segoe UI, Arial Black, sans-serif',
                fontWeight: 900,
                fontSize: Math.max(12, Math.round(16 * subtitleScale)),
                textTransform: subCss.uppercase ? 'uppercase' : 'none',
                letterSpacing: '0.02em',
              }}
            >
              {activeSubtitle.words.map((w, idx) => {
                const isActive = idx === activeSubtitle.activeIdx
                return (
                  <span
                    key={`${w}_${idx}`}
                    style={{
                      color: isActive ? (subCss.highlight || '#FFE600') : (subCss.text || '#FFFFFF'),
                      backgroundColor: isActive && subCss.pill ? subCss.pill : 'transparent',
                      padding: isActive && subCss.pill ? '1px 7px' : '0 1px',
                      borderRadius: isActive && subCss.pill ? 6 : 0,
                      textShadow: isActive && subCss.pill
                        ? '0 1px 2px rgba(0,0,0,0.45)'
                        : `0 2px 5px ${subCss.stroke || '#000'}, -1px -1px 0 ${subCss.stroke || '#000'}, 1px -1px 0 ${subCss.stroke || '#000'}, -1px 1px 0 ${subCss.stroke || '#000'}, 1px 1px 0 ${subCss.stroke || '#000'}`,
                      transform: isActive && !subCss.pill ? 'scale(1.06)' : 'none',
                      transition: 'all 0.12s ease',
                    }}
                  >
                    {w}
                  </span>
                )
              })}
            </div>
          </div>
        )}

        {/* Live Social Banners (all 24 presets, exact Pillow PNG, draggable) */}
        {!hideLiveOverlays && orderedBanners.map((b) => {
          const isSel = selectedItem?.kind === 'banner' && selectedItem.id === b.id
          const effNick = (b.nick || profileTwitch || 'diinjka').replace(/^@/, '')
          const bannerWidthPx = Math.round(dims.width * 0.58 * (b.scale || 1.0))
          return (
            <div
              key={b.id}
              data-testid={`wysiwyg-banner-${b.id}`}
              onPointerDown={(e) => startDrag(e, 'banner', b.id, b.x, b.y)}
              onClick={(e) => {
                e.stopPropagation()
                onSelectItem({ kind: 'banner', id: b.id })
              }}
              style={{
                position: 'absolute',
                left: `${b.x * 100}%`,
                top: `${b.y * 100}%`,
                transform: 'translate(-50%, -50%)',
                cursor: 'move',
                zIndex: 15 + (b.z_index || 20),
                opacity: b.opacity ?? 0.98,
                outline: isSel ? '2px solid #9146FF' : '1px solid transparent',
                outlineOffset: 3,
                borderRadius: 8,
              }}
            >
              <img
                src={`/api/studio/banners/preview/${encodeURIComponent(b.preset)}?nick=${encodeURIComponent(effNick)}`}
                alt={`${b.platform} ${effNick}`}
                draggable={false}
                style={{ width: bannerWidthPx, maxWidth: dims.width * 0.9, height: 'auto', display: 'block', pointerEvents: 'none' }}
              />
              {isSel && (
                <div style={{ position: 'absolute', top: -16, left: '50%', transform: 'translateX(-50%)', fontSize: 9, background: '#9146FF', color: '#fff', padding: '1px 5px', borderRadius: 4, whiteSpace: 'nowrap' }}>
                  Баннер · {Math.round(b.x * 100)}%, {Math.round(b.y * 100)}%
                </div>
              )}
            </div>
          )
        })}

        {/* Live Motion Studio Stickers (animated WebP / custom PNG, draggable) */}
        {!hideLiveOverlays && orderedStickers.map((s) => {
          const isSel = selectedItem?.kind === 'sticker' && selectedItem.id === s.id
          const sizePx = Math.round(dims.width * 0.24 * (s.scale || 0.85))
          const src = s.asset_path ? mediaUrl(s.asset_path) : `/api/studio/stickers/preview/${encodeURIComponent(s.sticker_id)}`
          return (
            <div
              key={s.id}
              data-testid={`wysiwyg-sticker-${s.id}`}
              onPointerDown={(e) => startDrag(e, 'sticker', s.id, s.x, s.y)}
              onClick={(e) => {
                e.stopPropagation()
                onSelectItem({ kind: 'sticker', id: s.id })
              }}
              style={{
                position: 'absolute',
                left: `${s.x * 100}%`,
                top: `${s.y * 100}%`,
                transform: 'translate(-50%, -50%)',
                cursor: 'move',
                zIndex: 18 + (s.z_index || 25),
                opacity: s.opacity ?? 0.96,
                outline: isSel ? '2px solid #38bdf8' : '1px solid transparent',
                outlineOffset: 3,
                borderRadius: 8,
              }}
            >
              <img
                src={src}
                alt={s.name || s.sticker_id}
                draggable={false}
                style={{ width: sizePx, height: sizePx, objectFit: 'contain', display: 'block', pointerEvents: 'none' }}
              />
              {isSel && (
                <div style={{ position: 'absolute', top: -16, left: '50%', transform: 'translateX(-50%)', fontSize: 9, background: '#0284c7', color: '#fff', padding: '1px 5px', borderRadius: 4, whiteSpace: 'nowrap' }}>
                  Стикер · {s.effect}
                </div>
              )}
            </div>
          )
        })}

        {/* Interactive Text & PNG Overlay Layers */}
        {!hideLiveOverlays && orderedOverlays.map((layer) => {
          const isSel = selectedItem?.kind === 'overlay' && selectedItem.id === layer.id
          const outside = aspect === '9:16' && safeZonePlatform !== 'none' && isLayerOutsideSafeZone(layer, safeZonePlatform)
          const fsPx = Math.max(10, Math.round((layer.font_size || 36) * scaleFactor))
          return (
            <div
              key={layer.id}
              data-testid={`wysiwyg-overlay-${layer.id}`}
              onPointerDown={(e) => startDrag(e, 'overlay', layer.id, layer.x, layer.y)}
              onClick={(e) => {
                e.stopPropagation()
                onSelectItem({ kind: 'overlay', id: layer.id })
              }}
              style={{
                position: 'absolute',
                left: `${layer.x * 100}%`,
                top: `${layer.y * 100}%`,
                maxWidth: `${Math.min(90, Math.max(16, layer.width * 100))}%`,
                cursor: 'move',
                zIndex: 10 + (layer.z_index || 10),
                opacity: layer.opacity ?? 1,
                transform: `rotate(${layer.rotation || 0}deg)`,
                outline: isSel
                  ? '2px solid #ffffff'
                  : outside
                    ? '1.5px dashed #f87171'
                    : '1px solid transparent',
                outlineOffset: 2,
                borderRadius: layer.bg_enabled ? Math.round((layer.bg_radius || 14) * scaleFactor) : 4,
              }}
            >
              {layer.kind === 'image' && layer.image_path ? (
                <img
                  src={mediaUrl(layer.image_path)}
                  alt="logo"
                  draggable={false}
                  style={{ width: `${Math.round(layer.width * dims.width)}px`, height: 'auto', display: 'block', pointerEvents: 'none' }}
                />
              ) : (
                <div
                  style={{
                    fontFamily: layer.font_family || 'Segoe UI',
                    fontSize: fsPx,
                    fontWeight: 700,
                    color: layer.color || '#F4F6FA',
                    letterSpacing: `${Math.round((layer.letter_spacing || 0) * scaleFactor)}px`,
                    textAlign: layer.align || 'left',
                    padding: layer.bg_enabled ? '4px 9px' : '2px 4px',
                    backgroundColor: layer.bg_enabled ? hexToRgba(layer.bg_color || '#0D1017', layer.bg_opacity ?? 0.76) : 'transparent',
                    borderRadius: layer.bg_enabled ? Math.round((layer.bg_radius || 14) * scaleFactor) : 0,
                    border: layer.bg_enabled ? '1px solid rgba(226,232,240,0.22)' : 'none',
                    textShadow: layer.glow_enabled
                      ? `0 0 10px ${layer.glow_color || '#C8D2E2'}, 0 2px 4px rgba(0,0,0,0.9)`
                      : layer.shadow_enabled
                        ? `0 2px 5px ${layer.shadow_color || '#000000'}`
                        : 'none',
                    WebkitTextStroke: layer.stroke_width ? `${Math.max(0.5, layer.stroke_width * scaleFactor)}px ${layer.stroke_color || '#080A0E'}` : undefined,
                    whiteSpace: 'pre-wrap',
                    lineHeight: 1.25,
                  }}
                >
                  {resolvePreviewText(layer.text)}
                </div>
              )}
              {outside && (
                <div
                  style={{
                    position: 'absolute',
                    top: -16,
                    left: 0,
                    fontSize: 9,
                    background: '#dc2626',
                    color: '#fff',
                    padding: '1px 5px',
                    borderRadius: 4,
                    whiteSpace: 'nowrap',
                  }}
                >
                  Вне безопасной зоны!
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Compact transport scrubber (so dragging elements never fights native video controls) */}
      {videoUrl && (
        <div style={{ width: '100%', maxWidth: Math.max(306, dims.width), display: 'flex', alignItems: 'center', gap: 8 }}>
          <button type="button" className="btn" style={{ padding: '4px 10px', fontSize: 12 }} onClick={togglePlay}>
            {playing ? '⏸' : '▶'}
          </button>
          <input
            type="range"
            min={0}
            max={clipDur}
            step={0.1}
            value={Math.min(clipDur, clipTime)}
            onChange={(e) => seekClip(Number(e.target.value))}
            style={{ flex: 1 }}
            aria-label="Позиция предпросмотра"
          />
          <span className="mono" style={{ fontSize: 11, color: 'var(--muted)', minWidth: 68, textAlign: 'right' }}>
            {clipTime.toFixed(1)} / {clipDur.toFixed(1)}с
          </span>
        </div>
      )}

      <div style={{ fontSize: 11, color: 'var(--muted)', textAlign: 'center' }}>
        Перетаскивайте баннеры, стикеры и текст мышью · Привязка к центру и безопасной зоне активна
      </div>
    </div>
  )
}
