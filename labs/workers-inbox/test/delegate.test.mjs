/** The separate right to delegate one review, whose conversation gets it back, and from when on it is taken. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const names=['atlas','iris','quill']
const sha=x=>createHash('sha256').update(x).digest('base64url')
function setup(t) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const s=new Studio(sql,uid(),10000000,names.map(id=>({id,name:id,device:'sandbox',caps:['review','advice','listen']})))
  const clock={now:1000}
  // The gateway runs every request inside one transaction, so a refusal leaves nothing behind.
  const call=(who,m)=>{
    db.exec('BEGIN')
    try { const r=s.handle(who,m,sha(m.op==='delegation'?String(m.open):JSON.stringify(m)),clock.now,[]);db.exec('COMMIT');return r }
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
  // The device turns itself on under a new number each time. Null turns it off.
  const epochs={}
  const reviews=(on=true,who='iris',bytes=4000)=>call(who,{op:'reviews',epoch:epochs[who]=on?uid():null,bytes:on?bytes:null})
  reviews()
  // What the asking conversation alone can show, by request key.
  const opens={}
  const packet=(room,extra={})=>{
    const key=uid(), open=opens[key]=randomBytes(32).toString('base64url')
    return {op:'delegate',key,room,rev:rev(room),to:'iris',body:'复核一下',ttl:300,sent:900,lock:sha(open),...extra}
  }
  const look=(key,open=opens[key],who='atlas')=>call(who,{op:'delegation',key,open})
  const count=q=>db.prepare('SELECT count(*) AS n FROM '+q).get().n
  const totals=()=>[count("messages WHERE kind='request'"),count('jobs')]
  const refused=(m,why,who='atlas')=>{
    const before=totals()
    assert.throws(()=>call(who,m),e=>e.message===why,why)
    assert.deepEqual(totals(),before)
  }
  const work=(key,claim={guarded:true,session:epochs.iris})=>{
    const {id}=look(key), job=db.prepare('SELECT id FROM jobs WHERE root=?').get(id).id, attempt=uid()
    call('iris',{op:'ack',ids:[id]})
    return {id,job,attempt,claim:()=>call('iris',{op:'claim',job,attempt,...claim}),start:()=>call('iris',{op:'start',job,attempt}),
      finish:(body='复核完成')=>call('iris',{op:'finish',job,attempt,outcome:'done',result:{body,data:{type:'review'}},began:clock.now})}
  }
  return {db,s,call,me,rev,member,pair,packet,refused,totals,work,clock,look,reviews,epochs,opens,count}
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
  const {call,pair,packet,refused,totals,work,clock,look}=setup(t), room=pair(), m=packet(room)
  const first=call('atlas',m)
  assert.deepEqual(call('atlas',m),{...first,duplicate:true})
  refused({...m,body:'别的'},'key_conflict')
  const see=()=>look(m.key)
  assert.deepEqual([see().state,see().answer,see().ran],['queued',null,'no'])
  const w=work(m.key)
  w.claim();w.start();w.finish()
  clock.now+=10
  assert.deepEqual([see().state,see().answer.body,see().id],['done','复核完成',first.id])
  assert.deepEqual(call('atlas',m),{...first,duplicate:true})
  assert.deepEqual(totals(),[1,1])
})

test('only the asker finds its delegation, and it is told no reason',t=>{
  const {call,pair,packet,member,look,opens}=setup(t), room=pair(), m=packet(room)
  call('atlas',m)
  for(const who of ['iris','quill']) assert.deepEqual(look(m.key,opens[m.key],who),{status:'unknown'})
  member(room,'iris',{wake:false})
  const seen=look(m.key)
  assert.deepEqual([seen.state,seen.ran],['cancelled','no'])
  assert.deepEqual(Object.keys(seen).sort(),['answer','id','ran','returned','room','state','status','to','until'])
  const view=call('atlas',{op:'view',room,before:null})
  assert.equal(JSON.stringify(view).includes('timeline'),false)
  assert.deepEqual(view.rooms[0].members.iris,{role:'review'})
})

test('a target that is unknown, elsewhere, closed for work or paused is refused in the same way',t=>{
  const {me,pair,packet,refused,member,reviews}=setup(t), room=pair()
  for(const to of ['nobody','quill','atlas','me','__proto__','']) refused(packet(room,{to}),'target_unavailable')
  member(room,'iris')
  refused(packet(room),'target_unavailable')
  member(room,'iris',{role:'advice',wake:true})
  refused(packet(room),'target_unavailable')
  member(room,'iris',{wake:true})
  reviews(false)
  refused(packet(room),'target_unavailable')
  reviews()
  me({op:'actor',key:uid(),bot:'iris',name:'iris',status:'paused',previous:'active'})
  refused(packet(room),'target_unavailable')
})

test('no broadcast, no extra fields and no more than eight in a window',t=>{
  const {reviews,call,pair,packet,refused,work,clock}=setup(t), three=pair(names), room=pair()
  refused(packet(three),'pair_only')
  refused(packet(three,{to:'nobody'}),'pair_only')
  for(const extra of [{plan:['iris']},{role:'editor'},{path:'/'},{ttl:0},{ttl:'9'},{to:['iris']},{body:'x'.repeat(1201)},{sent:0},{lock:'x'},{lock:null}])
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
  reviews(true,'quill')
  refused(packet(other,{to:'quill'}),'delegation_limit','iris')
})

test('an older device cannot take a delegated review, and no other work accepts the new mark',t=>{
  const {db,call,me,pair,packet,rev,epochs}=setup(t), room=pair(), m=packet(room)
  const {id}=call('atlas',m), job=db.prepare('SELECT id FROM jobs').get().id
  call('iris',{op:'ack',ids:[id]})
  for(const mark of [{},{guarded:true},{guarded:true,session:true}]) assert.throws(()=>call('iris',{op:'claim',job,attempt:uid(),...mark}),/session_required/)
  assert.equal(db.prepare('SELECT state FROM jobs').get().state,'queued')
  const other=me({op:'post',key:uid(),room,rev:rev(room),body:'普通委托',plan:['iris'],mode:'sequence',ttl:300,parent:null}).id
  call('iris',{op:'ack',ids:[other]})
  const plain=db.prepare('SELECT id FROM jobs WHERE root=?').get(other).id
  assert.throws(()=>call('iris',{op:'claim',job:plain,attempt:uid(),guarded:true,session:epochs.iris}),/not_delegated/)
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
    assert.equal(lab.look(m.key).state,'cancelled')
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

test('two conversations of one member are in flight together, and answers in reverse order each go back once',t=>{
  const {call,me,pair,packet,work,look,opens,clock,count}=setup(t), room=pair()
  const a=packet(room,{body:'甲的正文'}), b=packet(room,{body:'乙的正文'})
  for(const m of [a,b]) call('atlas',m)
  const jobs=[work(a.key),work(b.key)]
  for(const w of jobs) {w.claim();w.start()}
  jobs[1].finish('给乙的答复')
  assert.deepEqual([look(a.key).state,look(b.key).answer.body],['running','给乙的答复'])
  jobs[0].finish('给甲的答复')
  assert.equal(look(a.key).answer.body,'给甲的答复')
  // The credential is the same. What opens one answer opens no other, and a wrong one looks like no request at all.
  const nothing={status:'unknown'}
  assert.deepEqual([look(a.key,opens[b.key]),look(b.key,opens[a.key]),look(a.key,a.lock),look(uid(),opens[a.key])],[nothing,nothing,nothing,nothing])
  assert.throws(()=>call('atlas',{op:'delegation',key:a.key}),/need_key/)
  // Nor does the member's own view or feed of the room show the words, the answer or that there was a request.
  const seen=JSON.stringify([call('atlas',{op:'view',room,before:null}),call('atlas',{op:'view',room:null,before:null})])
  for(const word of ['甲','乙',a.key,b.key,...jobs.flatMap(w=>[w.id,w.job])]) assert.equal(seen.includes(word),false)
  assert.equal(count("delivery WHERE bot='atlas'"),0)
  // Back in the room and back in the conversation are counted apart. A second look returns the same answer, not another.
  const c=packet(room)
  call('atlas',c)
  const w=work(c.key)
  w.claim();w.start();w.finish()
  clock.now+=5
  assert.equal(count("messages WHERE kind='answer'"),3)
  assert.equal(count('origins WHERE returned IS NOT NULL'),2)
  assert.deepEqual([look(a.key).returned,look(a.key).answer.body],[1000,'给甲的答复'])
  assert.deepEqual([look(c.key).returned,look(c.key).returned],[null,1005])
  const shown=me({op:'view',room,before:null}).messages.filter(x=>x.kind==='request')
  assert.deepEqual(shown.map(x=>x.timeline.filter(e=>e.kind==='returned').length),[1,1,1])
})

test('turning reviews on counts from then on, whatever any clock says',t=>{
  const {db,call,pair,packet,work,look,reviews,epochs,refused,clock,member,rev}=setup(t), room=pair()
  const state=m=>[look(m.key).state,look(m.key).ran]
  const old=packet(room), claimed=packet(room), running=packet(room)
  for(const m of [old,claimed,running]) call('atlas',m)
  const first=epochs.iris, [w0,w1,w2]=[old,claimed,running].map(m=>work(m.key))
  w1.claim();w2.claim();w2.start()
  assert.equal(reviews(false).closed,2)
  // Whatever had not been told to start is over and says so. What had been may still finish.
  assert.deepEqual([state(old),state(claimed)],[['cancelled','no'],['cancelled','no']])
  w2.finish()
  assert.equal(look(running.key).state,'done')
  const late=packet(room)
  refused(late,'target_unavailable')
  clock.now-=500                                              // even if time runs backwards at the gateway
  reviews()
  for(const w of [w0,w1]) for(const step of ['claim','start']) assert.throws(w[step])
  assert.deepEqual(state(old),['cancelled','no'])
  assert.deepEqual(look(late.key),{status:'unknown'})
  // Turning it on again without turning it off closes the earlier ones too. The same call twice changes nothing.
  const next=packet(room)
  call('atlas',next)
  const w=work(next.key)
  assert.deepEqual(call('iris',{op:'reviews',epoch:epochs.iris,bytes:4000}),{epoch:epochs.iris,closed:0})
  assert.throws(()=>call('iris',{op:'claim',job:w.job,attempt:w.attempt,guarded:true,session:first}),/review_closed/)
  assert.equal(reviews().closed,1)
  assert.deepEqual(state(next),['cancelled','no'])
  // The number stands on its own, even if nothing had ended the work.
  const last=packet(room)
  call('atlas',last)
  const x=work(last.key)
  x.claim()
  db.prepare('UPDATE openings SET epoch=?').run(uid())
  assert.throws(x.start,/review_closed/)
  // Without the right to execute there is no review, while notes go on.
  member(room,'iris',{publish:true})
  refused(packet(room),'target_unavailable')
  call('iris',{op:'notice',key:uid(),room,rev:rev(room),body:'普通留言',data:null})
})

test('only a member that can review may turn it on, and a longer text than it allows is not let in',t=>{
  const {call,pair,packet,refused,reviews,epochs}=setup(t), room=pair()
  for(const bad of [{bytes:0},{bytes:9000},{epoch:'x'},{epoch:null},{extra:1}])
    assert.throws(()=>call('iris',{op:'reviews',epoch:uid(),bytes:300,...bad}),/bad_opening/)
  reviews(true,'iris',302)
  call('atlas',packet(room,{body:'字'.repeat(100)}))
  refused(packet(room,{body:'字'.repeat(100)+'x'}),'delegation_large')
  assert.throws(()=>call('me',{op:'reviews',epoch:uid(),bytes:300}))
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
  const sent=JSON.parse(vm.runInContext(`let memberForm,save
    dialog=(title,html,label,make)=>{memberForm=html;save=make}
    data={local:true,pending:[],people:[{id:'atlas',name:'A',device:'d',caps:['review','listen'],status:'active'}]}
    room={id:'r',rev:3,kind:'group',archived:false,members:{atlas:{role:'review',wake:false,publish:true,delegate:true}}}
    member('atlas')
    JSON.stringify({shown:memberForm,cmd:save()})`,page))
  assert.match(sent.shown,/id="delegate" type="checkbox" checked/)
  assert.deepEqual([sent.cmd.publish,sent.cmd.delegate],[true,true])
  boxes.cap.value='listen'
  assert.equal(JSON.parse(vm.runInContext('JSON.stringify(save())',page)).delegate,undefined)
})
