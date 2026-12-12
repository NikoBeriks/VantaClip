import { useEffect, useState } from 'react'
import { api } from '../api'

export const categories: Record<string, string> = {
  funny: 'Смешные', story: 'Истории', emotional: 'Эмоциональные', sad: 'Грустные',
  dialogue: 'Диалоги', epic: 'Эпичные', heartfelt: 'Душевные', unexpected: 'Неожиданные', insight: 'Познавательные',
}

type Vote = { overall: number; interest: number | null; editing_score: number | null; reasons: string[] }
type Profile = { ratings: Record<string, Vote>; weights: Record<string, number>; reasons: string[] }
const blank: Vote = { overall: 0, interest: null, editing_score: null, reasons: [] }

export function useFeedback() {
  const [profile, set] = useState<Profile>({ ratings: {}, weights: {}, reasons: [] })
  const [error, setError] = useState('')
  const reload = async () => {
    try { set(await api.preferences()); setError('') }
    catch (e: any) { setError(e.message) }
  }
  useEffect(() => { void reload() }, [])
  const reset = async () => {
    if (!window.confirm('Сбросить все локальные оценки, включая старые лайки и дизлайки? Клипы сохранятся.')) return
    try { await api.resetPreferences(); await reload() }
    catch (e: any) { setError(e.message) }
  }
  return { profile, reload, reset, error }
}

type History = ReturnType<typeof useFeedback>

export function Preferences({ history }: { history: History }) {
  const labels: Record<string, string> = {
    category: 'Категория', duration: 'Длительность', subtitle: 'Субтитры', banner: 'Баннер',
    pace: 'Темп', zoom: 'Приближения', sfx: 'Звуковые эффекты', stickers: 'Стикеры',
    short: 'до 20 с', regular: '20–60 с', long: '60–180 с', extended: 'больше 180 с',
    natural: 'естественный', slow: 'спокойный', fast: 'быстрый', accent: 'с акцентами', on: 'включены',
  }
  const weights = Object.entries(history.profile.weights)
  return <details className="sub-card">
    <summary style={{ cursor: 'pointer' }}>Мои предпочтения</summary>
    <p>Учитываются последние 200 оценок. Для каждого признака нужны три разных момента.
      Интересность влияет на отбор, монтаж — на оформление. Общая оценка хранится отдельно.</p>
    {!weights.length && <p>Пока недостаточно отдельных оценок.</p>}
    <div className="row" style={{ flexWrap: 'wrap', marginBottom: 10 }}>
      {weights.map(([key, weight]) => {
        const [group, value] = key.split(':')
        return <span className="badge" key={key}>{labels[group] || group} · {categories[value] || labels[value] || value} · {weight > 0 ? '+' : ''}{weight.toFixed(2)}</span>
      })}
    </div>
    <button className="secondary" onClick={history.reset}>Сбросить все оценки</button>
    {history.error && <p role="alert">{history.error}</p>}
  </details>
}

export function MomentFeedback({ history, id, project, start }: {
  history: History; id: string; project: string; start?: number
}) {
  const saved = history.profile.ratings[id]
  const [draft, setDraft] = useState<Vote>(saved || blank)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const isClip = start === undefined
  useEffect(() => { setDraft(saved || blank); setMessage('') }, [id, saved])
  const submit = async () => {
    setBusy(true)
    try {
      await api.rateMoment(id, { scale: 5, rating: draft.overall, project_id: project, start_ms: start,
        interest: isClip ? draft.interest : draft.overall, editing_score: draft.editing_score, reasons: draft.reasons })
      await history.reload()
      setMessage('Сохранено')
    } catch (e: any) { setMessage(e.message) }
    finally { setBusy(false) }
  }
  const field = (key: 'overall' | 'interest' | 'editing_score', label: string) =>
    <label>{label} <select value={draft[key] || 0} onChange={e => setDraft({ ...draft, [key]: Number(e.target.value) || null })}>
      <option value={0}>—</option>
      {[1, 2, 3, 4, 5].map(x => <option key={x} value={x}>{x}</option>)}
    </select></label>
  return <details style={{ margin: '10px 0' }}>
    <summary style={{ cursor: 'pointer', color: 'var(--gold)' }}>
      {saved ? 'Моя оценка · ' + saved.overall + ' / 5' : isClip ? 'Оценить нарезку' : 'Оценить интересность'}
    </summary>
    <div className="row" style={{ flexWrap: 'wrap', margin: '10px 0' }}>
      {field('overall', isClip ? 'Нарезка' : 'Момент')}
      {isClip && field('interest', 'Интересность')}
      {isClip && field('editing_score', 'Монтаж')}
    </div>
    <div className="row" style={{ flexWrap: 'wrap', gap: 5, marginBottom: 8 }}>
      {history.profile.reasons.filter(r => isClip || !/монтаж|эффектов|кадрирование|субтитры/.test(r)).map(r => {
        const checked = draft.reasons.includes(r)
        return <button key={r} className={checked ? 'primary' : 'secondary'} aria-pressed={checked}
          style={{ padding: '4px 8px', fontSize: 12 }}
          onClick={() => setDraft({ ...draft, reasons: checked ? draft.reasons.filter(x => x !== r) : [...draft.reasons, r] })}>{r}</button>
      })}
    </div>
    <button className="primary" disabled={!draft.overall || busy} onClick={submit}>Сохранить</button>
    <span role="status"> {message || history.error}</span>
  </details>
}
