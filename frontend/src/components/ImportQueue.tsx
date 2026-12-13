import { useEffect, useState, useRef } from 'react'
import { categories } from './MomentFeedback'
import { api } from '../api'
import { JobItem } from '../types'

interface Props {
  onSelectProject: (id:string)=>void
  watch: (id:string)=>void
}

const stages:Record<string,string> = {
  init:'В очереди', starting:'Запуск', connecting:'Получение информации о трансляции', waiting:'Ожидание ресурсов',
  ingesting:'Загрузка видео', downloading:'Загрузка видео', segments:'Загрузка видео', audio:'Подготовка звука',
  transcribing:'Распознавание речи', discovering:'Поиск интересных моментов', analyzing:'Смысловой анализ', ranking:'Смысловой анализ',
  editing:'Подготовка монтажа', rendering:'Создание нарезок', qc:'Проверка качества', done:'Готово'
}
const status:Record<string,string> = {
  queued:'В очереди', running:'Обработка', interrupted:'Прервано', paused:'На паузе',
  failed:'Ошибка', cancelled:'Отменено', completed:'Завершено',
}
const seconds = (n:number) => Math.floor(n/60)+' мин '+Math.floor(n%60)+' с'
const defaults={smart:true,aspect:'9:16' as '9:16'|'16:9'|'1:1',max:3,game:'auto',
  options:{auto_render:true,enable_captions:true,enable_sfx:true,enable_dynamic_framing:false,enable_brand:true}}
function preferences(){
  try{return {...defaults,...JSON.parse(localStorage.getItem('vanta.create')||'{}')} as typeof defaults}
  catch{return defaults}
}

export function ImportQueue({onSelectProject,watch}:Props) {
  const [source,setSource] = useState('')
  const [batch,setBatch] = useState('')
  const [prefs]=useState(preferences)
  const touched=useRef(false)
  const writes=useRef(Promise.resolve())
  const [smart,setSmart] = useState(prefs.smart)
  const [classic,setClassic] = useState(false)
  const [game,setGame] = useState(prefs.game)
  const [aspect,setAspect] = useState(prefs.aspect)
  const [max,setMax] = useState(prefs.max)
  const [options,setOptions] = useState({...defaults.options,...prefs.options,include_audio:false,consent_cloud_text:false,consent_cloud_media:false})
  const [wanted,setWanted]=useState<string[]>([])
  const [meta,setMeta]=useState<any>()
  const [nick,setNick]=useState('')
  useEffect(()=>{
    let closed=false
    fetch('/api/native/studio/choices').then(r=>r.json()).then(data=>{
      if(!closed&&!touched.current&&data.options){
        setSmart(data.smart);setAspect(data.aspect);setMax(data.max);setGame(data.game)
        setOptions(o=>({...o,...data.options}))
      }
    }).catch(()=>{})
    return ()=>{closed=true}
  },[])
  const vod=/^https:\/\/(?:www\.)?twitch\.tv\/videos\/(\d{1,20})(?:[?#].*)?$/.exec(source.trim())?.[1]
  useEffect(()=>{
    const {include_audio,consent_cloud_text,consent_cloud_media,...saved}=options
    if(!touched.current)return
    const body=JSON.stringify({smart,aspect,max,game,options:saved})
    try{localStorage.setItem('vanta.create',body)}catch{}
    writes.current=writes.current.then(async()=>{
      const r=await fetch('/api/native/studio/choices',{method:'POST',headers:{'Content-Type':'application/json'},body})
      if(!r.ok)throw Error()
    }).catch(()=>setError('Не удалось запомнить настройки. Обработку можно продолжить.'))
  },[smart,aspect,max,game,options])
  useEffect(()=>{
    setMeta(undefined);setNick('')
    if(!vod)return
    const ctrl=new AbortController()
    const timer=setTimeout(async()=>{
      try{
        const res=await fetch('/api/native/clipmaster/vod?source='+encodeURIComponent('https://www.twitch.tv/videos/'+vod),{signal:ctrl.signal})
        const data=await res.json()
        if(!ctrl.signal.aborted)setMeta(res.ok&&data.vod===vod?data:{vod})
      }catch{if(!ctrl.signal.aborted)setMeta({vod})}
    },400)
    return ()=>{clearTimeout(timer);ctrl.abort()}
  },[vod])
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
  const consent = {
    categories:wanted,
    consent_cloud_media:options.consent_cloud_media && options.consent_cloud_text,
    include_audio:options.include_audio && options.consent_cloud_media && options.consent_cloud_text
  }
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
            author_login:vod&&src===source.trim()?(nick.trim()||undefined):undefined,
            ...consent})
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
    <input type="checkbox" checked={options[key]} onChange={e=>setOptions({...options,[key]:e.target.checked,
      ...(!e.target.checked && key==='consent_cloud_text'?{consent_cloud_media:false,include_audio:false}:{}),
      ...(!e.target.checked && key==='consent_cloud_media'?{include_audio:false}:{})})}/> {label}
  </label>
  const active = (j:JobItem)=>['running','queued','paused','interrupted'].includes(j.status)
  const ordered = [...jobs.filter(active),...jobs.filter(j=>!active(j))]
  return <section className="workspace">
    <h1>Новая нарезка</h1>
    <form className="ingest" onChangeCapture={e=>{if((e.target as HTMLElement).closest('select,input[type=checkbox],details input'))touched.current=true}}
      onClickCapture={e=>{if((e.target as HTMLElement).closest('button'))touched.current=true}}
      onSubmit={e=>{e.preventDefault(); void submit()}}>
      <div className="row source-row">
        <input aria-label="Ссылка на запись или путь" placeholder="Ссылка на запись Twitch или путь к видео"
          value={source} onChange={e=>setSource(e.target.value)}/>
        <button type="button" className="secondary" onClick={()=>api.pickSource()
          .then(r=>{if(r.path)setSource(r.path)}).catch(e=>setError(e.message))}>Выбрать файл</button>
      </div>
      {vod&&<div className="row vod-card">
        {meta?.avatar&&<img className="avatar" key={meta.avatar} src={meta.avatar} alt="" referrerPolicy="no-referrer" onError={e=>e.currentTarget.hidden=true}/>}
        <div><strong>{meta?.display_name||meta?.login||(!meta?'Получаем сведения…':'Запись Twitch')}</strong>
          {meta?.channel&&<a href={meta.channel} target="_blank" rel="noreferrer"> @{meta.login}</a>}
          <div>{meta?.title}</div>
          <small>{meta?.duration?seconds(meta.duration):''} {meta?.date?.replace(/^(\d{4})(\d\d)(\d\d)$/,'$3.$2.$1')}</small>
          {!meta?.login&&<label> Ник для оформления <input placeholder="Необязательно" value={nick} pattern="[a-zA-Z0-9_]{1,25}"
            maxLength={25} onChange={e=>setNick(e.target.value.replace(/^@/,''))}/></label>}</div>
        {meta?.thumbnail&&<img key={meta.thumbnail} src={meta.thumbnail} alt="" referrerPolicy="no-referrer" onError={e=>e.currentTarget.hidden=true}/>}
      </div>}
      {!classic&&<div className="modes">
        <button type="button" aria-pressed={smart} onClick={()=>setSmart(true)}>Smart Streaming<small>Анализ записи Twitch по частям. Экономит место на диске.</small></button>
        <button type="button" aria-pressed={!smart} onClick={()=>setSmart(false)}>Full Download<small>Сначала скачиваем всю трансляцию, затем анализируем.</small></button>
      </div>}
      <div className="row workflow">
        {!classic && <>
          <div className="format-options" aria-label="Формат">
            {(['9:16','16:9','1:1'] as const).map(f=><button type="button" key={f} onClick={()=>setAspect(f)} aria-pressed={aspect===f}>
              <i style={{aspectRatio:f.replace(':','/'),height:f==='16:9'?12:20}}/>{f}
            </button>)}
          </div>
        </>}
        <button className="primary create" disabled={!inputs.length || busy}>
          {busy?'Добавляем…':options.auto_render?'Создать нарезки':'Найти моменты'}{inputs.length>1?' ('+inputs.length+')':''}
        </button>
      </div>
      <button type="button" onClick={()=>{setClassic(false);setSmart(true);setGame('auto');setMax(3);setAspect('9:16')
        setWanted([]);setOptions({...defaults.options,include_audio:false,consent_cloud_media:false,consent_cloud_text:false})}}>Вернуть рекомендуемые настройки</button>
      <details>
        <summary>Расширенные настройки и пакетный импорт</summary>
        <div className="row">
          {!classic&&<details><summary>Категории моментов · {wanted.length||'Все'}</summary>
            {Object.entries(categories).map(([id,title])=><label key={id}><input type="checkbox" checked={wanted.includes(id)}
              onChange={e=>setWanted(e.target.checked?[...wanted,id]:wanted.filter(x=>x!==id))}/> {title}</label>)}
          </details>}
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
      const stale=j.status==='running'&&Date.now()/1000-j.updated_at>150
      return <article className="job" key={j.id}>
        <div className="row"><strong title={j.source}>{j.project_title||j.source}</strong>
          {j.author&&!j.project_title?.includes(j.author)&&<span>@{j.author}</span>}
          <span>{stale?'Давно нет обновлений. Проверьте подробности':(status[j.status]||j.status)+(j.status==='running'?' · '+(stages[j.stage]||'Анализ'):'')}</span>
          <b>{Math.round(j.progress*100)}%</b>
        </div>
        <progress value={j.progress} max={1}/>
        <div className="row">
          {metrics&&<span>Прошло {seconds(metrics.elapsed)}</span>}
          {j.candidates!=null&&<span>Найдено моментов · {j.candidates}</span>}
          {j.processing_mode==='smart'&&j.status==='running'&&<small>Загрузка и анализ повторяются для каждой части записи.</small>}
          {j.error && <span role="alert">{j.error}</span>}
          {result?.status==='no_candidates' && <span>Подходящих моментов не найдено</span>}
          {result?.clips.some(c=>c.status==='needs_review') && <span>Есть клипы для ручной проверки</span>}
        </div>
        <details><summary>Подробная информация</summary>
        <p>{j.message} {j.checkpoint?.notice}</p>
        {metrics && <small>Профиль · {metrics.mode}
          {now && ' · CPU '+now.cpu_pct+'% · RAM '+now.rss_mb+' МиБ'}
          {now?.gpu_pct!=null && ' · GPU '+now.gpu_pct+'% · VRAM '+now.vram_mb+' МиБ'}
          {now?.network_mbps!=null && ' · Сеть ПК '+now.network_mbps+' Мбит/с'}
        </small>}</details>
        <div className="row actions">
          {j.kind==='clipmaster_auto' && ['running','queued'].includes(j.status) &&
            <button onClick={()=>control(api.pauseJob,j.id)}>Пауза</button>}
          {['paused','interrupted','failed'].includes(j.status) &&
            <button onClick={()=>control(api.resumeJob,j.id)}>Возобновить</button>}
          {j.status==='failed' && j.kind==='clipmaster_auto' && /twitch\.tv\/videos\//i.test(j.source) && (j.processing_mode !== 'full') &&
            <button className="primary" onClick={()=>{
              setError('')
              api.clipmasterAuto({
                source_url: j.source, mode: 'full', aspect, max_clips: max,
                ...options, ...consent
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
