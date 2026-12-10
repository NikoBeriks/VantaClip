import { useState } from 'react'
import { ImportQueue } from './components/ImportQueue'
import { AnalyzerMoments } from './components/AnalyzerMoments'
import { MultiTrackStudio } from './components/MultiTrackStudio'
import { AiAgentPanel } from './components/AiAgentPanel'
import { MonitorTelegram } from './components/MonitorTelegram'
import { SettingsHardware } from './components/SettingsHardware'
import { MomentItem } from './types'

type Tab = 'import' | 'analyzer' | 'studio' | 'agent' | 'monitor' | 'settings'

export function App() {
  const [tab, setTab] = useState<Tab>('import')
  const [projectId, setProjectId] = useState<string | null>(null)
  const [studioMoment, setStudioMoment] = useState<MomentItem | null>(null)

  const nav: [Tab, string][] = [
    ['import', '1. Импорт и очередь'],
    ['analyzer', '2. Анализ и моменты'],
    ['studio', '3. Видеоредактор'],
    ['agent', '4. ИИ-Агент'],
    ['monitor', '5. Стримы и Telegram'],
    ['settings', '6. Настройки и GPU'],
  ]

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">VANTA CLIPS</div>
        {nav.map(([id, label]) => (
          <button
            key={id}
            className={`nav-btn ${tab === id ? 'active' : ''}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </aside>
      <main className="main-area">
        {tab === 'import' && (
          <ImportQueue
            onSelectProject={(id) => {
              setProjectId(id)
              setTab('analyzer')
            }}
          />
        )}
        {tab === 'analyzer' && (
          <AnalyzerMoments
            projectId={projectId}
            onSelectProject={setProjectId}
            onOpenInStudio={(m) => {
              setStudioMoment(m)
              setTab('studio')
            }}
          />
        )}
        {tab === 'studio' && <MultiTrackStudio projectId={projectId} initialMoment={studioMoment} />}
        {tab === 'agent' && <AiAgentPanel projectId={projectId} />}
        {tab === 'monitor' && <MonitorTelegram />}
        {tab === 'settings' && <SettingsHardware />}
      </main>
    </div>
  )
}

export default App
