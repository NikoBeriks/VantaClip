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
    temperature_c?: number
    utilization_pct?: number
  }
}

export interface JobItem {
  author?:string
  project_title?:string
  processing_mode?:string
  updated_at:number
  candidates?:number
  metrics?: {elapsed:number; mode:string; current?:Record<string,number>; peaks:Record<string,number>; stages:Record<string,number>}
  checkpoint?: {notice?:string; clipmaster_result?:{status:string; clips:{status:string}[]}}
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

export interface EditPlan {
  composition_mode: string
  layout: string
  subtitle_preset: string
  subtitle_scale: number
  add_zoom: boolean
  transition: string
  sfx_style: string
  remove_silence: boolean
  normalize_audio: boolean
  plan_reason: string
}

export interface MomentItem {
  categories?: string[]
  confidence?: 'low' | 'medium' | 'high'
  director?: { reason: string }
  axes?: Record<string, number | null>
  axis_evidence?: Record<string, string[]>
  evidence?: { id: string; start: number; end: number; kind: string; text: string }[]
  beats?: Record<string, string>
  start: number
  end: number
  score: number
  game?: string
  title: string
  text: string
  reasons: string[]
  explanation?: string
  score_breakdown?: Record<string, number>
  edit_plan?: EditPlan
  visual?: {
    avg_brightness: number
    avg_motion: number
    face_detected: boolean
    face_corner?: string | null
  }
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

export interface OverlayLayer {
  id: string
  kind: 'text' | 'image'
  role: string
  text: string
  alt_texts?: string[]
  image_path?: string
  x: number
  y: number
  width: number
  font_family: string
  font_size: number
  color: string
  opacity: number
  stroke_color: string
  stroke_width: number
  shadow_enabled: boolean
  shadow_color: string
  shadow_blur: number
  glow_enabled: boolean
  glow_color: string
  bg_enabled: boolean
  bg_color: string
  bg_opacity: number
  bg_radius: number
  letter_spacing: number
  align: 'left' | 'center' | 'right'
  rotation: number
  z_index: number
  animation: string
  timing_mode: string
  start_sec: number
  duration_sec: number
  fade_out_sec: number
  period_sec: number
  visible: boolean
}

export interface StreamerProfile {
  twitch_nick: string
  twitch_url: string
  tiktok_nick: string
  youtube_channel: string
  telegram_channel: string
  logo_path: string
  primary_color: string
  accent_color: string
  preferred_font: string
  subtitle_preset: string
  edit_style: string
  preferred_overlay_position: string
  target_clip_min_sec: number
  target_clip_max_sec: number
  export_format: '9:16' | '16:9' | '1:1'
  safe_zone_platform: 'tiktok' | 'shorts' | 'reels' | 'none'
  default_template_id: string
  auto_apply_profile: boolean
  auto_clip_count: boolean
  normalize_audio: boolean
  denoise_audio: boolean
}

export interface UserTemplate {
  id: string
  name: string
  description: string
  builtin?: boolean
  aspect: '9:16' | '16:9' | '1:1'
  layout: 'split' | 'face_track' | 'blur' | 'full'
  subtitle_preset: string
  subtitle_scale: number
  transition: string
  sfx_style: string
  add_zoom: boolean
  remove_silence: boolean
  normalize_audio: boolean
  denoise_audio: boolean
  composition_mode: string
  safe_zone_platform: 'tiktok' | 'shorts' | 'reels' | 'none'
  overlays: OverlayLayer[]
  updated_at?: number
}

export interface ClipItem {
  id: string
  project_id: string
  project_title?: string
  title: string
  description: string
  start_time: number
  end_time: number
  score: number
  reasons: string[]
  aspect: '9:16' | '16:9' | '1:1'
  layout: 'split' | 'face_track' | 'blur' | 'full'
  timeline?: Record<string, any>
  export_path?: string | null
  thumbnail_path?: string | null
  created_at?: number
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

export interface AgentMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  trace?: any[]
  created_at?: number
}
