// Node 22 --experimental-strip-types. No browser, profile or media dependencies.
import assert from 'node:assert/strict'
import {cut,locate,splitLine,splitVideo,total} from '../frontend/src/components/studioModel.ts'
const plan={segments:[{start:800,end:810}],mix:{cues:[{at:4,style:'pop'},{at:8,style:'ding'}]},framing:{}}
const cue={id:'a',text:'раз два',start:5,end:7,words:[
  {word:'раз',start:5.1,end:5.5},{word:'два',start:6.25,end:6.8}]}
const d={plan,layers:[{id:'one',start:1,end:9},{id:'cut',start:3.3,end:4}],captions:[cue]}
const separated=splitVideo(d,3)
assert.equal(total(separated.plan),10)
assert.equal(locate(separated.plan.segments,3).source,803)
const next=cut(d,3,5)
assert.equal(total(next.plan),8)
assert.equal(locate(next.plan.segments,3).source,805)
assert.deepEqual(next.layers,[{id:'one',start:1,end:7}])
assert.deepEqual(next.plan.mix.cues,[{at:6,style:'ding'}])
assert.equal(next.captions[0].words[1].start,4.25)
const halves=splitLine(next.captions[0],4)
assert.equal(halves[0].text,'раз')
assert.equal(halves[1].words[0].start,4.25)
assert.notEqual(halves[0].id,halves[1].id)
assert.throws(()=>cut(d,0,10))
assert.equal(d.plan.segments[0].start,800)
assert.equal(d.layers.length,2)
console.log('Studio timeline assertions passed')
