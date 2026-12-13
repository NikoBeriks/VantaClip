import { useEffect, useState } from 'react'
import { api } from '../api'
import { HardwareStatus } from '../types'
import { NativeSettings } from './NativeSettings'

export function SettingsHardware() {
  const [hw, setHw] = useState<HardwareStatus | null>(null)
  const [settings, setSettings] = useState<any>({})
  const [providers, setProviders] = useState<Record<string, any>>({})
  const [models, setModels] = useState<string[]>([])
  const [configured, setConfigured] = useState<Record<string, boolean>>({})
  const [geminiUnbilledConfirmed, setGeminiUnbilledConfirmed] = useState(false)
  const [secretsInput, setSecretsInput] = useState<Record<string, string>>({})
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null)
  const [msg, setMsg] = useState('')
  const [testing, setTesting] = useState(false)
  const [diag, setDiag] = useState<any>(null)
  const [storage, setStorage] = useState<any>(null)
  const [quota, setQuota] = useState<any>(null)
  const [motion,setMotion] = useState(localStorage.getItem('motion') || 'system')

  const loadDiagnostics = () => {
    api.diagnostics().then(setDiag).catch(() => {})
    api.storageStats().then(setStorage).catch(() => {})
    api.aiQuota().then(setQuota).catch(() => {})
  }

  useEffect(() => {
    loadDiagnostics()
  }, [])

  const load = async () => {
    const [h, s] = await Promise.all([api.hardware(), api.settings()])
    setHw(h)
    setSettings(s.settings || {})
    setProviders(s.providers || {})
    setConfigured(s.secrets_configured || {})
    setGeminiUnbilledConfirmed(Boolean(s.gemini_unbilled_confirmed))
  }

  useEffect(() => {
    load()
  }, [])

  const onProviderChange = (prov: string) => {
    const def = providers[prov]
    setSettings({
      ...settings,
      ai_provider: prov,
      ai_model: def?.default_model || settings.ai_model,
      ai_base_url: def?.base_url || settings.ai_base_url,
    })
    setTestResult(null)
  }

  const saveAll = async () => {
    await api.saveSettings(settings)
    const nonEmpty: Record<string, string> = {}
    Object.entries(secretsInput).forEach(([k, v]) => {
      if (v.trim()) nonEmpty[k] = v.trim()
    })
    if (Object.keys(nonEmpty).length) {
      const r = await api.saveSecrets(nonEmpty)
      setConfigured(r.secrets_configured || {})
      if (typeof r.gemini_unbilled_confirmed === 'boolean') {
        setGeminiUnbilledConfirmed(r.gemini_unbilled_confirmed)
      }
      setSecretsInput({})
    }
    setMsg('Настройки и ключи (Windows DPAPI) сохранены')
  }

  const testConnection = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      await saveAll()
      const r = await api.testProvider({
        mode: settings.ai_mode,
        provider: settings.ai_provider,
        model: settings.ai_model,
        base_url: settings.ai_base_url,
      })
      setTestResult({ ok: Boolean(r.ok), message: r.message })
      if (r.models?.length) setModels(r.models)
    } catch (e: any) {
      setTestResult({ ok: false, message: e?.message || 'Ошибка проверки' })
    } finally {
      setTesting(false)
    }
  }

  return (
    <div className="grid-2">
      <div className="card">
        <h3>Скорость и качество</h3>
        <details><summary>Сведения о компьютере</summary>
        {hw && (
          <div className="sub-card mono" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div>ОС: {hw.os} ({hw.cpu_cores_physical}P / {hw.cpu_cores_logical}L CPU)</div>
            <div>RAM: {hw.ram_available_gb} GB свободно из {hw.ram_total_gb} GB ({hw.ram_used_percent}%)</div>
            <div>GPU: {hw.gpu.name} (Driver {hw.gpu.driver_version})</div>
            <div>
              VRAM: {hw.gpu.vram_free_mb} MB свободно из {hw.gpu.vram_total_mb} MB
              {hw.gpu.temperature_c ? ` · Temp: ${hw.gpu.temperature_c}°C · Load: ${hw.gpu.utilization_pct}%` : ''}
            </div>
            <div>CUDA: {hw.gpu.cuda_devices} | NVENC H.264: {String(hw.gpu.nvenc_h264)} | HEVC: {String(hw.gpu.nvenc_hevc)}</div>
          </div>
        )}
        </details>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 14 }}>
          <label>
            Нагрузка
            <select value={settings.performance_mode || 'balanced'} onChange={e=>setSettings({...settings,performance_mode:e.target.value})}>
              <option value="max">Максимальная производительность</option><option value="balanced">Сбалансированный</option>
              <option value="background">Фоновая обработка</option><option value="eco">Экономия ресурсов</option>
            </select>
          </label>
          <label><input type="checkbox" checked={settings.auto_twitch_banner !== false} onChange={(e) => setSettings({ ...settings, auto_twitch_banner: e.target.checked })} /> Добавлять Twitch-баннер в новые нарезки</label>
          <details><summary>Память, распознавание речи и кодирование</summary>
          <div style={{display:'grid',gap:12,paddingTop:12}}>
          <label>Кэш сегментов, МиБ
            <input type="number" min={128} max={4096} value={settings.stream_cache_mb ?? 768}
              onChange={e=>setSettings({...settings,stream_cache_mb:Number(e.target.value)})}/>
          </label>
          <label><input type="checkbox" checked={!!settings.gpu_decode} onChange={e=>setSettings({...settings,gpu_decode:e.target.checked})}/> NVDEC и CUDA для анализа кадров (эксперимент)</label>
          <label><input type="checkbox" checked={settings.whisper_cpu_fallback!==false} onChange={e=>setSettings({...settings,whisper_cpu_fallback:e.target.checked})}/> Разрешить Whisper перейти на CPU</label>
          <label>Анимации
            <select value={motion} onChange={e=>{setMotion(e.target.value);document.documentElement.dataset.motion=e.target.value;localStorage.setItem('motion',e.target.value)}}>
              <option value="system">Как в Windows</option><option value="less">Уменьшить</option><option value="off">Отключить</option>
            </select>
          </label>
          <label>
            Модель Whisper (русская речь)
            <select style={{ width: '100%', marginTop: 4 }} value={settings.whisper_model || 'medium'} onChange={(e) => setSettings({ ...settings, whisper_model: e.target.value })}>
              <option value="medium">medium (оптимально для 6 GB VRAM)</option>
              <option value="large-v3-turbo">large-v3-turbo (максимальное качество)</option>
              <option value="small">small (максимальная скорость)</option>
              <option value="auto">auto</option>
            </select>
          </label>
          <label><input type="checkbox" checked={Boolean(settings.use_cuda)} onChange={(e) => setSettings({ ...settings, use_cuda: e.target.checked })} /> CUDA ускорение (последовательная выгрузка VRAM)</label>
          <label><input type="checkbox" checked={Boolean(settings.use_nvenc)} onChange={(e) => setSettings({ ...settings, use_nvenc: e.target.checked })} /> Аппаратный рендер NVENC (H.264)</label>
          </div></details>
        </div>
      </div>

      <div className="card">
        <h3>Провайдер ИИ, модели и API-ключи (DPAPI)</h3>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div className="grid-2">
            <label>
              Режим ИИ:
              <select style={{ width: '100%', marginTop: 4 }} value={settings.ai_mode || 'hybrid'} onChange={(e) => setSettings({ ...settings, ai_mode: e.target.value })}>
                <option value="local">Локальный (без облака)</option>
                <option value="hybrid">Гибридный (Whisper GPU + LLM)</option>
                <option value="cloud">Облачный API</option>
              </select>
            </label>
            <label>
              Провайдер:
              <select style={{ width: '100%', marginTop: 4 }} value={settings.ai_provider || 'gemini'} onChange={(e) => onProviderChange(e.target.value)}>
                <option value="ollama">Ollama (Локальный)</option>
                <option value="lmstudio">LM Studio (Локальный)</option>
                <option value="gemini">Google Gemini API</option>
                <option value="openai">OpenAI API</option>
                <option value="anthropic">Anthropic Claude API</option>
                <option value="openrouter">OpenRouter API</option>
                <option value="custom">Custom OpenAI-compatible</option>
              </select>
            </label>
          </div>

          <label>
            Модель:
            <input
              list="vanta-models"
              style={{ width: '100%', marginTop: 4 }}
              value={settings.ai_model || ''}
              onChange={(e) => setSettings({ ...settings, ai_model: e.target.value })}
            />
            <datalist id="vanta-models">
              {models.map((m) => <option key={m} value={m} />)}
            </datalist>
          </label>

          <label>
            Base URL:
            <input style={{ width: '100%', marginTop: 4 }} value={settings.ai_base_url || ''} onChange={(e) => setSettings({ ...settings, ai_base_url: e.target.value })} />
          </label>

          <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
            <button className="secondary" disabled={testing} onClick={testConnection}>
              {testing ? 'Проверка...' : 'Проверить подключение API'}
            </button>
            <button
              className="secondary"
              disabled={testing}
              onClick={async () => {
                setTesting(true)
                try {
                  await saveAll()
                  const r = await api.selectBestFreeModel({ provider: settings.ai_provider })
                  if (r.models?.length) setModels(r.models)
                  if (r.recommended_model) {
                    setSettings({ ...settings, ai_model: r.recommended_model })
                    setTestResult({ ok: true, message: `Рекомендуемая бесплатная модель: ${r.recommended_model}` })
                  } else {
                    setTestResult({ ok: false, message: r.error || 'Бесплатные модели не найдены' })
                  }
                } catch (e: any) {
                  setTestResult({ ok: false, message: e?.message || 'Ошибка подбора модели' })
                } finally {
                  setTesting(false)
                }
              }}
            >
              Подобрать бесплатную модель
            </button>
            {testResult && (
              <span className={`badge ${testResult.ok ? 'ok' : 'err'}`}>{testResult.message}</span>
            )}
          </div>
          {quota && (
            <div className="sub-card mono" style={{ fontSize: 12 }}>
              Бесплатный кэш ИИ: <strong>{quota.cache_entries || 0}</strong> ответов ·{' '}
              {Object.keys(quota.providers || {}).length
                ? Object.entries(quota.providers).map(([p, info]: [string, any]) => (
                    <span key={p} style={{ marginRight: 10 }}>
                      {p}: {info.requests_today} запр./день{info.is_exhausted ? ' (квота исчерпана)' : ''}
                    </span>
                  ))
                : 'облачных запросов сегодня: 0 (бюджет платных API: $0)'}
            </div>
          )}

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
                placeholder="Введите ключ (шифруется локально)..."
                value={secretsInput[k] || ''}
                onChange={(e) => setSecretsInput({ ...secretsInput, [k]: e.target.value })}
              />
            </label>
          ))}

          <div className="sub-card" style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
              <strong>Подтверждение бесплатного проекта Gemini</strong>
              {geminiUnbilledConfirmed ? (
                <span className="badge ok">Подтверждено пользователем для текущего ключа</span>
              ) : (
                <span className="badge">Не подтверждено</span>
              )}
            </div>
            <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 12, cursor: configured.gemini_api_key ? 'pointer' : 'not-allowed' }}>
              <input
                type="checkbox"
                checked={geminiUnbilledConfirmed}
                disabled={!configured.gemini_api_key}
                onChange={async (e) => {
                  const next = e.target.checked
                  try {
                    const r = await api.confirmGeminiUnbilled(next)
                    setGeminiUnbilledConfirmed(Boolean(r.gemini_unbilled_confirmed))
                    setMsg(r.gemini_unbilled_confirmed
                      ? 'Подтверждение бесплатного проекта Gemini сохранено в DPAPI для текущего ключа.'
                      : 'Подтверждение бесплатного проекта Gemini снято.')
                  } catch (err: any) {
                    setMsg(err?.message || 'Не удалось обновить подтверждение Gemini')
                  }
                }}
              />
              <span>
                Я подтверждаю, что в моём проекте Google AI Studio / Google Cloud для сохранённого ключа отключена оплата (Free Tier).
                VANTA Clips не проверяет статус биллинга Google автоматически — это явное подтверждение владельца ключа.
                При смене ключа подтверждение сбрасывается автоматически.
              </span>
            </label>
            {!configured.gemini_api_key && (
              <span style={{ color: 'var(--muted)' }}>
                Сначала введите и сохраните Gemini API Key выше, затем отметьте подтверждение.
              </span>
            )}
          </div>

          <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
            <input
              type="checkbox"
              checked disabled
            />
            Режим Free Only (только локальные модели + опциональный Gemini Free API, без платных трат)
          </label>

          <button className="primary" onClick={()=>saveAll().catch(e=>setMsg(e.message))}>Сохранить настройки</button>
          {msg && <span style={{ color: 'var(--ok)' }}>{msg}</span>}
        </div>
      </div>

      {/* Diagnostics & Safe Cache Cleanup */}
      <NativeSettings />
      <div className="card" style={{ marginTop: 16 }}>
        <h3>Диагностика зависимостей и управление кэшем</h3>
        {diag?.checks && (
          <div className="row" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
            <span className={`badge ${diag.checks.ffmpeg ? 'ok' : ''}`}>FFmpeg: {diag.checks.ffmpeg ? 'OK' : 'Нет'}</span>
            <span className={`badge ${diag.checks.ffprobe ? 'ok' : ''}`}>FFprobe: {diag.checks.ffprobe ? 'OK' : 'Нет'}</span>
            <span className={`badge ${diag.checks.yt_dlp ? 'ok' : ''}`}>yt-dlp: {diag.checks.yt_dlp ? 'OK' : 'Нет'}</span>
            <span className={`badge ${diag.checks.cuda ? 'ok' : ''}`}>CUDA Whisper: {diag.checks.cuda ? 'OK' : 'CPU режим'}</span>
            <span className={`badge ${diag.checks.nvenc ? 'ok' : ''}`}>NVENC H.264: {diag.checks.nvenc ? 'OK' : 'Программный x264'}</span>
            <span className="badge">Свободно на диске: {diag.checks.disk_free_gb} ГБ</span>
          </div>
        )}
        {storage && (
          <div className="row" style={{ flexWrap: 'wrap', gap: 14, fontSize: 12, color: 'var(--muted)', marginBottom: 12 }}>
            <span>Проекты (исходники): <strong style={{ color: 'var(--platinum)' }}>{storage.projects_mb} МБ</strong></span>
            <span>Готовые клипы: <strong style={{ color: 'var(--platinum)' }}>{storage.exports_mb} МБ</strong></span>
            <span>Временные файлы/кэш: <strong style={{ color: 'var(--platinum)' }}>{(storage.temp_work_mb + storage.cache_mb).toFixed(1)} МБ</strong></span>
          </div>
        )}
        <div className="row">
          <span>Для очистки откройте «Проекты» и выберите «Действия».</span>
          <button className="secondary" onClick={loadDiagnostics}>Повторить диагностику</button>
        </div>
      </div>
    </div>
  )
}
