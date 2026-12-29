/** One request, two marked branches. Each branch keeps its own last evidence, time and next step.
 * Gateway state machine only: in-memory SQLite and a controlled clock.
 */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const digest=t=>createHash('sha256').update(t).digest('base64url')
const roles={atlas:'research',iris:'review',quill:'editor'}

function lab(t,plan=['atlas','iris'],{ttl=300,mode='parallel'}={}) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...args)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)}
  const s=new Studio(sql,uid(),10_000_000,Object.keys(roles).map(id=>
    ({id,name:id,device:'sandbox',caps:['research','review','editor','listen']})))
  const x={now:1000}
  const call=(who,m)=>s.handle(who,m,digest(JSON.stringify(m)),x.now,[])
  const room=call('me',{op:'new',key:uid(),title:'分支',kind:'group',
    members:Object.entries(roles).map(([id,role])=>({id,role,wake:true}))})
  const root=call('me',{op:'post',key:uid(),...room,body:'虚构委托',plan,mode,ttl,parent:null}).id
  const view=(who='me')=>call(who,{op:'view',room:room.room,before:null})
  const ids=Object.fromEntries(view().jobs.map(j=>[j.bot,j.id]))
  const attempts={}
  return Object.assign(x,{s,call,room,root,view,ids,
    tick:ms=>{x.now+=ms;s.expire(x.now)},
    ack:who=>call(who,{op:'ack',ids:[root]}),
    // An older device claims without promising to ask again. Its start stays unrecorded.
    old:who=>call(who,{op:'claim',job:ids[who],attempt:attempts[who]??=uid()}),
    claim:who=>call(who,{op:'claim',job:ids[who],attempt:attempts[who]??=uid(),guarded:true}),
    clear:who=>call(who,{op:'start',job:ids[who],attempt:attempts[who]}),
    run:who=>{x.claim(who);return x.clear(who)},
    packet:(who,outcome='done',type='facts')=>({op:'finish',job:ids[who],attempt:attempts[who],outcome,
      result:outcome==='done'?{body:who+' 标记 '+ids[who],data:{type}}:null}),
    seen:who=>{
      const j=view().jobs.find(j=>j.bot===who)
      return [j.state,j.progress.last,j.progress.at,j.progress.confirmed,j.progress.next]
    }})
}

test('stored, delivered and claimed are separate evidence, and none of them is an outcome',t=>{
  const x=lab(t)
  assert.deepEqual(x.seen('atlas'),['queued','stored',1000,false,'await_device'])
  x.now=2000;x.ack('atlas')
  assert.deepEqual(x.seen('atlas'),['queued','delivered',2000,false,'await_start'])
  x.now=3000;x.claim('atlas')
  assert.deepEqual(x.seen('atlas'),['running','claimed',3000,false,'await_clearance'])
  x.now=3500;x.clear('atlas')
  assert.deepEqual(x.seen('atlas'),['running','cleared',3500,false,'await_reply'])
  // The other branch has not moved.
  assert.deepEqual(x.seen('iris'),['queued','stored',1000,false,'await_device'])
  x.now=4000;x.call('atlas',x.packet('atlas'))
  assert.deepEqual(x.seen('atlas'),['done','replied',4000,true,null])
  assert.deepEqual(x.seen('iris'),['queued','stored',1000,false,'await_device'])
})

test('a silent branch ends unknown at its last evidence while the other stays complete, and a late reply changes nothing',t=>{
  const x=lab(t)
  for(const who of ['atlas','iris']) x.ack(who)
  x.now=5000;x.run('atlas')
  x.now=6000;x.run('iris');x.call('iris',x.packet('iris'))
  x.tick(120_000)
  assert.deepEqual(x.seen('atlas'),['unknown','cleared',5000,false,'check_device'])
  assert.deepEqual(x.seen('iris'),['done','replied',6000,true,null])
  const before=x.view()
  assert.throws(()=>x.call('atlas',x.packet('atlas')),/unavailable/)
  assert.equal(x.call('iris',x.packet('iris')).duplicate,true)
  assert.throws(()=>x.call('iris',x.packet('iris','unknown')),/already_final/)
  assert.deepEqual(x.view(),before)
  assert.equal(before.messages.length,2)
})

test('expired work says whether it was ever delivered and that no device was allowed to start',t=>{
  const x=lab(t,undefined,{ttl:5})
  x.now=2000;x.ack('atlas')
  x.tick(5000)
  assert.deepEqual(x.seen('atlas'),['expired','delivered',2000,true,'not_run'])
  assert.deepEqual(x.seen('iris'),['expired','stored',1000,true,'not_run'])
  assert.throws(()=>x.claim('atlas'),/unavailable/)
})

test('a refusal, a reported failure and a reported unknown are not shown as a usable answer',t=>{
  const x=lab(t,['atlas','iris','quill'])
  for(const who of Object.keys(roles)){x.ack(who);x.run(who)}
  x.now=7000
  x.call('atlas',x.packet('atlas','done','refused'))
  x.call('iris',x.packet('iris','failed'))
  x.call('quill',x.packet('quill','unknown'))
  // A refusal is final, but it is neither an answer nor a conclusion.
  assert.deepEqual(x.seen('atlas'),['done','refused',7000,true,'read_refusal'])
  assert.equal(x.view().jobs[0].progress.answered,false)
  assert.deepEqual(x.seen('iris'),['failed','reported',7000,true,'review_failure'])
  assert.deepEqual(x.seen('quill'),['unknown','reported',7000,false,'check_device'])
})

test('missing or conflicting evidence stays an answer without a result, unlike a refusal',t=>{
  for(const type of ['missing','conflict']) {
    const x=lab(t)
    x.ack('atlas');x.run('atlas');x.call('atlas',x.packet('atlas','done',type))
    assert.deepEqual(x.seen('atlas'),['done','replied',1000,true,'read_reason'])
  }
})

test('cancelling separates a branch that may have run from one that never started',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.run('atlas')
  x.now=3000;x.call('me',{op:'cancel',key:uid(),...x.room,id:x.root})
  assert.deepEqual(x.seen('atlas'),['cancelled','cleared',2000,false,'check_device'])
  assert.deepEqual(x.seen('iris'),['cancelled','stored',1000,true,'not_run'])
})

test('a claim that was never cleared ends confirmed as not run, however it ends',t=>{
  for(const end of [x=>x.call('me',{op:'cancel',key:uid(),...x.room,id:x.root}),
    x=>x.call('me',{op:'member',key:uid(),...x.room,bot:'atlas',role:'research',wake:false}),x=>x.tick(120_000)]) {
    const x=lab(t)
    x.now=2000;x.ack('atlas');x.claim('atlas');x.now=3000;end(x)
    const [state,...rest]=x.seen('atlas')
    assert.match(state,/cancelled|expired/)
    assert.deepEqual(rest,['claimed',2000,true,'not_run'])
  }
})

test('a claim by an older device says its start was not recorded, and stays uncertain when it ends',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.old('atlas')
  assert.deepEqual(x.seen('atlas'),['running','claimed',2000,false,'start_unrecorded'])
  x.call('me',{op:'cancel',key:uid(),...x.room,id:x.root})
  assert.deepEqual(x.seen('atlas'),['cancelled','claimed',2000,false,'check_device'])
})

test('steps behind a failed one point back to it instead of claiming their own failure',t=>{
  const x=lab(t,['atlas','iris'],{mode:'sequence'})
  assert.equal(x.seen('iris')[4],'await_previous')
  x.ack('atlas');x.run('atlas');x.call('atlas',x.packet('atlas','failed'))
  assert.deepEqual(x.seen('iris').slice(3),[true,'see_previous'])
})

test('a member whose access was narrowed reads no other result, not even by replaying its accepted claim',t=>{
  const x=lab(t,['atlas','iris'],{mode:'sequence'})
  x.ack('atlas');x.run('atlas');x.call('atlas',x.packet('atlas'))
  x.ack('iris')
  const secret=x.view().messages[1].body
  assert.equal(x.claim('iris').previous[0].body,secret)
  x.clear('iris')
  // Losing execution rights ends the claim. Leaving the room ends every read.
  let r=x.call('me',{op:'member',key:uid(),...x.room,bot:'iris',role:'review',wake:false})
  assert.throws(()=>x.claim('iris'),/policy/)
  r=x.call('me',{op:'member',key:uid(),...r,bot:'iris',role:null,wake:false})
  assert.throws(()=>x.view('iris'),/room_unavailable/)
  assert.throws(()=>x.claim('iris'),/room_unavailable/)
  assert.deepEqual([x.s.pending('iris').messages,x.s.pending('iris').jobs],[[],[]])
  x.call('me',{op:'member',key:uid(),...r,bot:'iris',role:'review',wake:true})
  assert.throws(()=>x.claim('iris'),/unavailable/)
  assert.ok(!JSON.stringify([x.view('iris'),x.s.pending('iris')]).includes(secret))
  // The owner still sees which branch finished and which may have started.
  assert.deepEqual(['atlas','iris'].map(who=>x.seen(who)[4]),[null,'check_device'])
})

test('members never see the delivery evidence of other branches',t=>{
  const x=lab(t)
  for(const who of ['atlas','iris']){x.ack(who);x.run(who)}
  const [own,other]=x.view('atlas').jobs
  assert.ok(![own,other].some(j=>'progress' in j))
  assert.equal(own.start,'cleared')
  assert.ok(!['cleared','began','start'].some(k=>k in other))
})

test('a group request partly received and partly answered keeps both counts, each from its own total',t=>{
  const x=lab(t)
  const both=()=>{
    const v=x.view(),{receipt}=v.messages.find(m=>m.id===x.root)
    return [receipt.state,receipt.acked,receipt.total,receipt.reasons,v.jobs.map(j=>j.progress.answered)]
  }
  x.ack('atlas');x.run('atlas');x.call('atlas',x.packet('atlas'))
  assert.deepEqual(both(),['waiting',1,3,[],[true,false]])
  // quill is in the room but was not asked. It counts as a recipient, never as a branch.
  x.ack('quill')
  x.call('me',{op:'member',key:uid(),...x.room,bot:'iris',role:null,wake:false})
  assert.deepEqual(both(),['partial',2,3,['removed'],[true,false]])
  assert.deepEqual(x.seen('atlas'),['done','replied',1000,true,null])
  assert.deepEqual(x.seen('iris'),['cancelled','stored',1000,true,'not_run'])
})
