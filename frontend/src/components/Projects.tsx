import { useState, useEffect, useRef } from 'react'
import { api, clipUrl } from '../api'

const states = { busy:'В обработке', active:'В работе', completed:'Завершён', archive:'В архиве', blocked:'Размер недоступен' }
type Project = { id:string; title:string; state:keyof typeof states; archived:boolean; duration:number; updated_at:number
  count:number; drafts:number; size:number; thumb?:string; unused:number; editable?:number; restorable:boolean }
type FileRow = {path:string; bytes:number}
type Preview = {action:string; token:string; bytes:number; projects:(Project & {files:FileRow[]; preserved:FileRow[]})[]}
const size = (n:number) => n >= 2**30 ? (n/2**30).toFixed(2)+' ГиБ' : n >= 2**20 ? (n/2**20).toFixed(1)+' МиБ' : n.toLocaleString('ru')+' Б'
const duration = (n:number) => [Math.floor(n/3600), Math.floor(n/60)%60, Math.floor(n)%60].map(v=>String(v).padStart(2,'0')).join(':')

export function Projects({archive,open,watch,queue}:{archive:boolean;open:(id:string)=>void;watch:(id:string)=>void;queue:()=>void}) {
  const [missing,setMissing]=useState<Record<string,boolean>>({})
  const [rows,setRows] = useState<Project[]>([])
  const [total,setTotal] = useState(0)
  const [error,setError] = useState('')
  const [filter,setFilter] = useState('')
  const [query,setQuery] = useState('')
  const [sort,setSort] = useState('date')
  const [selection,setSelection] = useState<string[]>([])
  const [plan,setPlan] = useState<Preview>()
  const [busy,setBusy] = useState(false)
  const [legacyInfo,setLegacyInfo] = useState<string>('')
  const dialog = useRef<HTMLDialogElement>(null)
  const load = () => api.library().then(r=>{setRows(r.projects); setTotal(r.bytes)}).catch(e=>setError(e.message))
  const importLegacy = async () => {
    setBusy(true); setError(''); setLegacyInfo('Копирование и проверка SHA-256...')
    try {
      const res = await api.legacyImport()
      setLegacyInfo(`Импортировано проектов: ${res.imported_projects}, проверено файлов по SHA-256: ${res.verified_sha256} (оригиналы сохранены).`)
      await load()
    } catch(e:any) {
      setError(e.message); setLegacyInfo('')
    } finally { setBusy(false) }
  }
  useEffect(()=>{void load()},[])
  useEffect(()=>{if(plan)dialog.current?.showModal()},[plan])
  const visible = rows.filter(p=>p.archived===archive && (!filter || filter===p.state) && p.title.toLowerCase().includes(query.toLowerCase()))
    .sort((a,b)=>sort==='title'?a.title.localeCompare(b.title):sort==='size'?b.size-a.size:b.updated_at-a.updated_at)
  const prepare = async (ids:string[],action:string) => {
    setError('')
    try { setPlan(await api.lifecycle('plan',ids,action)) }
    catch(e:any) { setError(e.message) }
  }
  const apply = async () => {
    if(!plan || busy)return
    setBusy(true)
    try { await api.lifecycle('apply',plan.projects.map(p=>p.id),plan.action,plan.token); setSelection([]) }
    catch(e:any){setError(e.message)}
    finally { setPlan(undefined); setBusy(false); await load() }
  }
  const rename = async (p:Project, title:string) => {
    try { await api.changeProject(p.id,'rename',title); await load() }
    catch(e:any) { setError(e.message) }
  }
  return <section>
    <div className="row library-tools">
      <h1>{archive?'Архив':'Проекты'}</h1>
      <span>Вся библиотека · {rows.some(p=>p.state==='blocked')?'от ':''}{size(total)}</span>
      <button onClick={load}>Обновить</button>
    </div>
    <div className="row library-tools">
      <input placeholder="Поиск по названию" aria-label="Поиск по названию" value={query} onChange={e=>{setQuery(e.target.value); setSelection([])}}/>
      {!archive && <select aria-label="Статус" value={filter} onChange={e=>{setFilter(e.target.value);setSelection([])}}>
        <option value="">Все проекты</option><option value="busy">В обработке</option><option value="active">В работе</option>
        <option value="completed">Завершённые</option></select>}
      <select aria-label="Порядок" value={sort} onChange={e=>setSort(e.target.value)}>
        <option value="date">Сначала новые</option><option value="title">По названию</option><option value="size">По размеру</option>
      </select>
      {!!selection.length && <button className="danger" onClick={()=>prepare(selection,'delete')}>Удалить выбранные ({selection.length})</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {legacyInfo && <div className="card" style={{ padding:'10px 14px', fontSize:12, color:'#9de0b5' }}>{legacyInfo}</div>}
    {!archive && rows.some(p=>p.state==='blocked') && (
      <div className="card" style={{ padding:'10px 14px', display:'flex', justifyContent:'space-between', alignItems:'center', gap:10, flexWrap:'wrap', borderColor:'rgba(245,158,11,0.45)' }}>
        <span style={{ fontSize:12, color:'#fbbf24' }}>
          Обнаружены старые проекты вне текущей библиотеки ({rows.filter(p=>p.state==='blocked').length}). Выполните безопасный импорт с проверкой SHA-256 (оригиналы не удаляются).
        </span>
        <button className="primary" disabled={busy} onClick={importLegacy}>
          {busy ? 'Импорт...' : 'Импортировать старые проекты (SHA-256)'}
        </button>
      </div>
    )}
    {!visible.length && <p>{archive?'Здесь будут проекты после действия «Завершить проект».':'Проекты не найдены.'}</p>}
    <div className="project-shelf">{visible.map(p=>{
      const locked = ['busy','blocked'].includes(p.state)
      return <article className="project-card" key={p.id}>
        <div className="project-cover">
          {p.thumb && !missing[p.thumb] ? <img loading="lazy" src={clipUrl(p.thumb)+'/thumbnail'} alt=""
            onError={()=>setMissing(prev=>({...prev,[p.thumb!]:true}))}/> : <b aria-label="Без миниатюры">▶</b>}
          <input type="checkbox" aria-label={'Выбрать '+p.title} checked={selection.includes(p.id)} disabled={locked}
            onChange={e=>setSelection(e.target.checked?[...selection,p.id]:selection.filter(id=>id!==p.id))}/>
          <span>{duration(p.duration)}</span>
        </div>
        <div className="project-body">
          <div className="row"><small>{states[p.state]}</small><small>{new Date(p.updated_at*1000).toLocaleDateString('ru')}</small></div>
          <h3>{p.title}</h3>
          <span>{p.count} готовых · {p.drafts||0} планов · {p.state==='blocked'?'—':size(p.size)}</span>
          <div className="row">
            {!!p.count && <button className="primary" onClick={()=>watch(p.id)}>Смотреть</button>}
            {!archive && <button onClick={()=>open(p.id)}>Моменты</button>}
            {!archive && !!p.count && <button disabled={locked} onClick={()=>prepare([p.id],'finish')}>Завершить проект</button>}
          </div>
          {!!p.editable && <small>Чистые фрагменты · {size(p.editable)}</small>}
          <details>
            <summary>Действия {p.unused>0 && '· кэш '+size(p.unused)}</summary>
            <form className="row" onSubmit={e=>{e.preventDefault(); void rename(p,String(new FormData(e.currentTarget).get('title')))}}>
              <input aria-label="Новое название" name="title" defaultValue={p.title} required maxLength={160}/>
              <button>Переименовать</button>
            </form>
            <div className="row">
              {p.restorable && <button disabled={locked} onClick={()=>api.changeProject(p.id,'restore').then(queue).catch(e=>setError(e.message))}>Загрузить исходник Twitch</button>}
              <button disabled={locked || !p.unused} onClick={()=>prepare([p.id],'clean')}>Очистить кэш</button>
              {!!p.editable && <button className="danger" disabled={locked} onClick={()=>prepare([p.id],'discard_sources')}>Удалить чистые фрагменты</button>}
              <button className="danger" disabled={locked} onClick={()=>prepare([p.id],'delete')}>Удалить проект</button>
            </div>
          </details>
        </div>
      </article>
    })}</div>
    {plan && <dialog ref={dialog} onCancel={e=>{e.preventDefault(); if(!busy)setPlan(undefined)}}>
      <h2>{plan.action==='discard_sources'?'Удалить чистые фрагменты?':plan.action==='delete'?'Удалить проекты и результаты?':plan.action==='finish'?'Завершить проект?':'Очистить временные файлы?'}</h2>
      <p>{plan.action==='discard_sources'?'Без полной записи останется монтаж поверх готового MP4. Снять встроенные слои и восстановить обрезанные области будет нельзя. Действие необратимо.':plan.action==='delete'?'Записи проектов, история и перечисленные файлы будут удалены безвозвратно.':
        plan.action==='finish'?'В архиве останутся MP4, чистые фрагменты, субтитры и монтаж. Для старых проектов сохранение фрагментов может потребовать дополнительного места.':
        'Исходник, готовые клипы и результаты анализа сохранятся.'}</p>
      <strong>К удалению · {size(plan.bytes)}</strong>
      <div className="manifest">{plan.projects.map(p=><div key={p.id}><h3>{p.title}</h3>
        {p.files.map(f=><div key={f.path}>{f.path} · {size(f.bytes)}</div>)}
        {p.preserved.map(f=><div key={f.path}>Останется · {f.path}</div>)}
      </div>)}</div>
      <div className="row"><button autoFocus disabled={busy} onClick={()=>setPlan(undefined)}>Отмена</button>
        <button className="danger" disabled={busy} onClick={apply}>{busy?'Проверка и обработка…':'Подтвердить удаление файлов'}</button>
      </div>
    </dialog>}
  </section>
}
