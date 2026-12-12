import { useEffect, useState } from 'react'

type Policy = { enabled: boolean; permissions: string[]; sources: string[] }
type Panel = {
  policy: Policy
  version: string
  available: string[]
  tools: Record<string, string>
  configs: Record<string, string>
  jobs: { job_id: string; kind: string; status: string; progress: number; stage: string }[]
  sessions: { id: string; protocol: string | null; last: number }[]
  history: { ts: number; session: string; tool: string; outcome: string }[]
}

const roles = ['Read', 'Analyze', 'Edit', 'Render', 'Export', 'Manage']
const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString()

export function NativeSettings() {
  const [panel, setPanel] = useState<Panel>()
  const [draft, setDraft] = useState<Policy>()
  const [message, setMessage] = useState('')
  const [online, setOnline] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let active = true
    async function refresh() {
      try {
        const res = await fetch('/api/native', { cache: 'no-store' })
        if (!res.ok) throw Error()
        const data: Panel = await res.json()
        if (active) {
          setPanel(data)
          setDraft(old => old ?? data.policy)
          setOnline(true)
        }
      } catch {
        if (active) setOnline(false)
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 6000)
    return () => { active = false; clearInterval(timer) }
  }, [])

  async function save() {
    if (!draft || !window.confirm('Применить доступ для всех локальных MCP-клиентов? Уже запущенная стадия может завершиться.')) return
    setSaving(true)
    try {
      const sources = draft.sources.map(s => s.trim()).filter(Boolean)
      const res = await fetch('/api/native', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Vanta-Local': 'settings' },
        body: JSON.stringify({ ...draft, sources }),
      })
      if (!res.ok) throw Error()
      const data: Panel = await res.json()
      setPanel(data)
      setDraft(data.policy)
      setMessage('Сохранено. Обновите список инструментов в клиенте или переподключитесь.')
    } catch {
      setMessage('Не удалось сохранить. Проверьте локальные пути и доступность backend.')
    } finally { setSaving(false) }
  }

  async function copy(client: string) {
    if (!panel) return
    try {
      await navigator.clipboard.writeText(panel.configs[client])
      setMessage('Скопировано. Добавьте запись VANTA, сохранив остальные серверы.')
    } catch {
      setMessage('Буфер обмена недоступен. Скопируйте текст из раздела конфигураций.')
    }
  }

  return <div className="card" style={{ marginTop: 16, overflowWrap: 'anywhere' }}>
    <h3>MCP и внешние агенты</h3>
    <p>Backend {online ? panel?.version : 'недоступен'} · STDIO · {panel?.policy.enabled ? 'включён' : 'выключен'}</p>
    {draft && panel && <>
      <fieldset disabled={saving} style={{ border: 0, padding: 0 }}>
        <label><input type="checkbox" checked={draft.enabled}
          onChange={e => setDraft({ ...draft, enabled: e.target.checked })} /> Разрешить MCP</label>
        <p>Read открывает проекты, речь, чат и кадры. Analyze разрешает импорт и анализ.
          Для экспорта нужны Render и Export. Manage управляет задачами и сохранением шаблонов.</p>
        <div className="row" style={{ flexWrap: 'wrap' }}>{roles.map(role =>
          <label key={role}><input type="checkbox" checked={draft.permissions.includes(role)}
            onChange={e => setDraft({ ...draft, permissions: e.target.checked
              ? [...draft.permissions, role] : draft.permissions.filter(r => r !== role) })} /> {role}</label>)}</div>
        <p>Разрешённые локальные видео или папки с подпапками, по одному абсолютному пути на строку</p>
        <textarea rows={3} style={{ width: '100%' }} value={draft.sources.join('\n')}
          onChange={e => setDraft({ ...draft, sources: e.target.value.split('\n') })} />
        <div className="row" style={{ flexWrap: 'wrap', margin: '12px 0' }}>
          <button className="secondary" onClick={save}>Применить доступ</button>
          <button className="secondary" onClick={() => copy('codex')}>Скопировать Codex</button>
          <button className="secondary" onClick={() => copy('antigravity')}>Скопировать Antigravity</button>
        </div>
      </fieldset>
      <p role="status">{message}</p>
      <details><summary>Конфигурации</summary>
        {Object.entries(panel.configs).map(([k, v]) => <pre key={k} style={{ whiteSpace: 'pre-wrap' }}>{v}</pre>)}
      </details>
      <details><summary>Инструменты · доступны {panel.available.length} из {Object.keys(panel.tools).length}</summary>
        {Object.entries(panel.tools).map(([k, v]) => <div key={k}>{panel.available.includes(k) ? '✓' : '–'} {k} · {v}</div>)}
      </details>
      <details><summary>Сессии и версия протокола · {panel.sessions.length}</summary>
        {panel.sessions.map(s => <div key={s.id}>{s.id} · MCP {s.protocol || 'ожидается согласование'} · {time(s.last)}</div>)}
      </details>
      <details><summary>Общая очередь · один исполнитель</summary>
        {panel.jobs.map(j => <div key={j.job_id}>{j.job_id} · {j.kind} · {j.status} · {j.stage} · {Math.round(j.progress * 100)}%</div>)}
      </details>
      <details><summary>История операций</summary>
        {panel.history.map((h, i) => <div key={i}>{time(h.ts)} · {h.session} · {h.tool} · {h.outcome}</div>)}
      </details>
    </>}
  </div>
}

