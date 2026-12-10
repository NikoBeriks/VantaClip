import { useState } from 'react'
import { api } from '../api'

interface Props {
  projectId: string | null
}

export function AiAgentPanel({ projectId }: Props) {
  const [goal, setGoal] = useState('Найди самый смешной или напряжённый момент, смонтируй в 9:16 и проверь качество.')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<any>(null)

  const run = async () => {
    if (!goal.trim()) return
    setBusy(true)
    try {
      const res = await api.runAgent(goal, projectId)
      setResult(res)
    } catch (e: any) {
      setResult({ reply: `Ошибка: ${e?.message}`, trace: [] })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <div className="card">
        <h2>Встроенный ИИ-агент VANTA</h2>
        <p style={{ color: 'var(--muted)', marginTop: 0 }}>
          Агент самостоятельно анализирует проект, ищет моменты, составляет план монтажа, рендерит клипы, проверяет A/V целостность и исправляет недостатки.
        </p>
        <textarea rows={3} value={goal} onChange={(e) => setGoal(e.target.value)} />
        <div className="row" style={{ marginTop: 10 }}>
          <button className="primary" disabled={busy} onClick={run}>
            {busy ? 'Агент работает...' : 'Запустить агента'}
          </button>
          <span className="mono" style={{ color: 'var(--muted)' }}>
            Активный проект: {projectId || 'не выбран'}
          </span>
        </div>
      </div>

      {result && (
        <div className="card">
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <h3>Результат работы агента</h3>
            <span className="badge ok">{result.mode} {result.provider ? `· ${result.provider}` : ''}</span>
          </div>
          <p>{result.reply}</p>
          {result.trace?.length > 0 && (
            <div>
              <h4>Журнал вызовов инструментов ({result.trace.length})</h4>
              {result.trace.map((t: any, i: number) => (
                <pre key={i} className="mono" style={{ background: 'var(--bg)', padding: 10, borderRadius: 6, overflowX: 'auto' }}>
                  {JSON.stringify(t, null, 2)}
                </pre>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
