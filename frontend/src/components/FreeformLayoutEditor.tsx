import React, { useRef, useState } from 'react'

export interface NormRect {
  x: number
  y: number
  w: number
  h: number
}

export interface FreeformRegion extends NormRect {
  id: string
  label: string
  fit?: 'contain' | 'cover'
  shape?: 'rect' | 'circle'
  src_crop?: NormRect
}

interface Props {
  sourceSize?: [number,number]
  layout: string
  aspect: string
  cam1Crop: NormRect
  cam2Crop: NormRect
  regions: FreeformRegion[]
  onChangeCam1Crop: (r: NormRect) => void
  onChangeCam2Crop: (r: NormRect) => void
  onChangeRegions: (regs: FreeformRegion[]) => void
}

const WEBCAM_LAYOUTS = new Set(['circle_cam', 'top_cam', 'bottom_cam', 'fixed_split', 'dual_cam'])

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

export function FreeformLayoutEditor({
  sourceSize,
  layout,
  aspect,
  cam1Crop,
  cam2Crop,
  regions,
  onChangeCam1Crop,
  onChangeCam2Crop,
  onChangeRegions,
}: Props) {
  const srcRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLDivElement>(null)
  const [activeCam, setActiveCam] = useState<'cam1' | 'cam2'>('cam1')

  const showCamPicker = WEBCAM_LAYOUTS.has(layout) || layout === 'freeform'
  const showDual = layout === 'dual_cam'
  const showFreeform = layout === 'freeform'

  if (!showCamPicker && !showFreeform) return null

  const startDragRect = (
    e: React.MouseEvent,
    containerRef: React.RefObject<HTMLDivElement | null>,
    rect: NormRect,
    mode: 'move' | 'resize-se',
    onUpdate: (next: NormRect) => void,
  ) => {
    e.preventDefault()
    e.stopPropagation()
    const el = containerRef.current
    if (!el) return
    const bounds = el.getBoundingClientRect()
    const startX = e.clientX
    const startY = e.clientY
    const orig = { ...rect }

    const onMove = (ev: MouseEvent) => {
      const dx = (ev.clientX - startX) / Math.max(bounds.width, 1)
      const dy = (ev.clientY - startY) / Math.max(bounds.height, 1)
      if (mode === 'move') {
        const nx = clamp(orig.x + dx, 0, 1 - orig.w)
        const ny = clamp(orig.y + dy, 0, 1 - orig.h)
        onUpdate({ ...orig, x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) })
      } else {
        const nw = clamp(orig.w + dx, sourceSize?.length ? .201 : .12, 1 - orig.x)
        const nh = clamp(orig.h + dy, sourceSize?.length ? .201 : .12, 1 - orig.y)
        onUpdate({ ...orig, w: Number(nw.toFixed(4)), h: Number(nh.toFixed(4)) })
      }
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  const canvasRatio =
    aspect === '16:9' ? 16 / 9 : aspect === '1:1' ? 1 : aspect === '4:5' ? 4 / 5 : 9 / 16
  const previewW = canvasRatio >= 1 ? 260 : 170
  const previewH = Math.round(previewW / canvasRatio)

  const renderDraggableBox = (
    key: string,
    label: string,
    rect: NormRect,
    color: string,
    refObj: React.RefObject<HTMLDivElement | null>,
    onUpdate: (r: NormRect) => void,
    testIdPrefix: string,
  ) => (
    <div
      key={key}
      data-testid={`${testIdPrefix}-box-${key}`}
      data-rect={`${rect.x},${rect.y},${rect.w},${rect.h}`}
      onMouseDown={(e) => startDragRect(e, refObj, rect, 'move', onUpdate)}
      style={{
        position: 'absolute',
        left: `${rect.x * 100}%`,
        top: `${rect.y * 100}%`,
        width: `${rect.w * 100}%`,
        height: `${rect.h * 100}%`,
        border: `2px solid ${color}`,
        background: `${color}28`,
        borderRadius: 4,
        cursor: 'move',
        boxSizing: 'border-box',
        userSelect: 'none',
      }}
    >
      <span
        style={{
          position: 'absolute',
          top: 2,
          left: 4,
          fontSize: 10,
          fontWeight: 700,
          color: '#fff',
          background: 'rgba(10,12,18,0.78)',
          padding: '1px 5px',
          borderRadius: 3,
          pointerEvents: 'none',
        }}
      >
        {label}
      </span>
      {/* Visual Drag-Handle (SE resize corner) */}
      <div
        data-testid={`${testIdPrefix}-resize-${key}`}
        onMouseDown={(e) => startDragRect(e, refObj, rect, 'resize-se', onUpdate)}
        title="Потяните для изменения размера"
        style={{
          position: 'absolute',
          right: -5,
          bottom: -5,
          width: 12,
          height: 12,
          borderRadius: 3,
          background: color,
          border: '2px solid #0B0D12',
          cursor: 'nwse-resize',
        }}
      />
    </div>
  )

  return (
    <div
      style={{
        marginTop: 10,
        padding: 10,
        borderRadius: 10,
        background: 'rgba(255,255,255,0.03)',
        border: '1px solid rgba(255,255,255,0.1)',
        display: 'flex',
        flexWrap: 'wrap',
        gap: 16,
        alignItems: 'flex-start',
      }}
    >
      {showCamPicker && (
        <div>
          <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--platinum)', marginBottom: 6 }}>
            Область камеры на исходном кадре
          </div>
          {showDual && (
            <div style={{ display: 'flex', gap: 6, marginBottom: 6 }}>
              <button
                className={`btn ${activeCam === 'cam1' ? 'primary' : ''}`}
                style={{ fontSize: 11, padding: '3px 8px' }}
                onClick={() => setActiveCam('cam1')}
              >
                Камера 1
              </button>
              <button
                className={`btn ${activeCam === 'cam2' ? 'primary' : ''}`}
                style={{ fontSize: 11, padding: '3px 8px' }}
                onClick={() => setActiveCam('cam2')}
              >
                Камера 2
              </button>
            </div>
          )}
          <div
            ref={srcRef}
            data-testid="freeform-cam-picker"
            style={{
              position: 'relative',
              width: 260,
              height: sourceSize?260*sourceSize[1]/sourceSize[0]:146,
              borderRadius: 8,
              background: 'linear-gradient(135deg, #121622, #0A0C12)',
              border: '1px solid rgba(255,255,255,0.16)',
              overflow: 'hidden',
            }}
          >
            {sourceSize&&<canvas className="source-frame" width={520} height={Math.round(520*sourceSize[1]/sourceSize[0])}
              style={{width:'100%',height:'100%'}} ref={node=>{
                if(!node)return
                const v=node.closest('.studio-mid')?.querySelector<HTMLVideoElement>('.monitor video')
                if(v&&v.readyState>=2&&v.paused)node.getContext('2d')?.drawImage(v,0,0,node.width,node.height)
              }}/>}
            {renderDraggableBox('cam1', 'Камера 1', cam1Crop, '#9146FF', srcRef, onChangeCam1Crop, 'src')}
            {showDual &&
              renderDraggableBox('cam2', 'Камера 2', cam2Crop, '#26A5E4', srcRef, onChangeCam2Crop, 'src')}
          </div>
          <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 4 }}>
            Перетаскивайте рамку и правый нижний маркер мышью для точного выделения камеры.
          </div>
        </div>
      )}

      {showFreeform && (
        <div>
          <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--platinum)', marginBottom: 6 }}>
            Freeform Editor — Позиция и размер слоёв ({aspect})
          </div>
          <div
            ref={canvasRef}
            data-testid="freeform-canvas"
            style={{
              position: 'relative',
              width: previewW,
              height: previewH,
              borderRadius: 8,
              background: '#090B10',
              border: '1px solid rgba(255,255,255,0.16)',
              overflow: 'hidden',
            }}
          >
            {regions.map((reg, idx) =>
              renderDraggableBox(
                reg.id,
                reg.label || reg.id,
                reg,
                reg.id === 'game' ? '#9146FF' : '#26A5E4',
                canvasRef,
                (nextRect) => {
                  const copy = [...regions]
                  copy[idx] = { ...reg, ...nextRect }
                  onChangeRegions(copy)
                },
                'freeform',
              ),
            )}
          </div>
        </div>
      )}
    </div>
  )
}
