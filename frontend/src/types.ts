export interface HardwareStatus {
  os: string
  cpu_cores_physical: number
  cpu_cores_logical: number
  ram_total_gb: number
  ram_available_gb: number
  ram_used_percent: number
  gpu: {
    available: boolean
    name: string
    vram_total_mb: number
    vram_free_mb: number
    driver_version: string
    cuda_devices: number
    nvenc_h264: boolean
    nvenc_hevc: boolean
  }
}

export interface JobItem {
  id: string
  project_id: string | null
  kind: string
  source: string
  status: string
  stage: string
  progress: number
  message: string
  error?: string | null
}

export interface MomentItem {
  start: number
  end: number
  score: number
  game?: string
  title: string
  text: string
  reasons: string[]
}

export interface ProjectItem {
  id: string
  title: string
  source_url: string
  platform: string
  video_path?: string
  duration: number
  game_hint: string
  moments: MomentItem[]
}

export interface ClipItem {
  id: string
  project_id: string
  title: string
  description: string
  start_time: number
  end_time: number
  score: number
  reasons: string[]
  aspect: '9:16' | '16:9' | '1:1'
  layout: 'split' | 'face_track' | 'blur' | 'full'
  export_path?: string | null
  thumbnail_path?: string | null
}

export interface MonitorItem {
  id: string
  platform: string
  channel: string
  enabled: number
  auto_process: number
  last_stream_id?: string | null
  status: string
}
