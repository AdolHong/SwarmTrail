/** The owner's timeline of one delegated request: claim, clearance, start and submission beside rights changes. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const roles={atlas:'research',iris:'review',quill:'editor'}
function lab(t,plan=['atlas'],{ttl=300,mode='parallel'}={}) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const people=Object.keys(roles).map(id=>({id,name:id,device:'dev-'+id,caps:['research','review','editor','listen']}))
  const x={now:1000,db},space=uid(),attempts={}
  x.open=()=>{x.s=new Studio(sql,space,10_000_000,people)}
  x.open()
  x.call=(who,m)=>x.s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),x.now,[])
  const me=m=>x.call('me',m)
  x.room=me({op:'new',key:uid(),title:'委托',kind:'group',members:Object.entries(roles).map(([id,role])=>({id,role,wake:true}))})
  x.root=me({op:'post',key:uid(),...x.room,body:'虚构委托',plan,mode,ttl,parent:null}).id
  x.view=(who='me')=>x.call(who,{op:'view',room:x.room.room,before:null})
  const ids=x.ids=Object.fromEntries(x.view().jobs.map(j=>[j.bot,j.id]))
  x.member=(bot,change)=>{x.room=me({op:'member',key:uid(),...x.room,bot,role:roles[bot],wake:true,publish:false,...change})}
  x.actor=(status,previous,bot)=>{me({op:'actor',key:uid(),bot,name:bot,status,previous});x.room.rev++}
  x.cancel=()=>me({op:'cancel',key:uid(),...x.room,id:x.root})
  x.ack=who=>x.call(who,{op:'ack',ids:[x.root]})
  x.claim=(who,guarded=true)=>x.call(who,{op:'claim',job:ids[who],attempt:attempts[who]??=uid(),...(guarded?{guarded}:{})})
  x.clear=who=>x.call(who,{op:'start',job:ids[who],attempt:attempts[who]})
  x.finish=(who,extra={},outcome='done')=>x.call(who,{op:'finish',job:ids[who],attempt:attempts[who],outcome,
    result:outcome==='done'?{body:'虚构',data:{type:'facts'}}:null,...extra})
  x.line=()=>x.view().messages.find(m=>m.id===x.root).timeline
  // Compact form of the parts about work: time kind who detail
  x.brief=()=>x.line().filter(e=>!['sent','stored','push','ack','stop'].includes(e.kind)).map(e=>
    [e.at,e.kind,e.who,e.on??e.to??e.outcome??e.state??e.start,e.during?`${e.during.step}+${e.during.ms}:${e.during.start}`:'']
      .filter(v=>v!==undefined&&v!=='').join(' '))
  return x
}

test('wake right revoked 2 s after the claim: the entry says so, and that it never started',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas')
  x.now=3000;x.claim('atlas')
  x.now=5000;x.member('atlas',{wake:false})
  assert.deepEqual(x.brief(),['3000 claim atlas','5000 wake atlas false claim+2000:none','5000 end atlas cancelled',' began atlas none'])
  const [,change]=x.line().filter(e=>['claim','wake'].includes(e.kind))
  assert.deepEqual([change.by,change.clock,change.device],['me','gateway','dev-atlas'])
  // Granting it again is on record and restarts nothing.
  x.now=6000;x.member('atlas',{})
  assert.ok(x.brief().includes('6000 wake atlas true'))
  assert.throws(()=>x.clear('atlas'),/unavailable/)
})

test('claim, clearance, the device start and submission are four entries, each on its own clock',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas')
  x.now=3000;x.claim('atlas')
  x.now=4000;x.clear('atlas')
  x.now=9000;x.finish('atlas',{began:999_999})
  x.now=9500;x.member('atlas',{wake:false})
  assert.deepEqual(x.brief(),['3000 claim atlas','4000 clear atlas','999999 began atlas began','9000 submit atlas done','9500 wake atlas false'])
  assert.deepEqual(x.line().filter(e=>e.kind==='began').map(e=>[e.clock,e.device]),[['device','dev-atlas']])
})

test('a repeated claim, clearance or submission keeps the first time and adds no entry',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.claim('atlas');x.clear('atlas')
  x.now=3000;x.claim('atlas');x.clear('atlas');x.finish('atlas')
  x.now=4000;assert.equal(x.finish('atlas').duplicate,true)
  assert.deepEqual(x.brief(),['2000 claim atlas','2000 clear atlas','3000 submit atlas done',' began atlas cleared'])
})

test('cleared, then revoked: the start may have happened and stays open, never guessed',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.claim('atlas')
  x.now=3000;x.clear('atlas')
  x.now=4500;x.actor('paused','active','atlas')
  assert.deepEqual(x.brief(),['2000 claim atlas','3000 clear atlas','4500 status atlas paused clear+1500:cleared',
    '4500 end atlas cancelled',' began atlas cleared'])
})

test('role change and removal between claim and start are told apart',t=>{
  for(const [change,kind] of [[{role:'review'},'role'],[{role:null,wake:false},'wake']]) {
    const x=lab(t)
    x.now=2000;x.ack('atlas');x.claim('atlas')
    x.now=3000;x.member('atlas',change)
    const [e]=x.line().filter(e=>e.kind===kind)
    assert.deepEqual(e.during,{step:'claim',ms:1000,start:'none'})
    assert.equal(!!e.left,change.role===null)
    if(kind==='role') assert.deepEqual([e.from,e.to],['research','review'])
  }
})

test("another member's change that stopped this work is shown as the cause; one that did not is left out",t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.claim('atlas')
  x.now=3000;x.member('quill',{wake:false})
  assert.deepEqual(x.brief(),['2000 claim atlas','3000 wake quill false','3000 end atlas cancelled claim+1000:none',' began atlas none'])
  x.now=4000;x.member('iris',{wake:false})
  assert.ok(!x.brief().some(s=>s.includes('iris')))
})

test('the end says what ended it: lease, waiting time, cancellation or an earlier step',t=>{
  const lost=lab(t);lost.now=2000;lost.ack('atlas');lost.claim('atlas');lost.clear('atlas');lost.now=122_000;lost.s.expire(lost.now)
  assert.equal(lost.brief()[2],'122000 end atlas unknown clear+120000:cleared')
  const idle=lab(t,undefined,{ttl:5});idle.now=6000;idle.s.expire(idle.now)
  assert.deepEqual(idle.brief(),['6000 end atlas expired'])
  const stop=lab(t);stop.now=2000;stop.cancel()
  assert.equal(stop.line().find(e=>e.kind==='end').reason,'owner')
  const chain=lab(t,['atlas','iris'],{mode:'sequence'})
  chain.now=2000;chain.ack('atlas');chain.claim('atlas');chain.clear('atlas');chain.finish('atlas',{},'failed')
  assert.deepEqual(chain.brief().slice(2),['2000 submit atlas failed','2000 end iris skipped',' began atlas cleared'])
})

test('events in one instant keep their order, also after a restart',t=>{
  const x=lab(t,['atlas','iris'])
  x.now=2000
  for(const who of ['iris','atlas']){x.ack(who);x.claim(who)}
  x.clear('iris');x.finish('iris',{began:1});x.member('atlas',{wake:false})
  const seen=x.brief()
  assert.deepEqual(seen,['2000 claim iris','2000 claim atlas','2000 clear iris','1 began iris began','2000 submit iris done',
    '2000 wake atlas false claim+0:none','2000 end atlas cancelled',' began atlas none'])
  x.open()
  assert.deepEqual(x.brief(),seen)
})

test('an older device leaves clearance and start unrecorded, and a revocation then settles nothing',t=>{
  const x=lab(t)
  x.now=2000;x.ack('atlas');x.claim('atlas',false)
  x.now=4000;x.member('atlas',{wake:false})
  assert.deepEqual(x.brief(),['2000 claim atlas','4000 wake atlas false claim+2000:unrecorded','4000 end atlas cancelled',
    ' clear atlas',' began atlas unrecorded'])
})

test('a refused submission is marked as refused, also when the database kept no events',t=>{
  const x=lab(t)
  x.ack('atlas');x.claim('atlas');x.clear('atlas')
  x.now=2000;x.finish('atlas',{result:{body:'超出范围',data:{type:'refused'}}})
  const submit=()=>x.line().find(e=>e.kind==='submit')
  assert.deepEqual([submit().at,submit().outcome,submit().answered,submit().refused],[2000,'done',false,true])
  x.db.exec("DELETE FROM events WHERE kind='submit'")
  assert.deepEqual([submit().at,submit().refused],[2000,true])
})

test('no member sees the timeline, the rights changes or the steps of other branches',t=>{
  const x=lab(t,['atlas','iris'])
  for(const who of ['atlas','iris']){x.ack(who);x.claim(who);x.clear(who)}
  x.finish('iris',{began:777_777})
  x.member('atlas',{wake:false})
  for(const who of ['atlas','quill']) {
    const seen=x.view(who),text=JSON.stringify(seen)
    assert.doesNotMatch(text,/timeline|\b777777\b|receipt|progress|"wake":false.*"wake":false/)
    for(const j of seen.jobs) if(j.bot!==who) assert.ok(!('start' in j))
  }
})
