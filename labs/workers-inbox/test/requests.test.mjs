/** Letters that ask to be handed to an assistant: who may ask, and that each one is let go once, whatever comes in between.
Every rule is taken out of a copy of the gateway once, and the same check has to notice. ../connector/PROTOCOL.md has the contract. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {DAY,MODULES,service,uid} from './issued-service.mjs'

const A='bot-a', B='bot-b'
const ask=(s,p,who,body,status)=>s.ask(p.ends[who],body,status)
const request=(s,p,{from=A,wants='session',key=uid(),body='虚构请求',ttl=3600,status=200,reply=null,auto=null}={})=>
  ask(s,p,from,{op:'request',key,conversation:p.conversation.id,in_reply_to:reply,body,ttl,auto,wants},status)
const allow=(s,p,{by=B,sender=A,kind='session',op='allow'}={},status)=>ask(s,p,by,{op,sender:p.ends[sender].id,kind},status)
const disallow=(s,p,x={},status)=>allow(s,p,{...x,op:'disallow'},status)
const permit=(s,p,id,claim=uid(),{by=B,status=200}={})=>ask(s,p,by,{op:'permit',id,claim},status)
const look=async(s,p,key,who=A)=>(await ask(s,p,who,{op:'requests',keys:[key]})).requests[0]

/** The gateway with one line changed. */
function changed(...pairs) {
  let text=readFileSync(new URL('../src/mailbox.mjs',import.meta.url),'utf8')
  for(const [a,b] of pairs) { assert.equal(text.split(a).length,2,a); text=text.replace(a,b) }
  return MODULES.map(m=>m.path==='src/mailbox.mjs'?{...m,contents:text}:m)
}

/** What has to come out, from the rules alone. One letter, one right at a time, two programs that ask with their own numbers. */
function model() {
  let right=0, rights=0, letter=null, signed=false
  return {
    allow() { right||=++rights; return right },
    disallow() {
      const was=right; right=0
      if(letter?.state==='waiting' && letter.right===was) letter.state='stopped'
    },
    request() { letter={state:right?'waiting':'refused',right:right||null,claim:null} },
    sign() { if(letter) signed=true },
    permit(claim) {
      if(!letter) return 'request_unavailable'
      if(letter.state==='waiting') { if(!signed) return 'not_signed'; Object.assign(letter,{state:'permitted',claim}) }
      return {...letter}
    },
    look:()=>letter && letter.state
  }
}
const orders=all=>all.length?all.flatMap((x,i)=>orders(all.toSpliced(i,1)).map(r=>[x,...r])):[[]]

/** Goes through one order and returns the first thing that is not as the model says, or null. */
async function follow(s,order) {
  const p=await s.aside(), m=model(), key=uid(), ids=[], claims={one:uid(),two:uid()}
  let note=null, first=null
  for(const step of order) {
    if(step.startsWith('allow')) {
      const n=m.allow(), r=await allow(s,p)
      ids[n]??=r.id
      if(ids[n]!==r.id || ids.indexOf(r.id)!==n) return order+': right at '+step
    }
    else if(step==='disallow') { m.disallow(); await disallow(s,p) }
    else if(step==='request') { m.request(); note=(await request(s,p,{key})).note }
    else if(step==='sign') { m.sign(); if(note) await s.ack(p,B,note) }
    else if(step==='restart') await s.start()
    else {
      const want=m.permit(claims[step]), got=await permit(s,p,note?.id??uid(),claims[step],{status:typeof want==='string'?(want==='not_signed'?409:404):200})
      if(typeof want==='string'?got.error!==want:got.state!==want.state || got.claim!==want.claim || got.right!==(ids[want.right]??null)) return order+': '+step+' '+JSON.stringify(got)
      if(want.state==='permitted') {
        first??=JSON.stringify(got)
        if(JSON.stringify(got)!==first) return order+': another answer'
      }
    }
    // Both sides read the same thing at every moment.
    if(note) for(const who of [A,B]) { const seen=(await look(s,p,key,who)).to[0].state; if(seen!==m.look()) return order+': '+who+' sees '+seen+' after '+step }
  }
  return null
}
async function all(s,list) {
  const bad=[]
  for(let i=0;i<list.length;i+=24) bad.push(...(await Promise.all(list.slice(i,i+24).map(o=>follow(s,o).catch(e=>o+': '+e.message)))).filter(Boolean))
  return bad
}
const SMALL=['allow','request','sign','disallow','one','two']

test('every order of giving, asking, signing, withdrawing and two programs letting it go',async t=>{
  const s=await service(t), list=orders(SMALL)
  assert.equal(list.length,720)
  assert.deepEqual(await all(s,list),[])
  // Withdrawn and given again: the old letter stays as it was, whatever the order.
  assert.deepEqual(await all(s,orders(['disallow','allow again','sign','one']).map(o=>['allow','request',...o])),[])
})

test('the gateway stops hard before and after every step, and nothing is let go twice',async t=>{
  const s=await service(t)
  for(const base of [['allow','request','sign','one','two','disallow','one'],['allow','request','sign','disallow','one','allow again','two']])
    for(let i=1;i<=base.length;i++) assert.equal(await follow(s,base.toSpliced(i,0,'restart')),null)
})

test('failure controls: each rule gone is noticed by the same orders',async t=>{
  for(const [name,...pairs] of [
    ['a withdrawal leaves waiting requests',["this.run(\"UPDATE requests SET state='stopped',at=? WHERE right=? AND state='waiting'\",now,right.id)",'']],
    ['a second number takes over',["if(r.state==='waiting') {","if(r.state==='waiting' || r.state==='permitted') {"]],
    ['let go without a signature',["check(this.one(\"SELECT 1 FROM deliveries WHERE seq=? AND endpoint=? AND state='acked'\",n.seq,me.id),409,'not_signed')",'']],
    ['a missing right is not looked at',["may:to.filter(id=>right[id])","may:to"]],
    ['given twice makes two rights',["if(!this.right(m.sender,me.id,m.kind)) {","this.run('UPDATE rights SET ended=? WHERE ended IS NULL',now); {"]]])
    await t.test(name,async t=>assert.ok((await all(await service(t,changed(...pairs)),orders(SMALL).filter((_,i)=>i%5===0).concat([['allow','request','allow','sign','disallow','one']]))).length>0))
})

test('at the same moment: one comes first and everybody reads the same',async t=>{
  const s=await service(t), seen=new Set()
  for(let i=0;i<40;i++) {
    const p=await s.aside(); await allow(s,p)
    const {note}=await request(s,p); await s.ack(p,B,note)
    const claims=[uid(),uid()], jobs=[()=>permit(s,p,note.id,claims[0]),()=>permit(s,p,note.id,claims[1]),()=>disallow(s,p)]
    const got=await Promise.all(i%2?jobs.map(f=>f()):jobs.reverse().map(f=>f()).reverse())
    assert.deepEqual(got[0],got[1])
    const end=got[2], state=got[0].state
    seen.add(state)
    assert.deepEqual([end.stopped,end.permitted],state==='permitted'?[0,1]:[1,0])
    assert.equal(got.slice(0,2).filter((g,n)=>g.claim===claims[n]).length,+(state==='permitted'))
    for(const who of [A,B]) assert.equal((await look(s,p,note.key,who)).to[0].state,state)
  }
  assert.deepEqual([...seen].sort(),['permitted','stopped'],'both orders have to occur')
})

test('without the right the letter arrives as a plain one, the sender is told, and it stays that way',async t=>{
  const s=await service(t), p=await s.aside(), b=await s.line(p,B)
  const {note,request:r}=await request(s,p)
  assert.deepEqual([r.wants,r.to[0].state,r.to[0].right],['session','refused',null])
  const [got]=await b.notes(1)
  // Nothing was added to what a receiver is given.
  assert.deepEqual(Object.keys(got).sort(),['body','conversation','digest','endpoint','id','in_reply_to','key','stored','until'])
  await s.ack(p,B,got); await allow(s,p)
  assert.equal((await permit(s,p,note.id)).state,'refused')
  // The right for one way says nothing about the other one, nor about the other direction.
  assert.equal((await request(s,p,{wants:'new'})).request.to[0].state,'refused')
  assert.equal((await request(s,p,{from:B})).request.to[0].state,'refused')
  assert.equal((await request(s,p)).request.to[0].state,'waiting')
})

test('what was asked for cannot be changed, and an old number is only looked up',async t=>{
  const s=await service(t), p=await s.aside(); await allow(s,p); await allow(s,p,{kind:'new'})
  const key=uid(), one=await request(s,p,{key}), say={op:'say',key,conversation:p.conversation.id,in_reply_to:null,body:'虚构请求',ttl:3600,auto:null}
  assert.deepEqual(await request(s,p,{key}),one)
  assert.equal((await request(s,p,{key,wants:'new',status:409})).error,'key_conflict')
  assert.equal((await ask(s,p,A,say,409)).error,'key_conflict')
  const plain=await s.say(p,A,'普通',{key:uid()})
  assert.equal((await request(s,p,{key:plain.key,body:'普通',status:409})).error,'key_conflict')
  assert.deepEqual(await look(s,p,plain.key),{key:plain.key,id:plain.id,wants:'note',to:[]})
  assert.equal((await permit(s,p,plain.id,uid(),{status:404})).error,'request_unavailable')
  for(const wants of ['note','run','',null]) await request(s,p,{wants,status:400})
  const other=await service(t,changed([' && this.wants(before.seq)===wants','']))
  const q=await other.aside(); await request(other,q,{key})
  assert.equal((await request(other,q,{key,wants:'new'})).request.wants,'session','the control lets the change through unnoticed')
})

test('a withdrawal stops requests only: the letters arrive, and replies still go',async t=>{
  const s=await service(t), p=await s.aside(); await allow(s,p)
  const {note}=await request(s,p)
  assert.deepEqual(await disallow(s,p),{sender:p.ends[A].id,kind:'session',stopped:1,permitted:0})
  assert.deepEqual((await disallow(s,p)).stopped,1)        // The same again after a lost answer.
  const b=await s.line(p,B), [got]=await b.notes(1)
  assert.equal(got.id,note.id)
  await s.ack(p,B,got)
  assert.equal((await s.say(p,B,'答',{in_reply_to:note.id})).in_reply_to,note.id)
})

test('a request ends with its deadline, its cancellation and the revocation of either computer',async t=>{
  const check=async modules=>{
    const s=await service(t,modules), out=[]
    const late=await s.aside(); await allow(s,late)
    const one=await request(s,late,{ttl:60}); await s.ack(late,B,one.note)
    const gone=await s.aside(); await allow(s,gone)
    const two=await request(s,gone); await ask(s,gone,A,{op:'cancel',key:two.note.key}); out.push((await look(s,gone,two.note.key)).to[0].state)
    const p=await s.aside(['bot-a','bot-b','bot-c']); await allow(s,p); await allow(s,p,{by:'bot-c'})
    const three=await request(s,p); await s.ack(p,B,three.note); await s.ack(p,'bot-c',three.note)
    await ask(s,p,'bot-c',{op:'revoke',endpoint:p.ends[B].id,code:p.code})
    const to=(await look(s,p,three.note.key)).to
    out.push(...[B,'bot-c'].map(w=>to.find(x=>x.endpoint===p.ends[w].id).state))
    await ask(s,p,'bot-c',{op:'revoke',endpoint:p.ends[A].id,code:p.code})
    out.push((await permit(s,p,three.note.id,uid(),{by:'bot-c'})).state,(await ask(s,p,'bot-c',{op:'rights'})).rights.length)
    await s.go(60_000)
    const r=await permit(s,late,one.note.id); out.push(r.state)
    if(r.state==='expired') assert.equal(r.at,one.note.until)
    return out
  }
  const good=['cancelled','stopped','waiting','stopped',0,'expired']
  assert.deepEqual(await check(),good)
  for(const pair of [["if(state!=='acked') this.run(\"UPDATE requests","if(false) this.run(\"UPDATE requests"],
    ["this.run(\"UPDATE requests SET state='expired',at=until WHERE state='waiting' AND until<=?\",now)",''],
    ["this.run(\"UPDATE requests SET state='stopped',at=? WHERE state='waiting' AND (endpoint=? OR seq IN (SELECT seq FROM notes WHERE endpoint=?))\",now,e.id,e.id)",'']])
    assert.notDeepEqual(await check(changed(pair)),good,pair[0])
})

test('only the receiving side gives and withdraws, and others learn nothing about it',async t=>{
  const s=await service(t), p=await s.aside(['bot-a','bot-b','bot-c'])
  await allow(s,p); await allow(s,p,{by:'bot-c',kind:'new'})
  const own=(await ask(s,p,B,{op:'rights'})).rights
  assert.deepEqual(own.map(r=>[r.sender,r.receiver,r.kind]),[[p.ends[A].id,p.ends[B].id,'session']])
  assert.equal((await ask(s,p,A,{op:'rights'})).rights.length,2)
  // The sender saying the same words gives a right for letters to itself, and takes nothing away from the other one.
  await allow(s,p,{by:A,sender:B}); await disallow(s,p,{by:A,sender:B}); await disallow(s,p,{by:'bot-c'})
  assert.deepEqual((await ask(s,p,B,{op:'rights'})).rights,own)
  const {note,request:r}=await request(s,p), state=who=>r.to.find(x=>x.endpoint===p.ends[who].id).state
  assert.deepEqual([state(B),state('bot-c')],['waiting','refused'])
  assert.deepEqual((await look(s,p,note.key,'bot-c')).to.map(x=>x.endpoint),[p.ends['bot-c'].id])
  assert.equal((await permit(s,p,note.id,uid(),{by:A,status:404})).error,'request_unavailable')
  await allow(s,p,{sender:B},404); await ask(s,p,B,{op:'allow',sender:uid(),kind:'session'},404)
  for(const bad of [{kind:'note'},{kind:'all'},{sender:'x'},{code:1}]) await ask(s,p,B,{op:'allow',sender:p.ends[A].id,kind:'session',...bad},400)
  await ask(s,p,B,{op:'permit',id:note.id},400); await ask(s,p,B,{op:'permit',id:note.id,claim:'x'},400)
})

test('another version is refused before a request or a right is written, and the records go with the letter',async t=>{
  const s=await service(t), p=await s.aside(), count=async x=>(await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM '+x}))[0].n
  for(const version of ['0.2','0.3','']) for(const m of [{op:'request',key:uid(),conversation:p.conversation.id,in_reply_to:null,body:'x',ttl:60,auto:null,wants:'session'},
    {op:'allow',sender:p.ends[A].id,kind:'session'},{op:'permit',id:uid(),claim:uid()}])
    assert.equal((await s.ask(p.ends[B],m,426,{headers:{'X-SwarmTrail-Version':version}})).error,'version_mismatch')
  assert.deepEqual([await count('rights'),await count('requests'),await count('notes')],[0,0,0])
  await allow(s,p); const {note}=await request(s,p); await s.ack(p,B,note); await permit(s,p,note.id)
  await s.go(364*DAY); assert.equal((await look(s,p,note.key)).to[0].state,'permitted')
  await s.go(2*DAY); assert.deepEqual(await look(s,p,note.key),{key:note.key,state:'unknown'})
  assert.equal(await count('requests'),0)
})
