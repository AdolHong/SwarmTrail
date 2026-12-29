/** The separate right to delegate one read-only review, at the gateway. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const names=['atlas','iris','quill']
function setup(t) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const s=new Studio(sql,uid(),10000000,names.map(id=>({id,name:id,device:'sandbox',caps:['review','advice','listen']})))
  const clock={now:1000}
  // The gateway runs every request inside one transaction, so a refusal leaves nothing behind.
  const call=(who,m)=>{
    db.exec('BEGIN')
    try { const r=s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),clock.now,[]);db.exec('COMMIT');return r }
    catch(e) { db.exec('ROLLBACK');throw e }
  }
  const me=m=>call('me',m)
  const rev=id=>me({op:'view',room:id,before:null}).rooms.find(r=>r.id===id).rev
  const member=(room,bot,rights={})=>me({op:'member',key:uid(),room,rev:rev(room),bot,role:'review',wake:false,...rights})
  const pair=(ids=['atlas','iris'])=>{
    const {room}=me({op:'new',key:uid(),title:'两人',kind:'group',members:ids.map(id=>({id,role:'review',wake:id!==ids[0]}))})
    member(room,ids[0],{publish:false,delegate:true})
    return room
  }
  const packet=(room,extra={})=>({op:'delegate',key:uid(),room,rev:rev(room),to:'iris',body:'复核一下',ttl:300,sent:900,...extra})
  const count=q=>db.prepare('SELECT count(*) AS n FROM '+q).get().n
  const totals=()=>[count("messages WHERE kind='request'"),count('jobs')]
  const refused=(m,why,who='atlas')=>{
    const before=totals()
    assert.throws(()=>call(who,m),e=>e.message===why,why)
    assert.deepEqual(totals(),before)
  }
  const work=(key,claim={guarded:true,session:true})=>{
    const {id}=call('atlas',{op:'delegation',key}), job=db.prepare('SELECT id FROM jobs WHERE root=?').get(id).id, attempt=uid()
    call('iris',{op:'ack',ids:[id]})
    return {id,job,attempt,claim:()=>call('iris',{op:'claim',job,attempt,...claim}),start:()=>call('iris',{op:'start',job,attempt}),
      finish:()=>call('iris',{op:'finish',job,attempt,outcome:'done',result:{body:'复核完成',data:{type:'review'}},began:clock.now})}
  }
  return {db,s,call,me,rev,member,pair,packet,refused,totals,work,clock}
}

test('delegate, publish and wake are three separate rights, and only the owner changes them',t=>{
  const {call,member,pair,packet,refused,me,rev}=setup(t), room=pair()
  const mine=()=>call('atlas',{op:'view',room,before:null}).rooms[0].members.atlas
  assert.equal(mine().delegate,true)
  refused({op:'notice',key:uid(),room,rev:rev(room),body:'x',data:null},'publish_denied')
  member(room,'atlas',{publish:true,wake:true})
  assert.equal(mine().delegate,undefined)
  refused(packet(room),'delegate_denied')
  call('atlas',{op:'notice',key:uid(),room,rev:rev(room),body:'x',data:null})
  // Off by default, never for a listener, and never set by a member.
  const fresh=me({op:'new',key:uid(),title:'新',kind:'group',members:names.slice(0,2).map(id=>({id,role:'review',wake:true}))}).room
  refused(packet(fresh),'delegate_denied')
  refused({op:'member',key:uid(),room,rev:rev(room),bot:'atlas',role:'listen',wake:false,publish:false,delegate:true},'delegate_denied','me')
  refused({op:'member',key:uid(),room,rev:rev(room),bot:'atlas',role:'review',wake:false,publish:false,delegate:true},'owner_only')
})

test('one request, one job, one answer; the same number never creates a second',t=>{
  const {call,pair,packet,refused,totals,work,clock}=setup(t), room=pair(), m=packet(room)
  const first=call('atlas',m)
  assert.deepEqual(call('atlas',m),{...first,duplicate:true})
  refused({...m,body:'别的'},'key_conflict')
  refused(packet(room),'delegation_open')
  assert.deepEqual(totals(),[1,1])
  const look=()=>call('atlas',{op:'delegation',key:m.key})
  assert.deepEqual([look().state,look().answer],['queued',null])
  const w=work(m.key)
  w.claim();w.start();w.finish()
  clock.now+=10
  assert.deepEqual([look().state,look().answer.body,look().id],['done','复核完成',first.id])
  assert.deepEqual(call('atlas',m),{...first,duplicate:true})
  assert.deepEqual(totals(),[1,1])
})

test('only the asker finds its delegation, and it is told no reason',t=>{
  const {call,pair,packet,member}=setup(t), room=pair(), m=packet(room)
  call('atlas',m)
  for(const who of ['iris','quill']) assert.deepEqual(call(who,{op:'delegation',key:m.key}),{status:'unknown'})
  member(room,'iris',{wake:false})
  const seen=call('atlas',{op:'delegation',key:m.key})
  assert.equal(seen.state,'cancelled')
  assert.deepEqual(Object.keys(seen).sort(),['answer','id','room','state','status','to','until'])
  const view=call('atlas',{op:'view',room,before:null})
  assert.equal(JSON.stringify(view).includes('timeline'),false)
  assert.deepEqual(view.rooms[0].members.iris,{role:'review'})
})

test('a target that is unknown, elsewhere, closed for work or paused is refused in the same way',t=>{
  const {me,pair,packet,refused,member}=setup(t), room=pair()
  for(const to of ['nobody','quill','atlas','me','__proto__','']) refused(packet(room,{to}),'target_unavailable')
  member(room,'iris')
  refused(packet(room),'target_unavailable')
  member(room,'iris',{role:'advice',wake:true})
  refused(packet(room),'target_unavailable')
  member(room,'iris',{wake:true})
  me({op:'actor',key:uid(),bot:'iris',name:'iris',status:'paused',previous:'active'})
  refused(packet(room),'target_unavailable')
})

test('no broadcast, no extra fields and no more than eight in a window',t=>{
  const {call,pair,packet,refused,work,clock}=setup(t), three=pair(names), room=pair()
  refused(packet(three),'pair_only')
  refused(packet(three,{to:'nobody'}),'pair_only')
  for(const extra of [{plan:['iris']},{role:'editor'},{path:'/'},{ttl:0},{ttl:'9'},{to:['iris']},{body:'x'.repeat(1201)},{sent:0}])
    refused(packet(room,extra),'bad_delegation')
  refused(packet(room,{rev:1}),'room_changed')
  refused(packet(room),'room_unavailable','quill')
  for(let i=0;i<8;i++) {
    const m=packet(room)
    call('atlas',m)
    const w=work(m.key)
    w.claim();w.start();w.finish()
    clock.now+=5
  }
  refused(packet(room),'delegation_limit')
  // The limit is for the window, not for each asker.
  const other=pair(['iris','quill'])
  refused(packet(other,{to:'quill'}),'delegation_limit','iris')
})

test('an older device cannot take a delegated review, and no other work accepts the new mark',t=>{
  const {db,call,me,pair,packet,rev}=setup(t), room=pair(), m=packet(room)
  const {id}=call('atlas',m), job=db.prepare('SELECT id FROM jobs').get().id
  call('iris',{op:'ack',ids:[id]})
  for(const mark of [{},{guarded:true}]) assert.throws(()=>call('iris',{op:'claim',job,attempt:uid(),...mark}),/session_required/)
  assert.equal(db.prepare('SELECT state FROM jobs').get().state,'queued')
  const other=me({op:'post',key:uid(),room,rev:rev(room),body:'普通委托',plan:['iris'],mode:'sequence',ttl:300,parent:null}).id
  call('iris',{op:'ack',ids:[other]})
  const plain=db.prepare('SELECT id FROM jobs WHERE root=?').get(other).id
  assert.throws(()=>call('iris',{op:'claim',job:plain,attempt:uid(),guarded:true,session:true}),/not_delegated/)
})

test('rights are asked again at the claim and at the start, and restoring them revives nothing',t=>{
  const ways={
    delegate:[s=>s.member(s.room,'atlas'),s=>s.member(s.room,'atlas',{publish:false,delegate:true})],
    wake:[s=>s.member(s.room,'iris'),s=>s.member(s.room,'iris',{wake:true})],
    asker:[s=>s.me({op:'actor',key:uid(),bot:'atlas',name:'atlas',status:'paused',previous:'active'}),
      s=>s.me({op:'actor',key:uid(),bot:'atlas',name:'atlas',status:'active',previous:'paused'})]
  }
  for(const [withdraw,restore] of Object.values(ways)) for(const step of ['claim','start']) {
    const lab=setup(t)
    lab.room=lab.pair()
    const m=lab.packet(lab.room)
    lab.call('atlas',m)
    const w=lab.work(m.key)
    if(step==='start') w.claim()
    withdraw(lab)
    assert.throws(w[step])
    restore(lab)
    assert.throws(w[step])
    assert.equal(lab.call('atlas',{op:'delegation',key:m.key}).state,'cancelled')
    assert.equal(lab.db.prepare('SELECT count(*) AS n FROM clearance WHERE cleared IS NOT NULL').get().n,0)
  }
  // The check stands on its own, even if a change of rights had not ended the work.
  const lab=setup(t), room=lab.pair(), m=lab.packet(room)
  lab.call('atlas',m)
  const w=lab.work(m.key)
  w.claim()
  const members=JSON.parse(lab.db.prepare('SELECT members FROM rooms WHERE id=?').get(room).members)
  delete members.atlas.delegate
  lab.db.prepare('UPDATE rooms SET members=? WHERE id=?').run(JSON.stringify(members),room)
  assert.throws(w.start,/policy/)
})

test('the owner sees who asked, and which withdrawn right ended the work',t=>{
  const {call,me,member,pair,packet}=setup(t), room=pair(), m=packet(room)
  const {id}=call('atlas',m)
  member(room,'atlas',{publish:true})
  const shown=me({op:'view',room,before:null}).messages.find(x=>x.id===id)
  assert.equal(shown.who,'atlas')
  assert.deepEqual(shown.timeline[0],{at:900,kind:'sent',who:'atlas',device:'sandbox',clock:'device'})
  assert.ok(shown.timeline.some(e=>e.kind==='delegate'&&e.on===false&&e.who==='atlas'))
})

test('the desk keeps the right to delegate when another setting is changed',()=>{
  const source=readFileSync(new URL('../desk/desk.js',import.meta.url),'utf8')
  const boxes={cap:{value:'review'},wake:{checked:false},publish:{checked:true},delegate:{checked:true}}
  const inert=new Proxy(function(){},{get:(_,k)=>k===Symbol.toPrimitive?()=>'':k==='forEach'?()=>{}:inert,apply:()=>inert,set:()=>true})
  const page=vm.createContext({crypto,document:inert,window:inert,navigator:inert,history:inert,location:{hash:''},setTimeout(){},clearTimeout(){},
    sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}}})
  vm.runInContext(source,page)
  page.document={getElementById:id=>boxes[id]}
  const sent=JSON.parse(vm.runInContext(`let shown,save
    dialog=(title,html,label,make)=>{shown=html;save=make}
    data={local:true,pending:[],people:[{id:'atlas',name:'A',device:'d',caps:['review','listen'],status:'active'}]}
    room={id:'r',rev:3,kind:'group',archived:false,members:{atlas:{role:'review',wake:false,publish:true,delegate:true}}}
    member('atlas')
    JSON.stringify({shown,cmd:save()})`,page))
  assert.match(sent.shown,/id="delegate" type="checkbox" checked/)
  assert.deepEqual([sent.cmd.publish,sent.cmd.delegate],[true,true])
  boxes.cap.value='listen'
  assert.equal(JSON.parse(vm.runInContext('JSON.stringify(save())',page)).delegate,undefined)
})
