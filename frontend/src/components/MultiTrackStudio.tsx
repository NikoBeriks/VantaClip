import {useEffect,useRef,useState} from 'react'
import {api,clipUrl,mediaUrl} from '../api'
import {ClipItem,MomentItem} from '../types'
import {FreeformLayoutEditor} from './FreeformLayoutEditor'
import {StudioMonitor,Transport} from './StudioMonitor'
import {StudioTimeline} from './StudioTimeline'
import {cut,clamp,Doc,id,Layer,Line,Plan,post,splitLine,splitVideo,stamp,still,studio,total} from './studioModel'
import './studio.css'

type Props={projectId:string|null,initialMoment:MomentItem|null,initialClip?:ClipItem|null,onBack:()=>void}
const tools=['Монтаж','Кадрирование','Субтитры','Баннеры','Текст','Стикеры','Эффекты','Звук','Шаблоны']
const names={text:'Текст',image:'Логотип',banner:'Баннер',sticker:'Стикер'}
const fallback={x:0,y:0,w:.32,h:.32}
const range=(label:string,n:number,a:number,b:number,change:(v:number)=>void,step=.01)=>
  <label className="slider">{label}<output>{Number(n.toFixed(2))}</output>
    <input type="range" min={a} max={b} step={step} value={n} onChange={e=>change(+e.target.value)}/></label>
const num=(n:number,change:(v:number)=>void)=><input type="number" step={.01} min={0} value={Number(n.toFixed(3))} onChange={e=>change(+e.target.value)}/>

export function MultiTrackStudio({projectId,initialMoment,initialClip,onBack}:Props){
  const [cid,setCid]=useState(initialClip?.id||'')
  const [clips,setClips]=useState<ClipItem[]>([])
  const [err,setErr]=useState('')
  const [busy,setBusy]=useState(false)
  const [loaded,setLoaded]=useState<any>()
  useEffect(()=>{
    let stale=false
    setLoaded(undefined)
    if(cid){
      Promise.all([post(cid+'/open'),api.studioCatalog(),api.templates()]).then(([info,cat,t])=>{
        if(!stale)setLoaded({info,cat,templates:t.templates})
      }).catch(e=>{if(!stale)setErr(e.message)})
    }else if(!initialMoment)api.allClips().then(r=>{if(!stale)setClips(r.clips||[])}).catch(e=>setErr(e.message))
    return ()=>{stale=true}
  },[cid])
  async function create(){
    if(!initialMoment||!projectId)return
    setBusy(true)
    try{
      const r=await api.saveClip({project_id:projectId,title:initialMoment.title,start_time:initialMoment.start,
        end_time:initialMoment.end,layout:'blur_backdrop',aspect:'9:16',timeline:{}})
      setCid(r.clip.id)
    }catch(e:any){setErr(e.message)}finally{setBusy(false)}
  }
  if(loaded)return <Editor key={cid} cid={cid} {...loaded} onBack={onBack}/>
  return <section><button onClick={onBack}>← Нарезки</button><h1>{initialMoment?.title||'VANTA Studio'}</h1>
    {err?<p role="alert">{err}</p>:cid?<p>Подготавливаем видео для монтажа…</p>:
      initialMoment?<button className="primary" disabled={busy} onClick={create}>Создать монтажный документ</button>:
      <><p>Выберите нарезку или сохранённый план.</p>{clips.map(c=><button key={c.id} onClick={()=>setCid(c.id)}>{c.title}</button>)}</>}
  </section>
}

function Editor({cid,info,cat,templates,onBack}:{cid:string,info:any,cat:any,templates:any[],onBack:()=>void}){
  const key='studio.2.'+cid
  const [d,setDoc]=useState<Doc>(info.document)
  const [tool,setTool]=useState('Монтаж'), [selected,setSelected]=useState('')
  const [time,setTime]=useState(0),[message,msg]=useState(''),[mode,setMode]=useState('')
  const [busy,setBusy]=useState(''),[saving,setSaving]=useState(false)
  const [command,setCommand]=useState(''),[manualName,setName]=useState('')
  const [hasExport,setExport]=useState(info.export),[rev,setRev]=useState(0)
  const [collapsed,fold]=useState(false),[panel,setPanel]=useState(true)
  const [past,setPast]=useState<Doc[]>([]),[future,setFuture]=useState<Doc[]>([])
  const [saved,setSaved]=useState<Doc|null>(info.document)
  const current=useRef<Doc>(d),version=useRef(info.version),savingNow=useRef<Promise<void>|null>(null)
  const committed=useRef<Doc|null>(info.document),transport=useRef<Transport>(null),alive=useRef(true)
  const [session]=useState(id)
  const sequence=useRef(0)
  const p=d.plan,len=total(p),l=d.layers.find(x=>x.id===selected),dirty=saved!==d
  const seek=(t:number)=>transport.current?.seek(t)
  const switchTool=(t:string)=>{setTool(t);setPanel(true);setSelected('')}
  const select=(x:Layer|null)=>{setSelected(x?.id||'');if(x)setPanel(true)}
  const change=(next:Doc)=>{
    if(busy)return
    setMode('');current.current=next;setDoc(next);sequence.current++
    try{localStorage.setItem(key,JSON.stringify({version:version.current,doc:next}))}
    catch{msg('Не удалось записать локальный черновик. Сохраните изменения перед выходом.')}
  }
  const commit=(next:Doc)=>{
    if(busy)return
    setPast([...past.slice(-49),d]);setFuture([]);change(next)
  }
  const patch=(m:Partial<Doc>)=>commit({...d,...m})
  const plan=(m:Partial<Plan>)=>patch({plan:{...p,...m},manual:Array.from(new Set([...d.manual,...Object.keys(m)]))})
  const mix=(m:Partial<Plan['mix']>)=>plan({mix:{...p.mix,...m}})
  const frame=(m:Partial<Plan>,framing_mode='manual')=>patch({plan:{...p,framing:still,...m},framing_mode,
    manual:Array.from(new Set([...d.manual,'layout']))})
  const update=(x:Layer)=>patch({layers:d.layers.map(y=>y.id===x.id?x:y)})
  const undo=()=>{if(past.length&&!busy){setPast(past.slice(0,-1));setFuture([d,...future]);change(past[past.length-1])}}
  const redo=()=>{if(future.length&&!busy){setPast([...past,d]);setFuture(future.slice(1));change(future[0])}}
  const attempt=(fn:()=>void)=>{try{fn()}catch(e:any){msg(e.message)}}
  const split=()=>attempt(()=>{
    if(!l)return commit(splitVideo(d,time))
    if(l.locked||time<=l.start+.1||time>=l.end-.1)throw Error('Поместите курсор внутри разблокированного слоя.')
    const next={...l,start:time,id:id()}
    patch({layers:[...d.layers.map(v=>v.id===l.id?{...l,end:time}:v),next]});select(next)
  })
  const remove=()=>{if(l&&!l.locked){patch({layers:d.layers.filter(v=>v!==l)});select(null)}}
  const insert=(kind:Layer['kind'],data:Partial<Layer>)=>{
    const x:Layer={kind,id:id(),x:.5,y:p.layout==='top_cam'?.39:.18,start:0,end:len,
      visible:true,locked:false,opacity:1,scale:1,animation:'none',z_index:Math.min(1000,Math.max(10,...d.layers.map(a=>a.z_index))+1),...data}
    patch({layers:[...d.layers,x]});select(x)
    if(time<x.start||time>=x.end)seek(x.start)
  }
  const duplicate=()=>{if(l&&!l.locked)insert(l.kind,{...l,id:id(),y:clamp(l.y+.09,.04,.94),z_index:Math.min(1000,l.z_index+1)})}
  const save=async(force=false)=>{
    while(savingNow.current)await savingNow.current
    if(!alive.current||(!force&&committed.current===current.current))return
    const snapshot=current.current
    setSaving(true)
    const op=post(cid+'/save?expected='+version.current+'&session='+session+'&sequence='+sequence.current,snapshot).then(r=>{
      version.current=r.version;committed.current=snapshot
      if(!alive.current)return
      setSaved(snapshot)
      if(current.current===snapshot)localStorage.removeItem(key)
      else localStorage.setItem(key,JSON.stringify({version:r.version,doc:current.current}))
    }).finally(()=>{savingNow.current=null;if(alive.current)setSaving(false)})
    savingNow.current=op
    return op
  }
  const report=(e:Error)=>msg(e.message)
  useEffect(()=>{
    alive.current=true
    const pending=localStorage.getItem(key)||(info.draft?JSON.stringify({doc:info.draft,version:info.version}):null)
    if(pending){
      try{
        const r=JSON.parse(pending)
        if(r.version===version.current&&r.doc.base_kind===info.document.base_kind){
          if(confirm('Восстановить несохранённый монтаж?'))commit(r.doc)
        }else msg('Есть черновик другой версии. Он не применён, чтобы сохранить более свежие изменения.')
      }catch{msg('Не удалось прочитать черновик. Открыта сохранённая версия.')}
    }
    return ()=>{alive.current=false}
  },[])
  useEffect(()=>{
    if(!dirty||busy)return
    const checkpoint=setTimeout(()=>void post(cid+'/draft?expected='+version.current+'&session='+session+'&sequence='+sequence.current,d)
      .catch(e=>{if(current.current===d&&committed.current!==d)report(e)}),280)
    const timer=setTimeout(()=>void save().catch(report),1200)
    return ()=>{clearTimeout(timer);clearTimeout(checkpoint)}
  },[d,busy,dirty])
  useEffect(()=>{
    function leave(e:Event){
      if((dirty||busy||saving)&&(e.type==='beforeunload'||!confirm('Есть незавершённые изменения или операция. Выйти из редактора?')))e.preventDefault()
    }
    function keydown(e:KeyboardEvent){
      if((e.target as HTMLElement)?.closest('input,textarea,select,[contenteditable=true]')||busy)return
      const action:Record<string,()=>void>=e.ctrlKey?{KeyS:()=>void save(true).catch(report),KeyZ:undo,KeyY:redo,KeyD:duplicate,KeyB:split}:
        {Space:()=>transport.current?.toggle(),Delete:remove,Escape:()=>select(null)}
      if(action[e.code]){e.preventDefault();action[e.code]()}
    }
    window.addEventListener('keydown',keydown);window.addEventListener('beforeunload',leave);window.addEventListener('studio-leave',leave)
    return ()=>{window.removeEventListener('keydown',keydown);window.removeEventListener('beforeunload',leave);window.removeEventListener('studio-leave',leave)}
  })
  async function run(action:'render'|'preview'|'speech'|'check'|'camera'){
    if(busy)return
    setBusy(({speech:'Распознаём речь…',render:'Создаём MP4…',preview:'Готовим контрольный MP4…',check:'Проверяем монтаж…',camera:'Ищем камеру…'})[action])
    msg('')
    try{
      await save(!dirty&&committed.current===info.document)
      const route=action==='speech'||action==='camera'?action:'render'
      const r=await post(cid+'/'+route+'?expected='+version.current+'&preview='+(action==='preview')+'&check='+(action==='check'))
      if(!alive.current||current.current!==d)return
      if(action==='speech'){
        if(!r.length)return msg('Речь не найдена. Добавьте реплику вручную.')
        patch({captions:r,plan:{...p,add_subtitles:true}});seek(r[0].start)
      }else if(action==='camera'){
        if(!r.is_real_webcam)return msg('Камера не подтверждена. Композиция сохранена. Можно указать область вручную.')
        frame({cam1_crop:r.cam1_crop,layout:p.aspect==='9:16'?'top_cam':'fit_16_9',split_ratio:.33},'auto')
      }else if(action==='check')msg('Исходник, слои и интервалы проверены. Изображение и звук проверьте в контрольном MP4.')
      else if(action==='preview')setMode(studio+cid+'/proof/'+r.render_id)
      else{
        setExport(true);setRev(version.current);setMode(clipUrl(cid)+'/video?v='+version.current)
        msg(r.qc?.ok?'MP4 сохранён в библиотеке.':'MP4 создан. Требуется просмотр качества.')
      }
    }catch(e:any){report(e)}finally{setBusy('')}
  }
  const addBanner=(b:any)=>{
    const nick=manualName.trim()||(b.platform==='twitch'?info.author?.login:'')||
      cat.profile?.[({twitch:'twitch_nick',youtube:'youtube_channel',telegram:'telegram_channel',tiktok:'tiktok_nick'} as Record<string,string>)[b.platform]]||
      prompt('Укажите ник или текст для '+b.platform)?.trim()
    if(!nick)return msg('Добавьте ник или текст баннера.')
    const existing=d.layers.find(x=>x.kind==='banner'&&x.nick===nick&&cat.banner_presets.find((a:any)=>a.id===x.preset)?.platform===b.platform)
    if(existing){
      if(existing.locked)return msg('Сначала разблокируйте баннер на шкале.')
      update({...existing,preset:b.id,visible:true});select(existing);seek(existing.start)
      msg('Стиль текущего баннера изменён. Для второй копии нажмите Ctrl+D.')
    }else insert('banner',{preset:b.id,nick})
  }
  const replaceLine=(line:Line,...items:Line[])=>patch({captions:d.captions.flatMap(x=>x.id===line.id?items:[x])})
  const addLine=()=>{
    if(d.captions.some(c=>c.start<=time&&time<c.end))return msg('Это время занято. Выберите паузу или разделите реплику.')
    const end=Math.min(time+2,d.captions.find(c=>c.start>time)?.start??len)
    if(end-time<.05)return msg('Выберите более длинную паузу.')
    const text=prompt('Текст реплики')?.trim()
    if(text)patch({plan:{...p,add_subtitles:true},captions:[...d.captions,{id:id(),start:time,end,text,words:[]}].sort((a,b)=>a.start-b.start)})
  }
  async function director(text:string){
    if(/баннер|twitch/i.test(text)){addBanner(cat.banner_presets.find((b:any)=>b.id==='twitch_purple_white'));return}
    if(/провер/i.test(text))return run('check')
    if(/кадр|камер/i.test(text))return d.locked?msg('Композиция зафиксирована.'):run('camera')
    if(!/субтит|титр|динами|спокой|оформ|улучш/i.test(text))return msg('Уточните действие. Можно изменить темп, подобрать титры или добавить Twitch-баннер.')
    try{
      const r=await api.studioDirectorPlan({category:info.category||'dialogue',has_webcam:!!p.cam1_crop,aspect:p.aspect,mode:'auto'})
      if(current.current!==d)return
      const calm=/спокой/i.test(text)||['story','sad','heartfelt'].includes(info.category)
      const dynamic=/динами/i.test(text)&&!calm
      const suggestion:Partial<Plan>={}
      if(!d.manual.includes('subtitle_preset')&&r.plan.subtitle_preset)suggestion.subtitle_preset=r.plan.subtitle_preset
      if(!d.manual.includes('add_subtitles')&&d.captions.length)suggestion.add_subtitles=true
      if(!/титр/i.test(text)){
        if(!d.locked&&!d.manual.includes('layout'))suggestion.layout=p.cam1_crop&&p.aspect==='9:16'?'top_cam':p.aspect==='9:16'?'blur_backdrop':'fit_16_9'
        if(!d.manual.includes('transition'))suggestion.transition=dynamic?'none':'fade'
        if(!d.locked&&!d.manual.includes('framing'))suggestion.framing={...still,enable_dynamic_pan:dynamic&&!p.cam1_crop}
      }
      patch({plan:{...p,...suggestion}});msg('Применены локальные рекомендации. Ручные настройки сохранены.')
    }catch(e:any){report(e)}
  }
  const substyle=(key:string,value:any)=>patch({caption_style:{...d.caption_style,[key]:value}})
  const sub=cat.subtitle_styles.find((s:any)=>s.id===p.subtitle_preset)
  const [cutA,setA]=useState(0),[cutB,setB]=useState(Math.min(1,len/2))
  const [stickers,setStickers]=useState<any[]>(cat.stickers)
  const [tpl,setTpl]=useState(templates)
  const applyTemplate=(t:any)=>{
    const alias:Record<string,string>={split:'top_cam',full:'fullscreen',face_track:'fullscreen',blur:'blur_backdrop'}
    const layout=alias[t.layout]||t.layout
    const camera=cat.layouts.find((v:any)=>v.id===layout)?.requires_webcam
    const fields:Record<string,string>={twitch:info.author?.login||cat.profile.twitch_nick,tiktok:cat.profile.tiktok_nick,
      youtube:cat.profile.youtube_channel,telegram:cat.profile.telegram_channel,clip_title:d.title}
    const added:Layer[]=[]
    for(const o of t.overlays||[]){
      if(o.role==='twitch'&&d.layers.some(x=>x.kind==='banner'&&x.preset?.startsWith('twitch')))continue
      let missing=false
      const text=(o.text||'').replace(/\{(twitch|tiktok|youtube|telegram|clip_title)\}/g,(_:string,k:string)=>{
        if(!fields[k])missing=true
        return fields[k]||''
      })
      if(missing||o.kind==='image'&&!o.image_path||d.layers.some(x=>x.text===text&&text))continue
      const start=o.timing_mode==='end_only'?Math.max(0,len-o.duration_sec):o.timing_mode==='full'?0:o.start_sec||0
      if(start>=len)continue
      added.push({kind:o.kind||'text',id:id(),x:o.x,y:o.y,start,end:o.timing_mode==='full'?len:Math.min(len,start+(o.duration_sec||4)),
        scale:1,z_index:o.z_index||20,opacity:o.opacity??1,visible:o.visible!==false,locked:false,animation:o.animation||'none',
        width:o.width,color:o.color,font_size:o.font_size,bg_color:o.bg_color,bg_enabled:o.bg_enabled,image_path:o.image_path,text,
        style:{font_family:o.font_family,stroke_width:o.stroke_width,bg_opacity:o.bg_opacity,rotation:o.rotation,alt_texts:o.alt_texts}})
    }
    const safeLayout=camera&&!p.cam1_crop?'blur_backdrop':layout
    patch({layers:[...d.layers,...added],safe_zone:t.safe_zone_platform||d.safe_zone,
      plan:{...p,aspect:d.locked?p.aspect:t.aspect,layout:d.locked?p.layout:safeLayout,framing:still,
        add_zoom:!d.locked&&safeLayout==='fullscreen'&&!!t.add_zoom,subtitle_preset:t.subtitle_preset,subtitle_scale:t.subtitle_scale??1,
        transition:t.transition==='fade'?'fade':'none',mix:{...p.mix,normalize_audio:t.normalize_audio!==false,denoise_audio:!!t.denoise_audio}}})
    msg('Применён шаблон «'+t.name+'». Добавлено слоёв · '+added.length+'. Пустые поля профиля и дубли пропущены.')
  }
  const [logoBusy,setLogoBusy]=useState(false)
  const upload=async(f:File,logo=false)=>{
    setLogoBusy(true)
    try{
      if(logo){
        const r=await api.uploadAsset(f)
        if(current.current===d)insert('image',{image_path:r.path,x:.1,y:.14,width:.18})
        else msg('Монтаж изменился. Повторите добавление логотипа.')
      }else{
        const r=await api.uploadSticker(f)
        const s={...r.sticker,id:'custom_'+r.sticker.id}
        info.assets[s.id]=s.asset_path
        setStickers([s,...stickers])
      }
    }catch(e:any){report(e)}finally{setLogoBusy(false)}
  }
  const exportUrl=clipUrl(cid)+'/video?v='+rev
  return <section className="studio2">
    <header className="row">
      <button onClick={()=>{if(window.dispatchEvent(new Event('studio-leave',{cancelable:true})))onBack()}}>← Нарезки</button>
      <input value={d.title} aria-label="Название нарезки" onChange={e=>patch({title:e.target.value})}/>
      <button disabled={!past.length||!!busy} onClick={undo} title="Отменить Ctrl+Z">↶</button>
      <button disabled={!future.length||!!busy} onClick={redo} title="Повторить Ctrl+Y">↷</button>
      <button disabled={saving||!!busy} onClick={()=>void save(true).catch(report)}>{saving?'Сохранение…':dirty?'● Сохранить':'Сохранено'}</button>
      <button onClick={()=>switchTool('AI Director')}>AI Director</button>
      <button disabled={!!busy} onClick={()=>run('preview')}>Контрольный MP4</button>
      <button disabled={!!busy} className="primary" onClick={()=>run('render')}>Экспорт</button>
    </header>
    <div className="row studio-note">
      <button aria-pressed={!mode} onClick={()=>setMode('')}>Живой монтаж</button>
      {hasExport&&<button aria-pressed={mode===exportUrl} onClick={()=>setMode(exportUrl)}>Последний MP4</button>}
      {mode===exportUrl&&<button onClick={()=>api.fileAction(cid,'export').catch(report)}>Сохранить копию…</button>}
      {mode.includes('/proof/')&&<strong>Контрольная версия</strong>}
      <small>{d.base_kind==='baked'?'Монтаж поверх MP4. Встроенное оформление и обрезку исходного кадра отменить нельзя.':'Чистый фрагмент · '+(info.size/1048576).toFixed(1)+' МиБ'}</small>
      <button onClick={()=>setPanel(!panel)}>{panel?'Скрыть':'Показать'} свойства</button>
    </div>
    {(busy||message)&&<div className="row notice" role="status">{busy||message}{!busy&&<button onClick={()=>msg('')}>Закрыть</button>}</div>}
    <fieldset disabled={!!busy} className="studio-work">
    <div className="studio-mid">
      <nav className={collapsed?'fold':''}><button onClick={()=>fold(!collapsed)}>{collapsed?'☰':'Свернуть'}</button>
        {!collapsed&&tools.map(t=><button key={t} aria-pressed={t===tool&&!l} onClick={()=>{switchTool(t);setMode('')}}>{t}</button>)}
      </nav>
      {mode?<video className="proof" src={mode} controls onError={()=>msg('MP4 недоступен. Вернитесь в живой монтаж.')}/>:
        <StudioMonitor ref={transport} doc={d} info={info} src={studio+cid+'/video'} time={time}
          select={select} update={update} active={selected} onTime={setTime} error={msg} style={sub}/>}
      {panel&&<aside className="inspector">
        <h3>{l?names[l.kind]:tool}</h3>
        {mode&&<p>Показан MP4. При изменении документа откроется живой монтаж.</p>}
        {l?<><div className="row">
          <button onClick={()=>update({...l,locked:!l.locked})}>{l.locked?'Разблокировать':'Закрепить'}</button>
          <button disabled={l.locked} onClick={()=>update({...l,visible:!l.visible})}>{l.visible?'Скрыть':'Показать'}</button>
          <button onClick={()=>{setMode('');seek(l.start)}}>К началу слоя</button>
        </div><fieldset disabled={l.locked}>
          {l.kind==='banner'&&<>
            <label>Ник<input value={l.nick||''} onChange={e=>update({...l,nick:e.target.value})}/></label>
            <label>Текст вместо ника<input value={l.custom_text||''} onChange={e=>update({...l,custom_text:e.target.value})}/></label>
            <label>Цвет текста<input type="color" value={l.text_color||'#ffffff'} onChange={e=>update({...l,text_color:e.target.value})}/></label>
            <label>Фон<input type="color" value={l.bg_color||'#9146ff'} onChange={e=>update({...l,bg_color:e.target.value})}/></label>
          </>}
          {l.kind==='text'&&<><textarea value={l.text} onChange={e=>update({...l,text:e.target.value})}/>
            <input type="color" value={l.color||'#ffffff'} onChange={e=>update({...l,color:e.target.value})}/></>}
          {range('Масштаб',l.scale,.65,1.5,v=>update({...l,scale:v}))}
          {range('Непрозрачность',l.opacity,.05,1,v=>update({...l,opacity:v}))}
          {range('По горизонтали',l.x,0,1,v=>update({...l,x:v}))}
          {range('По вертикали',l.y,0,1,v=>update({...l,y:v}))}
          <label>Начало и конец, с</label><div className="row">{num(l.start,v=>update({...l,start:v}))}{num(l.end,v=>update({...l,end:v}))}</div>
          <label>Порядок {num(l.z_index,v=>update({...l,z_index:Math.round(v)}))}</label>
          <label>Анимация<select value={l.animation} onChange={e=>update({...l,animation:e.target.value})}>
            {(l.kind==='sticker'?cat.motion_effects.map((m:any)=>m.id):l.kind==='banner'?['none','fade_in','ease_out_slide','spring_pop']:
              ['none','fade_in','fade_out','slide_up','slide_left','bounce']).map((v:string)=><option key={v} value={v}>{({none:'Нет',fade_in:'Плавное появление',ease_out_slide:'Выезд',spring_pop:'Пружина',fade_out:'Затухание'} as Record<string,string>)[v]||v}</option>)}
          </select></label>
          <div className="row"><button onClick={duplicate}>Дублировать</button><button className="danger" onClick={remove}>Удалить</button></div>
        </fieldset><button onClick={()=>switchTool(tool)}>Назад к инструменту</button></>:<>
        {tool==='Монтаж'&&<>
          <label>Формат<select value={p.aspect} onChange={e=>frame({aspect:e.target.value,layout:e.target.value==='9:16'&&p.cam1_crop?'top_cam':'fit_16_9'})}>
            {cat.export_formats.map((f:any)=><option key={f.id} value={f.id}>{f.label}</option>)}</select></label>
          <p>Обрезка · {stamp(len)}</p>
          <div className="row"><button onClick={()=>attempt(()=>commit(cut(d,0,time)))}>Начать здесь</button>
            <button onClick={()=>attempt(()=>commit(cut(d,time,len)))}>Закончить здесь</button></div>
          <details><summary>Вырезать отрывок</summary>
            {num(cutA,setA)}{num(cutB,setB)}<button onClick={()=>attempt(()=>commit(cut(d,cutA,cutB)))}>Вырезать</button></details>
          <label>Зоны интерфейса<select value={d.safe_zone} onChange={e=>patch({safe_zone:e.target.value})}>
            <option value="tiktok">TikTok</option><option value="shorts">Shorts</option><option value="reels">Reels</option><option value="none">Нет</option></select></label>
          <button onClick={()=>run('check')}>Проверить перед экспортом</button>
        </>}
        {tool==='Кадрирование'&&<>
          <label><input type="checkbox" checked={d.locked} onChange={e=>patch({locked:e.target.checked,plan:{...p,framing:still}})}/> Зафиксировать композицию</label>
          <fieldset disabled={d.locked}>
          <div className="row"><button onClick={()=>run('camera')}>Найти камеру</button>
            <button aria-pressed={d.framing_mode==='stable'} onClick={()=>frame({add_zoom:false},'stable')}>Стабильное</button>
            <button aria-pressed={d.framing_mode==='auto'} onClick={()=>frame({framing:{...still,enable_dynamic_pan:true,enable_dynamic_composition:p.aspect==='9:16'&&!p.cam1_crop}},'auto')}>Авто</button></div>
          <label>Ручной макет<select value={p.layout} onChange={e=>frame({layout:e.target.value,add_zoom:false})}>
            {cat.layouts.map((s:any)=><option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
          {p.layout.includes('cam')||p.layout==='fixed_split'||p.layout==='freeform'?<>
            {!p.cam1_crop&&<p>Обведите камеру в области исходника. Для экспорта с камерой нужна подтверждённая область.</p>}
            {p.layout!=='circle_cam'&&p.layout!=='freeform'&&range('Верхняя часть',p.split_ratio||.33,.25,p.layout==='dual_cam'?.55:.65,v=>frame({split_ratio:v}))}
            <FreeformLayoutEditor sourceSize={[info.width,info.height]} aspect={p.aspect} layout={p.layout} cam1Crop={p.cam1_crop||fallback}
              cam2Crop={p.cam2_crop||fallback} regions={p.custom_regions}
              onChangeCam1Crop={r=>frame({cam1_crop:r})} onChangeCam2Crop={r=>frame({cam2_crop:r})}
              onChangeRegions={regs=>frame({custom_regions:regs.map(({id,x,y,w,h,fit})=>({id,x,y,w,h,fit:fit||'contain'}))})}/>
          </>:null}
          <details><summary>Область игры</summary>
            {['x','y','w','h'].map((k,i)=>{
              const crop=p.game_crop||{x:0,y:0,w:1,h:1}
              return <div key={k}>{range(['Слева','Сверху','Ширина','Высота'][i],crop[k],i<2?0:.21,1-crop[['w','h','x','y'][i]],v=>frame({game_crop:{...crop,[k]:v}}))}</div>
            })}
            <button onClick={()=>frame({game_crop:null,game_zoom:1})}>Сбросить область</button></details>
          </fieldset></>}
        {tool==='Баннеры'&&<>
          <input placeholder={info.author?.login||'Ник или текст'} value={manualName} onChange={e=>setName(e.target.value)}/>
          <label>Добавить логотип PNG<button disabled={logoBusy} onClick={()=>document.getElementById('upload-sticker')?.click()}>Загрузить стикер</button>
          <input id="upload-sticker" hidden type="file" accept="image/png" disabled={logoBusy} onChange={e=>{if(e.target.files?.[0])void upload(e.target.files[0],true)}}/></label>
          <div className="presets">{cat.banner_presets.map((b:any)=><button key={b.id} onClick={()=>addBanner(b)}>
            <img loading="lazy" src={'/api/studio/banners/preview/'+b.id+'?nick='+encodeURIComponent(manualName||b.platform)} alt={b.platform}/>
            {b.name||b.label||b.platform}</button>)}</div></>}
        {tool==='Текст'&&<button onClick={()=>insert('text',{text:'Ваш текст',x:.12,y:.42,width:.6,font_size:52,bg_enabled:true})}>Добавить текст</button>}
        {tool==='Стикеры'&&<>
          <button disabled={logoBusy} onClick={()=>document.getElementById('upload-sticker')?.click()}>Загрузить стикер</button>
          <input id="upload-sticker" hidden type="file" accept=".png,.jpeg,.jpg,.gif,.webp" disabled={logoBusy} onChange={e=>{if(e.target.files?.[0])void upload(e.target.files[0]);e.target.value=""}}/>
          <div className="presets">{stickers.map((s:any)=><button key={s.id} onClick={()=>insert('sticker',{preset:s.id,animation:s.default_effect||'pop',start:time>=len-.2?0:time,end:time>=len-.2?len:Math.min(len,time+4)})}>
            <img loading="lazy" src={s.asset_path?mediaUrl(s.asset_path):'/api/studio/stickers/preview/'+s.id} alt=""/>{s.name}</button>)}</div></>}
        {tool==='Субтитры'&&<>
          <label><input type="checkbox" checked={p.add_subtitles} onChange={e=>plan({add_subtitles:e.target.checked})}/> Показывать субтитры</label>
          <select value={p.subtitle_preset} onChange={e=>{
            const enable=p.add_subtitles||confirm('Субтитры выключены. Включить их сейчас?')
            plan({subtitle_preset:e.target.value,add_subtitles:enable})
          }}>{cat.subtitle_styles.map((s:any)=><option key={s.id} value={s.id}>{s.label}</option>)}</select>
          {range('Размер',p.subtitle_scale,.65,1.5,v=>plan({subtitle_scale:v}))}
          {range('От нижнего края',p.bottom??.265,.24,.65,v=>plan({bottom:v}))}
          <details><summary>Шрифт и цвет</summary>
            <select value={d.caption_style.font||''} onChange={e=>substyle('font',e.target.value||null)}>
              <option value="">Из стиля</option>{['Arial','Segoe UI','Tahoma','Verdana'].map(f=><option key={f}>{f}</option>)}</select>
            <input aria-label="Цвет" type="color" value={d.caption_style.color||'#ffffff'} onChange={e=>substyle('color',e.target.value)}/>
            {range('Обводка',d.caption_style.outline??3,0,12,v=>substyle('outline',v),1)}
            {range('Тень',d.caption_style.shadow??2,0,10,v=>substyle('shadow',v),1)}
            <label><input type="checkbox" checked={!!d.caption_style.background} onChange={e=>substyle('background',e.target.checked)}/> Подложка</label>
            <label><input type="checkbox" checked={d.censor} onChange={e=>patch({censor:e.target.checked})}/> Цензура при экспорте</label>
          </details>
          {!d.captions.length&&<p>Нет реплик. Распознайте речь из этого фрагмента или введите текст.</p>}
          <button onClick={()=>{if(!d.captions.length||confirm('Заменить реплики результатом локального распознавания?'))void run('speech')}}>Распознать речь</button>
          <button onClick={addLine}>Новая реплика здесь</button>
          {d.captions.map((c,i)=><div className="line" key={c.id}>
            <button onClick={()=>seek(c.start)}>{stamp(c.start)} – {stamp(c.end)}</button>
            <textarea value={c.text} onChange={e=>{
              const text=e.target.value,tokens=text.trim().split(/\s+/)
              replaceLine(c,{...c,text,words:tokens.length===c.words.length?c.words.map((w,j)=>({...w,word:tokens[j]})):[]})
            }}/>
            <div className="row">{num(c.start,v=>replaceLine(c,{...c,start:v,words:c.words.some(w=>w.end<=v)?[]:c.words.map(w=>({...w,start:Math.max(v,w.start)}))}))}
              {num(c.end,v=>replaceLine(c,{...c,end:v,words:c.words.some(w=>w.start>=v)?[]:c.words.map(w=>({...w,end:Math.min(v,w.end)}))}))}</div>
            <div className="row"><button onClick={()=>attempt(()=>replaceLine(c,...splitLine(c,time)))}>Разделить</button>
              {i<d.captions.length-1&&<button onClick={()=>{
                const next=d.captions[i+1]
                const merged={...c,end:next.end,text:c.text+' '+next.text,words:c.words.length&&next.words.length?[...c.words,...next.words]:[]}
                patch({captions:[...d.captions.slice(0,i),merged,...d.captions.slice(i+2)]})
              }}>Склеить</button>}
              <button onClick={()=>replaceLine(c)}>Удалить</button></div>
          </div>)}</>}
        {tool==='Эффекты'&&<>
          <label><input type="checkbox" checked={p.transition==='fade'} onChange={e=>plan({transition:e.target.checked?'fade':'none'})}/> Плавное появление и затухание</label>
          {p.layout==='fullscreen'?<label><input type="checkbox" checked={p.add_zoom} onChange={e=>plan({add_zoom:e.target.checked})}/> Приблизить на 5%</label>:
            <p>Зум доступен в макете «На весь экран».</p>}
          <button onClick={()=>run('preview')}>Посмотреть с эффектами</button></>}
        {tool==='Звук'&&<>
          {range('Громкость',p.mix.volume_gain,.1,2,v=>mix({volume_gain:v}))}
          <label><input type="checkbox" checked={p.mix.normalize_audio} onChange={e=>mix({normalize_audio:e.target.checked})}/> Выровнять громкость</label>
          <label><input type="checkbox" checked={p.mix.denoise_audio} onChange={e=>mix({denoise_audio:e.target.checked})}/> Снизить шум</label>
          <h4>Музыка</h4>
          {info.music?.length?<><select aria-label="Музыкальная дорожка" value={d.music||''} onChange={e=>{
            if(!e.target.value||confirm('Подтверждаете право использовать эту музыку?'))patch({music:e.target.value||null})
          }}><option value="">Без музыки</option>{info.music.map((m:string)=><option key={m}>{m}</option>)}</select>
          {d.music&&range('Громкость музыки',d.music_volume,.02,.5,v=>patch({music_volume:v}))}</>:<small>Нет разрешённых записей в библиотеке музыки.</small>}
          <h4>Звуковые акценты</h4>
          {p.mix.cues.map((c,i)=><div key={i} className="row">{c.style}{num(c.at,v=>mix({cues:p.mix.cues.map(a=>a===c?{...a,at:v}:a)}))}
            <button onClick={()=>mix({cues:p.mix.cues.filter(a=>a!==c)})}>Убрать</button></div>)}
          {['whoosh','pop','impact','riser','ding'].map(style=><button key={style} disabled={p.mix.cues.length>=16||time>=len}
            onClick={()=>mix({cues:[...p.mix.cues,{at:time,style}]})}>+ {style}</button>)}</>}
        {tool==='Шаблоны'&&<>
          <button onClick={async()=>{
            const name=prompt('Имя шаблона формата, титров и звука')?.trim()
            if(!name)return
            try{
              const r=await api.saveTemplate({name,aspect:p.aspect,layout:p.layout,subtitle_preset:p.subtitle_preset,
                subtitle_scale:p.subtitle_scale,transition:p.transition,add_zoom:p.add_zoom,safe_zone_platform:d.safe_zone,
                normalize_audio:p.mix.normalize_audio,denoise_audio:p.mix.denoise_audio,
                overlays:d.layers.filter(o=>o.kind==='text'||o.kind==='image').map(o=>({...o,...o.style,
                  start_sec:o.start,duration_sec:o.end-o.start,timing_mode:o.start===0&&o.end===len?'full':'custom'}))} as any)
              setTpl([...tpl,r.template])
            }catch(e:any){report(e)}
          }}>Сохранить настройки как шаблон</button>
          {tpl.map(t=><button key={t.id} onClick={()=>applyTemplate(t)}>
            {t.name}</button>)}</>}
        {tool==='AI Director'&&<>
          <p>Локальные рекомендации для текущей нарезки</p>
          <form onSubmit={e=>{e.preventDefault();void director(command)}}><textarea placeholder="Например, сделай монтаж спокойнее" value={command} onChange={e=>setCommand(e.target.value)}/>
            <button>Применить</button></form>
          {['Оформить автоматически','Добавить Twitch-баннер','Подобрать субтитры','Исправить кадрирование','Сделать динамичнее','Сделать спокойнее','Проверить нарезку'].map(t=>
            <button key={t} onClick={()=>director(t)}>{t}</button>)}</>}
        </>}
      </aside>}
    </div>
    {!mode&&<StudioTimeline cid={cid} doc={d} time={time} active={selected} origin={info.origin}
      seek={seek} tool={switchTool} select={select} update={update} split={split}/>}
    </fieldset>
  </section>
}
