import { useEffect, useState } from 'react'
import { api } from '../api'
import { MonitorItem } from '../types'

export function MonitorTelegram() {
  const [monitors, setMonitors] = useState<MonitorItem[]>([])
  const [platform, setPlatform] = useState('twitch')
  const [channel, setChannel] = useState('')
  const [chatId, setChatId] = useState('')
  const [autoSend, setAutoSend] = useState(false)
  const [msg, setMsg] = useState('')

  const load = async () => {
    const [m, s] = await Promise.all([api.monitors(), api.settings()])
    setMonitors(m.monitors || [])
    setChatId(s.settings?.telegram_chat_id || '')
    setAutoSend(Boolean(s.settings?.telegram_auto_send))
  }

  useEffect(() => {
    load()
  }, [])

  const add = async () => {
    if (!channel.trim()) return
    await api.addMonitor(platform, channel.trim(), true)
    setChannel('')
    await load()
  }

  const saveTg = async () => {
    await api.saveSettings({ telegram_chat_id: chatId, telegram_auto_send: autoSend })
    setMsg('Настройки Telegram сохранены')
  }

  return (
    <div className="grid-2">
      <div className="card">
        <h3>Автоматическое отслеживание стримов</h3>
        <div className="row" style={{ marginBottom: 12 }}>
          <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
            <option value="twitch">Twitch</option>
            <option value="kick">Kick</option>
            <option value="youtube">YouTube</option>
          </select>
          <input placeholder="Ник канала (напр. diinjka)" value={channel} onChange={(e) => setChannel(e.target.value)} />
          <button className="primary" onClick={add}>Добавить</button>
          <button className="secondary" onClick={() => api.checkMonitors().then(load)}>Проверить сейчас</button>
        </div>
        {monitors.map((m) => (
          <div key={m.id} className="track-lane">
            <span>
              <strong>{m.platform.toUpperCase()}</strong> · {m.channel}
            </span>
            <div className="row">
              <span className={`badge ${m.status === 'online' ? 'ok' : ''}`}>{m.status}</span>
              <button className="secondary" onClick={() => api.deleteMonitor(m.id).then(load)}>Удалить</button>
            </div>
          </div>
        ))}
      </div>

      <div className="card">
        <h3>Интеграция с Telegram</h3>
        <p style={{ color: 'var(--muted)', marginTop: 0 }}>
          Токен бота задаётся во вкладке «Настройки» и шифруется через Windows DPAPI.
        </p>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <label>
            Telegram Chat ID:
            <input style={{ width: '100%', marginTop: 4 }} value={chatId} onChange={(e) => setChatId(e.target.value)} placeholder="-1001234567890" />
          </label>
          <label>
            <input type="checkbox" checked={autoSend} onChange={(e) => setAutoSend(e.target.checked)} /> Автоматически отправлять готовые клипы
          </label>
          <button className="primary" onClick={saveTg}>Сохранить Telegram</button>
          {msg && <span style={{ color: 'var(--ok)' }}>{msg}</span>}
        </div>
      </div>
    </div>
  )
}
