import { useEffect, useState } from 'react'

type ClientPolicy = { enabled: boolean; permissions: string[] }
type Policy = {
  enabled: boolean
  permissions: string[]
  clients?: Record<string, ClientPolicy>
  sources: string[]
}
type Panel = {
  policy: Policy
  version: string
  available: string[]
  client_available?: Record<string, string[]>
  tools: Record<string, string>
  configs: Record<string, string>
  jobs: { job_id: string; kind: string; status: string; progress: number; stage: string }[]
  sessions: { id: string; client?: string; protocol: string | null; last: number }[]
  history: { ts: number; session: string; tool: string; outcome: string }[]
}

const roles = ['Read', 'Analyze', 'Edit', 'Render', 'Export', 'Manage']
const clients = [
  { id: 'antigravity', label: 'Antigravity' },
  { id: 'codex', label: 'Codex' },
]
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

  function clientPolicy(cid: string): ClientPolicy {
    return draft?.clients?.[cid] ?? { enabled: false, permissions: ['Read'] }
  }

  function updateClient(cid: string, patch: Partial<ClientPolicy>) {
    if (!draft) return
    const current = clientPolicy(cid)
    setDraft({
      ...draft,
      clients: {
        ...(draft.clients ?? {}),
        [cid]: { ...current, ...patch },
      },
    })
  }

  async function save() {
    if (!draft || !window.confirm('Применить раздельные разрешения MCP для Codex и Antigravity?')) return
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

  async function rotateToken(cid: string) {
    if (!window.confirm(`Перевыпустить локальный токен для ${cid}? Старая конфигурация перестанет работать.`)) return
    setSaving(true)
    try {
      const res = await fetch(`/api/native/rotate-token/${cid}`, {
        method: 'POST', headers: { 'X-Vanta-Local': 'settings' },
      })
      if (!res.ok) throw Error()
      const data: Panel = await res.json()
      setPanel(data)
      setMessage(`Токен для ${cid} перевыпущен. Скопируйте обновлённую конфигурацию.`)
    } catch {
      setMessage('Не удалось перевыпустить токен.')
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
          onChange={e => setDraft({ ...draft, enabled: e.target.checked })} /> Разрешить MCP (главный переключатель)</label>
        <p>Read открывает проекты, речь, чат и кадры. Analyze разрешает импорт и анализ.
          Для экспорта нужны Render и Export. Manage управляет задачами и сохранением шаблонов.</p>
        <div className="grid-2" style={{ gap: 12, margin: '10px 0' }}>
          {clients.map(c => {
            const cp = clientPolicy(c.id)
            const availCount = panel.client_available?.[c.id]?.length ?? 0
            return <div key={c.id} style={{ padding: 10, border: '1px solid rgba(255,255,255,0.1)', borderRadius: 8 }}>
              <div className="row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
                <label><strong><input type="checkbox" checked={cp.enabled}
                  onChange={e => updateClient(c.id, { enabled: e.target.checked })} /> {c.label}</strong></label>
                <span style={{ fontSize: 12, opacity: 0.75 }}>{availCount} инстр.</span>
              </div>
              <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>{roles.map(role =>
                <label key={role}><input type="checkbox" checked={cp.permissions.includes(role)}
                  onChange={e => updateClient(c.id, {
                    permissions: e.target.checked
                      ? [...cp.permissions, role]
                      : cp.permissions.filter(r => r !== role),
                  })} /> {role}</label>)}</div>
              <div className="row" style={{ flexWrap: 'wrap', marginTop: 8, gap: 6 }}>
                <button className="secondary" type="button" onClick={() => copy(c.id)}>Скопировать {c.label}</button>
                <button className="secondary" type="button" onClick={() => rotateToken(c.id)}>Сменить токен</button>
              </div>
            </div>
          })}
        </div>
        <p>Разрешённые локальные видео или папки с подпапками, по одному абсолютному пути на строку</p>
        <textarea rows={3} style={{ width: '100%' }} value={draft.sources.join('\n')}
          onChange={e => setDraft({ ...draft, sources: e.target.value.split('\n') })} />
        <div className="row" style={{ flexWrap: 'wrap', margin: '12px 0' }}>
          <button className="secondary" type="button" onClick={save}>Применить доступ</button>
        </div>
      </fieldset>
      <p role="status">{message}</p>
      <details><summary>Конфигурации (с локальными токенами клиентов)</summary>
        {Object.entries(panel.configs).map(([k, v]) => <pre key={k} style={{ whiteSpace: 'pre-wrap' }}>{v}</pre>)}
      </details>
      <details><summary>Инструменты · доступны {panel.available.length} из {Object.keys(panel.tools).length}</summary>
        {Object.entries(panel.tools).map(([k, v]) => <div key={k}>{panel.available.includes(k) ? '✓' : '–'} {k} · {v}</div>)}
      </details>
      <details><summary>Сессии и версия протокола · {panel.sessions.length}</summary>
        {panel.sessions.map(s => <div key={s.id}>{s.id} · {s.client || 'unauthenticated'} · MCP {s.protocol || 'ожидается согласование'} · {time(s.last)}</div>)}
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
