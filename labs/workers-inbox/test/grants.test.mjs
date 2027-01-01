/** The grants of the gateway against the reference: every case step by step, long random runs, and the rules broken on purpose. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {BOOK,WAKES,load,memory,question,reference,state,translated} from './grants-case.mjs'

const real=await load()
const uid=(n=0)=>n.toString(16).padStart(32,'0')

// Cases of the reference that this first version does not cover, by reason. Nothing is left out in silence: they are run all the same,
// and whatever is not built has to be refused and must allow nothing.
const OPEN={
  'not one of the three rights':['only-read','only-forward','only-collect','only-query','only-subscribe','fields-are-separate','halves-are-not-joined',
    'stopped-read','stopped-forward','stopped-collect','stopped-query','stopped-subscribe','only-the-fields-change','query-and-subscribe','no-wildcard'],
  'roles':['role-gives-single-grants','role-above-the-owner','role-who-may','role-left','role-and-own-request','role-again','role-changed','role-renewal',
    'role-below-the-limits','role-one-line-revoked','again-not-through-a-role'],
  'more than one who approves':['not-for-oneself','approver-replaced','only-owner-appoints','again-only-the-owner','again-after-yes-and-no','former-stays',
    'former-removed-stays','former-until-the-term','only-owner-removes'],
  'what cannot be checked':['cannot-check','cannot-check-at-the-door','no-still-counts-unchecked','nobody-else-says-checked','ended-and-cannot-check']
}
const open=new Set(Object.values(OPEN).flat())
const LATER=/^(read|forward|observe\.)/
const later=e=>['approvers','role','assign','leave','lost','found'].includes(e.do) || LATER.test((e.want??e.ask??e).action??'')

function begin(m,wake) {
  const {g}=memory(m)
  for(const e of BOOK.given) assert.equal(g.step(translated(e,wake)),later(e)?'not_supported':'set')
  return g
}
/** The first thing that is not as the case says, or null. */
function differs(m,c,wake) {
  const g=begin(m,wake)
  for(const [i,x] of c.steps.entries()) {
    const execute=x.event.ask?.action==='execute', result=g.step(translated(x.event,wake)), {requests,uses,earlier}=state(g)
    const allowed=Object.entries(BOOK.questions).filter(([,q])=>g.answer(question(q,wake)).allowed).map(([k])=>k)
    try { assert.deepEqual({result,allowed,requests,uses,earlier},{result:execute?'bad_event':x.result,allowed:x.allowed,requests:x.requests,uses:x.uses,earlier:x.earlier}) }
    catch { return c.id+' step '+(i+1) }
  }
  const handed=c.evidence.handed.map(({fields,role,action,approved_by,...h})=>({...h,action:action==='wake'?wake:action,approved_by:'owner'}))
  try { assert.deepEqual(g.evidence(),handed) } catch { return c.id+' evidence' }
  return null
}
const covered=BOOK.cases.filter(c=>!open.has(c.id))

test('every covered case of the reference, step by step, for each of the two rights to wake',()=>{
  for(const wake of WAKES) for(const c of covered) assert.equal(differs(real,c,wake),null)
})

test('the cases that are not covered are named and counted, and what is not built is refused and allows nothing',t=>{
  const all=Object.values(OPEN).flat()
  assert.equal(all.length,open.size)
  assert.ok(all.every(id=>BOOK.cases.some(c=>c.id===id)))
  // Each of them needs something that is not there, or comes out otherwise when one owner stands for all who approve.
  for(const c of BOOK.cases.filter(c=>open.has(c.id)))
    assert.ok(c.steps.some(x=>later(x.event)) || differs(real,c,WAKES[0]),c.id+' could be covered')
  for(const c of covered) assert.ok(!c.steps.some(x=>later(x.event)),c.id)
  t.diagnostic(`covered ${covered.length} of ${BOOK.cases.length}, not covered ${open.size}: `+Object.entries(OPEN).map(([k,v])=>k+' '+v.length).join(', '))
  let refused=0
  for(const c of BOOK.cases.filter(c=>open.has(c.id))) {
    const g=begin(real,WAKES[0])
    for(const {event} of c.steps) {
      const before=JSON.stringify(state(g)), result=g.step(translated(event,WAKES[0]))
      if(later(event)) { assert.equal(result,'not_supported',c.id); assert.equal(JSON.stringify(state(g)),before); refused++ }
      for(const q of Object.values(BOOK.questions)) if(LATER.test(q.action)) assert.deepEqual(g.answer(question(q)),{allowed:false,reason:'not_supported',request:null})
    }
  }
  assert.ok(refused>50)
})

// Long runs. The numbers come from a seed, so a run that fails can be had again: SEED=... node --test test/grants.test.mjs
const SEED=Number(process.env.SEED??20270101), RUNS=60, LENGTH=120
function dice(seed) {        // mulberry32
  let a=seed>>>0
  const next=()=>{ a=a+0x6D2B79F5>>>0; let t=Math.imul(a^a>>>15,1|a); t=t+Math.imul(t^t>>>7,61|t)^t; return ((t^t>>>14)>>>0)/4294967296 }
  return {n:k=>Math.floor(next()*k),of:x=>x[Math.floor(next()*x.length)],chance:p=>next()<p}
}
// The reference has one right to wake. `forward` follows the very same rules there, so it stands in for the second one.
const PAIR={contact:'contact',wake:'wake.session',forward:'wake.new'}
const PARTIES=['bot-a','bot-b','bot-c']
function run(seed) {
  const d=dice(seed), events=[], requests=[], uses=[]
  let now=1
  const place=()=>{ const subject=d.of(PARTIES); return {space:'room',subject,object:d.of(PARTIES.filter(x=>x!==subject)),action:d.of(Object.keys(PAIR))} }
  const bounds=()=>({resources:d.of([['t1'],['t2'],['t1','t2'],['t2','t1','t1']]),fields:[],until:d.chance(.3)?null:now+1+d.n(40),uses:d.chance(.5)?null:1+d.n(3)})
  const push=(e,by)=>events.push({at:now,by,...e})
  for(const subject of PARTIES) for(const object of PARTIES) if(subject!==object) for(const action of Object.keys(PAIR)) for(const layer of ['owner','space','local'])
    push({do:'limit',layer,space:'room',subject,object,action,allow:{resources:['t1','t2'],fields:[],until:null,uses:null}},layer==='local'?object:'owner')
  while(events.length<LENGTH) {
    if(d.chance(.25)) now+=d.n(6)
    if(d.chance(.03)) now=Math.max(0,now-d.n(20))
    const p=d.n(100), somebody=d.of([...PARTIES,'owner']), owner=d.chance(.93)?'owner':somebody
    if(p<26) {
      // Often the content of an earlier one, and sometimes its number.
      const old=requests.length && d.chance(.45)?d.of(requests):null, want=old && d.chance(.85)?old.want:{...place(),...bounds()}
      const request=old && d.chance(.2)?old.request:'r'+requests.length
      requests.push({request,want})
      push({do:'apply',request,want},d.chance(.95)?want.subject:somebody)
    }
    else if(p<55 && requests.length) {
      const verb=d.of(['approve','approve','approve','approve','reject','revoke','withdraw']), r=d.of(d.chance(.7)?requests.slice(-6):requests)
      push({do:verb,request:d.chance(.97)?r.request:'nobody'},verb==='withdraw'?(d.chance(.9)?r.want.subject:somebody):owner)
    }
    else if(p<75) {
      const r=requests.length && d.chance(.85)?d.of(requests).want:{...place(),resources:['t1']}, {space,subject,object,action}=r
      const old=uses.length && d.chance(.15)?d.of(uses):null
      const u=old??{use:'u'+uses.length,ask:{space,subject,object,action,resource:d.of(r.resources),fields:[]},until:now+1+d.n(60)}
      uses.push(u)
      push({do:'use',...u},d.chance(.97)?u.ask.subject:somebody)
    }
    else if(p<88 && uses.length) { const u=d.of(uses); push({do:'deliver',use:u.use},d.chance(.95)?u.ask.object:somebody) }
    else if(p<94) { const near=requests.length && d.chance(.8)?d.of(requests.slice(-8)).want:place(), x=Object.fromEntries(['space','subject','object','action'].map(k=>[k,near[k]])), layer=d.of(['owner','space','local']); push({do:'limit',layer,...x,allow:d.chance(.15)?null:bounds()},d.chance(.9)?(layer==='local'?x.object:'owner'):somebody) }
    else if(p<95 && d.chance(.25)) push({do:'remove',who:d.of(PARTIES)},owner)
    else push({do:'tick'},'gateway')
  }
  return events
}
const ASKED=PARTIES.flatMap(subject=>PARTIES.filter(x=>x!==subject).flatMap(object=>Object.keys(PAIR).flatMap(action=>['t1','t2'].map(resource=>({space:'room',subject,object,action,resource,fields:[]})))))
const mine=e=>{ const turn=x=>({...x,action:PAIR[x.action]}), x=translated({...e,...(e.want?{want:turn(e.want)}:{}),...(e.ask?{ask:turn(e.ask)}:{}),...(e.do==='limit'?{action:PAIR[e.action]}:{})},null,false); return x }
const runs=Array.from({length:RUNS},(_,i)=>run(SEED+i))
// The reference has approvers, here there is the owner alone, so nobody is appointed there either.
const expected=reference(runs,ASKED)

/** The first step of the first run that is not as in the reference, or null. `seen` counts what came up. */
function astray(m,seen=new Map()) {
  for(const [i,events] of runs.entries()) {
    const {g}=memory(m), [steps,handed]=expected[i]
    for(const [j,e] of events.entries()) {
      const result=g.step(mine(e)), s=state(g)
      const now=[result,ASKED.map(q=>Object.values(g.answer(question({...q,action:PAIR[q.action]})))),s.requests,s.uses,s.earlier,
        Object.fromEntries(g.all('SELECT id,used,version FROM grant_requests').map(x=>[x.id,[x.used,x.version]])),
        Object.fromEntries(g.all('SELECT id,why FROM grant_uses').map(x=>[x.id,x.why]))]
      seen.set(e.do+' '+result,(seen.get(e.do+' '+result)??0)+1)
      try { assert.deepEqual(now,steps[j]) } catch(e) { return `seed ${SEED+i} step ${j+1} ${events[j].do}: `+e.message.slice(0,600) }
    }
    const same=handed.map(({fields,role,action,kind,...h})=>({...h,action:PAIR[action],kind:action==='contact'?'note':'wake'}))
    try { assert.deepEqual(g.evidence(),same) } catch { return `seed ${SEED+i} evidence` }
  }
  return null
}

test('long random runs give the same as model.py after every single step',t=>{
  const seen=new Map()
  assert.equal(astray(real,seen),null)
  t.diagnostic(`seed ${SEED}, ${RUNS} runs of ${LENGTH} events`)
  // Runs in which nothing ever happens would prove nothing.
  for(const x of ['apply merged','apply known','apply number_used','apply too_late','apply removed','approve granted','approve closed','approve already','approve over_limit','approve not_yours',
    'reject rejected','reject revoked','revoke revoked','revoke closed','withdraw withdrawn','use waiting','use refused','use known','deliver delivered','deliver closed','limit set','remove set'])
    assert.ok(seen.get(x)>=3,x+' came up '+(seen.get(x)??0)+' times')
})

const lab=(m=real)=>{
  const {g,db}=memory(m), [a,b,talk,space]=[uid(1),uid(2),uid(3),uid(4)]
  let made=100
  g.fresh=()=>uid(++made)
  g.open(space,[a,b],[talk],1000)
  const ask=(who,body,at=2000)=>g.operate(space,who,body,at)
  const want=(x={})=>({op:'grant_ask',id:uid(++made),object:b,action:'wake.session',resources:[talk],until:null,uses:null,...x})
  const decide=(who,id,decision,at)=>ask(who,{op:'grant_decide',id,decision},at)
  const use=(n,action,at=3000,from=a,to=b)=>g.step({do:'use',at,by:from,use:n,ask:{space,subject:from,object:to,action,resource:talk},until:at+1e6})
  return {g,db,a,b,talk,space,ask,want,decide,use}
}

test('a new pairing keeps letters and wakes nobody, and each right to wake needs a yes of its own',()=>{
  const s=lab()
  assert.equal(s.use('1/note','contact'),'waiting')
  for(const [i,w] of WAKES.entries()) assert.equal(s.use('1/'+i,w),'refused')
  assert.equal(s.g.step({do:'deliver',at:3001,by:s.b,use:'1/note'}),'delivered')
  const w=s.want()
  assert.equal(s.ask(s.a,w).result,'pending')
  assert.equal(s.use('2','wake.session'),'refused')
  assert.equal(s.decide(s.b,w.id,'approve').result,'granted')
  assert.deepEqual(WAKES.map((w,i)=>s.use('3/'+i,w)),['waiting','refused'])
  // The other direction is another grant.
  assert.equal(s.use('4','wake.session',3000,s.b,s.a),'refused')
  // What was refused before the yes stays refused.
  assert.equal(s.g.one("SELECT status FROM grant_uses WHERE id='2'").status,'refused')
})

test('the yes comes from the side that receives, and a stranger learns nothing',()=>{
  const s=lab(), w=s.want()
  s.ask(s.a,w)
  for(const d of ['approve','reject','revoke']) assert.throws(()=>s.decide(s.a,w.id,d),/not_yours/)
  assert.throws(()=>s.decide(s.b,w.id,'withdraw'),/not_yours/)
  const says=f=>{ try { return f() } catch(e) { return [e.status,e.message] } }
  for(const body of [{op:'grant',id:w.id},{op:'grant_decide',id:w.id,decision:'approve'}])
    assert.deepEqual(says(()=>s.ask(uid(9),body)),says(()=>s.ask(s.b,{...body,id:uid(8)})))
  assert.deepEqual(s.ask(uid(9),{op:'grants',before:null}).grants,[])
  for(const bad of [{op:'grant',id:w.id,x:1},{op:'grants'},{op:'grant_decide',id:w.id,decision:'allow'},{...s.want(),subject:s.b}]) assert.throws(()=>s.ask(s.b,bad))
  for(const action of ['read','forward','observe.query']) assert.equal(s.ask(s.a,s.want({action})).result,'not_supported')
  assert.equal(s.ask(s.a,s.want({action:'execute'})).result,'bad_event')
})

test('whoever decides sees what was rejected before, and can read afterwards what counted',()=>{
  const s=lab(), one=s.want({until:5000,uses:2}), two=s.want({until:5000,uses:2}), three=s.want({until:6000})
  s.ask(s.a,one); s.decide(s.b,one.id,'reject')
  assert.deepEqual(s.ask(s.a,two).grant.earlier,{same:[one.id],similar:[]})
  assert.deepEqual(s.ask(s.a,three).grant.earlier,{same:[],similar:[one.id]})
  assert.equal(s.decide(s.b,two.id,'approve').result,'granted')
  s.use('w1','wake.session'); s.use('w2','wake.session')
  assert.equal(s.use('w3','wake.session'),'refused')
  const claim=uid(77), first=s.g.hand('w1',s.b,claim,3100)
  assert.deepEqual([first.result,first.claim,first.request],['delivered',claim,two.id])
  assert.deepEqual(s.g.hand('w1',s.b,uid(78),3200),{...first,result:'closed'})
  assert.equal(s.g.hand('w1',s.a,uid(79),3200).result,'unknown')
  assert.equal(s.decide(s.b,two.id,'revoke',3300).result,'revoked')
  assert.deepEqual([s.g.hand('w2',s.b,uid(80),3400).status,s.g.hand('w2',s.b,uid(80),3400).claim],['stopped',null])
  const told=s.ask(s.a,{op:'grant',id:two.id},3500)
  assert.deepEqual(told.history.map(h=>[h.what,h.result,h.by]),[['apply','pending',s.a],['approve','granted','owner'],['revoke','revoked','owner']])
  assert.deepEqual([told.counts.notes,told.counts.wakes,told.counts.stopped,told.grant.approved_via],[0,1,1,s.b])
  assert.deepEqual(told.handed.map(h=>[h.use,h.request,h.version,h.approved_by,h.right]),[['w1',two.id,1,'owner','spent']])
  assert.deepEqual(told.versions,[{version:1,at:2000,resources:[s.talk],until:5000,uses:2}])
})

test('given without being asked is the request and the yes at once, and the same again is the same grant',()=>{
  const s=lab(), w={space:s.space,subject:s.a,object:s.b,action:'wake.new',resources:[s.talk],until:null,uses:null}
  assert.equal(s.g.give('g1',w,2000,s.b),'granted')
  assert.equal(s.g.give('g2',w,2001,s.b),'already')
  assert.equal(s.g.request('g2').id,'g1')
  assert.deepEqual(s.g.all("SELECT what,result,by FROM grant_history WHERE request='g1'").map(x=>Object.values(x)),[['apply','pending','owner'],['approve','granted','owner'],['apply','merged','owner'],['approve','already','owner']])
  s.g.step({do:'revoke',at:2002,by:'owner',request:'g1'})
  assert.equal(s.g.give('g1',w,2003,s.b),'closed')
  assert.equal(s.g.give('g3',w,2003,s.b),'granted')
})

test('a letter that is taken back stops, is not counted back, and nothing else can take it back',()=>{
  const s=lab()
  s.use('n1','contact')
  assert.equal(s.g.step({do:'cancel',at:3001,by:s.b,use:'n1'}),'not_yours')
  assert.equal(s.g.step({do:'cancel',at:3001,by:s.a,use:'n1'}),'cancelled')
  assert.equal(s.g.step({do:'deliver',at:3002,by:s.b,use:'n1'}),'closed')
  assert.equal(s.g.step({do:'cancel',at:3003,by:s.a,use:'n1'}),'closed')
  assert.equal(s.g.all("SELECT used FROM grant_requests WHERE subject=? AND action='contact'",s.a)[0].used,1)
  s.g.forget('(SELECT ?)','n1'); assert.equal(s.g.all('SELECT * FROM grant_uses').length,0)
  s.g.clear(); for(const {name} of s.g.all("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'grant_%'")) assert.equal(s.g.one('SELECT count(*) AS n FROM '+name).n,0)
})

test('a storage that fails in the middle of a step leaves everything as it was',()=>{
  const s=lab(), w=s.want({uses:1})
  const dump=()=>JSON.stringify(s.g.all("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'grant_%'").map(({name})=>s.g.all('SELECT * FROM '+name)))
  const events=[{do:'apply',at:2000,by:s.a,request:w.id,want:{space:s.space,subject:s.a,object:s.b,action:w.action,resources:w.resources,until:null,uses:1}},
    {do:'approve',at:2001,by:'owner',request:w.id},{do:'use',at:2002,by:s.a,use:'w',ask:{space:s.space,subject:s.a,object:s.b,action:w.action,resource:s.talk},until:9000},
    {do:'deliver',at:2003,by:s.b,use:'w'},{do:'revoke',at:2004,by:'owner',request:w.id}]
  const run=s.g.run
  for(const e of events) for(let n=0;;n++) {
    const before=dump(); let left=n, hit=false
    s.g.run=(...a)=>{ if(left--===0) { hit=true; throw Error('disk') } return run(...a) }
    try { s.g.step(e) } catch(x) { assert.equal(x.message,'disk') }
    s.g.run=run
    if(!hit) { assert.ok(n>1); break }
    assert.equal(dump(),before)
  }
})

// One place of the module changed at a time. The cases or the random runs have to notice, or one of the checks named here.
const broken={
  'a late yes counts':["if(!['pending','granted','spent'].includes(r.status)) return 'closed'\n      if(r.status!=='pending')","if(r.status==='granted')"],
  'merging leaves out the resources':['w.action,sorted(w.resources),w.until,w.uses])','w.action,[],w.until,w.uses])'],
  'merging leaves out the term':['sorted(w.resources),w.until,w.uses])','sorted(w.resources),null,w.uses])'],
  'merging leaves out the count':['w.until,w.uses])\nconst','w.until])\nconst'],
  'merging leaves out the target':['mark=w=>pack([w.space,w.subject,w.object,','mark=w=>pack([w.space,w.subject,'],
  'a cut grant takes repeats':["status='granted' AND version=1","status='granted'"],
  'nobody looks at the limits':["if(!this.within(r,w)) return 'over_limit'",''],
  "only the owner's limit counts":["LAYERS=['owner','space','local']","LAYERS=['owner']"],
  'anybody sets a limit':["local:e.by===e.object","local:true"],
  'a narrower limit changes nothing given':["AND status IN ${LIVE}`,...at","AND 0`,...at"],
  'widening gives back':["const now={resources:was.resources,until:was.until,uses:was.uses}","const now=parse(r.want)"],
  'the clock may go back':['Math.max(before,at)','at'],
  'the last moment still counts':['IN ${OPEN} AND ends<=?','IN ${OPEN} AND ends<?'],
  'a note outlives its own term':["WHERE status='waiting' AND until<=?\",now)","WHERE status='waiting' AND action<>'contact' AND until<=?\",now)"],
  'the end of the right to contact stops notes let in':["u.status='waiting' AND u.action<>'contact'`","u.status='waiting'`"],
  'a wake is handed over after its right ended':["if(!['granted','spent'].includes(u.status) || !parse","if(!parse"],
  'only one of the two wakes is stopped':["u.status='waiting' AND u.action<>'contact'`","u.status='waiting' AND u.action='wake.session'`"],
  'a refused number is judged again':["if(old) return old.until","if(old?.status==='refused') this.run('DELETE FROM grant_uses WHERE id=?',n); else if(old) return old.until"],
  'the count is not kept':['const used=r.used+1','const used=r.used'],
  'the count is taken by what is handed over, not by what is let in':["uses!==null && used>=uses?'spent'","uses!==null && used>uses?'spent'"],
  'a removed computer keeps its grants':["status IN ${OPEN} AND (subject=? OR object=?)`","status IN ${OPEN} AND subject=? AND object=?`"],
  'a removed computer still gets its notes':["why='removed',ended=? WHERE status='waiting' AND (subject","why='removed',ended=? WHERE status='waiting' AND action<>'contact' AND (subject"],
  'a removed computer goes on asking':["this.one('SELECT 1 FROM grant_removed WHERE who=?',e.by)","false"],
  'a letter brings the right to wake':["return {allowed:false,reason:'never_asked',request:null}","return q.action==='contact'?{allowed:false,reason:'never_asked',request:null}:this.answer({...q,action:'contact'})"],
  'one right to wake brings the other':["const of=PLACE.map(k=>q[k])\n    for(const r of this.all(`SELECT id,version","const of=PLACE.map(k=>k==='action' && q[k]==='wake.new'?'wake.session':q[k])\n    for(const r of this.all(`SELECT id,version"],
  'the newest grant is used first':["ORDER BY ends IS NULL,ends,seq","ORDER BY seq DESC"],
  'anybody approves':["if(e.by!==OWNER) return 'not_yours'\n      if(!['pending','granted','spent'].includes(r.status)) return 'closed'\n      if","if(!['pending','granted','spent'].includes(r.status)) return 'closed'\n      if"],
  'anybody withdraws':["if(e.by!==r.subject) return 'not_yours'",''],
  'a rejection is not remembered':["this.run('UPDATE grant_requests SET denied=1 WHERE id=?',r.id)",""],
  'a revocation counts as a rejection':["if(r.status==='pending' || e.do==='reject') this","this"],
  'an earlier rejection is shown as the same':["x.mark===r.mark?'same':'similar'","'same'"],
  'the evidence of a note follows later limits':["u.action==='contact'?u.version:r.version","r.version"],
  'the evidence of a wake stays with the old version':["u.action==='contact'?u.version:r.version","u.version"],
}
for(const [name,pair] of Object.entries(broken)) test('noticed: '+name,async t=>{
  const m=await load(pair), here=WAKES.flatMap(w=>covered.map(c=>{ try { return differs(m,c,w) } catch(e) { return c.id+' '+e.message } })).find(Boolean)
  let there
  // The runs take longer. They are asked only where no case says anything.
  if(!here) try { there=astray(m) } catch(e) { there=e.message }
  t.diagnostic(here??there?.slice(0,60)??'nothing')
  assert.ok(here || there)
})

test('noticed: what is only in the gateway',async()=>{
  const fails=async(pair,f)=>{ const m=await load(pair); assert.throws(()=>f(lab(m)),undefined,pair[0]); f(lab()) }
  await fails(["const LATER=['read','forward',","const LATER=['read',"],s=>assert.equal(s.ask(s.a,s.want({action:'forward'})).result,'not_supported'))
  await fails(["m.decision==='withdraw'?r.subject===me:r.object===me","true"],s=>{ const w=s.want(); s.ask(s.a,w); assert.throws(()=>s.decide(s.a,w.id,'approve'),/not_yours/) })
  await fails(["r && (r.subject===me || r.object===me)","r"],s=>{ const w=s.want(); s.ask(s.a,w); assert.throws(()=>s.ask(uid(9),{op:'grant',id:w.id}),/grant_unavailable/) })
  await fails(["|| !parse(u.resources).includes(u.resource))",")"],s=>{
    const other=uid(5), at={space:s.space,subject:s.a,object:s.b,action:'wake.session'}, line=resources=>({do:'limit',at:2000,by:'owner',layer:'owner',...at,allow:{resources,until:null,uses:null}})
    for(const layer of ['owner','space','local']) s.g.step({...line([s.talk,other]),layer,by:layer==='local'?s.b:'owner'})
    s.g.give('g',{...at,resources:[s.talk,other],until:null,uses:null},2000,s.b)
    s.use('w','wake.session')
    // The grant goes on for the other conversation. The wake for this one does not.
    s.g.step({...line([other]),at:3001})
    assert.deepEqual([s.g.request('g').status,s.g.one("SELECT status FROM grant_uses WHERE id='w'").status],['granted','stopped'])
  })
  await fails(["if(result==='delivered') this.run('UPDATE grant_uses SET claim","this.run('UPDATE grant_uses SET claim"],s=>{
    s.g.give('g',{space:s.space,subject:s.a,object:s.b,action:'wake.new',resources:[s.talk],until:null,uses:null},2000,s.b)
    s.use('w','wake.new'); s.g.hand('w',s.b,uid(1),3001)
    assert.equal(s.g.hand('w',s.b,uid(2),3002).claim,uid(1))
  })
  await fails(["this.give(this.fresh(),{space,subject,object,action:'contact',","for(const action of ACTIONS) this.give(this.fresh(),{space,subject,object,action,"],
    s=>assert.equal(s.use('w','wake.new'),'refused'))
})
