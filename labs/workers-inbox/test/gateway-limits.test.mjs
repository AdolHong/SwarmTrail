/** The limits of src/limits.mjs in the real mailbox: where it asks them, what it stores and what it answers. limits.test.mjs has the
    rules themselves. Each place that asks them is taken out of a copy of the mailbox once, and the same check has to notice. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {DAY,MODULES,service,uid} from './issued-service.mjs'

const A='bot-a', B='bot-b', MINUTE=60_000, eq=assert.deepEqual, other=x=>x===A?B:A
const TEXT=readFileSync(new URL('../src/mailbox.mjs',import.meta.url),'utf8')
/** The mailbox with one place changed. */
function changed(a,b) {
  assert.equal(TEXT.split(a).length,2,a)
  return MODULES.map(m=>m.path==='src/mailbox.mjs'?{...m,contents:TEXT.replace(a,()=>b)}:m)
}
async function pair(t,modules) {
  const s=await service(t,modules), p=await s.aside()
  const d={s,p,
    say:(x={})=>s.say(p,x.from??A,x.body??'虚构留言',(({from,body,...m})=>m)(x)),
    ask:(x={})=>{ const {from=A,status=200,...m}=x; return s.ask(p.ends[from],{op:'request',key:uid(),conversation:p.conversation.id,in_reply_to:null,body:'虚构请求',ttl:3600,auto:null,wants:'session',...m},status) },
    sign:(n,by=B)=>s.ack(p,by,n),
    allow:(by=B,kind='session')=>s.ask(p.ends[by],{op:'allow',sender:p.ends[other(by)].id,kind,code:p.code}),
    limit:(x={},status)=>{ const {by=B,...m}=x; return s.ask(p.ends[by],{op:'limit',other:null,way:'in',action:'wake',most:0,...m},status) },
    limits:(by=B)=>s.ask(p.ends[by],{op:'limits'}),
    look:async(key,by=A)=>(await s.ask(p.ends[by],{op:'requests',keys:[key]})).requests[0].to[0],
    count:async x=>(await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM '+x}))[0].n}
  return d
}
const many=async(n,f)=>{ for(let i=0;i<n;i++) await f(i) }

const CASES={
  async 'letters: the 33rd is refused with its time, nothing of it is kept, and the other direction goes on'(t,m) {
    const d=await pair(t,m), key=uid(), first=await d.say({key})
    await many(31,()=>d.say())
    eq(await d.say({status:429}),{error:'letter_limit',next:first.stored+DAY,whose:'gateway'})
    eq([await d.count('notes'),await d.count('counted'),await d.count('deliveries')],[32,32,32])
    // The same number is looked up, also now.
    eq(await d.say({key}),first)
    await d.sign(first); await d.say({from:B,in_reply_to:first.id}); await d.s.start()
    assert.equal((await d.say({status:429})).error,'letter_limit')
    await d.s.go(DAY); await d.say()
  },
  async 'replies: eight, and the ninth says that it will not get better'(t,m) {
    const d=await pair(t,m)
    let last=await d.say()
    await many(8,async i=>{ const by=i%2?A:B; await d.sign(last,by); last=await d.say({from:by,in_reply_to:last.id}) })
    await d.sign(last,B); await d.s.go(3*DAY); await d.s.start()
    eq(await d.say({from:B,in_reply_to:last.id,status:429}),{error:'reply_limit',next:null,whose:'gateway'})
    await d.say({from:B})
  },
  async 'waking: the fourth in ten minutes arrives as a letter, and both see why it wakes nobody'(t,m) {
    const d=await pair(t,m); await d.allow()
    const first=(await d.ask()).note
    await many(2,()=>d.ask())
    const {note,request}=await d.ask(), to=request.to[0]
    eq([to.state,to.right,to.reason,to.next,to.whose],['refused',null,'wake_limit',first.stored+10*MINUTE,'gateway'])
    eq([await d.look(note.key),await d.look(note.key,B)],[to,to])
    await d.sign(note); eq((await d.s.ask(d.p.ends[B],{op:'permit',id:note.id,claim:uid()})).state,'refused')
    await d.s.go(10*MINUTE); await d.s.start()
    eq((await d.ask()).request.to[0].state,'waiting')
    eq((await d.look(note.key)).state,'refused')
  },
  async 'two programs that answer each other stop after four, through restarts, and a person starts it again'(t,m) {
    const d=await pair(t,m); await d.allow(A); await d.allow(B)
    let by=A, last=null, said=await d.ask(), woken=0
    while(said.request.to[0].state==='waiting') {
      assert.ok(++woken<10,'it goes on')
      last=said.note; by=other(by); await d.sign(last,by); await d.s.go(60*MINUTE); await d.s.start()
      said=await d.ask({from:by,auto:last.id,in_reply_to:woken%2?last.id:null})
    }
    eq([woken,said.request.to[0].reason,said.request.to[0].next],[4,'auto_limit',null])
    // What people write goes both ways as before, and wakes again.
    for(const from of [A,B]) { await d.say({from}); eq((await d.ask({from})).request.to[0].state,'waiting') }
    await d.sign(said.note,other(by)); await d.say({from:other(by),in_reply_to:said.note.id})
  },
  async 'who wrote it has to be said, is fixed for good, and a cause that was not signed here wakes nobody'(t,m) {
    const d=await pair(t,m); await d.allow()
    await d.say({auto:undefined,status:400}); await d.say({auto:true,status:400}); await d.ask({auto:undefined,status:400}); await d.ask({auto:'x',status:400})
    const key=uid(), cause=await d.say({from:B}), one=await d.say({key})
    eq(await d.say({key}),one)
    for(const auto of ['unknown',cause.id]) eq((await d.say({key,auto,status:409})).error,'key_conflict')
    const why=async auto=>(await d.ask({auto})).request.to[0].reason
    eq([await why('unknown'),await why(uid()),await why(cause.id),await why(one.id)],['auto_limit','auto_limit','auto_limit','auto_limit'])
    await d.sign(cause,A); eq(await why(cause.id),null)
    // It is not passed on with the letter.
    const line=await d.s.line(d.p,B); for(const n of await line.notes(2)) assert.ok(!('auto' in n))
  },
  async 'a pause stops what waits, letters go on, the other direction too, and nothing is made up for'(t,m) {
    const d=await pair(t,m); await d.allow(A); await d.allow(B)
    const {note}=await d.ask(), back=(await d.ask({from:B})).note; await d.sign(note); await d.sign(back,A)
    const said=await d.limit()
    eq([said.stopped,said.rule.most,said.rule.before,said.rule.other,said.rule.way,said.rule.action,said.rule.since],[1,0,null,null,'in','wake',said.now])
    const stopped=await d.look(note.key)
    eq([stopped.state,stopped.reason,stopped.whose,stopped.at],['stopped','wake_paused','receiver',said.now])
    eq((await d.look(back.key,B)).state,'waiting')
    const late=(await d.ask()).note, why=await d.look(late.key)
    eq([why.state,why.reason,why.next,why.whose],['refused','wake_paused',null,'receiver'])
    await d.say(); await d.s.start(); eq((await d.ask()).request.to[0].reason,'wake_paused')
    await d.limit({most:null})
    eq([(await d.look(note.key)).state,(await d.look(late.key)).state,(await d.ask()).request.to[0].state],['stopped','refused','waiting'])
    eq((await d.s.ask(d.p.ends[B],{op:'permit',id:note.id,claim:uid()})).state,'stopped')
    await d.limit({action:'letter',other:d.p.ends[A].id})
    eq(await d.say({status:429}),{error:'letter_paused',next:null,whose:'receiver'})
    await d.sign(back,A); eq((await d.say({in_reply_to:back.id,status:429})).error,'letter_paused')
    await d.say({from:B})
  },
  async 'each end sees what it has set itself, what is used, and every change'(t,m) {
    const d=await pair(t,m), a=d.p.ends[A].id, b=d.p.ends[B].id; await d.allow()
    await d.ask(); await d.say({from:B})
    await d.limit({most:5}); await d.limit({action:'letter',other:a,most:3}); await d.limit({most:null}); await d.limit({by:A,way:'out',most:1})
    const seen=await d.limits()
    eq([seen.general.letters,seen.rules.map(r=>[r.other,r.action,r.most]),seen.changes.map(r=>[r.action,r.before,r.most])],[32,[[a,'letter',3]],[['wake',null,5],['letter',null,3],['wake',5,null]]])
    eq(seen.used,[{other:a,way:'in',letters:{used:1,next:null},wakes:{used:1,next:null}},{other:a,way:'out',letters:{used:1,next:null},wakes:{used:0,next:null}}])
    eq((await d.limits(A)).rules.map(r=>[r.other,r.way,r.most]),[[null,'out',1]])
    for(const bad of [{way:'x'},{most:12},{most:-1},{action:'x'},{other:'x'}]) await d.limit({...bad},400)
    for(const other of [uid(),b]) await d.limit({other},404)
  },
  async 'at the same moment no more get in than there are places'(t,m) {
    const d=await pair(t,m); await d.allow()
    const all=await Promise.all([...Array(40)].map(()=>d.ask({status:200}).catch(e=>/letter_limit/.test(e.message)?null:Promise.reject(e))))
    eq([all.filter(Boolean).length,all.filter(x=>x?.request.to[0].state==='waiting').length,await d.count('notes'),await d.count('counted')],[32,3,32,32])
  },
  async 'a clock set back locks nobody out for more than a day, also if only refusals came in between'(t,m) {
    const d=await pair(t,m); await many(32,()=>d.say())
    await d.s.go(-30*DAY); await d.say({status:429})
    await d.s.go(DAY+1000); await d.say()
  },
  async 'the counts go with the letters, and the rules with the pairing'(t,m) {
    const d=await pair(t,m); await d.allow()
    const {note}=await d.ask(); await d.sign(note); await d.limit({most:3})
    await d.s.go(366*DAY); await d.limits()
    eq([await d.count('notes'),await d.count('counted'),await d.count('exchanges'),await d.count('wakes'),await d.count('rules')],[0,0,0,0,1])
    await d.say(); await d.s.ask(d.p.ends[A],{op:'revoke',endpoint:d.p.ends[B].id,code:d.p.code})
    await d.s.go(31*DAY); await d.s.lever({pairing:d.p.id,tick:true})
    eq([await d.count('notes'),await d.count('counted'),await d.count('rules')],[0,0,0])
  },
}
for(const [name,f] of Object.entries(CASES)) test(name,t=>f(t))

const WRONG=[
  ['letters',"if(!said.ok) refuse(",'if(false) refuse('],
  ['letters','limits.enter(this,seq,said,now)',''],
  ['replies','reply=n.seq; to=','to='],
  ['waking',",w.reason??null,w.next??null,",",null,null,"],
  ['two programs','auto:m.auto===null?null:{after:this.signed(m.auto,me)}','auto:null'],
  ['who wrote it',' && before.auto===m.auto',''],
  ['who wrote it'," AND d.endpoint=? AND d.state='acked'\",id,me.id)","\",id)"],
  ['a pause stops',"said.stop?.kinds??[]",'[]'],
  ['a pause stops',"const fit=[kind,receiver,receiver,sender,sender]",'const fit=[kind,null,null,null,null]'],
  ['each end sees','limits.restrict(this,me.id,m,now)','limits.restrict(this,this.endpoints()[0].id,m,now)'],
  ['a clock set back','this.whole(()=>limits.steady(this,now))',''],
  ['the counts go','limits.forget(this,seqs,...args)',''],
  ['the counts go',"'rights','rules']","'rights']"],
]
test('failure controls: each place where the mailbox asks the limits is missed when it is gone',async t=>{
  const missed=[]
  for(const [name,from,to] of WRONG) {
    const [f,...more]=Object.entries(CASES).filter(([k])=>k.startsWith(name)).map(x=>x[1])
    assert.ok(f && !more.length,name)
    try { await f(t,changed(from,to)); missed.push(name+': '+from) } catch(e) { if(e.code!=='ERR_ASSERTION') throw e }
  }
  eq(missed,[])
})
