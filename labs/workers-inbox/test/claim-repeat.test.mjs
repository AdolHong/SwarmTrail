/** Q8. A device repeats its claim before each later step to learn whether it still holds. That lookup may not change the work.
 * Gateway state machine only: in-memory SQLite and a controlled clock. Every table is compared row by row. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const digest=t=>createHash('sha256').update(t).digest('base64url')
function lab(t){
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...args)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)}
  const s=new Studio(sql,uid(),10_000_000,['atlas','iris'].map(id=>({id,name:id,device:'sandbox',caps:['research','review','listen']})))
  const x={now:1000}
  const call=(who,m)=>s.handle(who,m,digest(JSON.stringify(m)),x.now,[])
  const room=call('me',{op:'new',key:uid(),title:'复核许可',kind:'group',
    members:[{id:'atlas',role:'research',wake:true},{id:'iris',role:'review',wake:true}]})
  const root=call('me',{op:'post',key:uid(),...room,body:'虚构委托',plan:['atlas'],mode:'sequence',ttl:300,parent:null}).id
  const job=call('me',{op:'view',room:room.room,before:null}).jobs[0].id
  call('atlas',{op:'ack',ids:[root]})
  const claim={op:'claim',job,attempt:uid(),guarded:true}
  const first=call('atlas',claim)
  call('atlas',{op:'start',job,attempt:claim.attempt})
  const rows=()=>Object.fromEntries(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all()
    .map(({name})=>[name,db.prepare(`SELECT * FROM ${name}`).all()]))
  return Object.assign(x,{call,room,root,job,claim,first,rows})
}

test('a repeated claim of running work returns the same lease and changes no row',t=>{
  const x=lab(t),before=x.rows()
  assert.ok(before.jobs.length&&before.clearance.length&&before.events.length&&'refusals' in before)
  for(let i=0;i<3;i++){
    x.now+=700
    const again=x.call('atlas',x.claim)
    assert.deepEqual([again.id,again.room,again.question.id,again.lease,again.cleared],[x.job,x.room.room,x.root,x.first.lease,1000])
    assert.deepEqual(x.rows(),before)
  }
  // Close to the end as well: the lease is not extended, and nobody else can take the work over.
  x.now=x.first.lease-1
  assert.equal(x.call('atlas',x.claim).lease,x.first.lease)
  assert.throws(()=>x.call('atlas',{...x.claim,attempt:uid()}),{message:'claimed'})
  assert.throws(()=>x.call('iris',x.claim),{message:'not_assigned'})
  assert.deepEqual(x.rows(),before)
  const [job]=x.rows().jobs
  assert.deepEqual([job.bot,job.attempt,job.started,job.lease,job.state],['atlas',x.claim.attempt,1000,x.first.lease,'running'])
  x.now=x.first.lease
  assert.throws(()=>x.call('atlas',x.claim),{message:'unavailable'})
  assert.deepEqual(x.rows(),before)
})

test('a refused repeat changes no row either, whatever took the right away',t=>{
  const cancel=x=>x.call('me',{op:'cancel',key:uid(),...x.room,id:x.root})
  const member=(role,wake)=>x=>x.call('me',{op:'member',key:uid(),...x.room,bot:'atlas',role,wake})
  const status=to=>x=>x.call('me',{op:'actor',key:uid(),bot:'atlas',name:'atlas',previous:'active',status:to})
  const wrong=x=>{x.claim={...x.claim,attempt:uid()}}
  for(const [end,reason] of [[cancel,'unavailable'],[member('research',false),'policy'],[member('review',true),'policy'],
    [member(null,false),'room_unavailable'],[status('paused'),'inactive'],[wrong,'claimed']]){
    const x=lab(t)
    x.now=2000;end(x)
    const before=x.rows()
    x.now=3000
    assert.throws(()=>x.call('atlas',x.claim),e=>e.message===reason,reason)
    assert.deepEqual(x.rows(),before)
  }
})
