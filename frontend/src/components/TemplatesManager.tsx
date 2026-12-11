import { useEffect, useState } from 'react'
import { api } from '../api'
import { StreamerProfile, UserTemplate } from '../types'

export function TemplatesManager() {
  const [templates, setTemplates] = useState<UserTemplate[]>([])
  const [profile, setProfile] = useState<StreamerProfile | null>(null)
  const [editing, setEditing] = useState<UserTemplate | null>(null)
  const [statusMsg, setStatusMsg] = useState('')

  const load = async () => {
    const [tRes, pRes] = await Promise.all([api.templates(), api.profile()])
    setTemplates(tRes.templates || [])
    setProfile(pRes.profile)
  }

  useEffect(() => {
    load().catch(() => {})
  }, [])

  const createNew = () => {
    setEditing({
      id: '',
      name: 'Новый шаблон',
      description: 'Мой персональный стиль монтажа и оформления',
      aspect: '9:16',
      layout: 'split',
      subtitle_preset: 'obsidian_minimal',
      subtitle_scale: 1.0,
      transition: 'fade',
      sfx_style: 'whoosh',
      add_zoom: true,
      remove_silence: true,
      normalize_audio: true,
      denoise_audio: false,
      composition_mode: 'auto',
      safe_zone_platform: 'tiktok',
      overlays: [
        {
          id: `lyr_${Date.now()}`,
          kind: 'text',
          role: 'twitch',
          text: 'Twitch: {twitch}',
          x: 0.07,
          y: 0.125,
          width: 0.42,
          font_family: profile?.preferred_font || 'Segoe UI',
          font_size: 34,
          color: '#F4F6FA',
          opacity: 0.96,
          stroke_color: '#090B10',
          stroke_width: 2,
          shadow_enabled: true,
          shadow_color: '#000000',
          shadow_blur: 6,
          glow_enabled: false,
          glow_color: '#C8D0DC',
          bg_enabled: true,
          bg_color: '#0D1017',
          bg_opacity: 0.76,
          bg_radius: 14,
          letter_spacing: 0,
          align: 'left',
          rotation: 0,
          z_index: 10,
          animation: 'platinum_shimmer',
          timing_mode: 'full',
          start_sec: 0,
          duration_sec: 4,
          fade_out_sec: 0.4,
          period_sec: 10,
          visible: true,
        },
      ],
    })
  }

  const saveEdit = async () => {
    if (!editing) return
    const r = await api.saveTemplate(editing as any)
    setEditing(null)
    setStatusMsg(`Шаблон «${r.template.name}» сохранён.`)
    await load()
  }

  const setAsDefault = async (id: string) => {
    const r = await api.saveProfile({ default_template_id: id })
    setProfile(r.profile)
    setStatusMsg('Шаблон назначен по умолчанию для всех новых клипов.')
  }

  const duplicate = async (id: string) => {
    await api.duplicateTemplate(id)
    setStatusMsg('Создана копия шаблона.')
    await load()
  }

  const remove = async (id: string) => {
    await api.deleteTemplate(id)
    setStatusMsg('Шаблон удалён.')
    await load()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="hero-banner" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <div>
          <div className="page-title">Шаблоны оформления и монтажа</div>
          <div className="page-sub">
            Создавайте, редактируйте и дублируйте собственные пресеты. Шаблон по умолчанию автоматически применяется ко всем новым клипам.
          </div>
        </div>
        <button className="btn primary" onClick={createNew}>+ Создать шаблон</button>
      </div>

      {statusMsg && <div className="badge ok" style={{ alignSelf: 'flex-start' }}>{statusMsg}</div>}

      {editing && (
        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12, borderColor: 'var(--border-strong)' }}>
          <div style={{ fontWeight: 700, fontSize: 15 }}>{editing.id ? `Редактирование: ${editing.name}` : 'Новый шаблон'}</div>
          <div className="grid-2">
            <div>
              <label className="label">Название шаблона</label>
              <input className="input" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
            </div>
            <div>
              <label className="label">Описание</label>
              <input className="input" value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} />
            </div>
          </div>
          <div className="grid-4">
            <div>
              <label className="label">Формат</label>
              <select className="select" value={editing.aspect} onChange={(e) => setEditing({ ...editing, aspect: e.target.value as any })}>
                <option value="9:16">9:16</option>
                <option value="16:9">16:9</option>
                <option value="1:1">1:1</option>
              </select>
            </div>
            <div>
              <label className="label">Кадрирование</label>
              <select className="select" value={editing.layout} onChange={(e) => setEditing({ ...editing, layout: e.target.value as any })}>
                <option value="split">Split (Вебка + Игра)</option>
                <option value="blur">Blur-Fill (Сохранить HUD)</option>
                <option value="face_track">Face Track</option>
                <option value="full">Полный кадр</option>
              </select>
            </div>
            <div>
              <label className="label">Субтитры</label>
              <select className="select" value={editing.subtitle_preset} onChange={(e) => setEditing({ ...editing, subtitle_preset: e.target.value })}>
                <option value="obsidian_minimal">VANTA Obsidian</option>
                <option value="karaoke_gold">Karaoke Gold</option>
                <option value="cyber_pop">Cyber Pop</option>
                <option value="neon_bounce">Neon Bounce</option>
                <option value="box_highlight">Box Highlight</option>
              </select>
            </div>
            <div>
              <label className="label">Безопасная зона</label>
              <select className="select" value={editing.safe_zone_platform} onChange={(e) => setEditing({ ...editing, safe_zone_platform: e.target.value as any })}>
                <option value="tiktok">TikTok</option>
                <option value="shorts">YouTube Shorts</option>
                <option value="reels">Instagram Reels</option>
                <option value="none">Без ограничений</option>
              </select>
            </div>
          </div>
          <div className="grid-3">
            <div>
              <label className="label">Переход</label>
              <select className="select" value={editing.transition} onChange={(e) => setEditing({ ...editing, transition: e.target.value })}>
                <option value="fade">Плавный (Fade)</option>
                <option value="flash">Вспышка (Flash)</option>
                <option value="none">Без перехода</option>
              </select>
            </div>
            <div>
              <label className="label">Звуковой эффект (SFX)</label>
              <select className="select" value={editing.sfx_style} onChange={(e) => setEditing({ ...editing, sfx_style: e.target.value })}>
                <option value="whoosh">Whoosh</option>
                <option value="pop">Pop</option>
                <option value="impact">Impact</option>
                <option value="riser">Riser</option>
                <option value="ding">Ding</option>
                <option value="none">Без SFX</option>
              </select>
            </div>
            <div>
              <label className="label">Текст плашки канала</label>
              <input
                className="input"
                value={editing.overlays?.[0]?.text || 'Twitch: {twitch}'}
                onChange={(e) => {
                  const nextOv = [...(editing.overlays || [])]
                  if (nextOv[0]) nextOv[0] = { ...nextOv[0], text: e.target.value }
                  setEditing({ ...editing, overlays: nextOv })
                }}
              />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn primary" onClick={saveEdit}>Сохранить шаблон</button>
            <button className="btn" onClick={() => setEditing(null)}>Отмена</button>
          </div>
        </div>
      )}

      <div className="grid-2">
        {templates.map((tpl) => {
          const isDefault = profile?.default_template_id === tpl.id
          return (
            <div key={tpl.id} className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10, borderColor: isDefault ? 'var(--platinum-2)' : undefined }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div style={{ fontWeight: 700, fontSize: 15 }}>{tpl.name}</div>
                {isDefault && <span className="badge ok">По умолчанию</span>}
              </div>
              <div style={{ fontSize: 12, color: 'var(--muted)' }}>{tpl.description}</div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <span className="badge">{tpl.aspect}</span>
                <span className="badge">{tpl.layout}</span>
                <span className="badge">{tpl.subtitle_preset}</span>
                <span className="badge">SFX: {tpl.sfx_style}</span>
                <span className="badge">Слоёв: {tpl.overlays?.length || 0}</span>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
                {!isDefault && (
                  <button className="btn primary" style={{ fontSize: 12 }} onClick={() => setAsDefault(tpl.id)}>
                    Сделать основным
                  </button>
                )}
                <button className="btn" style={{ fontSize: 12 }} onClick={() => setEditing(tpl)}>
                  Редактировать
                </button>
                <button className="btn" style={{ fontSize: 12 }} onClick={() => duplicate(tpl.id)}>
                  Дублировать
                </button>
                {!tpl.builtin && (
                  <button className="btn" style={{ fontSize: 12, color: 'var(--err)' }} onClick={() => remove(tpl.id)}>
                    Удалить
                  </button>
                )}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
