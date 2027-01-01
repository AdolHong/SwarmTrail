/** What a freshly paired device may and may not do. Each refusal also proves that no message or job exists. */
import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {setTimeout as wait} from 'node:timers/promises'

const PAGES='https://team.test',ORIGIN='https://gateway.test'
const IDS=['me','atlas','iris','quill','pico']
const uid=()=>randomBytes(16).toString('hex')
const key=()=>randomBytes(32).toString('base64url')
const digest=t=>createHash('sha256').update(t).digest('base64url')
const identities=()=>Object.fromEntries(IDS.map(id=>[id,key()]))
const people=IDS.slice(1).map(id=>({id,name:id[0].toUpperCase()+id.slice(1),device:id==='iris'||id==='pico'?'Mac':'unknownpc',
  caps:['research','review','advice','listen']}))
const view=(room=null)=>({op:'view',room,before:null})
const post=(r,plan=[])=>({op:'post',key:uid(),...r,body:'虚构留言',plan,mode:'sequence',ttl:300,parent:null})
const room=(id,role,wake)=>({op:'new',key:uid(),title:'首次留言',kind:'dm',members:[{id,role,wake}]})
const notice=r=>({op:'notice',...r,key:uid(),body:'虚构来信',data:null})
const actor=(bot,name,status='active',previous='active')=>({op:'actor',key:uid(),bot,name,status,previous})

async function gateway(t) {
  const dir=await mkdtemp(join(tmpdir(),'swarm-pair-'))
  let mf
  const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  // Opening another window redeploys the same Worker over the same storage, as pairing does.
  const open=async({tokens=identities(),space=uid(),end=Date.now()+600000,access}={})=>{
    if(mf) await mf.dispose()
    const env={PAGES,SPACE:space,END:String(end)}
    access??=Object.fromEntries(Object.entries(tokens).map(([id,v])=>[id,digest(v)]))
    mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,workers:[
      {name:'core',compatibilityDate:'2026-08-01',modules:modules('studio','studio-store','shared'),
        bindings:{...env,ORIGIN,PEOPLE:JSON.stringify(people),ACCESS:JSON.stringify(access)},
        durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
      {name:'web',routes:['team.test/*'],compatibilityDate:'2026-08-01',modules:modules('studio-pages'),bindings:env,
        durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
    await mf.ready
    return {tokens,space,end}
  }
  t.after(async()=>{await mf?.dispose();await rm(dir,{recursive:true,force:true})})
  const api=async(token,body,status=200,headers={},path='/v1')=>{
    const r=await mf.dispatchFetch(PAGES+path,{method:'POST',body:JSON.stringify(body),headers:{
      'Content-Type':'application/json','X-SwarmTrail-Version':VERSION,...(token?{Authorization:'Bearer '+token}:{}),...headers}})
    const text=await r.text()
    assert.equal(r.status,status,`${body.op} ${path} ${text.slice(0,160)}`)
    try { return JSON.parse(text) } catch { return {} }
  }
  const stream=async(token,status=101)=>{
    const r=await mf.dispatchFetch(PAGES+'/stream',{headers:{'X-SwarmTrail-Version':VERSION,Upgrade:'websocket',Authorization:'Bearer '+token}})
    assert.equal(r.status,status)
    if(status!==101) return
    const events=[]
    let closed
    const done=new Promise(resolve=>closed=resolve)
    r.webSocket.addEventListener('message',e=>events.push(JSON.parse(e.data)))
    r.webSocket.addEventListener('close',e=>closed(e.code))
    r.webSocket.accept()
    // Until it has said that it is ready, however slow the computer is, and then a moment for anything that should not come.
    const ready=async()=>{
      for(const end=Date.now()+20_000;!events.some(e=>e.event==='ready');await wait(5)) assert.ok(Date.now()<end,'not ready')
      await wait(50)
      return events.map(e=>e.event)
    }
    return {events,done,ready,close:()=>r.webSocket.close(1000,'ok')}
  }
  return {open,api,stream}
}
async function untouched(api,owner,id,messages=0) {
  const state=await api(owner,view(id))
  assert.equal(state.messages.length,messages)
  assert.deepEqual([state.jobs,state.pending],[[],[]])
}

test('pairing alone grants no room, wake, publish or readable content',async t=>{
  const {open,api,stream}=await gateway(t)
  const {tokens}=await open()
  assert.deepEqual((await api(tokens.me,view())).rooms,[])
  for(const id of IDS.slice(1)) {
    const seen=await api(tokens[id],view())
    assert.deepEqual([seen.who,seen.rooms,seen.people,seen.messages,seen.jobs],[id,[],[],[],[]])
    const ws=await stream(tokens[id])
    assert.deepEqual(await ws.ready(),['ready'])
    ws.close()
  }
  // A listening room delivers mail only. Neither side can turn it into work or a reply.
  const r=await api(tokens.me,room('atlas','listen',false))
  await api(tokens.me,post(r,['atlas']),403)
  await api(tokens.atlas,notice(r),403)
  await untouched(api,tokens.me,r.room)
  await api(tokens.me,post(r))
  await untouched(api,tokens.me,r.room,1)
})

test('unauthenticated, impersonated and over-scope requests are refused without any message or task',async t=>{
  const {open,api,stream}=await gateway(t)
  const {tokens}=await open()
  const r=await api(tokens.me,room('atlas','research',true))
  const work=post(r,['atlas'])
  for(const bad of [null,'short',key(),digest(tokens.me)]) await api(bad,work,401)
  for(const bad of [key(),digest(tokens.atlas)]) await stream(bad,401)
  // Claims inside a request never choose the principal. Only the device credential does.
  for(const claim of [{who:'me'},{from:'Atlas'},{name:'Atlas'}]) await api(tokens.iris,{...notice(r),...claim},400)
  await api(tokens.iris,notice(r),404,{'X-SwarmTrail-Actor':'atlas'})
  await api(tokens.iris,view(r.room),404)
  await api(tokens.atlas,work,403)
  await untouched(api,tokens.me,r.room)
  // The same request is accepted from its owner, so the refusals above are about identity.
  const q=await api(tokens.me,work)
  const job=(await api(tokens.me,view(r.room))).jobs[0].id
  await api(tokens.iris,{op:'claim',job,attempt:uid()},403)
  await api(tokens.iris,{op:'ack',ids:[q.id]},403)
  assert.equal((await api(tokens.me,view(r.room))).jobs[0].state,'queued')
})

test('devices sharing one credential are refused instead of merged',async t=>{
  const {open,api}=await gateway(t)
  const tokens=identities()
  await open({tokens:{...tokens,iris:tokens.atlas}})
  for(const id of ['me','atlas','quill']) await api(tokens[id],view(),401)
})

test('management is not callable with any device credential or from a public address',async t=>{
  const {open,api}=await gateway(t)
  const {tokens,space}=await open()
  const r=await api(tokens.me,{...room('atlas','research',true)})
  const stored=await api(tokens.me,post(r))
  const admin=[room('iris','research',true),{op:'edit',key:uid(),...r,title:'改名',archived:true},
    {op:'member',key:uid(),...r,bot:'atlas',role:'research',wake:true,publish:true},
    actor('atlas','Atlas'),actor('iris','Iris','revoked'),post(r,['atlas']),{op:'cancel',key:uid(),...r,id:stored.id},
    {op:'pin',key:uid(),...r,id:null},{op:'close',space},
    {op:'receipt',key:uid(),digest:digest('x')}]
  const before=await api(tokens.me,view(r.room))
  for(const id of IDS.slice(1)) for(const m of admin) await api(tokens[id],m,403)
  for(const path of ['/control','/mac-control','/ubuntu/control','/mcp','/authorize','/token'])
    for(const token of [tokens.atlas,tokens.me]) await api(token,{op:'close',space},404,{},path)
  assert.deepEqual(await api(tokens.me,view(r.room)),before)
})

test('the display name of an approved member gives an unapproved entry nothing',async t=>{
  const {open,api}=await gateway(t)
  const {tokens}=await open()
  let r=await api(tokens.me,room('atlas','advice',false))
  r=await api(tokens.me,{op:'member',key:uid(),...r,bot:'atlas',role:'advice',wake:false,publish:true})
  for(const name of ['Atlas','atlas']) {
    await api(key(),{...notice(r),name},401)
    await api(tokens.iris,actor('iris',name),403)
  }
  assert.equal((await api(tokens.me,actor('iris','Atlas'),409)).error,'name_in_use')
  // Even after Atlas is renamed and Iris takes the old label, rights stay with the identity.
  await api(tokens.me,actor('atlas','Archive'))
  await api(tokens.me,actor('iris','Atlas'))
  await api(tokens.iris,view(r.room),404)
  await api(tokens.iris,notice(r),404)
  await untouched(api,tokens.me,r.room)
  await api(tokens.atlas,notice(r))
  await untouched(api,tokens.me,r.room,1)
})

test('closing an entry and opening it again never restores old credentials, grants or queued work',async t=>{
  const {open,api,stream}=await gateway(t)
  const first=await open()
  const r=await api(first.tokens.me,room('atlas','research',true))
  await api(first.tokens.me,post(r,['atlas']))
  await api(first.tokens.me,{op:'close',space:first.space})
  const old=Object.values(first.tokens)
  for(const token of old) await api(token,view(),410)
  // The same configuration comes back after a restart. It stays closed.
  await open(first)
  for(const token of old) await api(token,view(),410)
  await stream(first.tokens.atlas,410)
  const next=await open()
  for(const token of old) { await api(token,view(),401);await api(token,post(r,['atlas']),401) }
  await stream(first.tokens.atlas,401)
  const ws=await stream(next.tokens.atlas)
  assert.deepEqual(await ws.ready(),['ready'])
  ws.close()
  const fresh=await api(next.tokens.me,view())
  assert.deepEqual([fresh.rooms,fresh.messages,fresh.pending],[[],[],[]])
  assert.ok(fresh.people.every(p=>p.status==='active'))
  await api(next.tokens.atlas,notice(r),404)
})

test('revoking one device leaves no task behind and the others keep working',async t=>{
  const {open,api,stream}=await gateway(t)
  const {tokens}=await open()
  const mine=await api(tokens.me,room('atlas','research',true))
  const other=await api(tokens.me,room('iris','review',true))
  await api(tokens.me,post(mine,['atlas']))
  await api(tokens.me,actor('atlas','Atlas','revoked'))
  for(const m of [view(),notice(mine)]) await api(tokens.atlas,m,403)
  await stream(tokens.atlas,403)
  const state=await api(tokens.me,view(mine.room))
  assert.deepEqual([state.jobs[0].state,state.jobs[0].claimed,state.pending],['cancelled',null,[]])
  await api(tokens.me,post({room:mine.room,rev:mine.rev+1},['atlas']),403)
  await api(tokens.me,actor('atlas','Atlas','active','revoked'),409)
  await api(tokens.me,post(other,['iris']))
  const ws=await stream(tokens.iris)
  await ws.ready()
  assert.equal(ws.events.at(-1).jobs.length,1)
  ws.close()
})

test('an expired window refuses every credential and delivers nothing further',{timeout:30000},async t=>{
  const {open,api,stream}=await gateway(t)
  const {tokens,end}=await open({end:Date.now()+3500})
  const r=await api(tokens.me,room('atlas','research',true))
  const ws=await stream(tokens.atlas)
  assert.deepEqual(await ws.ready(),['ready'])
  await wait(Math.max(end-Date.now()+100,0))
  for(const token of Object.values(tokens)) await api(token,view(),410)
  await api(tokens.me,post(r,['atlas']),410)
  await stream(tokens.atlas,410)
  // Requests stop at the deadline. Local workerd closes the idle socket about ten seconds later.
  await Promise.race([ws.done,wait(18000).then(()=>assert.fail('stream stayed open'))])
  assert.deepEqual(ws.events.map(e=>e.event),['ready'])
})

test('a stored note says when nobody will get it, on replay too, and never how many are paused',async t=>{
  const {open,api}=await gateway(t)
  const {tokens}=await open()
  const allow=r=>api(tokens.me,{op:'member',key:uid(),...r,bot:'atlas',role:'advice',wake:false,publish:true})
  const alone=await allow(await api(tokens.me,room('atlas','listen',false)))
  const pair=await allow(await api(tokens.me,{...room('atlas','listen',false),title:'两台设备',kind:'group',
    members:['atlas','iris'].map(id=>({id,role:'listen',wake:false}))}))
  for(const [r,nobody] of [[alone,true],[pair,undefined]]) {
    const m=notice(r)
    const first=await api(tokens.atlas,m)
    assert.equal(first.no_recipient,nobody)
    assert.deepEqual(await api(tokens.atlas,m),{...first,duplicate:true})
  }
  await api(tokens.me,actor('iris','Iris','paused'))
  const latest=async()=>({room:pair.room,rev:(await api(tokens.me,view())).rooms.find(r=>r.id===pair.room).rev})
  assert.equal((await api(tokens.atlas,notice(await latest()))).no_recipient,true)
  // The owner's own path has always refused this before storing.
  await api(tokens.me,actor('atlas','Atlas','paused'))
  assert.equal((await api(tokens.me,post(await latest()),403)).error,'inactive')
  await untouched(api,tokens.me,alone.room,1)
})

test('a sender learns the fate of its own notes only, never why one stopped or that others exist',async t=>{
  const {open,api}=await gateway(t)
  const {tokens}=await open()
  const allow=(r,bot,publish=true)=>api(tokens.me,{op:'member',key:uid(),...r,bot,role:'advice',wake:false,publish})
  const pair=async(a,b)=>allow(await allow(await api(tokens.me,{...room(a,'listen',false),title:a+b,kind:'group',
    members:[a,b].map(id=>({id,role:'listen',wake:false}))}),a),b)
  const mine=(who,key,status)=>api(tokens[who],{op:'receipt',key},status)
  const unknown={status:'unknown'}
  const r=await pair('atlas','iris'), other=await pair('atlas','quill')
  const m=notice(r), n=notice(other)
  const {id}=await api(tokens.atlas,m), second=await api(tokens.atlas,n)
  assert.deepEqual(await mine('atlas',m.key),{status:'stored',id,delivery:'waiting'})
  for(const who of ['iris','quill','pico']) assert.deepEqual(await mine(who,m.key),unknown)
  for(const key of [uid(),id]) assert.deepEqual(await mine('atlas',key),unknown)
  await mine('atlas','short',400)
  await api(tokens.iris,{op:'ack',ids:[id]})
  assert.deepEqual(await mine('atlas',m.key),{status:'stored',id,delivery:'delivered'})
  const verify={id,delivery:'delivered',original:digest(JSON.stringify(m)),parent:null}
  const check={op:'receipt',key:m.key,verify}
  assert.deepEqual(await api(tokens.atlas,check),{status:'verified'})
  for(const changed of [{id:uid()},{delivery:'waiting'},{original:digest(JSON.stringify(n))},{parent:second.id}])
    assert.deepEqual(await api(tokens.atlas,{...check,verify:{...verify,...changed}},409),{error:'incomplete_receipt'})
  for(const who of ['iris','quill','pico']) assert.deepEqual(await api(tokens[who],check),unknown)
  // Paused, revoked: the same answer, and a delivered note stays delivered.
  await api(tokens.me,actor('quill','Quill','paused'))
  const stopped={status:'stored',id:second.id,delivery:'stopped'}
  assert.deepEqual(await mine('atlas',n.key),stopped)
  await api(tokens.me,actor('quill','Quill','revoked','paused'))
  assert.deepEqual(await mine('atlas',n.key),stopped)
  assert.equal((await mine('quill',n.key,403)).error,'inactive')
  assert.equal((await api(tokens.me,actor('quill','Quill','active','revoked'),409)).error,'actor_changed')
  // Out of the conversation, even its own old note is no longer its business.
  const latest=(await api(tokens.me,view())).rooms.find(x=>x.id===r.room)
  await api(tokens.me,{op:'member',key:uid(),room:r.room,rev:latest.rev,bot:'atlas',role:null,wake:false})
  assert.deepEqual(await mine('atlas',m.key),unknown)
  assert.deepEqual(await api(tokens.atlas,check),unknown)
})

const kept=(state,r)=>state.messages.filter(m=>m.room===r.room)
async function trio(t) {
  const g=await gateway(t)
  const {tokens}=await g.open()
  const {api}=g
  const allow=(r,bot,publish=true)=>api(tokens.me,{op:'member',key:uid(),...r,bot,role:'advice',wake:false,publish})
  const make=async(...ids)=>{
    let r=await api(tokens.me,{...room(ids[0],'listen',false),title:ids.join('-'),kind:'group',members:ids.map(id=>({id,role:'listen',wake:false}))})
    for(const id of ids) r=await allow(r,id)
    return r
  }
  const send=(who,r,parent,more={},status=200)=>api(tokens[who],{...notice(r),...(parent===undefined?{}:{parent}),...more},status)
  const latest=async r=>({room:r.room,rev:(await api(tokens.me,view())).rooms.find(x=>x.id===r.room).rev})
  return {...g,tokens,allow,make,send,latest}
}

test('a device may reply only to a message it was sent, and every other reference looks the same',async t=>{
  const {api,tokens,make,send,latest}=await trio(t)
  const pair=await make('atlas','iris'), other=await make('atlas','quill')
  const first=await send('atlas',pair), second=await send('atlas',pair), secret=await send('atlas',other)
  await api(tokens.iris,{op:'ack',ids:[first.id,second.id]})
  // Out of order. Each reply keeps its own original, for both ends and for the owner.
  const late=await send('iris',pair,second.id), early=await send('iris',pair,first.id)
  await api(tokens.atlas,{op:'ack',ids:[late.id,early.id]})
  for(const who of ['me','atlas','iris']) {
    const seen=kept(await api(tokens[who],view(pair.room)),pair)
    for(const [reply,original] of [[late,second],[early,first]]) assert.equal(seen.find(m=>m.id===reply.id).parent,original.id)
  }
  const mine=async key=>api(tokens.iris,{op:'receipt',key})
  const m={...notice(pair),parent:first.id}
  const once=await api(tokens.iris,m)
  assert.deepEqual(await api(tokens.iris,m),{...once,duplicate:true})
  assert.equal((await mine(m.key)).parent,first.id)
  for(const change of [{parent:second.id},{body:'换了正文'}]) assert.equal((await api(tokens.iris,{...m,...change},409)).error,'key_conflict')
  const {parent,...bare}=m
  assert.equal((await api(tokens.iris,bare,409)).error,'key_conflict')
  // Unknown, another conversation, its own message, not a number at all: one answer, and nothing is stored.
  const before=await api(tokens.me,view(pair.room))
  const answers=[]
  for(const [who,bad] of [['iris',uid()],['iris',secret.id],['iris',late.id],['atlas',first.id],['iris','short'],['iris',null],['iris',7]])
    answers.push(await send(who,pair,bad,{},404))
  for(const a of answers) assert.deepEqual(a,{error:'reply_unavailable'})
  assert.deepEqual(await api(tokens.me,view(pair.room)),before)
  assert.deepEqual([before.jobs,before.pending],[[],[]])
  // Somebody who joined later was never a recipient of the earlier message.
  let group=await make('atlas','iris')
  const old=await send('atlas',group)
  await api(tokens.iris,{op:'ack',ids:[old.id]})
  await api(tokens.me,{op:'member',key:uid(),...group,bot:'quill',role:'advice',wake:false,publish:true})
  group=await latest(group)
  assert.deepEqual(await send('quill',group,old.id,{},404),{error:'reply_unavailable'})
  assert.equal((await send('iris',group,old.id)).room,group.room)
})

test('withdrawing or revoking a sender keeps stored messages and references, and stops only new ones',async t=>{
  const {open,api,tokens,make,send,allow,latest}=await trio(t)
  // The original sender may no longer write. Replies to what it wrote still reach it.
  let pair=await make('atlas','iris')
  const asked=await send('atlas',pair)
  await api(tokens.iris,{op:'ack',ids:[asked.id]})
  pair=await allow(pair,'atlas',false)
  const reply=await send('iris',pair,asked.id)
  assert.equal(reply.no_recipient,undefined)
  await send('atlas',pair,undefined,{},403)
  // The replier may no longer write. The reply that was already stored is still delivered.
  pair=await allow(pair,'iris',false)
  assert.equal((await send('iris',pair,asked.id,{},403)).error,'publish_denied')
  await api(tokens.atlas,{op:'ack',ids:[reply.id]})
  // The original sender is revoked: still a valid reference, for whoever is left.
  let group=await make('atlas','iris','quill'), alone=await make('atlas','quill')
  const last=await send('atlas',group), lone=await send('atlas',alone)
  await api(tokens.iris,{op:'ack',ids:[last.id]})
  await api(tokens.quill,{op:'ack',ids:[last.id,lone.id]})
  await api(tokens.me,actor('atlas','Atlas','revoked'))
  group=await latest(group);alone=await latest(alone)
  const after=await send('iris',group,last.id)
  assert.equal(after.no_recipient,undefined)
  await api(tokens.quill,{op:'ack',ids:[last.id,after.id]})
  assert.equal(kept(await api(tokens.quill,view(group.room)),group).find(m=>m.id===after.id).parent,last.id)
  assert.equal((await send('quill',alone,lone.id)).no_recipient,true)
  const state=await api(tokens.me,view(group.room))
  assert.deepEqual([state.jobs,state.pending],[[],[]])
})

test('live push and catch-up name an original only to a member that has it',async t=>{
  const {api,tokens,make,send,stream}=await trio(t)
  const group=await make('atlas','iris','quill')
  const asked=await send('atlas',group)
  await api(tokens.iris,{op:'ack',ids:[asked.id]})
  // Live: quill lost the original with its membership and came back. It gets the reply over an open connection.
  let now=(await api(tokens.me,{op:'member',key:uid(),...group,bot:'quill',role:null,wake:false}))
  now=await api(tokens.me,{op:'member',key:uid(),room:group.room,rev:now.rev,bot:'quill',role:'listen',wake:false})
  const feed=await stream(tokens.quill), other=await stream(tokens.atlas)
  const reply=await send('iris',now,asked.id), plain=await send('iris',now)
  const got=async f=>{
    for(let i=0;i<50&&!f.events.some(e=>e.messages?.some(m=>m.id===plain.id));i++) await wait(20)
    return f.events.flatMap(e=>e.messages??[])
  }
  const live=await got(feed)
  assert.ok(live.some(m=>m.id===reply.id))
  assert.doesNotMatch(JSON.stringify(live),new RegExp(asked.id))
  assert.ok((await got(other)).filter(m=>m.id===reply.id).every(m=>m.parent===asked.id))
  // Catch-up after a reconnect, and the member's own history, before and after it signed.
  feed.close()
  const again=await stream(tokens.quill)
  assert.doesNotMatch(JSON.stringify(await got(again)),new RegExp(asked.id))
  await api(tokens.quill,{op:'ack',ids:[reply.id,plain.id]})
  assert.doesNotMatch(JSON.stringify(await api(tokens.quill,view(group.room))),new RegExp(asked.id))
  assert.equal(kept(await api(tokens.me,view(group.room)),group).find(m=>m.id===reply.id).parent,asked.id)
})
