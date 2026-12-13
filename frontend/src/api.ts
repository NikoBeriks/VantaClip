async function req<T>(url: string, opts?: RequestInit): Promise<T> {
  const isFormData = opts?.body instanceof FormData
  const res = await fetch(url, {
    headers: isFormData ? undefined : { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const txt = await res.text()
    let message = txt
    try {
      const detail = JSON.parse(txt).detail
      message = typeof detail === 'string' ? detail : detail?.hint || detail?.code || txt
    } catch { /* plain text */ }
    throw new Error(message || (res.status === 403 ? 'Сессия истекла. Откройте приложение заново.' : 'HTTP ' + res.status))
  }
  return res.json() as Promise<T>
}

export const api = {
  library: () => req<any>('/api/native/library'),
  legacyScan: () => req<any>('/api/native/library/legacy'),
  legacyImport: () => req<any>('/api/native/library/legacy/import', { method: 'POST' }),
  lifecycle: (op:'plan'|'apply', ids:string[], action:string, token?:string) =>
    req<any>('/api/native/library/' + op, {method:'POST', body:JSON.stringify({ids,action,token})}),
  changeProject: (id:string, op:'rename'|'restore', title?:string) =>
    req<any>('/api/native/library/' + encodeURIComponent(id) + '/' + op, {method:'POST',body:JSON.stringify({title})}),
  pickSource: () => req<{path:string}>('/api/native/media/pick', {method:'POST'}),
  mediaInfo: (id:string, signal:AbortSignal) => req<{vcodec:string,acodec:string,fps:number}>(
    clipUrl(id) + '/info/detail', {signal}),
  frameTimes: (id:string) => req<number[]>(clipUrl(id) + '/info/frames'),
  fileAction: (id:string, action:'open'|'export'|'reveal') =>
    req<{ok:boolean}>(clipUrl(id) + '/' + action, {method:'POST'}),
  hardware: () => req<any>('/api/hardware'),
  diagnostics: () => req<any>('/api/diagnostics'),
  storageStats: () => req<any>('/api/storage/stats'),
  storageCleanup: () => req<any>('/api/storage/cleanup', { method: 'POST' }),
  settings: () => req<any>('/api/settings'),
  presets: () => req<any>('/api/presets'),
  saveSettings: (patch: Record<string, unknown>) =>
    req<any>('/api/settings', { method: 'POST', body: JSON.stringify(patch) }),
  saveSecrets: (secrets: Record<string, string>) =>
    req<any>('/api/secrets', { method: 'POST', body: JSON.stringify({ secrets }) }),
  confirmGeminiUnbilled: (confirmed: boolean) =>
    req<any>('/api/secrets/gemini-unbilled', { method: 'POST', body: JSON.stringify({ confirmed }) }),
  testProvider: (body: Record<string, unknown>) =>
    req<any>('/api/providers/test', { method: 'POST', body: JSON.stringify(body) }),
  listProviderModels: (body: Record<string, unknown>) =>
    req<any>('/api/providers/models', { method: 'POST', body: JSON.stringify(body) }),
  aiQuota: () => req<any>('/api/ai/quota'),
  selectBestFreeModel: (body: Record<string, unknown>) =>
    req<any>('/api/ai/select-best-free', { method: 'POST', body: JSON.stringify(body) }),

  // Streamer Profile, Branding & Custom Templates
  profile: () => req<any>('/api/profile'),
  saveProfile: (patch: Record<string, unknown>) =>
    req<any>('/api/profile', { method: 'POST', body: JSON.stringify(patch) }),
  brandingMeta: () => req<any>('/api/branding/meta'),
  smartCompose: (body: Record<string, unknown>) =>
    req<any>('/api/branding/smart-compose', { method: 'POST', body: JSON.stringify(body) }),
  safeZoneCheck: (body: Record<string, unknown>) =>
    req<any>('/api/branding/safe-zone-check', { method: 'POST', body: JSON.stringify(body) }),
  templates: () => req<any>('/api/templates'),
  saveTemplate: (tpl: Record<string, unknown>) =>
    req<any>('/api/templates', { method: 'POST', body: JSON.stringify(tpl) }),
  duplicateTemplate: (id: string) =>
    req<any>(`/api/templates/${id}/duplicate`, { method: 'POST' }),
  deleteTemplate: (id: string) =>
    req<any>(`/api/templates/${id}`, { method: 'DELETE' }),
  uploadAsset: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<any>('/api/assets/upload', { method: 'POST', body: fd })
  },

  // Jobs & Projects
  importSources: (body: {
    sources: string[]
    game_hint: string
    auto_render: boolean
    start_sec?: number | null
    end_sec?: number | null
  }) => req<any>('/api/jobs/import', { method: 'POST', body: JSON.stringify(body) }),
  jobs: () => req<any>('/api/jobs?compact=true'),
  resumeJob: (id: string) => req<any>(`/api/jobs/${id}/resume`, { method: 'POST' }),
  pauseJob: (id: string) => req<any>(`/api/jobs/${id}/pause`, { method: 'POST' }),
  cancelJob: (id: string) => req<any>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
  projects: () => req<any>('/api/projects'),
  projectDetail: (id: string) => req<any>(`/api/projects/${id}`),
  searchProject: (id: string, query: string) =>
    req<any>(`/api/projects/${id}/search`, { method: 'POST', body: JSON.stringify({ query }) }),
  analyzeProject: (id: string, body?: { auto_count?: boolean; top_k?: number }) =>
    req<any>(`/api/projects/${id}/analyze`, { method: 'POST', body: JSON.stringify(body || { auto_count: true, top_k: 12 }) }),
  batchRender: (id: string, body: Record<string, unknown>) =>
    req<any>(`/api/projects/${id}/batch-render`, { method: 'POST', body: JSON.stringify(body) }),

  // Clips & Moment Intelligence Feedback
  allClips: () => req<any>('/api/clips?compact=true'),
  deleteClip: (id: string) => req<any>(`/api/clips/${id}`, { method: 'DELETE' }),
  rateClip: (id: string, rating: 1 | -1, project_id?: string | null, features?: Record<string, number>) =>
    req<any>(`/api/clips/${id}/feedback`, {
      method: 'POST',
      body: JSON.stringify({ rating, project_id: project_id || null, features: features || null }),
    }),
  preferences: () => req<any>('/api/intelligence/preferences'),
  resetPreferences: () => req<any>('/api/intelligence/preferences/reset', { method: 'POST' }),
  rateMoment: (id: string, value: Record<string, unknown>) =>
    req<any>('/api/clips/' + encodeURIComponent(id) + '/feedback', { method: 'POST', body: JSON.stringify(value) }),
  intelligenceStatus: () => req<any>('/api/intelligence/status'),
  saveClip: (body: Record<string, unknown>) =>
    req<any>('/api/clips', { method: 'POST', body: JSON.stringify(body) }),
  renderClip: (id: string, body: Record<string, unknown>) =>
    req<any>(`/api/clips/${id}/render`, { method: 'POST', body: JSON.stringify(body) }),
  clipQc: (id: string) => req<any>(`/api/clips/${id}/qc`),
  sendTelegram: (id: string) =>
    req<any>(`/api/clips/${id}/telegram`, { method: 'POST' }),

  // AI Agent
  runAgent: (goal: string, project_id: string | null) =>
    req<any>('/api/agent/run', { method: 'POST', body: JSON.stringify({ goal, project_id }) }),
  agentHistory: (project_id: string | null) =>
    req<any>(`/api/agent/history${project_id ? `?project_id=${encodeURIComponent(project_id)}` : ''}`),
  clearAgentHistory: (project_id: string | null) =>
    req<any>(`/api/agent/history${project_id ? `?project_id=${encodeURIComponent(project_id)}` : ''}`, { method: 'DELETE' }),

  // VANTA 1.1 Unified Visual Studio (Layouts, Smart Captions, Social Banners, Motion Studio, AI Director 2.0)
  studioCatalog: () => req<any>('/api/studio/catalog'),
  saveStudioLayout: (payload: Record<string, unknown>) =>
    req<any>('/api/studio/layouts', { method: 'POST', body: JSON.stringify(payload) }),
  deleteStudioLayout: (id: string) =>
    req<any>(`/api/studio/layouts/${id}`, { method: 'DELETE' }),
  studioDirectorPlan: (payload: Record<string, unknown>) =>
    req<any>('/api/studio/director/plan', { method: 'POST', body: JSON.stringify(payload) }),
  uploadSticker: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return req<any>('/api/studio/stickers/upload', { method: 'POST', body: fd })
  },

  // VANTA ClipMaster 1.3 (Multimodal AI Director + Visual QC + Bounded Self-Correction)
  clipmasterRead: (body: Record<string, unknown> = {}) =>
    req<any>('/api/native/clipmaster/read', { method: 'POST', body: JSON.stringify(body) }),
  clipmasterAuto: (body: {
    author_login?: string
    project_id?: string | null
    source_url?: string | null
    mode?: "smart" | "full"
    aspect?: '9:16' | '16:9' | '1:1'
    max_clips?: number
    consent_cloud_text?: boolean
    consent_cloud_media?: boolean
    include_audio?: boolean
    categories?: string[]
    enable_captions?: boolean
    enable_sfx?: boolean
    enable_brand?: boolean
    enable_motion?: boolean
    enable_dynamic_framing?: boolean
    auto_render?: boolean
  }) => req<any>('/api/native/clipmaster/auto', { method: 'POST', body: JSON.stringify(body) }),

  // Autopilot & Monitors
  autopilotStatus: () => req<any>('/api/autopilot/status'),
  pauseAutopilot: () => req<any>('/api/autopilot/pause', { method: 'POST' }),
  resumeAutopilot: () => req<any>('/api/autopilot/resume', { method: 'POST' }),
  monitors: () => req<any>('/api/monitors'),
  addMonitor: (platform: string, channel: string, auto_process = true) =>
    req<any>('/api/monitors', { method: 'POST', body: JSON.stringify({ platform, channel, auto_process }) }),
  deleteMonitor: (id: string) => req<any>(`/api/monitors/${id}`, { method: 'DELETE' }),
  checkMonitors: () => req<any>('/api/monitors/check', { method: 'POST' }),
}

export const clipUrl = (id: string) => '/api/native/media/' + encodeURIComponent(id)

export const projectSourceUrl = (id: string) => '/api/native/project/' + encodeURIComponent(id) + '/source'

export function mediaUrl(path?: string | null): string {
  if (!path) return ''
  return `/api/media/file?path=${encodeURIComponent(path)}`
}
