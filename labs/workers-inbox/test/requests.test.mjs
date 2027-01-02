/** Letters that ask to be handed to an assistant: who may ask, who may allow it, and that each one is let go once, whatever comes in
between. ../connector/PROTOCOL.md has the contract. The orders and the failure controls for them are in requests-*.test.mjs. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {A,B,allow,ask,changed,disallow,follow,look,permit,request} from './requests-case.mjs'
import {DAY,service,uid} from './issued-service.mjs'

test('the gateway stops hard before and after every step, and nothing is let go twice',async t=>{
  const s=await service(t)
  for(const base of [['allow','request','sign','one','two','disallow','one'],['allow','request','sign','disallow','one','allow again','two']])
    for(let i=1;i<=base.length;i++) assert.equal(await follow(s,base.toSpliced(i,0,'restart')),null)
})

test('only the person\'s code gives a right, with the same count of failures as every other use of it',async t=>{
  const s=await service(t), p=await s.aside(), other=p.code.replace(/^./,c=>c==='0'?'1':'0')
  const rights=async()=>(await ask(s,p,B,{op:'rights'})).rights
  const bare={op:'allow',sender:p.ends[A].id,kind:'session'}
  await ask(s,p,B,bare,400)
  // Wrong or not even a code: one of five attempts each. Nothing is written, and nothing is said about the sender before the code.
  for(const [code,left] of [[other,4],['',3],[null,2]]) assert.deepEqual(await allow(s,p,{code},403),{error:'wrong_code',left})
  assert.deepEqual(await ask(s,p,B,{...bare,sender:uid(),code:other},403),{error:'wrong_code',left:1})
  assert.deepEqual(await rights(),[])
  // The right one, and the same again after a lost answer.
  const one=await allow(s,p)
  assert.equal((await allow(s,p)).id,one.id)
  // With a right already there a wrong code is refused too, and takes nothing away. The same count holds for revoking.
  assert.deepEqual(await ask(s,p,B,{op:'revoke',endpoint:p.ends[A].id,code:other},403),{error:'wrong_code',left:0})
  const locked=await allow(s,p,{},429)
  assert.equal(locked.error,'code_locked'); assert.ok(locked.next>s.now())
  assert.deepEqual((await rights()).map(r=>r.id),[one.id])
  // Withdrawing needs no code, not even now, and the other computer has a count of its own.
  await disallow(s,p); assert.deepEqual(await rights(),[])
  await allow(s,p,{by:A,sender:B})
  await s.go(3600_000); assert.notEqual((await allow(s,p)).id,one.id)
})

test('without the rule: a right is given without the code',async t=>{
  const s=await service(t,changed(["isID(m.sender) && HANDLING.includes(m.kind))\n    await this.proven(me,m.code,now)","isID(m.sender) && HANDLING.includes(m.kind))"])), p=await s.aside()
  await allow(s,p,{code:uid()})
  assert.equal((await ask(s,p,B,{op:'rights'})).rights.length,1,'the same wrong code that is refused above gives a right here')
})

test('a computer revoked while its code is being checked gets no right',async t=>{
  // The moment between the check and the writing is made long enough to be hit every time.
  const wait=["await this.proven(me,m.code,now)\n    return this.whole","await this.proven(me,m.code,now); await new Promise(r=>setTimeout(r,400))\n    return this.whole"]
  const run=async(status,...more)=>{
    const s=await service(t,changed(wait,...more)), p=await s.aside(['bot-a','bot-b','bot-c'])
    const late=allow(s,p,{},status)
    await new Promise(r=>setTimeout(r,100))
    await ask(s,p,'bot-c',{op:'revoke',endpoint:p.ends[B].id,code:p.code})
    await late
    return (await ask(s,p,A,{op:'rights'})).rights.length
  }
  assert.equal(await run(410),0)
  // Without the second look the grants themselves still know that this computer is out, and say so in another word.
  assert.equal(await run(409,['      this.still(me)\n      check(m.sender!==me.id','      check(m.sender!==me.id']),0)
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
  const other=await service(t,changed([' && this.wants(before)===wants','']))
  const q=await other.aside(); await request(other,q,{key})
  assert.equal((await request(other,q,{key,wants:'new'})).request.wants,'session','the control lets the change through unnoticed')
})

test('a withdrawal stops requests only: the letters arrive, and replies still go',async t=>{
  const s=await service(t), p=await s.aside(); await allow(s,p)
  const {note}=await request(s,p)
  assert.deepEqual(await disallow(s,p),{sender:p.ends[A].id,kind:'session',stopped:1,permitted:0,live:0})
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
    out.push((await look(s,late,one.note.key)).to[0].state)
    const r=await permit(s,late,one.note.id); out.push(r.state)
    if(r.state==='expired') assert.equal(r.at,one.note.until)
    return out
  }
  const good=['cancelled','stopped','waiting','stopped',0,'expired','expired']
  assert.deepEqual(await check(),good)
  for(const pair of [["if(state==='cancelled') for(const what of ['note','wake'])","if(state==='cancelled') for(const what of ['note'])"],
    ["this.grants.sweep(now)\n",'\n'],
    ["this.grants.take({do:'remove',at:now,by:OWNER,who:e.id})",'']])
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
  await allow(s,p,{sender:B},404); await ask(s,p,B,{op:'allow',sender:uid(),kind:'session',code:p.code},404)
  for(const bad of [{kind:'note'},{kind:'all'},{sender:'x'},{extra:1}]) await ask(s,p,B,{op:'allow',sender:p.ends[A].id,kind:'session',code:p.code,...bad},400)
  await ask(s,p,B,{op:'permit',id:note.id},400); await ask(s,p,B,{op:'permit',id:note.id,claim:'x'},400)
})

test('another version is refused before a request or a right is written, and the records go with the letter',async t=>{
  const s=await service(t), p=await s.aside(), count=async x=>(await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM '+x}))[0].n
  for(const version of ['0.2','0.3','']) for(const m of [{op:'request',key:uid(),conversation:p.conversation.id,in_reply_to:null,body:'x',ttl:60,auto:null,wants:'session'},
    {op:'allow',sender:p.ends[A].id,kind:'session',code:p.code},{op:'permit',id:uid(),claim:uid()}])
    assert.equal((await s.ask(p.ends[B],m,426,{headers:{'X-SwarmTrail-Version':version}})).error,'version_mismatch')
  const wakes="grant_uses WHERE action<>'contact'"
  assert.deepEqual([await count("grant_requests WHERE action<>'contact'"),await count(wakes),await count('notes')],[0,0,0])
  await allow(s,p); const {note}=await request(s,p); await s.ack(p,B,note); await permit(s,p,note.id)
  await s.go(364*DAY); assert.equal((await look(s,p,note.key)).to[0].state,'permitted')
  await s.go(2*DAY); assert.deepEqual(await look(s,p,note.key),{key:note.key,state:'unknown'})
  assert.equal(await count('grant_uses'),0)
})
