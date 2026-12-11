import { useEffect, useState } from 'react'
import { api } from '../api'
import { JobItem, MonitorItem } from '../types'

export function MonitorTelegram() {
  const [monitors, setMonitors] = useState<MonitorItem[]>([])
  const [processed, setProcessed] = useState<any[]>([])
  const [jobs, setJobs] = useState<JobItem[]>([])
  const [paused, setPaused] = useState(false)
  const [platform, setPlatform] = useState('twitch')
  const [channel, setChannel] = useState('')
  const [chatId, setChatId] = useState('')
  const [autoSend, setAutoSend] = useState(false)
  const [msg, setMsg] = useState('')
  const [checking, setChecking] = useState(false)

  const load = async () => {
    const [ap, s] = await Promise.all([api.autopilotStatus(), api.settings()])
    setMonitors(ap.monitors || [])
    setProcessed(ap.processed_streams || [])
    setJobs(ap.jobs || [])
    setPaused(Boolean(ap.paused))
    setChatId(s.settings?.telegram_chat_id || '')
    setAutoSend(Boolean(s.settings?.telegram_auto_send))
  }

  useEffect(() => {
    load().catch(() => {})
  }, [])

  const add = async () => {
    if (!channel.trim()) return
    await api.addMonitor(platform, channel.trim(), true)
    setChannel('')
    setMsg('Канал добавлен в Autopilot.')
    await load()
  }

  const checkNow = async () => {
    setChecking(true)
    try {
      await api.checkMonitors()
      setMsg('Проверка новых записей стримов завершена.')
      await load()
    } finally {
      setChecking(false)
    }
  }

  const toggleAutopilot = async () => {
    if (paused) {
      await api.resumeAutopilot()
      setMsg('Autopilot возобновлён.')
    } else {
      await api.pauseAutopilot()
      setMsg('Autopilot поставлен на паузу.')
    }
    await load()
  }

  const saveTg = async () => {
    await api.saveSettings({ telegram_chat_id: chatId, telegram_auto_send: autoSend })
    setMsg('Настройки Telegram сохранены.')
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="hero-banner" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <div className="page-title">Autopilot — Автоматическая обработка стримов</div>
          <div className="page-sub">
            Один раз добавьте свой Twitch-канал: программа сама найдёт новые VOD, смонтирует клипы с вашим профилем и ником и не будет повторно обрабатывать завершённые стримы.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className={`badge ${paused ? '' : 'ok'}`}>{paused ? 'НА ПАУЗЕ' : 'АКТИВЕН'}</span>
          <button className="btn primary" onClick={toggleAutopilot}>
            {paused ? '▶ Возобновить Autopilot' : '⏸ Пауза Autopilot'}
          </button>
        </div>
      </div>

      {msg && <div className="badge ok" style={{ alignSelf: 'flex-start' }}>{msg}</div>}

      <div className="grid-2">
        <div className="card">
          <h3>Отслеживаемые каналы</h3>
          <div className="row" style={{ marginBottom: 14 }}>
            <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
              <option value="twitch">Twitch</option>
              <option value="kick">Kick</option>
              <option value="youtube">YouTube</option>
            </select>
            <input
              placeholder="Ник канала (например diinjka)"
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
              style={{ flex: 1 }}
            />
            <button className="primary" onClick={add}>Добавить</button>
            <button className="secondary" disabled={checking} onClick={checkNow}>
              {checking ? 'Проверка...' : 'Проверить'}
            </button>
          </div>
          {monitors.length === 0 && <p style={{ color: 'var(--muted)' }}>Каналы для отслеживания ещё не добавлены.</p>}
          {monitors.map((m) => (
            <div key={m.id} className="track-lane">
              <span>
                <strong>{m.platform.toUpperCase()}</strong> · {m.channel}
              </span>
              <div className="row">
                <span className={`badge ${m.status === 'online' || m.status === 'ok' ? 'ok' : ''}`}>{m.status}</span>
                <button className="secondary" onClick={() => api.deleteMonitor(m.id).then(load)}>Удалить</button>
              </div>
            </div>
          ))}
        </div>

        <div className="card">
          <h3>Отправка готовых клипов в Telegram</h3>
          <p style={{ color: 'var(--muted)', marginTop: 0 }}>
            Получайте готовые MP4 прямо в Telegram. Токен бота хранится зашифрованным через Windows DPAPI.
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <label>
              Telegram Chat ID:
              <input style={{ width: '100%', marginTop: 4 }} value={chatId} onChange={(e) => setChatId(e.target.value)} placeholder="-1001234567890" />
            </label>
            <label>
              <input type="checkbox" checked={autoSend} onChange={(e) => setAutoSend(e.target.checked)} /> Автоматически отправлять готовые клипы в Telegram
            </label>
            <button className="primary" onClick={saveTg}>Сохранить Telegram</button>
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>Очередь задач ({jobs.length})</h3>
          {jobs.length === 0 && <p style={{ color: 'var(--muted)' }}>Очередь пуста.</p>}
          {jobs.slice(0, 10).map((j) => (
            <div key={j.id} className="track-lane" style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ flex: 1, minWidth: 160 }}>
                <div style={{ fontWeight: 600, fontSize: 12 }}>{j.source.slice(0, 52)}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  {j.stage} · {Math.round((j.progress || 0) * 100)}% · {j.message}
                </div>
              </div>
              <div className="row">
                <span className={`badge ${j.status === 'completed' ? 'ok' : ''}`}>{j.status}</span>
                {j.status === 'running' && (
                  <button className="secondary" style={{ fontSize: 11 }} onClick={() => api.pauseJob(j.id).then(load)}>Пауза</button>
                )}
                {(j.status === 'paused' || j.status === 'interrupted' || j.status === 'failed') && (
                  <button className="secondary" style={{ fontSize: 11 }} onClick={() => api.resumeJob(j.id).then(load)}>Возобновить</button>
                )}
                {(j.status === 'running' || j.status === 'queued' || j.status === 'paused') && (
                  <button className="secondary" style={{ fontSize: 11, color: 'var(--err)' }} onClick={() => api.cancelJob(j.id).then(load)}>Отмена</button>
                )}
              </div>
            </div>
          ))}
        </div>

        <div className="card">
          <h3>История обработанных трансляций ({processed.length})</h3>
          <p style={{ color: 'var(--muted)', marginTop: 0, fontSize: 12 }}>
            Эти трансляции уже обработаны и не будут запускаться повторно без вашего запроса.
          </p>
          {processed.length === 0 && <p style={{ color: 'var(--muted)' }}>Пока нет записей в истории Autopilot.</p>}
          {processed.map((p: any) => (
            <div key={p.stream_id} className="track-lane">
              <span><strong>{p.channel}</strong> · {p.title || p.stream_id}</span>
              <span className="badge ok">Завершено</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
