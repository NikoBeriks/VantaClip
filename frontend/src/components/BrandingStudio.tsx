import { useEffect, useState } from 'react'
import { api, mediaUrl } from '../api'
import { OverlayLayer, StreamerProfile, UserTemplate } from '../types'
import { OverlayCanvas, clampToSafeZone } from './OverlayCanvas'

export function BrandingStudio() {
  const [profile, setProfile] = useState<StreamerProfile | null>(null)
  const [templates, setTemplates] = useState<UserTemplate[]>([])
  const [meta, setMeta] = useState<any>(null)
  const [previewOverlays, setPreviewOverlays] = useState<OverlayLayer[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [showSafeZones, setShowSafeZones] = useState(true)
  const [statusMsg, setStatusMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const load = async () => {
    const [pRes, tRes, mRes] = await Promise.all([api.profile(), api.templates(), api.brandingMeta()])
    setProfile(pRes.profile)
    setTemplates(tRes.templates || [])
    setMeta(mRes)
    const defTpl = (tRes.templates || []).find((t: UserTemplate) => t.id === pRes.profile.default_template_id)
    if (defTpl?.overlays?.length) {
      setPreviewOverlays(defTpl.overlays)
    }
  }

  useEffect(() => {
    load().catch(() => {})
  }, [])

  const save = async () => {
    if (!profile) return
    setBusy(true)
    try {
      const r = await api.saveProfile(profile as any)
      setProfile(r.profile)
      setStatusMsg('Профиль стримера сохранён и будет автоматически применяться ко всем новым клипам.')
    } finally {
      setBusy(false)
    }
  }

  const uploadLogo = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f || !profile) return
    setBusy(true)
    try {
      const r = await api.uploadAsset(f)
      const next = { ...profile, logo_path: r.path }
      setProfile(next)
      await api.saveProfile({ logo_path: r.path })
      setStatusMsg(`Логотип загружен: ${r.filename}`)
    } catch (err: any) {
      setStatusMsg(`Ошибка загрузки: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  const runSmartCompose = async (mode: string) => {
    if (!profile) return
    await api.saveProfile(profile as any)
    const r = await api.smartCompose({
      mode,
      platform: profile.safe_zone_platform,
      has_webcam: false,
      game: 'auto',
      clip_title: 'Пример заголовка клипа',
    })
    setPreviewOverlays(r.overlays || [])
    setStatusMsg(`ИИ собрал композицию в стиле «${meta?.composition_modes?.[mode] || mode}» с учётом безопасных зон.`)
  }

  const savePreviewAsTemplate = async () => {
    if (!profile) return
    setBusy(true)
    try {
      const defTpl = templates.find((t) => t.id === profile.default_template_id)
      const isCustom = defTpl && !defTpl.builtin
      const saved = await api.saveTemplate({
        ...(defTpl || {}),
        id: isCustom ? defTpl.id : '',
        name: isCustom ? defTpl.name : `Мой стиль (${profile.twitch_nick || 'VANTA'})`,
        description: 'Персональное оформление из VANTA Branding Studio',
        aspect: profile.export_format,
        safe_zone_platform: profile.safe_zone_platform,
        overlays: previewOverlays,
      } as any)
      if (saved?.template?.id) {
        const pRes = await api.saveProfile({ ...profile, default_template_id: saved.template.id, auto_apply_profile: true } as any)
        setProfile(pRes.profile)
      }
      const tRes = await api.templates()
      setTemplates(tRes.templates || [])
      setStatusMsg(`Оформление сохранено в шаблон «${saved.template.name}» и будет автоматически применяться к следующим нарезкам.`)
    } catch (err: any) {
      setStatusMsg(`Ошибка сохранения шаблона: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  if (!profile) return <div className="card">Загрузка VANTA Branding Studio...</div>

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <div className="hero-banner">
        <div className="page-title">VANTA Branding Studio & Профиль стримера</div>
        <div className="page-sub">
          Настройте ваш ник Twitch, соцсети, логотип и стиль один раз — оформление будет автоматически добавляться к новым клипам без обязательного водяного знака VANTA.
        </div>
      </div>

      <div className="grid-2" style={{ gridTemplateColumns: '1.25fr 1fr', alignItems: 'start' }}>
        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ fontWeight: 700, fontSize: 15 }}>Профиль стримера</div>

          <div className="grid-2">
            <div>
              <label className="label">Ник Twitch (например @diinjka)</label>
              <input
                className="input"
                placeholder="@diinjka"
                value={profile.twitch_nick}
                onChange={(e) => setProfile({ ...profile, twitch_nick: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Ссылка на Twitch</label>
              <input
                className="input"
                placeholder="https://www.twitch.tv/diinjka"
                value={profile.twitch_url}
                onChange={(e) => setProfile({ ...profile, twitch_url: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Ник TikTok</label>
              <input
                className="input"
                placeholder="@diinjka"
                value={profile.tiktok_nick}
                onChange={(e) => setProfile({ ...profile, tiktok_nick: e.target.value })}
              />
            </div>
            <div>
              <label className="label">YouTube канал</label>
              <input
                className="input"
                placeholder="Название канала"
                value={profile.youtube_channel}
                onChange={(e) => setProfile({ ...profile, youtube_channel: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Telegram канал</label>
              <input
                className="input"
                placeholder="@channel"
                value={profile.telegram_channel}
                onChange={(e) => setProfile({ ...profile, telegram_channel: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Шаблон по умолчанию</label>
              <select
                className="select"
                value={profile.default_template_id}
                onChange={(e) => {
                  const id = e.target.value
                  setProfile({ ...profile, default_template_id: id })
                  const found = templates.find((t) => t.id === id)
                  if (found) setPreviewOverlays(found.overlays || [])
                }}
              >
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid-3">
            <div>
              <label className="label">Основной цвет текста</label>
              <input
                type="color"
                className="input"
                style={{ height: 40, padding: 4 }}
                value={profile.primary_color}
                onChange={(e) => setProfile({ ...profile, primary_color: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Акцентный цвет</label>
              <input
                type="color"
                className="input"
                style={{ height: 40, padding: 4 }}
                value={profile.accent_color}
                onChange={(e) => setProfile({ ...profile, accent_color: e.target.value })}
              />
            </div>
            <div>
              <label className="label">Шрифт</label>
              <select
                className="select"
                value={profile.preferred_font}
                onChange={(e) => setProfile({ ...profile, preferred_font: e.target.value })}
              >
                {(meta?.fonts || ['Segoe UI', 'Arial', 'Impact']).map((f: string) => (
                  <option key={f} value={f}>{f}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid-3">
            <div>
              <label className="label">Стиль монтажа ИИ</label>
              <select
                className="select"
                value={profile.edit_style}
                onChange={(e) => setProfile({ ...profile, edit_style: e.target.value })}
              >
                {Object.entries(meta?.composition_modes || { auto: 'Автоматический' }).map(([k, v]) => (
                  <option key={k} value={k}>{String(v)}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label">Безопасная зона</label>
              <select
                className="select"
                value={profile.safe_zone_platform}
                onChange={(e) => setProfile({ ...profile, safe_zone_platform: e.target.value as any })}
              >
                <option value="tiktok">TikTok (9:16)</option>
                <option value="shorts">YouTube Shorts (9:16)</option>
                <option value="reels">Instagram Reels (9:16)</option>
                <option value="none">Без ограничений</option>
              </select>
            </div>
            <div>
              <label className="label">Формат экспорта</label>
              <select
                className="select"
                value={profile.export_format}
                onChange={(e) => setProfile({ ...profile, export_format: e.target.value as any })}
              >
                <option value="9:16">9:16 (Вертикальный)</option>
                <option value="16:9">16:9 (YouTube)</option>
                <option value="1:1">1:1 (Квадрат)</option>
              </select>
            </div>
          </div>

          <div className="grid-2">
            <div>
              <label className="label">Мин. длительность клипа (сек)</label>
              <input
                className="input"
                type="number"
                value={profile.target_clip_min_sec}
                onChange={(e) => setProfile({ ...profile, target_clip_min_sec: Number(e.target.value) })}
              />
            </div>
            <div>
              <label className="label">Макс. длительность клипа (сек)</label>
              <input
                className="input"
                type="number"
                value={profile.target_clip_max_sec}
                onChange={(e) => setProfile({ ...profile, target_clip_max_sec: Number(e.target.value) })}
              />
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
            <label className="btn" style={{ cursor: 'pointer' }}>
              Загрузить логотип (PNG)
              <input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={uploadLogo} />
            </label>
            {profile.logo_path && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <img src={mediaUrl(profile.logo_path)} alt="logo" style={{ height: 34, borderRadius: 6, border: '1px solid var(--border)' }} />
                <button
                  className="btn"
                  style={{ fontSize: 11, padding: '4px 8px' }}
                  onClick={() => setProfile({ ...profile, logo_path: '' })}
                >
                  Убрать логотип
                </button>
              </div>
            )}
          </div>

          <div style={{ display: 'flex', gap: 18, flexWrap: 'wrap', fontSize: 13 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={profile.auto_apply_profile}
                onChange={(e) => setProfile({ ...profile, auto_apply_profile: e.target.checked })}
              />
              Автоматически применять профиль к новым клипам
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={profile.auto_clip_count}
                onChange={(e) => setProfile({ ...profile, auto_clip_count: e.target.checked })}
              />
              ИИ сам выбирает оптимальное число клипов
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={profile.normalize_audio}
                onChange={(e) => setProfile({ ...profile, normalize_audio: e.target.checked })}
              />
              Нормализация громкости (-14 LUFS)
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input
                type="checkbox"
                checked={profile.denoise_audio}
                onChange={(e) => setProfile({ ...profile, denoise_audio: e.target.checked })}
              />
              Подавление фонового шума
            </label>
          </div>

          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <button className="btn primary" disabled={busy} onClick={save}>
              Сохранить профиль стримера
            </button>
            {statusMsg && <span style={{ fontSize: 12, color: 'var(--ok)' }}>{statusMsg}</span>}
          </div>
        </div>

        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 12, alignItems: 'center' }}>
          <div style={{ width: '100%', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div style={{ fontWeight: 700, fontSize: 14 }}>Живой предпросмотр оформления</div>
            <label style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 5 }}>
              <input type="checkbox" checked={showSafeZones} onChange={(e) => setShowSafeZones(e.target.checked)} />
              Безопасные зоны
            </label>
          </div>

          <OverlayCanvas
            aspect={profile.export_format}
            overlays={previewOverlays}
            selectedItem={selectedId ? { kind: 'overlay', id: selectedId } : null}
            onSelectItem={(item) => setSelectedId(item?.kind === 'overlay' ? item.id : null)}
            onChangeLayer={(id, patch) =>
              setPreviewOverlays((prev) => prev.map((l) => (l.id === id ? { ...l, ...patch } : l)))
            }
            safeZonePlatform={profile.safe_zone_platform}
            showSafeZones={showSafeZones}
            profileTwitch={profile.twitch_nick}
            subtitlePreviewText="Пример анимированных субтитров"
          />

          <div style={{ width: '100%' }}>
            <div className="label">Умное оформление через ИИ (режимы композиции)</div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {Object.entries(meta?.composition_modes || {}).map(([k, v]) => (
                <button key={k} className="btn" style={{ fontSize: 11, padding: '6px 10px' }} onClick={() => runSmartCompose(k)}>
                  {String(v)}
                </button>
              ))}
              {selectedId && (
                <button
                  className="btn"
                  style={{ fontSize: 11, padding: '6px 10px' }}
                  onClick={() => {
                    const target = previewOverlays.find((o) => o.id === selectedId)
                    if (!target) return
                    const fixed = clampToSafeZone(target, profile.safe_zone_platform)
                    setPreviewOverlays((prev) => prev.map((o) => (o.id === selectedId ? { ...o, ...fixed } : o)))
                  }}
                >
                  В безопасную зону
                </button>
              )}
              <button
                className="btn primary"
                disabled={busy}
                style={{ fontSize: 11, padding: '6px 10px' }}
                onClick={savePreviewAsTemplate}
              >
                Сохранить оформление в шаблон
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
