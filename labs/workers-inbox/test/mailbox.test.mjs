/** The notes of a long pairing: what is kept for how long, and what is said about a note whose end nobody saw. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {DAY,service,sha,uid} from './issued-service.mjs'
import {readFileSync} from 'node:fs'

// Read, not repeated here: what one part may be, and how often there is one.
const CHUNK=Number(/CHUNK=(\d+)/.exec(readFileSync(new URL('../src/mailbox.mjs',import.meta.url),'utf8'))[1]), PACE=DAY/4

const state=n=>[n.to[0].state,n.to[0].pushed], view={op:'view'}

test('a note waits for the other end, is handed over once, and its text goes with the signature',async t=>{
  const s=await service(t), p=await s.paired()
  const sent=await s.say(p,'bot-a','第一条'), key=sent.key
  assert.deepEqual(state(sent),['waiting',false])
  assert.equal(sent.digest,sha([key,p.conversation.id,'','第一条'].join('\n')))
  await s.go(5*DAY); await s.start()
  const b=await s.line(p,'bot-b'), [got]=await b.notes(1)
  assert.deepEqual([got.body,got.id,got.digest,got.endpoint],['第一条',sent.id,sent.digest,p.ends['bot-a'].id])
  assert.deepEqual(state((await s.status(p,'bot-a',key))[0]),['waiting',true])
  assert.equal((await s.ask(p.ends['bot-b'],{op:'ack',notes:[{id:got.id,digest:sha('x')}]})).notes[0].state,'other_content')
  const a=await s.line(p,'bot-a')
  assert.equal((await s.ack(p,'bot-b',got)).notes[0].state,'acked')
  assert.equal((await a.event('settled')).notes[0].to[0].state,'acked')
  // The answer to the signature was lost: the same again changes nothing, and nothing is handed over twice.
  const before=await s.status(p,'bot-a',key)
  assert.equal((await s.ack(p,'bot-b',got)).notes[0].state,'acked')
  assert.deepEqual(await s.status(p,'bot-a',key),before)
  assert.ok(!JSON.stringify(await s.lever({pairing:p.id,sql:'SELECT * FROM notes'})).includes('第一条'))
  b.ws.close(); await a.event('change'); await s.start()
  const again=await s.line(p,'bot-b')
  await s.say(p,'bot-a','第二条')
  assert.deepEqual((await again.notes(1)).map(n=>n.body),['第二条'])
})

test('stopped between the signature and the clearing, the text is cleared by whatever comes next',async t=>{
  for(const next of ['request','alarm']) {
    const s=await service(t), p=await s.paired(), b=await s.line(p,'bot-b')
    await s.say(p,'bot-a','要清的正文')
    const [got]=await b.notes(1), bodies=()=>s.lever({pairing:p.id,sql:'SELECT body,settled FROM notes'})
    // Before the signature a stop loses nothing.
    await s.start()
    assert.equal((await bodies())[0].body,'要清的正文')
    await s.lever({hold:true})
    await s.ack(p,'bot-b',got)
    const held=(await bodies())[0]
    assert.ok(held.settled && held.body)
    await s.start()
    if(next==='alarm') await s.lever({pairing:p.id,tick:true}); else await s.ask(p.ends['bot-a'],view)
    assert.equal((await bodies())[0].body,null)
    assert.equal((await s.status(p,'bot-a',got.key))[0].to[0].state,'acked')
  }
})

test('replies in reverse order stay with their notes, and only a signed note can be answered',async t=>{
  const s=await service(t), p=await s.paired(), b=await s.line(p,'bot-b'), a=await s.line(p,'bot-a')
  const one=await s.say(p,'bot-a','甲'), two=await s.say(p,'bot-a','乙')
  const got=await b.notes(2)
  assert.equal((await s.say(p,'bot-b','早了',{in_reply_to:one.id,status:404})).error,'reply_unavailable')
  await s.ack(p,'bot-b',...got)
  await s.say(p,'bot-b','答乙',{in_reply_to:two.id}); await s.say(p,'bot-b','答甲',{in_reply_to:one.id})
  assert.deepEqual((await a.notes(2)).map(n=>[n.body,n.in_reply_to]),[['答乙',two.id],['答甲',one.id]])
  assert.equal((await s.say(p,'bot-a','自答',{in_reply_to:one.id,status:404})).error,'reply_unavailable')
  assert.equal((await s.say(p,'bot-b','没有',{in_reply_to:uid(),status:404})).error,'reply_gone')
})

test('thirty days count from storing, a shorter wish ends sooner, and nothing renews them',async t=>{
  const s=await service(t), p=await s.paired()
  const away=await s.say(p,'bot-a','没交出'), short=await s.say(p,'bot-a','短',{ttl:3600})
  await s.go(3601_000)
  assert.deepEqual((await s.status(p,'bot-a',short.key))[0].to[0],{endpoint:p.ends['bot-b'].id,state:'expired',pushed:false,at:short.until})
  const b=await s.line(p,'bot-b')
  assert.deepEqual((await b.notes(1)).map(n=>n.body),['没交出'])
  const later=await s.say(p,'bot-b','给甲')
  b.ws.close()
  await s.go(20*DAY); await s.start()
  const again=await s.line(p,'bot-b'); await again.notes(1)
  await s.ask(p.ends['bot-a'],view)
  await s.go(10*DAY-3700_000)
  assert.deepEqual(state((await s.status(p,'bot-a',away.key))[0]),['waiting',true])
  await s.go(200_000)
  await s.lever({pairing:p.id,tick:true})
  // Handed over and never signed: over, but not said to be undelivered. A signature that comes now changes nothing.
  const over=(await s.status(p,'bot-a',away.key))[0]
  assert.deepEqual([...state(over),over.to[0].at],['expired',true,away.until])
  assert.equal((await s.ack(p,'bot-b',away)).notes[0].state,'expired')
  assert.deepEqual((await s.status(p,'bot-a',away.key))[0],over)
  const third=await s.line(p,'bot-a')
  assert.deepEqual((await third.notes(1)).map(n=>n.id),[later.id])
  assert.equal((await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM notes WHERE body IS NOT NULL'}))[0].n,1)
  await s.go(2*3600_000+2*DAY)
  assert.deepEqual(state((await s.status(p,'bot-b',later.key))[0]),['expired',true])
})

test('cancelling stops only what is unsigned, and says whether it had been handed over',async t=>{
  const s=await service(t), p=await s.paired()
  const one=await s.say(p,'bot-a','没交出'), stop=(n,who='bot-a',status)=>s.ask(p.ends[who],{op:'cancel',key:n.key},status)
  assert.equal((await stop(one,'bot-b',404)).error,'note_unavailable')
  const gone=await stop(one)
  assert.deepEqual(state(gone),['cancelled',false])
  assert.deepEqual(await stop(one),gone)
  const b=await s.line(p,'bot-b'), two=await s.say(p,'bot-a','交出'), three=await s.say(p,'bot-a','签收')
  const got=await b.notes(2)
  assert.deepEqual(state(await stop(two)),['cancelled',true])
  await s.ack(p,'bot-b',got[1])
  assert.equal((await stop(three,'bot-a',409)).error,'already_final')
})

test('revoking stops both directions of that computer, counts them apart, and leaves the others alone',async t=>{
  const s=await service(t), p=await s.paired(['bot-a','bot-b','bot-c']), c=await s.line(p,'bot-c')
  const text=n=>n.to.map(d=>[d.state,d.pushed])
  const first=await s.say(p,'bot-a','都收'), [toC]=await c.notes(1)
  await s.ack(p,'bot-c',toC)
  const b=await s.line(p,'bot-b'), [toB]=await b.notes(1)
  await s.ack(p,'bot-b',toB)
  const handed=await s.say(p,'bot-a','交给乙'); await b.notes(2)
  b.ws.close(); await c.event('change')
  const kept=await s.say(p,'bot-a','乙不在'), from=await s.say(p,'bot-b','乙写的')
  await c.notes(4)
  const r=await s.ask(p.ends['bot-c'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code})
  assert.deepEqual([r.to,r.from],[{unsent:1,unsure:1},{unsent:1,unsure:1}])
  // Again, after a lost answer: the same record, not a second revocation.
  await s.go(1000)
  assert.deepEqual(await s.ask(p.ends['bot-c'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code}),r)
  const [n1,n2,n3,n4]=await s.status(p,'bot-a',first.key,handed.key,kept.key,from.key), at=(n,who)=>n.to.find(d=>d.endpoint===p.ends[who].id)
  assert.equal(at(n1,'bot-b').state,'acked')
  assert.deepEqual([at(n2,'bot-b').state,at(n2,'bot-b').pushed],['stopped',true])
  assert.deepEqual([at(n3,'bot-b').state,at(n3,'bot-b').pushed],['stopped',false])
  assert.equal(text(n4).filter(x=>x[0]==='stopped').length,2)
  // A and C were not concerned: their own notes are still there, and the pairing goes on.
  assert.equal(at(n2,'bot-c').state,'waiting')
  assert.equal((await s.ack(p,'bot-c',handed)).notes[0].state,'acked')
  assert.equal((await s.ask(p.ends['bot-a'],view)).over,null)
  assert.equal((await s.say(p,'bot-a','继续')).to.length,1)
  await s.line(p,'bot-b',410); await s.start(); await s.line(p,'bot-b',410)
})

test('records go a year after their note was settled, or thirty days after the revocation, whichever is first',async t=>{
  const s=await service(t), p=await s.paired(), b=await s.line(p,'bot-b')
  const old=await s.say(p,'bot-a','旧'); await s.ack(p,'bot-b',(await b.notes(1))[0])
  b.ws.close()
  await s.go(364*DAY)
  assert.equal((await s.status(p,'bot-b',old.key))[0].id,old.id)
  const unsure=await s.say(p,'bot-a','不签'); await (await s.line(p,'bot-b')).notes(1)
  await s.go(DAY+1000)
  assert.deepEqual(await s.status(p,'bot-a',old.key),[{key:old.key,state:'unknown'}])
  assert.equal((await s.say(p,'bot-b','回旧的',{in_reply_to:old.id,status:404})).error,'reply_gone')
  await s.start()
  assert.equal((await s.ack(p,'bot-b',old)).notes[0].state,'unknown')
  // One without a signature is settled by its deadline, and its year starts there. It is never called undelivered.
  await s.go(29*DAY+364*DAY); await s.lever({pairing:p.id,tick:true})
  assert.deepEqual(state((await s.status(p,'bot-a',unsure.key))[0]),['expired',true])
  await s.go(2*DAY); await s.lever({pairing:p.id,tick:true})
  assert.equal((await s.status(p,'bot-a',unsure.key))[0].state,'unknown')
  const last=await s.say(p,'bot-a','撤前')
  await s.ask(p.ends['bot-a'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code})
  assert.equal((await s.say(p,'bot-a','没有人',{status:409})).error,'no_recipient')
  await s.go(29*DAY)
  assert.deepEqual(state((await s.status(p,'bot-a',last.key))[0]),['stopped',false])
  await s.go(DAY+1000); await s.lever({pairing:p.id,tick:true})
  for(const [table,n] of [['notes',0],['deliveries',0],['endpoints',0],['conversations',0],['tries',0],['pairing',1]])
    assert.equal((await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM '+table}))[0].n,n,table)
  assert.deepEqual(await s.lever({pairing:p.id,sql:'SELECT id,digest,code,purged FROM pairing'}),[{id:p.id,digest:null,code:null,purged:1}])
  for(const who of ['bot-a','bot-b']) assert.equal((await s.ask(p.ends[who],view,410)).error,'pairing_gone')
  assert.equal((await s.ask(p.owner(),p.opening(),410)).error,'pairing_over')
  const x=await s.paired()
  assert.deepEqual([(await s.ask(x.ends['bot-a'],view)).pairing,(await s.lever({pairing:x.id,sql:'SELECT count(*) AS n FROM notes'}))[0].n],[x.id,0])
})

test('a full day stops new notes only, and a place comes back 24 hours after its own note',async t=>{
  const s=await service(t), p=await s.paired(), first=await s.say(p,'bot-a','0')
  await s.go(3600_000)
  // Letters to one other end have a lower limit of their own, see limits.mjs. Replies and letters to others fill up the day as well.
  await Promise.all(Array.from({length:31},(_,i)=>s.say(p,'bot-a',String(i))))
  await s.lever({pairing:p.id,sql:`WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM c WHERE i<168) INSERT INTO notes(id,op,conversation,endpoint,digest,stored,until,settled)
    SELECT i,i,'${p.conversation.id}','${p.ends['bot-a'].id}','x',${s.now()},${s.now()+DAY},${s.now()} FROM c`})
  const full=await s.say(p,'bot-a','满',{status:429})
  assert.deepEqual(full,{error:'daily_limit',next:first.stored+DAY})
  assert.equal((await s.ask(p.ends['bot-a'],view)).room.left,0)
  const b=await s.line(p,'bot-b'), some=await b.notes(20)
  assert.equal((await s.ack(p,'bot-b',...some)).notes.length,20)
  await b.notes(32)
  await s.say(p,'bot-b','对方照写',{in_reply_to:some[0].id})
  await s.ask(p.ends['bot-a'],{op:'cancel',key:(await b.notes(32))[30].key})
  await s.start()
  assert.equal((await s.say(p,'bot-a','满',{status:429})).error,'daily_limit')
  await s.go(23*3600_000)
  await s.say(p,'bot-a','有一格'); await s.say(p,'bot-a','又满',{status:429})
  await s.ask(p.ends['bot-a'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code})
})

test('one connection for each end, a silent one makes room, and the heartbeat is answered without the mailbox',async t=>{
  const s=await service(t), p=await s.paired(), b=await s.line(p,'bot-b')
  assert.equal((await s.line(p,'bot-b',409)).error,'already_connected')
  b.ws.send('pulse')
  await new Promise(r=>setTimeout(r,200))
  assert.equal(b.seen.at(-1),'pulse')
  const online=async()=>(await s.ask(p.ends['bot-a'],view)).endpoints.map(e=>e.online)
  assert.deepEqual(await online(),[false,true])
  await s.go(91_000)
  assert.deepEqual(await online(),[false,false])
  const next=await s.line(p,'bot-b')
  next.ws.send('claim'); assert.equal(await next.closed(),1008)
})

test('what a note may be',async t=>{
  const s=await service(t), p=await s.paired(), b=x=>s.say(p,'bot-a','x',{status:400,...x}), key=uid()
  for(const bad of [{key:'x'},{conversation:null},{body:''},{body:' \n'},{body:'字'.repeat(4001)},{ttl:4},{ttl:30*86400+1},{ttl:1.5},{in_reply_to:'x'},{wake:true},{plan:['bot-b']}]) await b(bad)
  await s.say(p,'bot-a','字'.repeat(4000))
  assert.equal((await b({conversation:uid(),status:404})).error,'conversation_unavailable')
  const one=await s.say(p,'bot-a','一',{key})
  assert.deepEqual(await s.say(p,'bot-a','一',{key}),one)
  assert.equal((await b({key,status:409})).error,'key_conflict')
})

test('a full year of records is removed in parts, and nobody reads them meanwhile',async t=>{
  const s=await service(t), p=await s.paired(), {id}=p.ends['bot-a'], count=async()=>(await s.lever({pairing:p.id,sql:'SELECT count(*) AS n FROM notes'}))[0].n
  await s.lever({pairing:p.id,sql:`WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM c WHERE i<${2*CHUNK+10}) INSERT INTO notes(id,op,conversation,endpoint,digest,stored,until,settled)
    SELECT i,i,'${p.conversation.id}','${id}','x',${s.now()},${s.now()},${s.now()} FROM c`})
  await s.ask(p.ends['bot-a'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code})
  await s.go(31*DAY)
  assert.equal((await s.ask(p.ends['bot-a'],view,410)).error,'pairing_gone')
  assert.equal(await count(),CHUNK+10)
  // Whoever asks in between, and however often, removes nothing more until it is time.
  for(let i=0;i<3;i++) { await s.ask(p.ends['bot-a'],view,410); await s.lever({pairing:p.id,tick:true}) }
  assert.equal(await count(),CHUNK+10)
  for(const n of [10,0]) { await s.go(PACE); await s.lever({pairing:p.id,tick:true}); assert.equal(await count(),n) }
})

test('the worst part that can be removed writes no more rows than it may, in a pairing that goes on and in one that is over',async t=>{
  for(const over of [false,true]) {
    const s=await service(t), p=await s.paired(), [a,b]=['bot-a','bot-b'].map(x=>p.ends[x].id), sql=q=>s.lever({pairing:p.id,sql:q})
    const many=`WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM c WHERE i<${CHUNK+500})`, old=s.now()-400*DAY
    // Every letter asked to wake, and every one opened an exchange of its own. That is the most that hangs on one.
    await sql(`${many} INSERT INTO notes(seq,id,op,conversation,endpoint,digest,stored,until,settled) SELECT i,i,i,'${p.conversation.id}','${a}','x',${old},${old},${over?s.now():old} FROM c`)
    await sql(`${many} INSERT INTO deliveries SELECT i,'${b}','acked',1,1 FROM c`)
    await sql(`${many} INSERT INTO counted SELECT i,'${b}','${a}',i,'${b}',0,0,0,0,0,${old} FROM c`)
    await sql(`${many} INSERT INTO exchanges SELECT i,'${b}',0,0 FROM c`)
    await sql(`${many} INSERT INTO wakes SELECT i,'${b}','${a}','new',${old} FROM c`)
    for(const what of ['note','wake']) await sql(`${many} INSERT INTO grant_uses(id,space,subject,object,action,resource,until,status,why,let_in) SELECT i||':${b}:${what}','${p.id}','${a}','${b}','contact','x',1,'delivered','granted',1 FROM c`)
    if(over) {
      // And many decisions, which go after the letters.
      await sql(`${many.replace(CHUNK+500,CHUNK*8)} INSERT INTO grant_history(request,at,what,result,by) SELECT 'r'||i,1,'apply','pending','x' FROM c`)
      await s.ask(p.ends['bot-a'],{op:'revoke',endpoint:b,code:p.code}); await s.go(31*DAY)
    }
    const left=async()=>(await sql('SELECT (SELECT count(*) FROM notes)+(SELECT count(*) FROM grant_uses)+(SELECT count(*) FROM counted)+(SELECT count(*) FROM wakes)+(SELECT count(*) FROM exchanges) AS n'))[0].n
    const parts=[]; await s.lever({written:true})
    for(let i=0;i<8;i++) { await s.lever({pairing:p.id,tick:true}); await s.ask(p.ends['bot-a'],view,over?410:200); parts.push(await s.lever({written:true})); await s.go(PACE) }
    t.diagnostic((over?'over':'going on')+': '+parts.join(' '))
    // A few more rows are the marks of the pairing itself and the clock, never the records.
    assert.ok(parts[0]>=CHUNK*7 && Math.max(...parts)<=CHUNK*7+20,parts.join(' '))
    assert.ok(CHUNK*7*4<=70_000)
    assert.equal(await left(),0)
    if(over) for(const x of ['uses','history','versions','numbers','requests','limits','removed','clock']) assert.equal((await sql('SELECT count(*) AS n FROM grant_'+x))[0].n,0,x)
  }
})

test('a program of another version is refused before anything is read or written, whatever it asks',async t=>{
  const s=await service(t), p=await s.paired(), note=await s.say(p,'bot-a','同版写的'), tables=['pairing','endpoints','notes','deliveries','conversations']
  const dump=async()=>JSON.stringify(await Promise.all(tables.map(x=>s.lever({pairing:p.id,sql:'SELECT * FROM '+x}))))
  const before=await dump()
  for(const version of ['0.1','9.9','']) for(const m of [view,{op:'say',key:uid(),conversation:p.conversation.id,in_reply_to:null,body:'异版',ttl:60,auto:null},{op:'cancel',key:note.key},
    {op:'status',keys:[note.key]},{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code}])
    assert.equal((await s.ask(p.ends['bot-a'],m,426,{headers:{'X-SwarmTrail-Version':version}})).error,'version_mismatch',version+' '+m.op)
  assert.equal(await dump(),before)
  assert.equal((await s.ask(p.ends['bot-a'],view)).me,p.ends['bot-a'].id)
})
