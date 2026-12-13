import {useEffect,useRef,useState} from 'react'
import {clamp,Doc,Layer,stamp,total,post} from './studioModel'
// Keep at most one decoded strip while switching between the proof and live views.
let cached:{key:string,pending:Promise<any>}|undefined
type Props={cid:string,doc:Doc,time:number,seek:(t:number)=>void,select:(l:Layer|null)=>void,active?:string,
  update:(l:Layer)=>void,tool:(t:string)=>void,split:()=>void,origin:number}
export function StudioTimeline({cid,doc:d,time,seek,select,active,update,tool,split,origin}:Props){
  const [zoom,setZoom]=useState(1),[ghost,setGhost]=useState<Layer|null>(null)
  const [strip,setStrip]=useState<any>()
  const [error,setError]=useState('')
  const drag=useRef<{layer:Layer,mode:string,x:number,width:number}|null>(null)
  const p=d.plan,len=total(p)
  const pct=(t:number)=>t*100/len+'%'
  const span=(a:number,b:number)=>({left:pct(a),width:pct(b-a)})
  const snap=(n:number)=>[0,len,time,...d.captions.flatMap(c=>[c.start,c.end])]
    .find(v=>Math.abs(v-n)<.08)??n
  useEffect(()=>{
    let stale=false
    const key=cid+':'+origin+':'+d.base_kind
    if(cached?.key!==key)cached={key,pending:post(cid+'/strip')}
    cached.pending.then(s=>{if(!stale)setStrip(s)}).catch(()=>{
      if(cached?.key===key)cached=undefined
      if(!stale)setError('Миниатюры и волна недоступны')
    })
    return ()=>{stale=true}
  },[cid,origin,d.base_kind])
  let start=0
  return <section className="tracks">
    <div className="row"><button onClick={split}>Разделить</button><span>Шкала · {stamp(len)}</span>
      <input type="range" min={1} max={8} step={.25} value={zoom} aria-label="Масштаб шкалы" onChange={e=>setZoom(+e.target.value)}/>
      <small>{error||'Перетащите слой или его края. Щелчок по шкале перемещает курсор.'}</small>
    </div>
    <div className="scroll"><div className="lanes" style={{width:zoom*100+'%'}} onClick={e=>{
      const r=e.currentTarget.getBoundingClientRect()
      seek((e.clientX-r.left)/r.width*len)
    }}>
      <div className="needle" style={{left:pct(time)}}/>
      <div className="ruler">{Array.from({length:Math.round(zoom*6)},(_,i)=><small key={i}>{stamp(i*len/Math.round(zoom*6))}</small>)}</div>
      <div className="lane video-track" onClick={()=>{select(null);tool('Монтаж')}}>
        {p.segments.map((s,i)=>{
          const a=start;start+=s.end-s.start
          const x=(s.start-origin)/(strip?.duration||1),w=(s.end-s.start)/(strip?.duration||1)
          return <div key={i} style={span(a,start)}>
            {strip&&<><img alt="" src={'data:image/jpeg;base64,'+strip.frames} style={{width:100/w+'%',left:-100*x/w+'%'}}/>
              <svg viewBox="0 0 300 30" preserveAspectRatio="none" style={{width:100/w+'%',left:-100*x/w+'%'}}>
                {strip.peaks.map((v:number,j:number)=><path key={j} stroke="white" d={'M'+j+' '+(15-v*15)+'v'+30*v}/>)}</svg></>}
            <b>Видео {i+1}</b></div>
        })}
      </div>
      {p.cam1_crop&&<div className="lane"><button style={span(0,len)} onClick={()=>tool('Кадрирование')}>Камера · {p.layout}</button></div>}
      {p.add_subtitles&&<div className="lane">{d.captions.map(c=><button style={span(c.start,c.end)} key={c.id}
        title={c.text} onClick={e=>{e.stopPropagation();tool('Субтитры');seek(c.start)}}>{c.text}</button>)}</div>}
      {d.layers.slice().sort((a,b)=>b.z_index-a.z_index).map(l=>{
        const item=ghost?.id===l.id?ghost:l
        return <div className="lane" key={l.id}><button style={{...span(item.start,item.end),opacity:l.visible?1:.5}}
          aria-pressed={active===l.id} onClick={e=>e.stopPropagation()}
          onPointerDown={e=>{
            select(l)
            if(l.locked)return
            e.currentTarget.setPointerCapture(e.pointerId)
            drag.current={layer:l,mode:(e.target as HTMLElement).dataset.edge||'move',x:e.clientX,width:e.currentTarget.parentElement!.clientWidth}
          }}
          onPointerMove={e=>{
            const a=drag.current
            if(!a||l.id!==a.layer.id)return
            const dx=(e.clientX-a.x)*len/a.width, dur=l.end-l.start
            const t=clamp(snap(l.start+dx),0,len-dur)
            setGhost(a.mode==='left'?{...l,start:clamp(snap(l.start+dx),0,l.end-.1)}:
              a.mode==='right'?{...l,end:clamp(snap(l.end+dx),l.start+.1,len)}:{...l,start:t,end:t+dur})
          }}
          onPointerCancel={()=>{drag.current=null;setGhost(null)}}
          onPointerUp={()=>{if(ghost)update(ghost);else seek(l.start);setGhost(null);drag.current=null}}>
          <i data-edge="left"/>{l.locked?'🔒 ':''}{l.custom_text||l.nick||l.text||l.preset||'Логотип'}<i data-edge="right"/>
        </button></div>
      })}
      {(p.add_zoom||p.transition==='fade')&&<div className="lane"><button style={span(0,len)} onClick={()=>tool('Эффекты')}>{p.add_zoom?'Зум ':''}{p.transition==='fade'?'Появление и затухание':''}</button></div>}
      {d.music&&<div className="lane"><button style={span(0,len)} onClick={()=>tool('Звук')}>Музыка · {d.music}</button></div>}
      {!!p.mix.cues.length&&<div className="lane">{p.mix.cues.map((c,i)=><button key={i} style={{left:pct(c.at)}} onClick={()=>tool('Звук')}>{c.style}</button>)}</div>}
    </div></div>
  </section>
}
