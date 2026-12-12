import { Projects } from './components/Projects'
import { useEffect, useState } from 'react'
import { api } from './api'
import { ImportQueue } from './components/ImportQueue'
import { AnalyzerMoments } from './components/AnalyzerMoments'
import { MultiTrackStudio } from './components/MultiTrackStudio'
import { AiAgentPanel } from './components/AiAgentPanel'
import { MonitorTelegram } from './components/MonitorTelegram'
import { SettingsHardware } from './components/SettingsHardware'
import { BrandingStudio } from './components/BrandingStudio'
import { TemplatesManager } from './components/TemplatesManager'
import { ClipsLibrary } from './components/ClipsLibrary'
import { ClipItem, HardwareStatus, MomentItem } from './types'

type Tab =
  | 'home'
  | 'projects'
  | 'archive'
  | 'agent'
  | 'streams'
  | 'clips'
  | 'editor'
  | 'branding'
  | 'templates'
  | 'autopilot'
  | 'settings'

export function App() {
  const [tab, setTab] = useState<Tab>('home')
  const [projectId, setProjectId] = useState<string | null>(null)
  const [studioMoment, setStudioMoment] = useState<MomentItem | null>(null)
  const [studioClip, setStudioClip] = useState<ClipItem | null>(null)
  const [clipFilter,setClipFilter] = useState<string | null>(null)
  const watch = (id:string) => {setClipFilter(id); setTab('clips')}
  const [hw, setHw] = useState<HardwareStatus | null>(null)

  useEffect(() => {
    const loadHw = () => api.hardware().then(setHw).catch(() => {})
    loadHw()
    const id = setInterval(loadHw, 10000)
    return () => clearInterval(id)
  }, [])

  const nav: [Tab, string, string][] = [
    ['home', '◈', 'Главная'],
    ['projects', '▤', 'Проекты'],
    ['clips', '▶', 'Нарезки'],
    ['archive', '▥', 'Архив'],
    ['settings', '⚙', 'Настройки'],
    ['streams', '◉', 'Моменты'],
    ['agent', '❖', 'ИИ-монтажёр'],
    ['editor', '▣', 'Редактор'],
    ['branding', '◇', 'Оформление'],
    ['templates', '▤', 'Шаблоны'],
    ['autopilot', '◎', 'Автоматизация'],
  ]

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-wrap">
          <div className="brand">VANTA CLIPS</div>
          <div className="brand-sub">1.3.0-rc.1 Studio · Obsidian</div>
        </div>

        {nav.map(([id, icon, label]) => (
          <button
            key={id}
            className={`nav-btn ${tab === id ? 'active' : ''}`}
            onClick={() => {setClipFilter(null); setTab(id)}}
          >
            <span style={{ opacity: 0.85, width: 16, textAlign: 'center' }}>{icon}</span>
            <span>{label}</span>
          </button>
        ))}

        {hw && (
          <div className="sidebar-footer">
            <div className="hw-pill">
              <div style={{ color: 'var(--platinum)', fontWeight: 600 }}>{hw.gpu.name}</div>
              <div className="mono">
                VRAM: {hw.gpu.vram_free_mb}/{hw.gpu.vram_total_mb} MB
                {hw.gpu.temperature_c ? ` · ${hw.gpu.temperature_c}°C` : ''}
              </div>
              <div className="mono">RAM: {hw.ram_available_gb} / {hw.ram_total_gb} GB</div>
              <div>
                <span className={`badge ${hw.gpu.nvenc_h264 ? 'ok' : ''}`}>
                  {hw.gpu.nvenc_h264 ? 'NVENC READY' : 'CPU MODE'}
                </span>
              </div>
            </div>
          </div>
        )}
      </aside>

      <main className="main-area">
        {tab === 'home' && (
          <ImportQueue
            onSelectProject={(id) => {
              setProjectId(id)
              setTab('streams')
            }}
          />
        )}
        {(tab === 'projects' || tab === 'archive') && <Projects key={tab} archive={tab==='archive'}
          open={id=>{setProjectId(id);setTab('streams')}} watch={watch} queue={()=>setTab('home')}/>}
        {tab === 'agent' && <AiAgentPanel projectId={projectId} />}
        {tab === 'streams' && (
          <AnalyzerMoments
            projectId={projectId}
            onSelectProject={setProjectId}
            onOpenInStudio={(m) => {
              setStudioClip(null)
              setStudioMoment(m)
              setTab('editor')
            }}
          />
        )}
        {tab === 'clips' && (
          <ClipsLibrary filter={clipFilter} clearFilter={()=>setClipFilter(null)}
            onOpenClipInEditor={(c) => {
              setProjectId(c.project_id)
              setStudioMoment(null)
              setStudioClip(c)
              setTab('editor')
            }}
          />
        )}
        {tab === 'editor' && (
          <MultiTrackStudio projectId={projectId} initialMoment={studioMoment} initialClip={studioClip} />
        )}
        {tab === 'branding' && <BrandingStudio />}
        {tab === 'templates' && <TemplatesManager />}
        {tab === 'autopilot' && <MonitorTelegram />}
        {tab === 'settings' && <SettingsHardware />}
      </main>
    </div>
  )
}

export default App
