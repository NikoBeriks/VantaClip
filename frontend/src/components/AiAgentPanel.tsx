import { useEffect, useState } from 'react'
import { api } from '../api'
import { AgentMessage } from '../types'

interface Props {
  projectId: string | null
}

const QUICK_PROMPTS = [
  'Найди самые смешные моменты этого стрима',
  'Найди момент, где я испугалась крипера',
  'Найди смешные разговоры с тиммейтами',
  'Сделай этот клип динамичнее',
  'Добавь мой ник Twitch',
  'Сделай субтитры крупнее',
  'Убери начало клипа',
  'Добавь смешное приближение',
  'Убери лишние звуковые эффекты',
  'Сделай другой вариант монтажа',
]

export function AiAgentPanel({ projectId }: Props) {
  const [goal, setGoal] = useState('')
  const [messages, setMessages] = useState<AgentMessage[]>([])
  const [busy, setBusy] = useState(false)

  const loadHistory = async () => {
    try {
      const r = await api.agentHistory(projectId)
      setMessages(r.messages || [])
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    loadHistory()
  }, [projectId])

  const send = async (textOverride?: string) => {
    const prompt = (textOverride ?? goal).trim()
    if (!prompt) return
    setBusy(true)
    setGoal('')
    try {
      await api.runAgent(prompt, projectId)
      await loadHistory()
    } catch (e: any) {
      setMessages((m) => [
        ...m,
        { id: String(Date.now()), role: 'assistant', content: `Ошибка: ${e?.message}` },
      ])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
        <div>
          <h2 style={{ margin: 0 }}>Встроенный ИИ-Монтажёр</h2>
          <p style={{ color: 'var(--muted)', margin: '4px 0 0', fontSize: 13 }}>
            Управляйте поиском моментов, повторным монтажом, шаблонами и проверкой качества обычным текстом.
          </p>
        </div>
        <div className="row">
          <span className="badge">Проект: {projectId || 'не выбран'}</span>
          <button
            className="secondary"
            onClick={() => api.clearAgentHistory(projectId).then(() => setMessages([]))}
          >
            Очистить чат
          </button>
        </div>
      </div>

      <div className="row" style={{ marginBottom: 12 }}>
        {QUICK_PROMPTS.map((q) => (
          <button key={q} className="secondary" disabled={busy} onClick={() => send(q)} style={{ fontSize: 12 }}>
            ✦ {q}
          </button>
        ))}
      </div>

      <div className="chat-feed">
        {messages.length === 0 && (
          <div style={{ padding: 28, textAlign: 'center', color: 'var(--muted)' }}>
            Напишите задачу ИИ-монтажёру или выберите быструю команду выше.
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`chat-bubble ${m.role}`}>
            <div style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 4 }}>
              {m.role === 'user' ? 'Вы' : 'VANTA ИИ-Монтажёр'}
            </div>
            <div style={{ whiteSpace: 'pre-wrap' }}>{m.content}</div>
            {m.trace && m.trace.length > 0 && (
              <details style={{ marginTop: 8 }}>
                <summary className="mono" style={{ cursor: 'pointer', color: 'var(--platinum-2)' }}>
                  Выполненные инструменты ({m.trace.length})
                </summary>
                {m.trace.map((t: any, i: number) => (
                  <pre key={i} className="mono" style={{ background: 'var(--obsidian-0)', padding: 8, borderRadius: 6, overflowX: 'auto', margin: '6px 0 0' }}>
                    {JSON.stringify(t, null, 2)}
                  </pre>
                ))}
              </details>
            )}
          </div>
        ))}
      </div>

      <div className="row">
        <input
          style={{ flex: 1, padding: '11px 14px' }}
          placeholder="Например: перемонтируй последний клип в 9:16 с шаблоном hype_shorts и без пауз..."
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !busy) send()
          }}
        />
        <button className="primary" disabled={busy || !goal.trim()} onClick={() => send()}>
          {busy ? 'Выполняю...' : 'Отправить'}
        </button>
      </div>
    </div>
  )
}
