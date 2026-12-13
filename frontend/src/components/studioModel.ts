export type Span={start:number,end:number}
export type Line=Span & {id:string,text:string,words:(Span & {word:string})[]}
export type Layer=Span & {
  id:string,kind:'text'|'image'|'banner'|'sticker',x:number,y:number,scale:number,z_index:number,
  opacity:number,visible:boolean,locked:boolean,animation:string,preset?:string,nick?:string,custom_text?:string,
  text?:string,image_path?:string,width?:number,color?:string,bg_color?:string,text_color?:string,font_size?:number,
  style?:Record<string,unknown>,bg_enabled?:boolean
}
export type Plan={
  segments:Span[],layout:string,aspect:string,game_zoom:number|null,split_ratio:number|null,cam1_crop:any,cam2_crop:any,
  game_crop:any,custom_regions:any[],add_zoom:boolean,transition:string,add_subtitles:boolean,
  subtitle_scale:number,subtitle_preset:string,bottom:number|null,framing:Record<string,any>,
  mix:{normalize_audio:boolean,denoise_audio:boolean,volume_gain:number,cues:{style:string,at:number}[]}
}
export type Doc={schema_version:2,base_kind:'clean'|'baked',title:string,plan:Plan,layers:Layer[],captions:Line[],music?:string|null,music_volume:number,
  caption_style:Record<string,any>,safe_zone:string,framing_mode:string,locked:boolean,manual:string[],censor:boolean}
export const id=()=>crypto.randomUUID().replaceAll('-','')
export const total=(p:Plan)=>round(p.segments.reduce((n,s)=>n+s.end-s.start,0))
export const round=(n:number)=>Math.round(n*1e6)/1e6
export const clamp=(n:number,min=0,max=1)=>Math.max(min,Math.min(max,n))
export const stamp=(n:number)=>Math.floor(n/60)+':'+(n%60).toFixed(2).padStart(5,'0')
export const still={enable_dynamic_pan:false,enable_dynamic_composition:false,composition_segments:[]}
export function locate(spans:Span[],time:number){
  let offset=0
  for(const [index,s] of spans.entries()){
    if(time < offset+s.end-s.start-.000001 || index===spans.length-1)
      return {index,offset,source:clamp(s.start+time-offset,s.start,s.end)}
    offset+=s.end-s.start
  }
  throw Error('Нет видеодорожки')
}
export function splitVideo(d:Doc,t:number){
  const spans=d.plan.segments.slice()
  const {index,source}=locate(spans,t)
  const s=spans[index]
  if(source-s.start<.25||s.end-source<.25||spans.length>=32)throw Error('Для каждого фрагмента нужно хотя бы 0,25 с. Допускается до 32 фрагментов.')
  spans.splice(index,1,{...s,end:round(source)},{...s,start:round(source)})
  return {...d,plan:{...d.plan,segments:spans}}
}
export function cut(d:Doc,from:number,to:number){
  const length=total(d.plan),delta=round(to-from)
  if(from<0||to>length||delta<=0||length-delta<1)throw Error('После обрезки должна остаться хотя бы секунда.')
  const map=(n:number)=>round(n<=from?n:n>=to?n-delta:from)
  const remap=<T extends Span>(rows:T[])=>rows.map(r=>({...r,start:map(r.start),end:map(r.end)})).filter(r=>r.end-r.start>=.01)
  let pos=0
  const segments=d.plan.segments.flatMap(s=>{
    const a=pos
    pos+=s.end-s.start
    return [[a,Math.min(from,pos)],[Math.max(to,a),pos]].filter(([x,y])=>y-x>.00001)
      .map(([x,y])=>({start:round(s.start+x-a),end:round(s.start+y-a)}))
  })
  if(segments.length>32||segments.some(s=>s.end-s.start<.24999))throw Error('Проверьте границы. Минимальный отрывок — 0,25 с.')
  const cues=d.plan.mix.cues.filter(c=>c.at<from||c.at>=to).map(c=>({...c,at:map(c.at)}))
  const captions=remap(d.captions).map(c=>{
    const words=remap(c.words)
    return {...c,words,text:words.length?words.map(w=>w.word.trim()).join(' '):c.text}
  })
  return {...d,captions,layers:remap(d.layers),plan:{...d.plan,segments,mix:{...d.plan.mix,cues},
    framing:{...d.plan.framing,composition_segments:remap(d.plan.framing.composition_segments||[])}}}
}
export function splitLine(c:Line,time:number):Line[]{
  const tokens=c.words.length?c.words.map(w=>w.word.trim()):c.text.trim().split(/\s+/)
  if(tokens.length<2)throw Error('Для разделения нужно хотя бы два слова.')
  const k=clamp(c.words.length?c.words.filter(w=>w.start<time).length:Math.round(tokens.length/2),1,tokens.length-1)
  const at=c.words[k]?.start??(c.start+c.end)/2
  return [{...c,end:at,words:c.words.slice(0,k),text:tokens.slice(0,k).join(' ')},
    {...c,id:id(),start:at,words:c.words.slice(k),text:tokens.slice(k).join(' ')}]
}
export const studio='/api/native/studio/'
export async function post(url:string,body?:unknown){
  const res=await fetch(studio+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  if(!res.ok){
    const data=await res.json().catch(()=>({}))
    throw Error(typeof data.detail==='string'?data.detail:'Не удалось выполнить операцию. Проверьте доступ к файлам и повторите.')
  }
  return res.json()
}
