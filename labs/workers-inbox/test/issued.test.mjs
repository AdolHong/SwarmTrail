/** The service side of LOCAL-ISSUER.md: what a grant must be, how a pairing opens, and how the computer that signs is put out. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {ORIGIN,DAY,b64,issuer,secret,service,sha,uid} from './issued-service.mjs'

const view={op:'view'}

test('every defect of a grant is refused, and before the signature holds nobody learns which',async t=>{
  const s=await service(t), p=await s.paired(), {k,claims,grant:good}=p.ends['bot-b'], as=(grant,key=k)=>({grant,k:key})
  assert.equal((await s.ask(as(good),view)).me,claims.endpoint)
  const [h,c,sig]=good.split('.'), other=issuer()
  const flip=x=>(x[5]==='A'?x.slice(0,5)+'B':x.slice(0,5)+'A')+x.slice(6), head=x=>s.key.make(claims,x)
  const unsigned=[null,'','x','a.b.c',good+'.x',[h,c,flip(sig)].join('.'),[h,flip(c),sig].join('.'),[h,c,''].join('.'),
    [h,b64(JSON.stringify({...claims,identity:'bot-a'})),sig].join('.'),other.make(claims),good+'=',good.replace('.',' .'),
    other.make(claims,{alg:'EdDSA',typ:'st-grant+jwt',kid:s.key.kid}),head({alg:'none',typ:'st-grant+jwt',kid:s.key.kid}),
    head({alg:'HS256',typ:'st-grant+jwt',kid:s.key.kid}),head({alg:'EdDSA',typ:'JWT',kid:s.key.kid}),head({alg:'EdDSA',typ:'st-grant+jwt'}),
    head({alg:'EdDSA',typ:'st-grant+jwt',kid:other.kid}),head({alg:'EdDSA',typ:'st-grant+jwt',kid:s.key.kid,crit:['x']}),s.key.make('not json'),good+'A'.repeat(1300)]
  for(const bad of unsigned) assert.deepEqual(await s.ask(as(bad),view,401),{error:'unauthorized'},String(bad).slice(0,40))
  const signed=(change,drop)=>{const x={...claims,...change};if(drop) delete x[drop];return as(s.key.make(x))}
  for(const field of Object.keys(claims)) assert.deepEqual(await s.ask(signed({},field),view,401),{error:'bad_grant'},field)
  for(const change of [{v:1},{v:'2'},{extra:1},{identity:'atlas'},{identity:'owner'},{pairing:'x'},{endpoint:null},{key:'x'},{sys:'x'},{until:1},{until:Math.floor(Date.now()/1000)+60}])
    assert.deepEqual(await s.ask(signed(change),view,401),{error:'bad_grant'},JSON.stringify(change))
  assert.deepEqual(await s.ask(signed({aud:uid()}),view,401),{error:'wrong_service'})
  // Rightly signed, but not what the pairing was opened with.
  for(const change of [{identity:'bot-c'},{endpoint:uid()},{endpoint:p.ends['bot-a'].id}]) assert.deepEqual(await s.ask(signed(change),view,403),{error:'wrong_grant'})
  assert.deepEqual(await s.ask(signed({pairing:uid()}),view,403),{error:'not_paired'})
  const fresh=secret()
  assert.deepEqual(await s.ask(as(s.key.make({...claims,key:sha(fresh)}),fresh),view,403),{error:'wrong_grant'})
  for(const bad of [null,secret(),p.ends['bot-a'].k,'short']) assert.deepEqual(await s.ask(as(good,bad),view,401),{error:'wrong_key'})
})

test('no public way in besides the two known paths, and each kind of grant opens its own operations only',async t=>{
  const s=await service(t), p=await s.paired(), b=p.ends['bot-b']
  for(const [path,extra] of [['/',{}],['/v1/',{}],['/admin',{}],['/v1?x=1',{}],['/healthz',{}],['/v1',{Origin:ORIGIN}],['/v1',{Cookie:'a=b'}]])
    await s.ask(b,view,404,{path,headers:extra})
  await s.ask(b,view,404,{method:'GET'})
  for(const op of ['standing','open','post','new','claim','start','finish','delegate','member','close','constructor','fetch','sweep','proven']) assert.equal((await s.ask(b,{op},400)).error,'bad_operation')
  for(const op of ['view','say','revoke','recode','status']) assert.equal((await s.ask(p.owner(),{op},403)).error,'owner_errands_only')
  // What the front adds cannot be supplied from outside.
  assert.equal((await s.ask(b,view,200,{headers:{'X-SwarmTrail-Claims':JSON.stringify(p.ends['bot-a'].claims)}})).me,b.id)
  assert.equal((await s.ask(b,view,426,{headers:{'X-SwarmTrail-Version':'0.1'}})).error,'version_mismatch')
  assert.equal((await s.ask(p.owner({until:Math.floor(Date.now()/1000)-1}),{op:'standing'},401)).error,'clock_off')
  assert.equal((await s.ask(p.owner({until:Math.floor(Date.now()/1000)+3600}),{op:'standing'},401)).error,'clock_off')
})

test('an opening is all or nothing and once, and a second pairing waits until the first one is over',async t=>{
  const s=await service(t), p=s.pairing(), o=p.opening()
  assert.deepEqual((({pairing,state})=>({pairing,state}))(await s.ask(p.owner(),{op:'standing'})),{pairing:null,state:'none'})
  assert.equal((await s.ask(p.ends['bot-a'],view,403)).error,'not_paired')
  const x=s.pairing()
  for(const bad of [{grants:[o.grants[0]]},{grants:[o.grants[0],o.grants[0]]},{grants:[o.grants[0],x.ends['bot-b'].grant]},{issuer:uid()},{code:'x'},{conversation:{id:uid()}},
    {grants:[...o.grants,p.owner().grant]}]) assert.equal((await s.ask(p.owner(),{...o,...bad},400)).error,'bad_opening')
  assert.equal((await s.ask(p.owner(),{...o,grants:[o.grants[0],o.grants[1]+'A']},401)).error,'unauthorized')
  assert.deepEqual(await s.ask(p.owner(),o),{opened:p.id})
  await s.start()
  assert.deepEqual(await s.ask(p.owner(),o),{opened:p.id})
  assert.equal((await s.ask(p.owner(),{...o,code:sha('x')},409)).error,'pairing_used')
  assert.equal((await s.ask(x.owner(),x.opening(),409)).error,'pairing_open')
  // Never by itself: no time ends it.
  await s.go(3*365*DAY)
  assert.equal((await s.ask(p.ends['bot-b'],view)).over,null)
  await s.ask(p.ends['bot-a'],{op:'revoke',endpoint:p.ends['bot-b'].id,code:p.code})
  assert.equal((await s.ask(p.owner(),o,410)).error,'pairing_over')
  const reuse=s.pairing()
  reuse.ends['bot-b']={...p.ends['bot-b'],claims:{...p.ends['bot-b'].claims,pairing:reuse.id}}
  reuse.ends['bot-b'].grant=s.key.make(reuse.ends['bot-b'].claims)
  assert.equal((await s.ask(reuse.owner(),reuse.opening(),409)).error,'key_used')
  await s.ask(x.owner(),x.opening())
  assert.equal((await s.ask(p.owner(),o,409)).error,'pairing_open')
  assert.equal((await s.ask(p.ends['bot-b'],view,410)).error,'revoked')
  assert.equal((await s.ask(x.ends['bot-b'],view)).pairing,x.id)
})

test('with every file of the Mac but without the code nobody is put out and the code stays',async t=>{
  const s=await service(t), p=await s.paired(), a=p.ends['bot-a'], b=p.ends['bot-b']
  const x=s.pairing()   // The signing key and all grants are there. They open no second pairing and stand in for no code.
  assert.equal((await s.ask(x.owner(),x.opening(),409)).error,'pairing_open')
  assert.equal((await s.ask(a,{op:'revoke',endpoint:b.id},400)).error,'invalid_request')
  for(const [n,code] of [null,'',uid(),p.code.toUpperCase()+'0',p.opening().code].entries())
    assert.deepEqual(await s.ask(a,{op:'revoke',endpoint:b.id,code},403),{error:'wrong_code',left:4-n})
  assert.equal((await s.ask(a,{op:'recode',code:uid(),next:sha('x')},429)).error,'code_locked')
  // Locked is this caller alone, and only for an hour.
  const locked=await s.ask(a,{op:'revoke',endpoint:b.id,code:p.code},429)
  assert.ok(locked.next>s.now() && locked.next<=s.now()+3600_000)
  assert.equal((await s.say(p,'bot-a')).to.length,1)
  assert.equal((await s.ask(b,{op:'recode',code:p.code,next:sha('x')},403)).error,'issuer_only')
  await s.start()
  assert.equal((await s.ask(a,{op:'revoke',endpoint:b.id,code:p.code},429)).error,'code_locked')
  await s.go(3600_001)
  const next=uid(), mark=x=>sha('swarmtrail-revoke\n'+p.id+'\n'+x)
  assert.equal((await s.ask(a,{op:'recode',code:uid(),next:mark(next)},403)).error,'wrong_code')
  await s.ask(a,{op:'recode',code:p.code,next:mark(next)})
  assert.equal((await s.ask(b,{op:'revoke',endpoint:a.id,code:p.code},403)).error,'wrong_code')
  assert.equal((await s.ask(b,{op:'revoke',endpoint:a.id,code:next})).issuer,true)
})

test('revoking the Mac ends its sending, reading, signing and new codes, also across restarts and the last clean-up',async t=>{
  const s=await service(t), p=await s.paired(), a=p.ends['bot-a'], b=p.ends['bot-b']
  await s.line(p,'bot-a')
  await s.ask(b,{op:'revoke',endpoint:a.id,code:p.code})
  assert.deepEqual((await s.ask(b,view)).endpoints.map(e=>e.online),[false,false])
  const refused=async()=>{
    for(const m of [view,{op:'status',keys:[uid()]},{op:'say'},{op:'recode',code:p.code,next:sha('x')},{op:'revoke',endpoint:b.id,code:p.code}])
      assert.match((await s.ask(a,m,410)).error,/^(revoked|pairing_gone)$/)
    await s.line(p,'bot-a',410)
    const x=s.pairing()
    for(const m of [{op:'standing'},x.opening()]) assert.equal((await s.ask(x.owner(),m,410)).error,'service_retired')
  }
  await refused()
  await s.start(); await refused()
  const seen=(await s.ask(b,view)).endpoints.find(e=>e.issuer).revoked
  assert.equal(seen.by,b.id)
  await s.go(31*DAY); await refused()
  assert.equal((await s.ask(b,view,410)).error,'pairing_gone')
})
test('what is left after the last clean-up is the list in LOCAL-ISSUER.md, field by field, and no word, number or name of a note',async t=>{
  const guide=(await readFile(new URL('../LOCAL-ISSUER.md',import.meta.url),'utf8')).split('## 云端留多久')[1].split('\n## ')[0]
  const listed=name=>guide.split('`'+name+'`，')[1].split('\n\n')[1].split('\n').slice(2).flatMap(row=>[...row.split('|')[1].matchAll(/`([a-z_]+\.[a-z_]+)`/g)].map(x=>x[1])).sort()
  for(const out of ['bot-a','bot-b']) {
    const s=await service(t), p=await s.paired(), other=out==='bot-a'?'bot-b':'bot-a'
    const notes=[await s.say(p,'bot-a','第一封的正文'),await s.say(p,'bot-b','第二封的正文'),await s.say(p,'bot-a','没有签收的正文')]
    await s.ack(p,'bot-b',(await (await s.line(p,'bot-b')).notes(1))[0])
    await s.ask(p.ends[other],{op:'revoke',endpoint:p.ends[other].id,code:uid()},403)
    await s.ask(p.ends[other],{op:'revoke',endpoint:p.ends[out].id,code:p.code})
    await s.go(31*DAY); await s.lever({pairing:p.id,tick:true})
    const left={}
    for(const [name,at] of [['MAIL',{pairing:p.id}],['BOOK',{book:true}]]) {
      left[name]={}
      // The platform keeps a table for itself that nobody can read.
      for(const {name:table} of await s.lever({...at,sql:"SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_cf%' ESCAPE '\\'"}))
        for(const row of await s.lever({...at,sql:'SELECT * FROM '+table})) for(const [k,v] of Object.entries(row)) if(v!==null) (left[name][table+'.'+k]??=[]).push(v)
    }
    const signer=out==='bot-a'
    assert.deepEqual(Object.keys(left.MAIL).sort(),listed('MAIL').filter(x=>signer||x!=='pairing.issuer_out'))
    assert.deepEqual(Object.keys(left.BOOK).sort(),listed('BOOK').filter(x=>signer||x!=='retired.at'))
    assert.deepEqual([left.MAIL['sqlite_sequence.seq'],left.BOOK['sqlite_sequence.seq'],left.MAIL['pairing.id'],left.BOOK['pairings.id']],[[3],[1],[p.id],[p.id]])
    assert.deepEqual(left.BOOK['used.key'].sort(),Object.values(p.ends).map(e=>sha(e.k)).sort())
    const text=JSON.stringify(left)
    for(const x of ['正文','bot-','Linux','macOS','两台',p.code,p.conversation.id,...notes.flatMap(n=>[n.id,n.key,n.digest]),...Object.values(p.ends).flatMap(e=>[e.id,e.k])]) assert.ok(!text.includes(x),x)
  }
})
