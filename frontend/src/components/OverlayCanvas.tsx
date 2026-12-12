import React, { useRef, useState } from 'react'
import { mediaUrl } from '../api'
import { OverlayLayer } from '../types'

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

interface Props {
  videoUrl?: string | null
  aspect: '9:16' | '16:9' | '1:1' | '4:5'
  overlays: OverlayLayer[]
  selectedId: string | null
  onSelect: (id: string | null) => void
  onChangeLayer: (id: string, patch: Partial<OverlayLayer>) => void
  safeZonePlatform: 'tiktok' | 'shorts' | 'reels' | 'none'
  showSafeZones: boolean
  profileTwitch?: string
  subtitlePreviewText?: string
  subtitleScale?: number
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

export function isLayerOutsideSafeZone(layer: OverlayLayer, platform: string): boolean {
  const sz = SAFE_BOUNDS[platform] || SAFE_BOUNDS.tiktok
  const estH = layer.kind === 'text' ? 0.065 : Math.min(0.18, layer.width * 0.6)
  return (
    layer.x < sz.left - 0.005 ||
    layer.x + Math.min(layer.width, 0.55) > 1 - sz.right + 0.02 ||
    layer.y < sz.top - 0.005 ||
    layer.y + estH > 1 - sz.bottom + 0.01
  )
}

export function clampToSafeZone(layer: OverlayLayer, platform: string): Partial<OverlayLayer> {
  const sz = SAFE_BOUNDS[platform] || SAFE_BOUNDS.tiktok
  const estH = layer.kind === 'text' ? 0.07 : Math.min(0.16, layer.width * 0.6)
  const minX = sz.left + 0.01
  const maxX = Math.max(minX, 1 - sz.right - Math.min(layer.width, 0.45) - 0.01)
  const minY = sz.top + 0.01
  const maxY = Math.max(minY, 1 - sz.bottom - estH - 0.01)
  return {
    x: Number(Math.min(Math.max(layer.x, minX), maxX).toFixed(4)),
    y: Number(Math.min(Math.max(layer.y, minY), maxY).toFixed(4)),
  }
}

export function OverlayCanvas({
  videoUrl,
  aspect,
  overlays,
  selectedId,
  onSelect,
  onChangeLayer,
  safeZonePlatform,
  showSafeZones,
  profileTwitch,
  subtitlePreviewText,
  subtitleScale = 1.0,
}: Props) {
  const boxRef = useRef<HTMLDivElement | null>(null)
  const [dragState, setDragState] = useState<{
    id: string
    startX: number
    startY: number
    origX: number
    origY: number
  } | null>(null)
  const [snapGuideX, setSnapGuideX] = useState<number | null>(null)
  const [snapGuideY, setSnapGuideY] = useState<number | null>(null)

  const sz = SAFE_BOUNDS[safeZonePlatform] || SAFE_BOUNDS.tiktok
  const aspectStyle: React.CSSProperties =
    aspect === '9:16'
      ? { width: 324, height: 576 }
      : aspect === '1:1'
        ? { width: 420, height: 420 }
        : { width: 576, height: 324 }

  const resolvePreviewText = (raw: string) => {
    const tw = profileTwitch ? (profileTwitch.startsWith('@') ? profileTwitch : `@${profileTwitch}`) : '@your_nick'
    return (raw || '').replace(/\{twitch\}/g, tw).replace(/\{tiktok\}/g, tw).replace(/\{telegram\}/g, tw)
  }

  const onPointerDownLayer = (e: React.PointerEvent, layer: OverlayLayer) => {
    e.stopPropagation()
    onSelect(layer.id)
    setDragState({
      id: layer.id,
      startX: e.clientX,
      startY: e.clientY,
      origX: layer.x,
      origY: layer.y,
    })
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    if (!dragState || !boxRef.current) return
    const rect = boxRef.current.getBoundingClientRect()
    const dx = (e.clientX - dragState.startX) / rect.width
    const dy = (e.clientY - dragState.startY) / rect.height
    let nx = Math.max(0.01, Math.min(0.92, dragState.origX + dx))
    let ny = Math.max(0.01, Math.min(0.92, dragState.origY + dy))

    // Snap to center & safe-zone edges
    let gx: number | null = null
    let gy: number | null = null
    const snapPointsX = [sz.left + 0.01, 0.5]
    const snapPointsY = [sz.top + 0.01, 0.5, 1 - sz.bottom - 0.07]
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
    onChangeLayer(dragState.id, { x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) })
  }

  const onPointerUp = () => {
    setDragState(null)
    setSnapGuideX(null)
    setSnapGuideY(null)
  }

  const ordered = [...overlays].filter((o) => o.visible !== false).sort((a, b) => (a.z_index || 10) - (b.z_index || 10))
  const scaleFactor = aspect === '9:16' ? 324 / 1080 : aspect === '1:1' ? 420 / 1080 : 324 / 1080

  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10 }}>
      <div
        ref={boxRef}
        onClick={() => onSelect(null)}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        style={{
          ...aspectStyle,
          position: 'relative',
          overflow: 'hidden',
          borderRadius: 14,
          background: '#050608',
          border: '1px solid var(--border-strong)',
          userSelect: 'none',
          boxShadow: '0 16px 40px rgba(0,0,0,0.6)',
        }}
      >
        {videoUrl ? (
          <video
            key={videoUrl} preload="metadata" src={videoUrl}
            controls
            style={{ width: '100%', height: '100%', objectFit: 'contain', display: 'block' }}
          />
        ) : (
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
        )}

        {/* Safe Zones Guides */}
        {showSafeZones && aspect === '9:16' && safeZonePlatform !== 'none' && (
          <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 4 }}>
            <div style={{ position: 'absolute', top: 0, left: 0, right: 0, height: `${sz.top * 100}%`, background: 'rgba(248,113,113,0.14)', borderBottom: '1px dashed rgba(248,113,113,0.6)' }} />
            <div style={{ position: 'absolute', bottom: 0, left: 0, right: 0, height: `${sz.bottom * 100}%`, background: 'rgba(248,113,113,0.14)', borderTop: '1px dashed rgba(248,113,113,0.6)' }} />
            <div style={{ position: 'absolute', top: `${sz.top * 100}%`, bottom: `${sz.bottom * 100}%`, right: 0, width: `${sz.right * 100}%`, background: 'rgba(248,113,113,0.14)', borderLeft: '1px dashed rgba(248,113,113,0.6)' }} />
            <div style={{ position: 'absolute', top: `${sz.top * 100}%`, bottom: `${sz.bottom * 100}%`, left: 0, width: `${sz.left * 100}%`, background: 'rgba(248,113,113,0.10)', borderRight: '1px dashed rgba(248,113,113,0.45)' }} />
            <div style={{ position: 'absolute', top: 6, left: 8, fontSize: 10, color: '#fca5a5', fontWeight: 700, letterSpacing: '0.06em' }}>
              SAFE ZONE: {sz.label.toUpperCase()}
            </div>
          </div>
        )}

        {/* Snap Alignment Guides */}
        {snapGuideX !== null && (
          <div style={{ position: 'absolute', top: 0, bottom: 0, left: `${snapGuideX * 100}%`, width: 1, background: '#38bdf8', pointerEvents: 'none', zIndex: 90 }} />
        )}
        {snapGuideY !== null && (
          <div style={{ position: 'absolute', left: 0, right: 0, top: `${snapGuideY * 100}%`, height: 1, background: '#38bdf8', pointerEvents: 'none', zIndex: 90 }} />
        )}

        {/* Subtitle safe position preview */}
        {subtitlePreviewText && (
          <div
            style={{
              position: 'absolute',
              left: '8%',
              right: '14%',
              bottom: `${(aspect === '9:16' ? sz.bottom + 0.025 : 0.08) * 100}%`,
              textAlign: 'center',
              pointerEvents: 'none',
              zIndex: 8,
            }}
          >
            <span
              style={{
                display: 'inline-block',
                padding: '3px 8px',
                borderRadius: 6,
                background: 'rgba(8,10,14,0.68)',
                color: '#ffffff',
                fontWeight: 800,
                fontSize: Math.max(11, Math.round(14 * subtitleScale)),
                textShadow: '0 2px 6px rgba(0,0,0,0.9)',
              }}
            >
              {subtitlePreviewText.slice(0, 42)}
            </span>
          </div>
        )}

        {/* Interactive Overlay Layers */}
        {ordered.map((layer) => {
          const isSel = layer.id === selectedId
          const outside = aspect === '9:16' && safeZonePlatform !== 'none' && isLayerOutsideSafeZone(layer, safeZonePlatform)
          const fsPx = Math.max(10, Math.round((layer.font_size || 36) * scaleFactor))
          return (
            <div
              key={layer.id}
              onPointerDown={(e) => onPointerDownLayer(e, layer)}
              onClick={(e) => {
                e.stopPropagation()
                onSelect(layer.id)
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
                  style={{ width: `${Math.round(layer.width * (aspectStyle.width as number))}px`, height: 'auto', display: 'block' }}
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
      <div style={{ fontSize: 11, color: 'var(--muted)' }}>
        Перетаскивайте элементы мышью · Привязка к центру и краям безопасной зоны активна
      </div>
    </div>
  )
}
