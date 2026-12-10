import { useEffect, useState } from 'react'
import { api } from '../api'
import { HardwareStatus } from '../types'

export function SettingsHardware() {
  const [hw, setHw] = useState<HardwareStatus | null>(null)
  const [settings, setSettings] = useState<any>({})
  const [configured, setConfigured] = useState<Record<string, boolean>>({})
  const [secretsInput, setSecretsInput] = useState<Record<string, string>>({})
  const [msg, setMsg] = useState('')

  const load = async () => {
    const [h, s] = await Promise.all([api.hardware(), api.settings()])
    setHw(h)
    setSettings(s.settings || {})
    setConfigured(s.secrets_configured || {})
  }

  useEffect(() => {
    load()
  }, [])

  const saveAll = async () => {
    await api.saveSettings(settings)
    const nonEmpty: Record<string, string> = {}
    Object.entries(secretsInput).forEach(([k, v]) => {
      if (v.trim()) nonEmpty[k] = v.trim()
    })
    if (Object.keys(nonEmpty).length) {
      const r = await api.saveSecrets(nonEmpty)
      setConfigured(r.secrets_configured || {})
      setSecretsInput({})
    }
    setMsg('Настройки и ключи (DPAPI) сохранены')
  }

  return (
    <div className="grid-2">
      <div className="card">
        <h3>Аппаратная оптимизация и телеметрия</h3>
        {hw && (
          <div className="mono" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div>ОС: {hw.os} ({hw.cpu_cores_physical}P / {hw.cpu_cores_logical}L CPU)</div>
            <div>RAM: {hw.ram_available_gb} GB свободно из {hw.ram_total_gb} GB ({hw.ram_used_percent}%)</div>
            <div>GPU: {hw.gpu.name} (Driver {hw.gpu.driver_version})</div>
            <div>VRAM: {hw.gpu.vram_free_mb} MB свободно из {hw.gpu.vram_total_mb} MB</div>
            <div>CUDA Devices: {hw.gpu.cuda_devices} | NVENC H.264: {String(hw.gpu.nvenc_h264)} | HEVC: {String(hw.gpu.nvenc_hevc)}</div>
          </div>
        )}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 14 }}>
          <label>
            Модель Whisper (RU):
            <select style={{ width: '100%', marginTop: 4 }} value={settings.whisper_model || 'medium'} onChange={(e) => setSettings({ ...settings, whisper_model: e.target.value })}>
              <option value="medium">medium (оптимально для 6 GB VRAM)</option>
              <option value="large-v3-turbo">large-v3-turbo</option>
              <option value="small">small (быстро / CPU)</option>
              <option value="auto">auto</option>
            </select>
          </label>
          <label><input type="checkbox" checked={Boolean(settings.use_cuda)} onChange={(e) => setSettings({ ...settings, use_cuda: e.target.checked })} /> Использовать CUDA (последовательная загрузка)</label>
          <label><input type="checkbox" checked={Boolean(settings.use_nvenc)} onChange={(e) => setSettings({ ...settings, use_nvenc: e.target.checked })} /> Аппаратное кодирование NVENC</label>
        </div>
      </div>

      <div className="card">
        <h3>Провайдеры ИИ и ключи (Windows DPAPI)</h3>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <label>
            Режим работы ИИ:
            <select style={{ width: '100%', marginTop: 4 }} value={settings.ai_mode || 'hybrid'} onChange={(e) => setSettings({ ...settings, ai_mode: e.target.value })}>
              <option value="local">Локальный (без платных API)</option>
              <option value="hybrid">Гибридный (локальный Whisper + опциональный LLM)</option>
              <option value="cloud">Облачный</option>
            </select>
          </label>
          <label>
            Провайдер LLM:
            <select style={{ width: '100%', marginTop: 4 }} value={settings.ai_provider || 'ollama'} onChange={(e) => setSettings({ ...settings, ai_provider: e.target.value })}>
              <option value="ollama">Ollama (Local)</option>
              <option value="lmstudio">LM Studio (Local)</option>
              <option value="gemini">Google AI Studio / Gemini</option>
              <option value="openai">OpenAI</option>
              <option value="anthropic">Anthropic</option>
              <option value="openrouter">OpenRouter</option>
              <option value="custom">Custom OpenAI-compatible API</option>
            </select>
          </label>
          <label>
            Модель LLM:
            <input style={{ width: '100%', marginTop: 4 }} value={settings.ai_model || ''} onChange={(e) => setSettings({ ...settings, ai_model: e.target.value })} />
          </label>
          <label>
            Base URL:
            <input style={{ width: '100%', marginTop: 4 }} value={settings.ai_base_url || ''} onChange={(e) => setSettings({ ...settings, ai_base_url: e.target.value })} />
          </label>

          <hr style={{ borderColor: 'var(--border)', width: '100%' }} />
          {[
            ['gemini_api_key', 'Gemini API Key'],
            ['openai_api_key', 'OpenAI API Key'],
            ['anthropic_api_key', 'Anthropic API Key'],
            ['openrouter_api_key', 'OpenRouter API Key'],
            ['custom_api_key', 'Custom API Key'],
            ['telegram_bot_token', 'Telegram Bot Token'],
          ].map(([k, label]) => (
            <label key={k}>
              {label} {configured[k] ? <span className="badge ok">Сохранён (DPAPI)</span> : <span className="badge">Не задан</span>}
              <input
                type="password"
                style={{ width: '100%', marginTop: 4 }}
                placeholder="Введите новый ключ для обновления..."
                value={secretsInput[k] || ''}
                onChange={(e) => setSecretsInput({ ...secretsInput, [k]: e.target.value })}
              />
            </label>
          ))}

          <button className="primary" onClick={saveAll}>Сохранить настройки</button>
          {msg && <span style={{ color: 'var(--ok)' }}>{msg}</span>}
        </div>
      </div>
    </div>
  )
}
