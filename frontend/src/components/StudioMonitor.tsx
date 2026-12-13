import {forwardRef, useEffect, useImperativeHandle, useRef, useState} from 'react'
import {mediaUrl} from '../api'
import {clamp,Doc,Layer,locate,post,stamp,studio,total} from './studioModel'

export type Transport={seek:(t:number)=>void,toggle:()=>void}
type Props={doc:Doc,info:any,src:string,time:number,select:(l:Layer|null)=>void,active?:string,
  update:(l:Layer)=>void,onTime:(t:number)=>void,error:(msg:string)=>void,style:any}

function paint(canvas:HTMLCanvasElement,v:HTMLVideoElement,g:any,quality:number){
  if(v.readyState<2||!v.videoWidth||!v.videoHeight||!g)return
  const w=g.canvas_w,h=g.canvas_h
  if(canvas.width!==Math.round(w*quality)||canvas.height!==Math.round(h*quality)){
    canvas.width=Math.round(w*quality)
    canvas.height=Math.round(h*quality)
  }
  const ctx=canvas.getContext('2d')!
  ctx.setTransform(quality,0,0,quality,0,0)
  ctx.fillStyle='#080a0f'
  ctx.fillRect(0,0,w,h)
  function region(box:any,blur=false){
    const c=box.src_crop||{x:0,y:0,w:1,h:1}
    const sw=v.videoWidth*c.w,sh=v.videoHeight*c.h
    const scale=(box.fit==='contain'&&!blur?Math.min:Math.max)(box.w/sw,box.h/sh)
    const dw=sw*scale, dh=sh*scale
    ctx.save()
    ctx.beginPath()
    if(box.shape==='circle')ctx.arc(box.x+box.w/2,box.y+box.h/2,box.w/2,0,2*Math.PI)
    else ctx.rect(box.x,box.y,box.w,box.h)
    ctx.clip()
    if(blur)ctx.filter='blur(8px) brightness(65%)'
    ctx.drawImage(v,v.videoWidth*c.x,v.videoHeight*c.y,sw,sh,box.x+(box.w-dw)/2,box.y+(box.h-dh)/2,dw,dh)
    ctx.restore()
  }
  for(const [key,box] of Object.entries(g.boxes)){
    if(key==='game'&&g.layout_id==='top_cam')region(box,true)
    region(box,key==='bg')
  }
}

export const StudioMonitor=forwardRef<Transport,Props>(function StudioMonitor({doc:d,info,src,time,select,active,update,onTime,error,style},ref){
  const video=useRef<HTMLVideoElement>(null), canvas=useRef<HTMLCanvasElement>(null), box=useRef<HTMLDivElement>(null)
  const [g,setG]=useState(info.geometry), [guides,setGuides]=useState(true), [quality,setQuality]=useState(.5)
  const [zoom,setZoom]=useState(1),[playing,setPlaying]=useState(false)
  const [ghost,setGhost]=useState<Layer|null>(null)
  const drag=useRef<{l:Layer,x:number,y:number,resize:boolean}|null>(null)
  const span=useRef(0), clock=useRef(time), p=d.plan, length=total(p)
  const seek=(t:number)=>{
    const target=locate(p.segments,clamp(t,0,length))
    span.current=target.index
    clock.current=clamp(t,0,length)
    onTime(clock.current)
    if(video.current)video.current.currentTime=Math.max(0,target.source-info.origin)
  }
  function toggle(){
    const v=video.current!
    if(!v.paused)return v.pause()
    if(clock.current>=length-.03)seek(0)
    void v.play().catch(()=>error('Не удалось начать просмотр. Проверьте формат исходника.'))
  }
  useImperativeHandle(ref,()=>({seek,toggle}))
  const geometryKey=JSON.stringify([p.layout,p.aspect,p.cam1_crop,p.cam2_crop,p.game_crop,p.custom_regions,p.split_ratio,p.game_zoom])
  useEffect(()=>{
    let stale=false
    const timer=setTimeout(()=>post('geometry',{plan:p,width:info.width,height:info.height})
      .then(x=>{if(!stale)setG(x)}).catch(e=>{if(!stale)error(e.message)}),60)
    return ()=>{stale=true; clearTimeout(timer)}
  },[geometryKey])
  const spans=JSON.stringify(p.segments)
  useEffect(()=>{seek(clock.current)},[spans,src])
  useEffect(()=>{
    const v=video.current!
    let frame=0
    const draw=()=>{
      cancelAnimationFrame(frame)
      if(!canvas.current)return
      const s=p.segments[span.current]
      if(!s)return
      if(!v.seeking){
        const absolute=v.currentTime+info.origin
        const elapsed=p.segments.slice(0,span.current).reduce((a,r)=>a+r.end-r.start,0)
        if(absolute>=s.end-.012 && !v.paused){
          if(span.current===p.segments.length-1){v.pause();clock.current=length;onTime(length)}
          else seek(elapsed+s.end-s.start+.00001)
        }else{
          const now=clamp(elapsed+absolute-s.start,0,length)
          if(Math.abs(now-clock.current)>.03){clock.current=now;onTime(now)}
        }
        paint(canvas.current,v,g,quality)
        const picker=v.closest('.studio-mid')?.querySelector<HTMLCanvasElement>('.source-frame')
        if(picker&&v.readyState>=2)picker.getContext('2d')?.drawImage(v,0,0,picker.width,picker.height)
      }
      if(!v.paused)frame=requestAnimationFrame(draw)
    }
    let callback=0
    const refresh=()=>{
      draw()
      if(v.requestVideoFrameCallback){
        v.cancelVideoFrameCallback(callback)
        callback=v.requestVideoFrameCallback(()=>{if(v.paused)draw()})
      }
    }
    const observer=new ResizeObserver(()=>{if(v.paused)refresh()})
    observer.observe(box.current!)
    const events=['play','seeking','seeked','loadeddata','canplay','pause','resize']
    events.forEach(name=>v.addEventListener(name,refresh))
    draw()
    return ()=>{
      observer.disconnect()
      v.cancelVideoFrameCallback?.(callback)
      cancelAnimationFrame(frame)
      events.forEach(name=>v.removeEventListener(name,refresh))
    }
  },[g,quality,spans,src])
  const line=d.captions.find(c=>time>=c.start&&time<c.end)
  const cs=d.caption_style, css=style?.preview_css||{}
  const sz=({tiktok:[11,17,24,6],shorts:[10,16,22,6],reels:[12,16,23,6],none:[3,3,3,3]} as Record<string,number[]>)[d.safe_zone]
  const width=g.canvas_w,height=g.canvas_h
  return <section className="monitor">
    <video aria-hidden="true" tabIndex={-1} playsInline
      style={{position:'absolute',width:2,height:2,opacity:0,pointerEvents:'none'}} ref={video} src={src} preload="auto" onLoadedMetadata={()=>seek(clock.current)}
      onPlay={()=>setPlaying(true)} onPause={()=>setPlaying(false)}
      onError={()=>error('Нет изображения. Проверьте доступ к клипу и поддержку его кодека.')}/>
    <div className="stage">
      <div ref={box} className="screen" style={{aspectRatio:width+'/'+height,width:'min(100cqw,'+(100*width/height)+'cqh)',transform:'scale('+zoom+')'}}
        onPointerDown={()=>select(null)}>
        <canvas ref={canvas}/>
        {guides&&<div className="safe" style={{inset:sz.join('% ')+'%'}}/>}
        {ghost&&<div className="cross"/>}
        {p.add_subtitles&&line&&<div className="caption" style={{
          bottom:100*Math.max(sz[2]/100,p.bottom??.265)+'%',color:cs.color||css.text||'white',
          fontFamily:cs.font||style?.font,fontSize:((height>width?3.9:5.2)*p.subtitle_scale)+'cqh',
          background:cs.background?'#000a':'transparent',textTransform:style?.uppercase?'uppercase':'none',
          WebkitTextStroke:(cs.outline??2)*100/width+'cqw #111',textShadow:'0 '+(cs.shadow??2)*100/width+'cqw 2px #000'
        }}>{line.words.length?line.words.map((w,i)=><span key={i} style={time>=w.start&&time<w.end?
          {color:css.highlight||'#ffe600',background:css.pill}:undefined}>{w.word.trim()} </span>):line.text}</div>}
        {d.layers.map(raw=>{
          const l=ghost?.id===raw.id?ghost:raw
          if(!l.visible||l.start>time||time>=l.end)return null
          const banner=l.kind==='banner', sticker=l.kind==='sticker', centered=banner||sticker
          const url=banner?studio+'banner.png?'+new URLSearchParams({preset:l.preset!,nick:l.custom_text||l.nick||'',aspect:p.aspect,
            scale:String(l.scale),bg_color:l.bg_color||'',text_color:l.text_color||''}):
            sticker?(info.assets[l.preset!]?mediaUrl(info.assets[l.preset!]):'/api/studio/stickers/preview/'+l.preset):mediaUrl(l.image_path)
          return <div key={l.id} className={'surface '+(active===l.id?'chosen':'')}
            style={{left:centered?'clamp(var(--half-w,0px),'+l.x*100+'%,100% - var(--half-w,0px))':l.x*100+'%',
              top:centered?'clamp(var(--half-h,0px),'+l.y*100+'%,100% - var(--half-h,0px))':l.y*100+'%',
              transform:centered?'translate(-50%,-50%)':undefined,
              zIndex:1100+l.z_index,opacity:l.opacity,width:centered?'auto':100*(l.width||.45)*l.scale+'%',
              color:l.color, fontSize:(l.font_size||44)*l.scale*100/width+'cqw',background:l.kind==='text'&&l.bg_enabled?(l.bg_color||'#080a0fbc'):undefined}}
            onPointerDown={e=>{
              e.stopPropagation();select(l)
              if(l.locked)return
              e.currentTarget.setPointerCapture(e.pointerId)
              drag.current={l,x:e.clientX,y:e.clientY,resize:(e.target as HTMLElement).tagName==='I'}
            }}
            onPointerMove={e=>{
              const a=drag.current
              if(!a||a.l.id!==l.id)return
              const rect=box.current!.getBoundingClientRect()
              const dx=(e.clientX-a.x)/rect.width,dy=(e.clientY-a.y)/rect.height
              const snap=(n:number)=>Math.abs(n-.5)<.013?.5:clamp(n)
              setGhost(a.resize?{...a.l,scale:clamp(a.l.scale+dx*3,.65,1.5)}:{...a.l,x:snap(a.l.x+dx),y:snap(a.l.y+dy)})
            }}
            onPointerCancel={()=>{drag.current=null;setGhost(null)}}
            onPointerUp={()=>{if(ghost)update(ghost);drag.current=null;setGhost(null)}}>
            {l.kind==='text'?l.text:<img key={centered?[url,l.scale,width,height].join('|'):url} draggable={false} src={url} alt={l.nick||l.preset||'Логотип'}
              style={{width:centered?undefined:'100%'}} onLoad={e=>{if(centered){
                const img=e.currentTarget
                const size=Math.max(64,Math.round(Math.floor(Math.min(width,height)*.16)*l.scale))
                const custom=sticker&&!!info.assets[l.preset!]
                const ratio=img.naturalWidth/img.naturalHeight
                const w=banner?img.naturalWidth:custom?Math.round(size*Math.min(1,ratio)):ratio>2?Math.round(size*2.15):size
                const h=banner?img.naturalHeight:custom?Math.round(size/Math.max(1,ratio)):ratio>2?Math.round(size*.68):size
                const margin=banner?12:16
                img.style.width=100*w/width+'cqw'
                img.style.height=100*h/height+'cqh'
                img.parentElement!.style.setProperty('--half-w',(w/2+margin)*100/width+'cqw')
                img.parentElement!.style.setProperty('--half-h',(h/2+margin)*100/height+'cqh')
              }}}
              onError={()=>error('Слой не загрузился. Проверьте текст или замените файл.')}/>}
            {active===l.id&&!l.locked&&<i/>}
          </div>
        })}
      </div>
    </div>
    <div className="row">
      <button onClick={toggle}>{playing?'Пауза':'Играть'}</button>
      <input type="range" aria-label="Перемотка" min={0} max={length} step={.01} value={time} onChange={e=>seek(+e.target.value)}/>
      <output>{stamp(time)} / {stamp(length)}</output>
      <button aria-pressed={guides} onClick={()=>setGuides(!guides)}>Зоны</button>
      <select aria-label="Масштаб" value={zoom} onChange={e=>setZoom(+e.target.value)}>{[.75,1,1.25,1.5].map(x=><option key={x} value={x}>{x*100}%</option>)}</select>
      <select aria-label="Качество просмотра" value={quality} onChange={e=>setQuality(+e.target.value)}>
        <option value="0.25">Лёгкий</option><option value="0.5">Обычный</option><option value="1">Полный</option></select>
      <button onClick={()=>document.fullscreenElement?document.exitFullscreen():box.current?.closest('.monitor')?.requestFullscreen()}>На весь экран</button>
    </div>
    <small>Живой монтаж · Анимацию, шрифты, звук и динамическое кадрирование сверяйте в контрольном MP4.</small>
  </section>
})
