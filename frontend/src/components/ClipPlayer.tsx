import { useEffect, useRef, useState } from 'react'
import { api, clipUrl } from '../api'

export function ClipPlayer({ id }: { id: string }) {
  const ref = useRef<HTMLVideoElement>(null)
  const frames = useRef<number[] | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)
  const [stepping, setStepping] = useState(false)
  useEffect(() => {
    const video = ref.current!
    const controller = new AbortController()
    frames.current = null
    setReady(false)
    setError('')
    setNotice('')
    video.src = clipUrl(id) + '/video'
    video.load()
    api.mediaInfo(id, controller.signal).then(info => {
      const codecs = info.vcodec + ' / ' + (info.acodec || 'без аудио')
      setNotice(codecs + ' · ' + info.fps + ' fps' +
        (info.vcodec !== 'h264' || info.acodec !== 'aac' ? ' · Совместимость с WebView2 зависит от кодеков Windows.' : ''))
    }).catch(e => { if (!controller.signal.aborted) setNotice(e.message) })
    const timer = setTimeout(() => {
      if (!video.readyState) setError('Метаданные не загружены. Проверьте доступ к файлу.')
    }, 12000)
    return () => {
      clearTimeout(timer)
      controller.abort()
      video.pause()
      video.removeAttribute('src')
      video.load()
    }
  }, [id])
  const step = async (delta: number) => {
    const video = ref.current!
    video.pause()
    setStepping(true)
    try {
      const times = frames.current ??= await api.frameTimes(id)
      if (!times.length) throw Error('Нет меток кадров')
      const current = video.currentTime + 0.0005
      const next = times.findIndex(t => t > current)
      const idx = (next < 0 ? times.length : next) - 1
      if (ref.current === video) video.currentTime = times[Math.max(0, Math.min(times.length - 1, idx + delta))]
    } catch (e: any) { setError(e.message) }
    finally { setStepping(false) }
  }
  return <div className="viewer">
    <video ref={ref} controls playsInline preload="metadata"
      onLoadedMetadata={() => {setReady(true); setError('')}}
      onError={e => {
        if (!e.currentTarget.hasAttribute('src')) return
        setError(e.currentTarget.error?.code === 3 ? 'Ошибка декодирования. Проверьте кодеки H.264 и AAC в Windows.'
          : 'Видео недоступно. Проверьте файл, формат и сессию приложения.')
      }}/>
    <div className="row">
      <button disabled={!ready || stepping} onClick={() => step(-1)} aria-label="Предыдущий кадр">−1 кадр</button>
      <button disabled={!ready || stepping} onClick={() => step(1)} aria-label="Следующий кадр">+1 кадр</button>
      <select aria-label="Скорость воспроизведения" defaultValue="1" onChange={e => ref.current!.playbackRate = Number(e.target.value)}>
        {[0.25, 0.5, 0.75, 1, 1.25, 1.5, 2].map(n => <option value={n} key={n}>{n}×</option>)}
      </select>
      <button onClick={() => ref.current?.requestFullscreen().catch(() => setError('Полный экран недоступен'))}>На весь экран</button>
    </div>
    <small>{notice}</small>
    {error && <div role="alert">{error} <button onClick={() => ref.current?.load()}>Повторить</button></div>}
  </div>
}
