import { useEffect, useState } from 'react'
import { api } from '../api'
import { JobItem } from '../types'

interface Props {
  onSelectProject: (id:string)=>void
  watch: (id:string)=>void
}

const stages:Record<string,string> = {
  init:'В очереди', starting:'Запуск', connecting:'Подключение к Twitch', waiting:'Ожидание ресурсов',
  ingesting:'Получение видео', downloading:'Загрузка', segments:'Получение сегментов', audio:'Подготовка аудио',
  transcribing:'Распознавание речи', discovering:'Поиск кандидатов', analyzing:'Анализ', ranking:'Анализ ClipMaster',
  editing:'Монтаж', rendering:'Рендеринг', qc:'Проверка качества', done:'Готово'
}
const status:Record<string,string> = {
  queued:'В очереди', running:'Обработка', interrupted:'Прервано', paused:'На паузе',
  failed:'Ошибка', cancelled:'Отменено', completed:'Завершено',
}
const seconds = (n:number) => Math.floor(n/60)+' мин '+Math.floor(n%60)+' с'

export function ImportQueue({onSelectProject,watch}:Props) {
  const [source,setSource] = useState('')
  const [batch,setBatch] = useState('')
  const [smart,setSmart] = useState(true)
  const [classic,setClassic] = useState(false)
  const [game,setGame] = useState('auto')
  const [aspect,setAspect] = useState<'9:16'|'16:9'|'1:1'>('9:16')
  const [max,setMax] = useState(3)
  const [options,setOptions] = useState({auto_render:true,enable_captions:true,enable_sfx:true,
    enable_dynamic_framing:true,enable_brand:true,include_audio:false,consent_cloud_text:false,consent_cloud_media:false})
  const [jobs,setJobs] = useState<JobItem[]>([])
  const [more,setMore] = useState(false)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const inputs = [source,...batch.split('\n')].map(x=>x.trim()).filter(Boolean)
  const refresh = async () => {
    try { setJobs((await api.jobs()).jobs) } catch(e:any) { setError(e.message) }
  }
  useEffect(()=>{
    let closed = false
    let timer:number
    const poll = async () => {
      if(!document.hidden) await refresh()
      if(!closed) timer=window.setTimeout(poll,3000)
    }
    void poll()
    return ()=>{closed=true; clearTimeout(timer)}
  },[])
  const submit = async () => {
    if(!inputs.length || busy) return
    setBusy(true);setError('')
    let remaining = [...inputs]
    try {
      if(classic){
        await api.importSources({sources:inputs,game_hint:game,auto_render:options.auto_render})
        remaining=[]
      } else {
        for(const src of inputs){
          await api.clipmasterAuto({source_url:src,mode:smart?'smart':'full',aspect,max_clips:max,...options,
            consent_cloud_media:options.consent_cloud_media && options.consent_cloud_text})
          remaining.shift()
        }
      }
    } catch(e:any) { setError(e.message) }
    finally { setSource(remaining.shift() || '');setBatch(remaining.join('\n'));setBusy(false);void refresh() }
  }
  const control = (fn:(id:string)=>Promise<any>, id:string) => {
    setError('');fn(id).then(refresh).catch(e=>setError(e.message))
  }
  const toggle = (key:keyof typeof options, label:string) => <label>
    <input type="checkbox" checked={options[key]} onChange={e=>setOptions({...options,[key]:e.target.checked})}/> {label}
  </label>
  const active = (j:JobItem)=>['running','queued','paused','interrupted'].includes(j.status)
  const ordered = [...jobs.filter(active),...jobs.filter(j=>!active(j))]
  return <section className="workspace">
    <h1>Новая нарезка</h1>
    <form className="ingest" onSubmit={e=>{e.preventDefault(); void submit()}}>
      <div className="row source-row">
        <input aria-label="Ссылка на запись или путь" placeholder="Ссылка на запись Twitch или путь к видео"
          value={source} onChange={e=>setSource(e.target.value)}/>
        <button type="button" className="secondary" onClick={()=>api.pickSource()
          .then(r=>{if(r.path)setSource(r.path)}).catch(e=>setError(e.message))}>Выбрать файл</button>
      </div>
      <div className="row workflow">
        {!classic && <>
          <div className="format-options" aria-label="Формат">
            {(['9:16','16:9','1:1'] as const).map(f=><button type="button" key={f} onClick={()=>setAspect(f)} aria-pressed={aspect===f}>
              <i style={{aspectRatio:f.replace(':','/'),height:f==='16:9'?12:20}}/>{f}
            </button>)}
          </div>
          <select aria-label="Режим обработки Twitch" value={smart?'smart':'full'} onChange={e=>setSmart(e.target.value==='smart')}>
            <option value="smart">Smart Streaming</option><option value="full">Full Download</option>
          </select>
        </>}
        <button className="primary create" disabled={!inputs.length || busy}>
          {busy?'Добавляем…':options.auto_render?'Создать нарезки':'Найти моменты'}{inputs.length>1?' ('+inputs.length+')':''}
        </button>
      </div>
      <p>{!classic && smart?'Для Twitch VOD скачиваем сегменты по частям. В исходном качестве получаем выбранные отрывки.':
        'Полная запись сохранится для повторного монтажа.'} Локальные файлы остаются на месте.</p>
      <details>
        <summary>Расширенные настройки и пакетный импорт</summary>
        <div className="row">
          {toggle('auto_render','Монтаж и проверка качества')}
          <label><input type="checkbox" checked={classic} onChange={e=>setClassic(e.target.checked)}/> Классическая обработка</label>
          {classic?<label>Игра <input value={game} onChange={e=>setGame(e.target.value)}/></label>:<>
            <label>До <select value={max} onChange={e=>setMax(Number(e.target.value))}>
              {[1,2,3,4,5,6,7,8].map(n=><option key={n}>{n}</option>)}</select> клипов</label>
            {toggle('enable_captions','Субтитры')}{toggle('enable_sfx','Звуковые акценты')}
            {toggle('enable_dynamic_framing','Динамическое кадрирование')}{toggle('enable_brand','Автоматически добавлять Twitch-баннер')}
            {toggle('consent_cloud_text','Разрешаю передачу текста выбранной модели Free Only')}
            {options.consent_cloud_text && toggle('consent_cloud_media','Разрешаю передать также кадры')}
            {options.consent_cloud_text && options.consent_cloud_media && toggle('include_audio','Разрешаю до двух аудиофрагментов по 12 с из полной записи')}
          </>}
        </div>
        <textarea rows={3} value={batch} placeholder="Дополнительные ссылки или пути, по одному в строке"
          onChange={e=>setBatch(e.target.value)}/>
      </details>
    </form>
    {error && <p role="alert">{error}</p>}
    <div className="row library-tools"><h2>Очередь</h2><button onClick={refresh}>Обновить</button></div>
    {!jobs.length && <p>Здесь появятся этапы обработки и готовые нарезки.</p>}
    {ordered.slice(0,more?ordered.length:Math.max(5,jobs.filter(active).length)).map(j=>{
      const metrics = j.metrics, now = metrics?.current
      const result = j.checkpoint?.clipmaster_result
      return <article className="job" key={j.id}>
        <div className="row"><strong title={j.source}>{j.source}</strong>
          <span>{status[j.status]||j.status} · {stages[j.stage]||j.stage}</span>
          <b>{Math.round(j.progress*100)}%</b>
        </div>
        <progress value={j.progress} max={1}/>
        <div className="row">
          <span>{j.message} {j.checkpoint?.notice}</span>
          {j.error && <span role="alert">{j.error}</span>}
          {result?.status==='no_candidates' && <span>Подходящих моментов не найдено</span>}
          {result?.clips.some(c=>c.status==='needs_review') && <span>Есть клипы для ручной проверки</span>}
        </div>
        {metrics && <small>{seconds(metrics.elapsed)} · {metrics.mode}
          {now && ' · CPU '+now.cpu_pct+'% · RAM '+now.rss_mb+' МиБ'}
          {now?.gpu_pct!=null && ' · GPU '+now.gpu_pct+'% · VRAM '+now.vram_mb+' МиБ'}
          {now?.network_mbps!=null && ' · Сеть ПК '+now.network_mbps+' Мбит/с'}
        </small>}
        <div className="row actions">
          {j.kind==='clipmaster_auto' && ['running','queued'].includes(j.status) &&
            <button onClick={()=>control(api.pauseJob,j.id)}>Пауза</button>}
          {['paused','interrupted','failed'].includes(j.status) &&
            <button onClick={()=>control(api.resumeJob,j.id)}>Возобновить</button>}
          {j.status==='failed' && j.kind==='clipmaster_auto' && /twitch\.tv\/videos\//i.test(j.source) && (j.metrics?.mode !== 'full') &&
            <button className="primary" onClick={()=>{
              setError('')
              api.clipmasterAuto({
                source_url: j.source, mode: 'full', aspect, max_clips: max,
                ...options, consent_cloud_media: options.consent_cloud_media && options.consent_cloud_text
              }).then(refresh).catch(e=>setError(e.message))
            }}>Скачать полностью (Full Download)</button>}
          {active(j) && <button onClick={()=>control(api.cancelJob,j.id)}>Отменить</button>}
          {j.project_id && j.status==='completed' && <>
            <button onClick={()=>onSelectProject(j.project_id!)}>Моменты</button>
            <button onClick={()=>watch(j.project_id!)}>Смотреть нарезки</button>
          </>}
        </div>
      </article>
    })}
    {jobs.length>5 && <button onClick={()=>setMore(!more)}>{more?'Свернуть историю':'Вся история'}</button>}
  </section>
}
