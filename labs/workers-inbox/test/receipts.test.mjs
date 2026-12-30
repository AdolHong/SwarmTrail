/** Who received a message, judged against the recipients it was first stored for. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
import {Studio} from '../src/studio-store.mjs'

// Run the shipped page script against an inert document and return the text it lists for a message.
const page=vm.createContext((()=>{
  const inert=new Proxy(function(){},{get:(_,k)=>k===Symbol.toPrimitive?()=>'':k==='forEach'?()=>{}:inert,
    apply:()=>inert,set:()=>true})
  return {document:inert,window:inert,navigator:inert,history:inert,location:{hash:''},setTimeout(){},clearTimeout(){},
    sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}}}
})())
vm.runInContext(readFileSync(new URL('../desk/desk.js',import.meta.url),'utf8'),page)
function listed(view,id) {
  page.input={view,id}
  const html=vm.runInContext(`data=input.view;room=data.rooms.find(r=>r.id===data.room);
    message(data.messages.find(m=>m.id===input.id))`,page)
  return /<span class="meta">([^<]*)<\/span>\s*<\/div><\/div><\/article>/.exec(html)[1]
}
const uid=()=>randomBytes(16).toString('hex')
const names=['atlas','iris','quill']
function setup(t) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const people=names.map(id=>({id,name:id,device:'sandbox',caps:['research','listen']}))
  const space=uid(), open=()=>new Studio(sql,space,10000000,people)
  const s=open(), clock={now:1000}
  const call=(who,m)=>s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),clock.now,[])
  const me=m=>call('me',m)
  const room=from=>{
    const ids=from==='me'?['iris','quill']:names
    const r=me({op:'new',key:uid(),title:'群留言',kind:'group',members:ids.map(id=>({id,role:'research',wake:false}))})
    return from==='me'?r:me({op:'member',key:uid(),...r,bot:from,role:'research',wake:false,publish:true})
  }
  const note=(from,r,ttl=300)=>from==='me'?
    me({op:'post',key:uid(),...r,body:'虚构留言',plan:[],mode:'sequence',ttl,parent:null}).id:
    call(from,{op:'notice',key:uid(),...r,body:'虚构留言',data:null}).id
  const ack=(who,id)=>call(who,{op:'ack',ids:[id]})
  const actor=(bot,status,previous='active')=>me({op:'actor',key:uid(),bot,name:bot,status,previous})
  const view=r=>me({op:'view',room:r.room,before:null})
  const show=(r,id)=>view(r).messages.find(m=>m.id===id).receipt
  const list=(r,id)=>listed(view(r),id)
  return {db,s,open,clock,call,me,room,note,ack,actor,show,list}
}

// Two directions, two orders, and every way one recipient can be stopped.
const stops={
  paused:{reason:'policy',text:'权限变化',run:({actor})=>actor('quill','paused')},
  revoked:{reason:'policy',text:'权限变化',run:({actor})=>actor('quill','revoked')},
  removed:{reason:'removed',text:'成员移出',run:({me},r)=>me({op:'member',key:uid(),...r,bot:'quill',role:null,wake:false})}
}
for(const from of ['me','atlas']) for(const [how,{reason,text,run}] of Object.entries(stops)) {
  for(const first of ['received',how]) test(`note from ${from}: one received, one ${how}, ${first} first`,t=>{
    const lab=setup(t), {room,note,ack,show,list}=lab
    const r=room(from), id=note(from,r), kind=from==='me'?'只留言':'主动留言'
    assert.deepEqual(show(r,id),{state:'waiting',acked:0,total:2,reasons:[]})
    assert.equal(list(r,id),kind+' · 等待签收 · 0/2 已签收')
    const steps=[()=>ack('iris',id),()=>run(lab,r)]
    if(first!=='received') steps.reverse()
    for(const step of steps) step()
    assert.deepEqual(show(r,id),{state:'partial',acked:1,total:2,reasons:[reason]})
    assert.equal(list(r,id),kind+' · 部分签收 · '+text+' · 1/2 已签收')
    if(how!=='paused') return
    lab.actor('quill','active','paused')
    assert.equal(list(r,id),kind+' · 部分签收 · 权限变化 · 1/2 已签收')
  })
}

test('complete, untouched, expired, cancelled and mixed outcomes stay apart',t=>{
  const {room,note,ack,actor,show,list,me,clock,s}=setup(t)
  const r=room('me')
  const full=note('me',r), cancelled=note('me',r), late=note('me',r,5), half=note('me',r,5)
  for(const who of ['iris','quill']) ack(who,full)
  ack('iris',half)
  me({op:'cancel',key:uid(),...r,id:cancelled})
  clock.now+=6000
  s.expire(clock.now)
  assert.deepEqual(show(r,full),{state:'all',acked:2,total:2,reasons:[]})
  assert.equal(list(r,full),'只留言 · 已全部签收 · 2/2 已签收')
  assert.equal(list(r,late),'只留言 · 已过期 · 0/2 已签收')
  assert.deepEqual(show(r,cancelled),{state:'cancelled',acked:0,total:2,reasons:['cancelled']})
  assert.deepEqual(show(r,late),{state:'expired',acked:0,total:2,reasons:['expired']})
  assert.deepEqual(show(r,half),{state:'partial',acked:1,total:2,reasons:['expired']})
  const mixed=note('me',r)
  actor('quill','paused')
  me({op:'cancel',key:uid(),room:r.room,rev:r.rev+1,id:mixed})
  assert.deepEqual(show(r,mixed),{state:'cancelled',acked:0,total:2,reasons:['policy','cancelled']})
  // Paused before sending, so never a recipient of this one.
  const next=note('me',{room:r.room,rev:r.rev+1})
  ack('iris',next)
  assert.deepEqual(show(r,next),{state:'all',acked:1,total:1,reasons:[]})
})

test('a database without the original recipients never claims that all received',t=>{
  const {db,open,room,note,ack,show,list,me}=setup(t)
  const r=room('me')
  const lost=note('me',r), waiting=note('me',r), cancelled=note('me',r)
  // An older gateway deleted the paused copy and marked the rest delivered.
  ack('iris',lost)
  me({op:'cancel',key:uid(),...r,id:cancelled})
  db.exec(`DELETE FROM delivery WHERE msg='${lost}' AND bot='quill'`)
  db.exec(`UPDATE note_state SET state='delivered' WHERE msg='${lost}'`)
  db.exec(`DROP TABLE window_format; DROP TABLE recipients; DROP TABLE notice_origin; DROP TABLE openings;
    DROP TABLE origins; DROP TABLE refusals; DROP TABLE events; DELETE FROM flags WHERE id='events_since';
    DROP TABLE clearance; DROP TABLE stopped; DROP TABLE audience`)
  open()
  assert.deepEqual(show(r,lost),{state:'unknown',acked:1,total:null,reasons:[]})
  assert.equal(list(r,lost),'只留言 · 收件人记录不全 · 1 人已签收')
  assert.deepEqual(show(r,waiting),{state:'waiting',acked:0,total:null,reasons:[]})
  assert.deepEqual(show(r,cancelled),{state:'cancelled',acked:0,total:null,reasons:['cancelled']})
})

test('withdrawing publish leaves a stored note in transit; only the owner can look it up',t=>{
  const {call,me,room,ack,show}=setup(t)
  let r=room('atlas')
  const m={op:'notice',key:uid(),...r,body:'虚构留言',data:null}
  const {id}=call('atlas',m)
  r=me({op:'member',key:uid(),...r,bot:'atlas',role:'research',wake:false,publish:false})
  assert.throws(()=>call('atlas',m),/publish_denied/)
  const find={op:'receipt',key:m.key,bot:'atlas'}
  const before=me({op:'view',room:r.room,before:null})
  assert.deepEqual(me(find),{status:'stored',answer:{room:r.room,id}})
  assert.deepEqual(me({...find,bot:'iris'}),{status:'unknown'})
  assert.deepEqual(me({...find,key:uid()}),{status:'unknown'})
  for(const who of names) assert.throws(()=>call(who,find),/owner_only/)
  assert.throws(()=>me({...find,key:m.key.slice(0,8)}),/need_key/)
  assert.throws(()=>me({...find,bot:'nobody'}),/not_allowed/)
  assert.deepEqual(me({op:'view',room:r.room,before:null}),before)
  // Current delivery rule: the withdrawal does not recall what the gateway already holds.
  ack('iris',id)
  ack('quill',id)
  assert.equal(show(r,id).state,'all')
})

for(const fault of ['missing message','wrong number','wrong operation','other recipient','other event','old audience','old origin']){
  test('a note lookup and replay require independent evidence: '+fault,t=>{
    const {db,call,me,room,ack,show,open}=setup(t)
    const r=room('atlas'),m={op:'notice',key:uid(),...r,body:'虚构留言',data:null}
    const {id}=call('atlas',m)
    ack('iris',id)
    ack('quill',id)
    const find={op:'receipt',key:m.key}
    const verify={...find,verify:{original:createHash('sha256').update(JSON.stringify(m)).digest('base64url'),
      id,delivery:'delivered',parent:null}}
    const count=()=>db.prepare('SELECT count(*) AS n FROM messages').get().n
    const before=count()
    db.exec('SAVEPOINT mismatch')
    const alter=(query,...values)=>db.prepare(query).run(...values)
    if(fault==='missing message') alter('DELETE FROM messages WHERE id=?',id)
    if(fault==='wrong number') alter('UPDATE journal SET reply=? WHERE id=?',JSON.stringify({room:r.room,id:uid()}),'note:atlas:'+m.key)
    if(fault==='wrong operation') alter("UPDATE journal SET op='post' WHERE id=?",'note:atlas:'+m.key)
    if(fault==='other recipient'){
      // Same count and same timestamp. Even a matching ack event cannot
      // make a different recipient part of the original audience.
      alter("UPDATE delivery SET bot='atlas' WHERE msg=? AND bot='iris'",id)
      alter("UPDATE events SET bot='atlas' WHERE kind='ack' AND msg=? AND bot='iris'",id)
    }
    if(fault==='other event') alter("UPDATE delivery SET acked=acked+1 WHERE msg=? AND bot='iris'",id)
    if(fault==='old audience') alter('DELETE FROM recipients WHERE msg=?',id)
    if(fault==='old origin') alter('DELETE FROM notice_origin WHERE msg=?',id)
    open()
    const remaining=count()
    for(const query of [find,verify,m]) assert.throws(()=>call('atlas',query),/incomplete_receipt/)
    assert.throws(()=>me({...find,bot:'atlas'}),/incomplete_receipt/)
    assert.deepEqual(call('iris',find),{status:'unknown'})
    assert.equal(count(),remaining)
    if(['old audience','other event','other recipient'].includes(fault)) assert.equal(show(r,id).state,'unknown')
    db.exec('ROLLBACK TO mismatch; RELEASE mismatch')
    assert.deepEqual(call('atlas',find),{status:'stored',id,delivery:'delivered'})
    assert.deepEqual(call('atlas',verify),{status:'verified'})
    for(const change of [{original:uid()},{id:uid()},{delivery:'waiting'},{parent:uid()}])
      assert.throws(()=>call('atlas',{...find,verify:{...verify.verify,...change}}),/incomplete_receipt/)
    assert.deepEqual(call('atlas',m),{room:r.room,id,duplicate:true})
    assert.equal(count(),before)
  })
}

test('only the original sender stops outstanding copies, retaining the first signature and desk history',t=>{
  const {call,me,room,ack,show,list,db,open}=setup(t)
  const r=room('atlas'), key=uid(), m={op:'notice',key,...r,body:'虚构留言',data:null,ttl:30}
  for(const ttl of [0,4,5.1,3601,null,true,'5'])
    assert.throws(()=>call('atlas',{...m,ttl}),/bad_ttl/)
  const {id}=call('atlas',m), cancel={op:'cancel',key,id}
  const view={op:'view',room:r.room,before:null}
  const row=()=>me(view).messages.find(x=>x.id===id)
  assert.equal(row().until,row().created+30000)
  assert.throws(()=>call('atlas',{...m,ttl:31}),/key_conflict/)
  assert.throws(()=>call('iris',cancel),/notice_unavailable/)
  assert.throws(()=>call('atlas',{...cancel,id:uid()}),/notice_unavailable/)
  assert.throws(()=>call('atlas',{...cancel,bot:'iris'}),/owner_only/)
  assert.throws(()=>me({...cancel,...r,key:uid()}),/already_final/)
  ack('iris',id)
  const before=me(view).delivery.find(d=>d.bot==='iris')
  assert.ok(before.acked)
  assert.deepEqual(call('atlas',cancel),{id,state:'cancelled'})
  open()
  assert.deepEqual(call('atlas',cancel),{id,state:'cancelled',duplicate:true})
  assert.equal(call('atlas',m).id,id)
  assert.throws(()=>ack('quill',id),/not_deliverable/)
  ack('iris',id)
  assert.deepEqual(me(view).delivery,[before])
  assert.deepEqual(show(r,id),{state:'partial',acked:1,total:2,reasons:['cancelled']})
  assert.equal(list(r,id),'主动留言 · 部分签收 · 发起人取消 · 1/2 已签收')
  assert.deepEqual(row().timeline.filter(e=>e.kind==='cancelled').map(e=>e.by),['atlas'])
  assert.equal(db.prepare('SELECT count(*) AS n FROM jobs').get().n,0)
  for(const who of ['iris','atlas']) {
    const msg=call(who,view).messages[0]
    for(const field of ['state','reason','receipt','timeline','until']) assert.ok(!Object.hasOwn(msg,field))
  }
  assert.deepEqual(call('atlas',{op:'receipt',key}),{status:'stored',id,delivery:'stopped'})
})

test('pre-deadline notices require original evidence and continuous membership for cancellation',t=>{
  const {call,me,room,db,open,show}=setup(t)
  let r=room('atlas')
  const send=()=>{
    const key=uid(),{id}=call('atlas',{op:'notice',...r,key,body:'虚构旧留言',data:null})
    return {op:'cancel',key,id}
  }
  const first=send(),second=send(),third=send()
  db.exec('DELETE FROM note_state')
  db.prepare('DELETE FROM notice_origin WHERE msg=?').run(third.id)
  open()
  assert.throws(()=>call('atlas',third),/incomplete_receipt/)
  assert.equal(call('atlas',first).state,'cancelled')
  r=me({op:'member',...r,key:uid(),bot:'atlas',role:null,wake:false})
  r=me({op:'member',...r,key:uid(),bot:'atlas',role:'research',wake:false,publish:true})
  assert.throws(()=>call('atlas',second),/notice_unavailable/)
  assert.equal(show(r,second.id).state,'waiting')
  assert.equal(show(r,third.id).state,'waiting')
})
