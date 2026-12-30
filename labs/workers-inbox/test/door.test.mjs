/** A device's word that its work under one claim has stopped. Gateway state machine only: in-memory SQLite, a controlled clock.
 * The word may confirm a stop once. It may never change a result, and nobody else's word may confirm anything. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const digest=t=>createHash('sha256').update(t).digest('base64url')
function lab(t,ttl=300,plan=['atlas']){
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...args)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)}
  const space=uid(),people=['atlas','iris'].map(id=>({id,name:id,device:'sandbox',caps:['research','review','listen']}))
  const s=new Studio(sql,space,10_000_000,people)
  const x={now:1000}
  const call=(who,m)=>s.handle(who,m,digest(JSON.stringify(m)),x.now,[])
  const room=call('me',{op:'new',key:uid(),title:'停止确认',kind:'group',
    members:[{id:'atlas',role:'research',wake:true},{id:'iris',role:'review',wake:true}]})
  const root=call('me',{op:'post',key:uid(),...room,body:'虚构委托',plan,mode:'sequence',ttl,parent:null}).id
  const view=()=>call('me',{op:'view',room:room.room,before:null})
  const job=view().jobs[0].id, attempt=uid()
  call('atlas',{op:'ack',ids:[root]})
  call('atlas',{op:'claim',job,attempt,guarded:true})
  const word=(more={})=>({op:'door',job,attempt,reads:1,requests:2,other:0,open:[],doubt:null,basis:'live',saved:1500,began:1200,...more})
  const rows=()=>Object.fromEntries(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all()
    .map(({name})=>[name,db.prepare(`SELECT * FROM ${name}`).all()]))
  const refuse=(who,m)=>{
    try { call(who,m); assert.fail('accepted') } catch(e) { if(e.code==='ERR_ASSERTION') throw e; s.refused(who,m,e.message,x.now); return e.message }
  }
  const status=to=>call('me',{op:'actor',key:uid(),bot:'atlas',name:'atlas',previous:s.person('atlas').status,status:to})
  return Object.assign(x,{s,sql,space,people,call,room,root,job,attempt,word,rows,view,refuse,status,
    start:()=>call('atlas',{op:'start',job,attempt}),
    cancel:()=>call('me',{op:'cancel',key:uid(),...room,id:root}),
    finish:()=>({op:'finish',job,attempt,outcome:'done',result:{body:'迟到的结果',data:{}},began:1200}),
    branch:()=>view().jobs[0]})
}

test('the word of the claiming device is kept once, beside the refusal, and changes no result',t=>{
  const x=lab(t);x.start();x.now=2000;x.cancel()
  assert.equal(x.refuse('atlas',x.finish()),'unavailable')
  const before=x.rows(),was=x.branch()
  assert.equal(was.door,null)
  x.now=3000
  assert.equal(x.s.door('atlas',x.word(),x.now),'new')
  const after=x.rows()
  for(const name of Object.keys(before)) if(name!=='refusals') assert.deepEqual(after[name],before[name],name)
  assert.deepEqual(after.refusals.filter(r=>r.job!=='door:'+x.job),before.refusals)
  assert.equal(after.refusals.length,before.refusals.length+1)
  const now=x.branch()
  assert.deepEqual({...now,door:null},was)
  assert.deepEqual(now.door,{reads:1,requests:2,other:0,open:[],doubt:null,basis:'live',saved:1500,began:1200,at:3000})
  // The same word again is on record. Another one is not, and the first stays.
  x.now=4000
  assert.equal(x.s.door('atlas',x.word(),x.now),true)
  assert.equal(x.s.door('atlas',x.word({reads:0}),x.now),false)
  assert.equal(x.refuse('atlas',x.finish()),'unavailable')
  assert.deepEqual(x.rows(),after)
})

test('paused and revoked members can say it, and nothing else',t=>{
  for(const to of ['paused','revoked']){
    const x=lab(t);x.start();x.now=2000;x.status(to)
    for(const m of [{op:'view',room:null,before:null},{op:'claim',job:x.job,attempt:x.attempt,guarded:true},{op:'ack',ids:[x.root]}])
      assert.throws(()=>x.call('atlas',m),{message:'inactive'})
    assert.equal(x.s.door('atlas',(({began,...w})=>({...w,reads:0,requests:0}))(x.word()),x.now),'new')
    const j=x.branch()
    assert.deepEqual([j.state,j.reply,j.acted,j.start,j.door.reads],['cancelled',null,'unknown','cleared',0])
  }
})

test('a wrong claim, another member, running or finished work and a review confirm nothing',t=>{
  const x=lab(t);x.start()
  const same=(run,want)=>{const before=x.rows();if(want instanceof Object) assert.throws(run,want);else assert.equal(run(),want);assert.deepEqual(x.rows(),before)}
  same(()=>x.s.door('atlas',x.word(),x.now),{message:'not_ended'})
  x.now=2000;x.cancel()
  same(()=>x.s.door('atlas',x.word({attempt:uid()}),x.now),false)
  same(()=>x.s.door('atlas',x.word({job:uid()}),x.now),false)
  same(()=>x.s.door('iris',x.word(),x.now),false)
  for(const bad of [{reads:-1},{reads:1.5},{reads:'1'},{open:[9]},{open:[1,1]},{open:[1,2,3]},{doubt:7},{basis:'sure'},{saved:0},{began:0},{extra:1},{v:1},{v:3},{v:'2'}])
    same(()=>x.s.door('atlas',x.word(bad),x.now),{message:'invalid_request'})
  // It asked for the start again and was refused, so it had done nothing. A later count of steps contradicts that.
  assert.equal(x.refuse('atlas',{op:'start',job:x.job,attempt:x.attempt}),'unavailable')
  same(()=>x.s.door('atlas',x.word(),x.now),{message:'door_mismatch'})
  const done=lab(t);done.start();done.call('atlas',done.finish())
  const kept=done.rows()
  assert.equal(done.s.door('atlas',done.word(),done.now),false)
  assert.deepEqual(done.rows(),kept)
  const never=lab(t);never.cancel()
  assert.equal(never.s.door('atlas',never.word(),never.now),false)
  const review=lab(t);review.start()
  review.sql.exec(`UPDATE messages SET data='{"mode":"delegate"}' WHERE id='${review.root}'`)
  review.cancel()
  assert.equal(review.s.door('atlas',review.word(),review.now),false)
  assert.equal(review.rows().refusals.length,0)
})

test('after the end of a lease the word is kept, and the outcome stays unknown, also when nothing was done',t=>{
  for(const steps of [{},{reads:0,requests:0,began:null}]){
    const x=lab(t,10);x.start();x.now=20_000;x.s.expire(x.now)
    assert.equal(x.branch().state,'unknown')
    const {began,...w}=x.word(steps)
    assert.equal(x.s.door('atlas',began===null?w:{...w,began},x.now),'new')
    assert.deepEqual([x.branch().state,x.branch().door.at],['unknown',20_000])
  }
})

test('no word, valid, repeated or made up, writes anything but its own row',t=>{
  // Every way a job can stand when the word comes, with the later step that waits for it.
  const ways={
    cancelled:x=>x.cancel(),
    'start refused':x=>{x.cancel();x.refuse('atlas',{op:'start',job:x.job,attempt:x.attempt})},
    'late result refused':x=>{x.cancel();x.refuse('atlas',x.finish())},
    'cannot tell, refused':x=>{x.cancel();x.refuse('atlas',{op:'finish',job:x.job,attempt:x.attempt,outcome:'unknown',result:null})},
    lapsed:x=>{x.now=20_000;x.s.expire(x.now)},
    'lapsed, start refused':x=>{x.now=20_000;x.s.expire(x.now);x.refuse('atlas',{op:'start',job:x.job,attempt:x.attempt})},
    'lapsed, cannot tell':x=>{x.now=20_000;x.s.expire(x.now);x.refuse('atlas',{op:'finish',job:x.job,attempt:x.attempt,outcome:'unknown',result:null})},
    paused:x=>x.status('paused'),revoked:x=>x.status('revoked')}
  const {began,...zero}=lab(t).word({reads:0,requests:0})
  let kept=0
  for(const [name,end] of Object.entries(ways)) for(const said of [zero,{...zero,basis:'saved'},{...zero,basis:'none'},{},{open:[3]},{open:[3],doubt:3},{open:[3],doubt:3,basis:'saved',v:2},{open:[1]},{began:1}]){
    const x=lab(t,10,['atlas','iris'])
    x.start();x.now=2000;end(x);x.now+=1000
    const before=x.rows(),was=x.view().jobs,own=r=>r.job==='door:'+x.job
    const word={...(said.basis?said:x.word(said)),job:x.job,attempt:x.attempt}
    for(const m of [word,word,{...word,reads:word.reads+1},{...word,saved:1},{...word,attempt:uid()},{...word,job:uid()},{...word,state:'expired'},{...word,basis:'sure'}])
      for(const who of ['atlas','iris']){
        try { x.s.door(who,m,x.now) } catch(e) { assert.ok(['invalid_request','door_mismatch'].includes(e.message),e.stack) }
        const now=x.rows()
        for(const table of Object.keys(before)) assert.deepEqual(table==='refusals'?now[table].filter(r=>!own(r)):now[table],before[table],name+' '+table)
        assert.ok(now.refusals.filter(own).length<=1)
        assert.deepEqual(x.view().jobs.map(j=>({...j,door:null})),was)
      }
    kept+=x.rows().refusals.filter(own).length
  }
  assert.ok(kept>40,String(kept))
})

// Thirteen words that cannot be true, and eleven that can, each with how the work had ended.
function words(t){
  const {began,...plain}=lab(t).word(), zero={...plain,reads:0,requests:0}
  const cancelled=x=>x.cancel()
  const unused=x=>{x.cancel();x.refuse('atlas',{op:'start',job:x.job,attempt:x.attempt})}
  const late=x=>{x.cancel();x.refuse('atlas',x.finish())}
  const unsure=x=>{x.cancel();x.refuse('atlas',{op:'finish',job:x.job,attempt:x.attempt,outcome:'unknown',result:null})}
  const wrong={
    'an unanswered step before the last':[cancelled,{...plain,began,open:[1]}],
    'two unanswered steps':[cancelled,{...plain,began,open:[2,3]}],
    'a step in doubt before the last':[cancelled,{...plain,began,basis:'saved',doubt:2}],
    'only requests, one in doubt and all answered':[cancelled,{...plain,began,basis:'saved',reads:0,doubt:2}],
    'a living process in doubt about a finished step':[cancelled,{...plain,began,doubt:3}],
    'steps without any record of steps':[cancelled,{...plain,began,basis:'none'}],
    'steps of a living process without a time':[cancelled,plain],
    'stopped before it acted':[cancelled,{...plain,began,saved:began-1}],
    'steps after the permit was given back unused':[unused,{...plain,began}],
    'a time after the permit was given back unused':[unused,{...zero,began}],
    'another time than the late result had':[late,{...plain,began:began+1}],
    'no time where the late result had one':[late,{...plain,basis:'saved'}],
    'a time where the late result had none':[unsure,{...plain,began}]}
  const right={
    ordinary:[late,{...plain,began}],'nothing done':[cancelled,zero],'unused, nothing done':[unused,zero],
    'last request unanswered':[late,{...plain,began,open:[3]}],'last request perhaps not sent':[late,{...plain,began,open:[3],doubt:3}],
    'killed at a read':[unsure,{...plain,basis:'saved',doubt:3}],'killed, last answer not saved':[late,{...plain,began,basis:'saved',open:[3]}],
    'answered without a step':[late,{...zero,began}],'left by an older program':[late,{...zero,began,basis:'none'}],
    'its clock runs far ahead':[late,{...plain,began,saved:9e12}],'its clock runs behind the gateway':[cancelled,{...plain,began:3,saved:4}]}
  return {wrong,right}
}

test('a first word that contradicts itself or an earlier one is no evidence, and leaves no trace',t=>{
  const {wrong,right}=words(t)
  for(const v of [{},{v:2}]) {
    for(const [name,[end,m]] of Object.entries(wrong)){
      const x=lab(t);x.start();x.now=2000;end(x)
      const before=x.rows(),was=x.branch()
      for(let i=0;i<2;i++) assert.throws(()=>x.s.door('atlas',{...m,...v,job:x.job,attempt:x.attempt},x.now),{message:'door_mismatch',status:409},name)
      assert.deepEqual([x.rows(),x.branch()],[before,was],name)
    }
    for(const [name,[end,m]] of Object.entries(right)){
      const x=lab(t);x.start();x.now=2000;end(x)
      const said={...m,...v,job:x.job,attempt:x.attempt}
      assert.equal(x.s.door('atlas',said,x.now),'new',name)
      const kept=x.rows()
      // Repeated in either form, by a device that was upgraded meanwhile or not. One record, without the version.
      for(const w of [{},{v:2}]) assert.equal(x.s.door('atlas',{...m,...w,job:x.job,attempt:x.attempt},x.now+9),true,name)
      assert.deepEqual(x.rows(),kept)
      assert.ok(!('v' in x.branch().door))
    }
  }
})

test('a word that an earlier gateway took is judged by the same rule when it is shown and when it is repeated',t=>{
  const {wrong,right}=words(t)
  // As 49d8e2b wrote it: any word of the right form, in a row of its own.
  const plant=(end,m)=>{
    const x=lab(t);x.start();x.now=2000;end(x)
    x.was=x.branch()
    x.sql.exec("INSERT INTO refusals VALUES(?,?,?,'unknown')",'door:'+x.job,2100,JSON.stringify({door:{...m,op:undefined,job:undefined,attempt:undefined,at:2100}}))
    x.kept=x.rows()
    return x
  }
  const gaps={'no steps on record':'reads','no time of the stop':'saved','no word on open requests':'open','no word on doubt':'doubt','no basis':'basis'}
  const [end,whole]=right.ordinary
  for(const [name,key] of Object.entries(gaps)){const m={...whole};delete m[key];wrong[name]=[end,m]}
  for(const [name,[end,m]] of Object.entries(wrong)){
    const x=plant(end,m)
    for(let i=0;i<2;i++){
      const seen=x.branch()
      assert.deepEqual([seen.door,seen.door_doubt],[null,true],name)
      const {door,door_doubt,...rest}=seen,{door:_,...was}=x.was
      assert.deepEqual(rest,was,name)
      // Neither the same word nor a better one gets a yes, and the original stays as it is.
      for(const w of [m,{...m,v:2},whole,{...whole,v:2}])
        assert.throws(()=>x.s.door('atlas',{op:'door',...w,job:x.job,attempt:x.attempt},x.now+i),e=>['door_mismatch','invalid_request'].includes(e.message),name)
      assert.throws(()=>x.s.door('atlas',{...whole,job:x.job,attempt:x.attempt},x.now),{message:'door_mismatch'},name)
      assert.deepEqual(x.rows(),x.kept,name)
      x.s=new Studio(x.sql,x.space,10_000_000,x.people)
    }
    assert.ok(!x.view().messages.some(q=>q.timeline?.some(e=>e.kind==='door')),name)
  }
  for(const [name,[end,m]] of Object.entries(right)){
    const x=plant(end,m),seen=x.branch()
    assert.equal(seen.door.reads,m.reads,name)
    assert.ok(!('door_doubt' in seen),name)
    for(const v of [{},{v:2}]) assert.equal(x.s.door('atlas',{...m,...v,job:x.job,attempt:x.attempt},x.now),true,name)
    assert.deepEqual(x.rows(),x.kept,name)
  }
})

test('the kept word survives a reopened store and leaves the tables as they were',t=>{
  const x=lab(t);x.call('iris',{op:'ack',ids:[x.root]});x.start();x.cancel();x.s.door('atlas',x.word(),x.now)
  const before=x.rows()
  const again=new Studio(x.sql,x.space,10_000_000,x.people)
  assert.deepEqual(x.rows(),before)
  assert.equal(again.view('me',{op:'view',room:x.room.room,before:null},[]).jobs[0].door.requests,2)
  // Other members learn neither the word nor the reason beside it.
  const seen=again.view('iris',{op:'view',room:x.room.room,before:null},[]).jobs[0]
  assert.ok(!('door' in seen))
})
