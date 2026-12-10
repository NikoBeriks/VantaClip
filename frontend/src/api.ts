async function req<T>(url: string, opts?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const txt = await res.text()
    throw new Error(txt || `HTTP ${res.status}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  hardware: () => req<any>('/api/hardware'),
  settings: () => req<any>('/api/settings'),
  saveSettings: (patch: Record<string, unknown>) =>
    req<any>('/api/settings', { method: 'POST', body: JSON.stringify(patch) }),
  saveSecrets: (secrets: Record<string, string>) =>
    req<any>('/api/secrets', { method: 'POST', body: JSON.stringify({ secrets }) }),
  importSources: (body: {
    sources: string[]
    game_hint: string
    auto_render: boolean
    start_sec?: number | null
    end_sec?: number | null
  }) => req<any>('/api/jobs/import', { method: 'POST', body: JSON.stringify(body) }),
  jobs: () => req<any>('/api/jobs'),
  resumeJob: (id: string) => req<any>(`/api/jobs/${id}/resume`, { method: 'POST' }),
  projects: () => req<any>('/api/projects'),
  projectDetail: (id: string) => req<any>(`/api/projects/${id}`),
  searchProject: (id: string, query: string) =>
    req<any>(`/api/projects/${id}/search`, { method: 'POST', body: JSON.stringify({ query }) }),
  analyzeProject: (id: string) =>
    req<any>(`/api/projects/${id}/analyze`, { method: 'POST' }),
  saveClip: (body: Record<string, unknown>) =>
    req<any>('/api/clips', { method: 'POST', body: JSON.stringify(body) }),
  renderClip: (id: string, body: Record<string, unknown>) =>
    req<any>(`/api/clips/${id}/render`, { method: 'POST', body: JSON.stringify(body) }),
  sendTelegram: (id: string) =>
    req<any>(`/api/clips/${id}/telegram`, { method: 'POST' }),
  runAgent: (goal: string, project_id: string | null) =>
    req<any>('/api/agent/run', { method: 'POST', body: JSON.stringify({ goal, project_id }) }),
  monitors: () => req<any>('/api/monitors'),
  addMonitor: (platform: string, channel: string, auto_process = true) =>
    req<any>('/api/monitors', { method: 'POST', body: JSON.stringify({ platform, channel, auto_process }) }),
  deleteMonitor: (id: string) => req<any>(`/api/monitors/${id}`, { method: 'DELETE' }),
  checkMonitors: () => req<any>('/api/monitors/check', { method: 'POST' }),
}

export function mediaUrl(path?: string | null): string {
  if (!path) return ''
  return `/api/media/file?path=${encodeURIComponent(path)}`
}
