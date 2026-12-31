import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,createHmac,randomBytes} from 'node:crypto'
import {setTimeout as delay} from 'node:timers/promises'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

const site='https://research.test',issuer=site+'/ubuntu'
const callback='https://connectors.api.openai.com/synthetic-only'
const id=()=>randomBytes(16).toString('hex')
const gen=()=>randomBytes(32).toString('base64url')
const hash=s=>createHash('sha256').update(s).digest('base64url')
const auth=token=>({'X-SwarmTrail-Version':VERSION,...token?{Authorization:'Bearer '+token}:{}})
const modules=(...names)=>names.map(name=>({type:'ESModule',path:'src/'+name+'.mjs'}))
const redirect='https://chatgpt.com/connector_platform_oauth_redirect'
const scopes='research.read research.submit desk.notify desk.read'

// The unchanged production worker behind an adjustable clock, so a one-hour grant expires for real.
// The probe counts whole tables, not the 64 latest events. "unmark" stores replies as the older version did.
const clocked=`export * from './research-worker.mjs'
export {default} from './research-worker.mjs'
import {AgentMailbox as Base} from './research-worker.mjs'
const real=Date.now.bind(Date)
let skew=0
Date.now=()=>real()+skew
export class AgentMailbox extends Base {
  fetch(req){
    skew=Number(req.headers.get('X-Test-Skew')||skew)
    const probe=req.headers.get('X-Test-Probe')
    if(!probe) return super.fetch(req)
    const sql=this.ctx.storage.sql,one=q=>[...sql.exec(q)][0]
    const s=JSON.parse(one("SELECT value FROM flags WHERE id='mac_web'").value)
    if(probe==='unmark'){
      for(const reply of Object.values(s.replies)) delete reply.epoch
      sql.exec("UPDATE flags SET value=? WHERE id='mac_web'",JSON.stringify(s))
    }
    return Response.json({requests:Object.keys(s.requests).length,delegations:Object.keys(s.delegations).length,
      replies:Object.keys(s.replies).length,
      // jobs.started is the claim time. Only the clearance table knows about a start.
      ...one('SELECT count(*) AS jobs,count(jobs.started) AS claims,count(c.cleared) AS clearances,'+
        'count(c.began) AS starts_reported FROM jobs LEFT JOIN clearance c ON c.job=jobs.id'),
      ...one('SELECT count(*) AS messages FROM messages'),...one('SELECT count(*) AS deliveries FROM delivery')})
  }
}`

async function lab(t,outboundService=()=>{throw Error('unexpected outbound request')},extra={}) {
  const owner=gen(),device=gen(),mac=gen(),iris=gen(),extraTokens=extra.tokens||{}
  const life=extra.clock?7200000:120000
  const env={PAGES:site,MAC_WEB:'1',SPACE:id(),END:String(Date.now()+life),
    RESEARCH_SPACE:id(),RESEARCH_END:String(Date.now()+life+30000),
    ...(extra.members?{RESEARCH_MEMBERS:JSON.stringify(extra.members)}:{})}
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,logRequests:false,workers:[
    {name:'core',compatibilityDate:'2026-08-01',outboundService,
      modules:[...extra.clock?[{type:'ESModule',path:'src/clocked.mjs',contents:clocked}]:[],
        ...modules('research-worker','mac-worker','mcp','events','studio','studio-store','shared','oauth')],
      bindings:{...env,ORIGIN:'https://core.test',ACCESS:JSON.stringify({me:hash(mac),iris:hash(iris)}),
        RESEARCH_ACCESS:JSON.stringify({me:hash(owner),atlas:hash(device),
          ...Object.fromEntries(Object.entries(extraTokens).map(([id,key])=>[id,hash(key)]))}),
        PEOPLE:JSON.stringify([{id:'iris',name:'Iris',device:'Mac',caps:['research','listen']}])},
      durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
    {name:'pages',routes:['research.test/*'],compatibilityDate:'2026-08-01',modules:modules('studio-pages'),
      bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
  t.after(()=>mf.dispose())
  await mf.ready
  const get=(path,init={})=>mf.dispatchFetch(site+path,{redirect:'manual',...init})
  const post=async(path,key,packet,expected=200)=>{
    const res=await get(path,{method:'POST',body:JSON.stringify(packet),
      headers:{'Content-Type':'application/json',...auth(key)}})
    assert.equal(res.status,expected,[path,packet.op||packet.method].join(' '))
    // Clients accept a success only with the digest of the very request they sent.
    if(expected===200) assert.equal(res.headers.get('X-SwarmTrail-Request'),hash(JSON.stringify(packet)),path)
    return res.json()
  }
  const form=(path,body,headers={})=>get(path,{method:'POST',body:new URLSearchParams(body).toString(),
    headers:{'Content-Type':'application/x-www-form-urlencoded',...headers}})
  const ctl=(op,extra={},key=owner,code=200)=>post('/ubuntu/control',key,{op,...extra},code)
  const rpc=(key,method,params={},code=200)=>post('/ubuntu/mcp',key,{jsonrpc:'2.0',id:1,method,params},code)
  const call=async(key,name,args)=>(await rpc(key,'tools/call',{name,arguments:args})).result
  // A claim goes on to its start at once. `post` leaves it at the claim.
  const api=async(value,code=200,key=device)=>{
    const got=await post('/ubuntu/v1',key,value,code)
    if(value.op==='claim'&&code===200) await post('/ubuntu/v1',key,{op:'start',job:value.job,attempt:value.attempt})
    return got
  }
  const login=async(asMac=false)=>{
    const verifier=gen(),state='a= a&b+%ä'
    const prefix=asMac?'':'/ubuntu'
    const client={client_id:asMac?'swarmtrail-chatgpt':'swarmtrail-unknownpc',
      redirect_uri:redirect,resource:site+prefix+'/mcp',scope:asMac?'mac.read mac.send':scopes}
    const p={...client,response_type:'code',state,code_challenge_method:'S256',code_challenge:hash(verifier)}
    const page=await get(prefix+'/authorize?'+new URLSearchParams(p))
    assert.equal(page.status,200)
    const html=await page.text()
    assert.ok(html.includes('action="'+prefix+'/authorize"'))
    const pair=html.match(/<strong>([0-9a-f]{16})<\/strong>/)[1]
    const cookie=page.headers.get('Set-Cookie').split(';')[0]
    if(asMac)await post('/mac-control',mac,{op:'approve',pair})
    else await ctl('approve',{pair})
    const reply=await form(prefix+'/authorize',{pair},{Cookie:cookie,Origin:site})
    assert.equal(reply.status,303)
    const u=new URL(reply.headers.get('Location'))
    assert.equal(u.origin+u.pathname,redirect)
    assert.equal(u.searchParams.get('iss'),site+prefix)
    assert.equal(u.searchParams.get('state'),state)
    const data={...client,code:u.searchParams.get('code'),grant_type:'authorization_code',code_verifier:verifier}
    const grant=await form(prefix+'/token',data)
    assert.equal(grant.status,200)
    return (await grant.json()).access_token
  }
  const room=await ctl('open')
  const letter=(packet,key=device,code=200)=>post('/ubuntu/letter',key,packet,code)
  // Applies to every later request in this lab.
  const skew=async ms=>assert.equal((await get('/ubuntu/control',{method:'POST',body:'{"op":"status"}',
    headers:{'Content-Type':'application/json','X-Test-Skew':String(ms),...auth(owner)}})).status,200)
  const probe=async(mode='count')=>(await get('/ubuntu/control',{method:'POST',body:'{}',
    headers:{'Content-Type':'application/json','X-Test-Probe':mode}})).json()
  return {skew,probe,room,owner,mac,device,iris,env,get,post,ctl,rpc,call,api,login,letter,tokens:extraTokens}
}

test('Mac and Ubuntu use distinct discovery, grants, rooms and device identities on one origin',async t=>{
  const {get,post,ctl,login,device,owner,mac,iris,rpc}=await lab(t)
  const challenge=await get('/ubuntu/mcp')
  assert.equal(challenge.status,401)
  assert.ok(challenge.headers.get('www-authenticate').includes(site+'/.well-known/oauth-protected-resource/ubuntu/mcp'))
  const resource=await (await get('/.well-known/oauth-protected-resource/ubuntu/mcp')).json()
  assert.equal(resource.resource,issuer+'/mcp')
  assert.deepEqual(resource.authorization_servers,[issuer])
  assert.equal(resource.scopes_supported.join(' '),scopes)
  const server=await (await get('/.well-known/oauth-authorization-server/ubuntu')).json()
  assert.equal(server.issuer,issuer)
  assert.equal(server.token_endpoint,issuer+'/token')
  assert.equal(server.authorization_endpoint,issuer+'/authorize')
  await post('/mac-control',mac,{op:'open'})
  const web=await login(),macLogin=await login(true)
  for(const wrong of [mac,device,iris,macLogin,web]) await ctl('status',{},wrong,403)
  for(const wrong of [mac,owner,device,iris,macLogin,null])await rpc(wrong,'tools/list',{},401)
  const list={id:1,jsonrpc:'2.0',method:'tools/list'}
  await post('/mcp',web,list,401)
  const original=await post('/mcp',macLogin,list)
  assert.deepEqual(original.result.tools.map(t=>t.name),['send_to_mac','read_mac_message'])
  assert.deepEqual((await rpc(web,'tools/list')).result.tools.map(t=>t.name),
    ['ask_unknownpc','ask_experiment','research_status','list_inbox','prepare_reply','confirm_reply','message_status',
      'list_members','prepare_delegation','confirm_delegation','delegation_status','read_message'])
  assert.equal((await rpc(web,'events/list')).result.events[0].name,'message.created')
  await ctl('revoke')
  await rpc(web,'tools/list',{},401)
  await post('/mcp',macLogin,list)
})
test('dated research binds follow-ups to completed answers, protects replay and separates missing evidence',async t=>{
  const {login,call,api,rpc,owner}=await lab(t)
  const key=await login()
  const submit=async(args,token=key)=>(await call(token,'ask_experiment',args)).structuredContent
  const get=async request_id=>(await call(key,'research_status',{request_id})).structuredContent
  const view=()=>api({op:'view',room:null,before:null},200,owner)
  const first={tag:'WEB-789001',metric:'score',day:'yesterday',rank:1,parent_request_id:null}
  for(const invalid of [{rank:0},{rank:1.1},{rank:4},{metric:'hello'},{day:'same_batch'},
    {day:'2026-02-30'},{day:'2026-09-01 extra'},{file:'other'},{parent_request_id:'bad'}]){
    const r=await rpc(key,'tools/call',{name:'ask_experiment',arguments:{...first,...invalid}})
    assert.equal(r.error.code,-32602)
  }
  assert.equal((await view()).jobs.length,0)
  const a=await submit(first)
  assert.equal(a.status,'queued')
  assert.equal((await submit(first)).request_id,a.request_id)
  assert.equal((await submit({...first,rank:2})).reason,'tag_in_use')
  assert.equal((await submit({...first,day:'today'})).reason,'tag_in_use')
  assert.equal((await call(key,'ask_unknownpc',{tag:first.tag,metric:first.metric})).structuredContent.reason,'tag_in_use')
  const second={...first,tag:'WEB-789002',metric:'ms',rank:2,day:'same_batch',parent_request_id:a.request_id}
  assert.equal((await submit(second)).reason,'parent_unavailable')
  const finish=async(root,expectedParent,body,data)=>{
    const job=(await view()).jobs.find(j=>j.root===root).id,attempt=id()
    await api({op:'ack',ids:[root]})
    const task=await api({op:'claim',job,attempt})
    assert.equal(task.question.body,body)
    assert.equal(task.question.parent,expectedParent)
    assert.equal(task.quote?.id??null,expectedParent)
    return api({op:'finish',job,attempt,outcome:'done',result:{body:'synthetic',data}})
  }
  const facts={type:'ranking',metric:'score',rank:1,source:'fixture-abcdef123456',sample_date:'2026-12-27',
    selected_id:'LAB-121',value:96}
  const reply=await finish(a.request_id,null,'WEB-789001 查昨晚虚构实验，按得分排名第1。',facts)
  const b=await submit(second)
  assert.equal(b.parent_request_id,a.request_id)
  assert.notEqual(b.request_id,a.request_id)
  assert.equal((await submit({...second,parent_request_id:id()})).reason,'tag_in_use')
  await finish(b.request_id,reply.id,'WEB-789002 查同批虚构实验，按耗时排名第2。',
    {...facts,rank:2,metric:'ms',selected_id:'LAB-548',value:81})
  const read=await get(b.request_id)
  assert.equal(read.parent_request_id,a.request_id)
  assert.equal(read.selected_id,'LAB-548')
  assert.equal(read.source,facts.source)
  assert.equal(read.value,81)
  assert.deepEqual(await submit(second),{...read,duplicate:true})
  const c=await submit({...first,tag:'WEB-789003',day:'2026-12-26'})
  await finish(c.request_id,null,'WEB-789003 查2026-12-26虚构实验，按得分排名第1。',{type:'missing'})
  const missing=await get(c.request_id)
  assert.equal(missing.result_type,'missing')
  assert.equal(missing.value,undefined)
  assert.equal((await submit({...second,tag:'WEB-789004',parent_request_id:c.request_id})).reason,'parent_unavailable')
  assert.equal((await submit({...second,tag:'WEB-789004'},await login())).reason,'parent_unavailable')
  assert.equal((await view()).jobs.length,3)
})

test('queued request reaches a reconnecting unknownpc once and returns by original ID',{timeout:8000},async t=>{
  const {login,get,device,call,api,ctl,rpc}=await lab(t)
  const key=await login()
  const ask=(metric='score')=>call(key,'ask_unknownpc',{tag:'WEB-234518',metric})
  const ret=await ask()
  const {request_id,status}=ret.structuredContent
  assert.equal(status,'queued')
  assert.equal((await ask()).structuredContent.request_id,request_id)
  assert.equal((await ask('ms')).structuredContent.reason,'tag_in_use')
  const invalid=await rpc(key,'tools/call',{name:'ask_unknownpc',arguments:{tag:'WEB-234519',metric:'score',file:'other'}})
  assert.equal(invalid.error.code,-32602)
  const response=await get('/ubuntu/stream',{headers:{Upgrade:'websocket',...auth(device)}})
  assert.equal(response.status,101)
  const ws=response.webSocket
  const got=Promise.withResolvers(),ready=Promise.withResolvers()
  ws.addEventListener('message',e=>{
    const p=JSON.parse(e.data)
    if(p.event==='ready')ready.resolve(p.who)
    if(p.jobs?.length)got.resolve(p)
  })
  ws.accept()
  try{
    assert.equal(await ready.promise,'atlas')
    const m=await got.promise
    assert.equal(m.jobs.length,1)
    assert.equal(m.messages[0].id,request_id)
    assert.equal(m.messages[0].body,'WEB-234518 查虚构实验的最高得分。')
    const attempt=id(),job=m.jobs[0].id
    await api({op:'ack',ids:[request_id]})
    const q=await api({op:'claim',job,attempt})
    assert.equal(q.question.id,request_id)
    const result={body:'Receipt UB-1200ABCD',data:{type:'facts',winner:'LAB-234',source:'fixture-abcdef123456'}}
    const finish={op:'finish',job,attempt,outcome:'done',result}
    const settled=await api(finish)
    assert.equal((await api(finish)).duplicate,true)
    const read=async()=> (await call(key,'research_status',{request_id})).structuredContent
    const {last_evidence,...seen}=await read()
    assert.equal(last_evidence.step,'replied')
    assert.deepEqual(seen,{request_id,status:'done',device_received:true,confirmed:true,tag:'WEB-234518',
      metric:'score',sender:'unknownpc',message_id:settled.id,body:result.body,winner:result.data.winner,source:result.data.source})
    assert.equal((await ask()).structuredContent.duplicate,true)
    assert.equal((await ctl('status')).requests,1)
    assert.ok((await call(key,'read_message',{message_id:settled.id})).isError)
    const next=await login()
    assert.equal((await call(next,'research_status',{request_id})).structuredContent.status,'not_found')
    await rpc(key,'tools/list',{},401)
  }finally{ws.close(1000,'ok')}
})

test('only an approved callback receives one signed event with no body; reading needs exact ID and current grant',
  {timeout:10000},async t=>{
  const actual=Promise.withResolvers(),secret=randomBytes(32)
  let pushes=0,challenges=0
  const {post,device,owner,login,rpc,call,ctl}=await lab(t,async request=>{
    try{
      assert.equal(request.url,callback)
      const raw=await request.text()
      const data=JSON.parse(raw)
      const ref=request.headers.get('webhook-id'),ts=request.headers.get('webhook-timestamp')
      const signature=createHmac('sha256',secret).update([ref,ts,raw].join('.')).digest('base64')
      assert.equal(request.headers.get('webhook-signature'),'v1,'+signature)
      assert.equal(request.headers.get('authorization'),null)
      if(data.type==='verification'){
        challenges++
        return Response.json({challenge:data.challenge})
      }
      assert.equal(data.eventId,ref)
      pushes++
      actual.resolve({data,raw})
      return new Response(null,{status:204})
    }catch(e){actual.reject(e);throw e}
  })
  const key=await login()
  const note={id:id(),body:'虚构信号 TS-25428'}
  const send=(code=200,sender=device,packet=note)=>post('/ubuntu/signal',sender,packet,code)
  await send(403,owner)
  await send(403,key)
  await send(409)
  const event={name:'message.created',arguments:{sender:'unknownpc'},cursor:null,
    delivery:{mode:'webhook',url:callback,secret:'whsec_'+secret.toString('base64')}}
  const sub=async p=>rpc(key,'events/subscribe',p)
  assert.equal((await sub({...event,arguments:{sender:'Mac'}})).error.code,-32602)
  assert.equal((await sub({...event,delivery:{...event.delivery,url:'https://elsewhere.test/'}})).error.code,-32602)
  assert.ok((await sub(event)).result.id)
  await send(400,device,{...note,body:'a real message would be refused'})
  const stored=await Promise.all([send(),send()])
  assert.deepEqual(stored.map(r=>r.duplicate).sort(),[false,true])
  await send(409,device,{...note,body:'虚构信号 TS-99999'})
  const {data,raw}=await actual.promise
  assert.deepEqual(data.data,{sender:'unknownpc',message_id:note.id})
  assert.equal(data.name,'message.created')
  assert.equal(raw.includes(note.body),false)
  await delay(80)
  const status=await ctl('status')
  assert.equal(status.acknowledged,true)
  assert.equal(status.duplicates,1)
  assert.equal(status.reads,0)
  assert.equal(status.pending,false)
  assert.equal(pushes,1)
  const read=msg=>call(key,'read_message',{message_id:msg})
  assert.ok((await read(id())).isError)
  const result=await read(note.id)
  assert.equal(result.structuredContent.body,note.body)
  assert.deepEqual(JSON.parse(result.content[0].text),result.structuredContent)
  assert.equal((await ctl('status')).reads,1)
  const cancel={...event,delivery:{mode:'webhook',url:callback}}
  await rpc(key,'events/unsubscribe',cancel)
  await rpc(key,'events/unsubscribe',cancel)
  // Reproduce an automatic resubscribe ten seconds after a real one-shot unsubscribe.
  assert.equal((await sub(event)).error.code,-32602)
  assert.equal((await ctl('status')).listenerUntil,null)
  assert.equal((await send()).duplicate,true)
  assert.equal(challenges,1)
  assert.equal(pushes,1)
  await ctl('revoke')
  const reset=await ctl('status')
  assert.equal(reset.notes,0)
  assert.equal(reset.signalUsed,true)
  assert.equal(reset.listenerUntil,null)
  await rpc(key,'tools/call',{name:'read_message',arguments:{message_id:note.id}},401)
  await send(409)
  const after=await login()
  assert.equal((await rpc(after,'events/subscribe',event)).error.code,-32602)
  assert.ok((await call(after,'read_message',{message_id:note.id})).isError)
  assert.equal(challenges,1)
})

test('active inbox stores two letters while ChatGPT is offline, then confirms reverse-order replies by original id',
  {timeout:10000},async t=>{
  const {login,get,device,owner,ctl,rpc,call,api,letter}=await lab(t)
  const a={id:id(),body:'虚构来信 AB-12345'},b={id:id(),body:'虚构来信 CD-67890'}
  assert.deepEqual(await letter(a),{id:a.id,status:'stored',duplicate:false})
  assert.deepEqual(await letter(b),{id:b.id,status:'stored',duplicate:false})
  assert.equal((await letter(a)).duplicate,true)
  assert.equal((await letter({...a,body:'虚构来信 AB-99999'},device,409)).error,'message_conflict')
  assert.equal((await letter({id:id(),body:'not a synthetic letter'},device,400)).error,'invalid_letter')
  assert.equal((await letter({id:id(),body:'虚构来信 EF-11111'},owner,403)).error,'denied')
  assert.equal((await letter({id:id(),body:'虚构来信 EF-11111'},null,403)).error,'denied')
  const key=await login()
  const list=await call(key,'list_inbox',{})
  assert.equal(list.structuredContent.status,'ok')
  assert.deepEqual(list.structuredContent.messages.map(x=>x.message_id),[a.id,b.id])
  assert.ok(list.structuredContent.messages.every(x=>x.status==='stored'&&x.read===false))
  const one=await call(key,'read_message',{message_id:a.id})
  assert.equal(one.structuredContent.body,a.body)
  assert.equal((await call(key,'read_message',{message_id:id()})).isError,true)
  assert.equal((await call(key,'list_inbox',{})).structuredContent.messages[0].read,true)
  const draftB=await call(key,'prepare_reply',{message_id:b.id,body:'虚构回复 B 已收到'})
  assert.equal(draftB.structuredContent.status,'confirmation_required')
  assert.equal(draftB.structuredContent.recipient,'unknownpc')
  assert.equal(draftB.structuredContent.message_id,b.id)
  let view=await api({op:'view',room:null,before:null},200,owner)
  assert.equal(view.messages.filter(m=>m.who==='me').length,0)
  assert.equal(view.jobs.length,0)
  const res=await get('/ubuntu/stream',{headers:{Upgrade:'websocket',...auth(device)}})
  assert.equal(res.status,101)
  const ws=res.webSocket,batches=[],waiters=[],ready=Promise.withResolvers()
  ws.addEventListener('message',e=>{
    const p=JSON.parse(e.data)
    if(p.event==='ready'){ready.resolve(p.who);return}
    if(p.messages?.length){batches.push(...p.messages);for(const w of waiters.splice(0))w()}
  })
  ws.accept()
  try{
    assert.equal(await ready.promise,'atlas')
    const waitFor=async pred=>{
      const until=Date.now()+4000
      while(!pred()){
        const left=until-Date.now()
        assert.ok(left>0,'timed out waiting for device delivery')
        await Promise.race([new Promise(r=>waiters.push(r)),delay(left)])
      }
    }
    const sentB=await call(key,'confirm_reply',{confirmation_id:draftB.structuredContent.confirmation_id})
    assert.equal(sentB.structuredContent.status,'sent')
    assert.equal(sentB.structuredContent.duplicate,false)
    assert.equal(sentB.structuredContent.delivered,false)
    const replyB=sentB.structuredContent.reply_id
    await waitFor(()=>batches.some(m=>m.id===replyB))
    const msgB=batches.find(m=>m.id===replyB)
    assert.equal(msgB.parent,b.id)
    assert.equal(msgB.root,b.id)
    assert.equal(msgB.body,'虚构回复 B 已收到')
    assert.equal(msgB.who,'me')
    const draftA=await call(key,'prepare_reply',{message_id:a.id,body:'虚构回复 A 已收到'})
    const sentA=await call(key,'confirm_reply',{confirmation_id:draftA.structuredContent.confirmation_id})
    const replyA=sentA.structuredContent.reply_id
    await waitFor(()=>batches.some(m=>m.id===replyA))
    const msgA=batches.find(m=>m.id===replyA)
    assert.equal(msgA.parent,a.id)
    assert.equal(msgA.root,a.id)
    assert.equal(msgA.body,'虚构回复 A 已收到')
    const before=(await api({op:'view',room:null,before:null},200,owner)).messages.length
    const again=await call(key,'confirm_reply',{confirmation_id:draftB.structuredContent.confirmation_id})
    assert.equal(again.structuredContent.duplicate,true)
    assert.equal(again.structuredContent.reply_id,replyB)
    assert.deepEqual(Object.keys(again.structuredContent).sort(),Object.keys(sentB.structuredContent).sort())
    assert.equal((await api({op:'view',room:null,before:null},200,owner)).messages.length,before)
    const blocked=await call(key,'prepare_reply',{message_id:b.id,body:'再一次'})
    assert.equal(blocked.isError,true)
    assert.equal(blocked.structuredContent.reason,'already_replied')
    const beforeAck=await call(key,'message_status',{message_id:a.id})
    assert.equal(beforeAck.structuredContent.status,'replied')
    assert.equal(beforeAck.structuredContent.reply.delivered,false)
    const ack=await api({op:'ack',ids:[replyB,replyA]})
    assert.equal(ack.acked,2)
    const statusA=await call(key,'message_status',{message_id:a.id})
    assert.equal(statusA.structuredContent.reply.reply_id,replyA)
    assert.equal(statusA.structuredContent.reply.delivered,true)
    assert.ok(statusA.structuredContent.reply.received_at>0)
    const byReply=await call(key,'message_status',{message_id:replyA})
    assert.equal(byReply.structuredContent.message_id,a.id)
    const status=await ctl('status')
    assert.equal(status.letters,2)
    assert.equal(status.replied,2)
    assert.equal((await api({op:'view',room:null,before:null},200,owner)).jobs.length,0)
  }finally{ws.close(1000,'ok')}
})

test('active inbox rejects wrong identities, stale grants and unconfirmed or invalid reply tokens',
  {timeout:8000},async t=>{
  const {login,device,owner,ctl,rpc,call,letter}=await lab(t)
  const a={id:id(),body:'虚构来信 GH-24680'}
  assert.equal((await letter(a)).duplicate,false)
  const key=await login()
  await rpc(device,'tools/list',{},401)
  await rpc(owner,'tools/list',{},401)
  assert.equal((await rpc(key,'tools/call',{name:'prepare_reply',
    arguments:{message_id:a.id,body:''}})).error.code,-32602)
  const draft=await call(key,'prepare_reply',{message_id:a.id,body:'虚构回复 A'})
  assert.equal((await call(key,'confirm_reply',{confirmation_id:id()})).isError,true)
  const next=await login()
  await rpc(key,'tools/list',{},401)
  const refused=await call(next,'confirm_reply',{confirmation_id:draft.structuredContent.confirmation_id})
  assert.equal(refused.isError,true)
  assert.equal(refused.structuredContent.reason,'confirmation_expired')
  assert.equal((await call(next,'list_inbox',{})).structuredContent.messages.length,1)
  const good=await call(next,'prepare_reply',{message_id:a.id,body:'虚构回复 A2'})
  const sent=await call(next,'confirm_reply',{confirmation_id:good.structuredContent.confirmation_id})
  assert.equal(sent.structuredContent.status,'sent')
  await ctl('revoke')
  await rpc(next,'tools/list',{},401)
  await rpc(next,'tools/call',{name:'list_inbox',arguments:{}},401)
})

test('members expose only granted capabilities and directed delegation keeps reverse replies by original id',
  {timeout:12000},async t=>{
  const tokens={iris:gen(),pico:gen(),quill:gen()}
  const members=[
    {id:'atlas',name:'AutoResearch',device:'unknownpc',role:'research',discoverable:true,communicate:true,wake:true,delegate:true,read_resources:true,forward:false},
    {id:'autoresearch2',name:'AutoResearch',device:'unknownpc',role:'listen',discoverable:true,communicate:false,wake:false,delegate:false,read_resources:false,forward:false},
    {id:'iris',name:'Iris',device:'Mac',role:'research',discoverable:true,communicate:true,wake:true,delegate:true,read_resources:false,forward:false},
    {id:'pico',name:'Pico',device:'Mac',role:'research',discoverable:true,communicate:true,wake:true,delegate:true,read_resources:false,forward:false},
    {id:'quill',name:'Quill',device:'unknownpc',role:'research',discoverable:true,communicate:true,wake:true,delegate:true,read_resources:false,forward:false},
    {id:'hidden',name:'Hidden',device:'Mac',role:'listen',discoverable:false,communicate:false,wake:false,delegate:false,read_resources:false,forward:false}
  ]
  const {login,owner,device,ctl,call,api,get,post,rpc,letter}=await lab(t,undefined,{members,tokens})
  const key=await login()
  const ownerView=async(room=null)=>api({op:'view',room,before:null},200,owner)
  const delegationRoom=async target=>{
    const v=await ownerView()
    const r=v.rooms.find(x=>x.title==='ChatGPT 定向委托 · '+target)
    return r?ownerView(r.id):null
  }
  const listed=await call(key,'list_members',{})
  assert.equal(listed.structuredContent.status,'ok')
  const byId=Object.fromEntries(listed.structuredContent.members.map(x=>[x.id,x]))
  assert.deepEqual(Object.keys(byId).sort(),['atlas','autoresearch2','iris','pico','quill'])
  assert.equal(byId.hidden,undefined)
  assert.equal(byId.atlas.name,'AutoResearch')
  assert.equal(byId.autoresearch2.name,'AutoResearch')
  assert.equal(byId.autoresearch2.delegate,false)
  assert.equal('device' in byId.autoresearch2,false)
  assert.equal(byId.atlas.device,'unknownpc')
  assert.equal(byId.iris.device,'Mac')
  assert.equal(byId.atlas.read_resources,true)
  assert.equal(byId.atlas.forward,false)
  assert.equal((await rpc(key,'tools/call',{name:'prepare_delegation',
    arguments:{tag:'WEB-100001',metric:'score'}})).error.code,-32602)
  assert.equal((await rpc(key,'tools/call',{name:'prepare_delegation',
    arguments:{target_id:'AutoResearch',tag:'WEB-100001',metric:'score'}})).error.code,-32602)
  assert.equal((await rpc(key,'tools/call',{name:'prepare_delegation',
    arguments:{target_id:'atlas',tag:'WEB-100001',metric:'score',forward_to:'iris'}})).error.code,-32602)
  for(const target of ['autoresearch2','hidden']){
    const denied=await call(key,'prepare_delegation',{target_id:target,tag:'WEB-100001',metric:'score'})
    assert.equal(denied.isError,true)
    assert.equal(denied.structuredContent.reason,'not_allowed')
  }
  assert.equal((await ownerView()).pending.length,0)
  assert.equal((await ownerView()).rooms.length,1)
  const draftIris=await call(key,'prepare_delegation',{target_id:'iris',tag:'WEB-200001',metric:'score'})
  assert.equal(draftIris.structuredContent.status,'confirmation_required')
  assert.equal(draftIris.structuredContent.target.device,'Mac')
  assert.equal(draftIris.structuredContent.body,'WEB-200001 查虚构实验的最高得分。')
  assert.equal((await ownerView()).pending.length,0)
  assert.equal((await delegationRoom('iris')).jobs.length,0)
  const sentIris=await call(key,'confirm_delegation',{confirmation_id:draftIris.structuredContent.confirmation_id})
  assert.equal(sentIris.structuredContent.duplicate,false)
  assert.equal(sentIris.structuredContent.status,'queued')
  const irisRoot=sentIris.structuredContent.request_id
  let room=await delegationRoom('iris')
  const irisJob=room.jobs.find(j=>j.root===irisRoot)
  assert.equal(irisJob.bot,'iris')
  const messagesBefore=room.messages.length
  const dupIris=await call(key,'confirm_delegation',{confirmation_id:draftIris.structuredContent.confirmation_id})
  assert.equal(dupIris.structuredContent.duplicate,true)
  assert.equal(dupIris.structuredContent.request_id,irisRoot)
  assert.equal((await delegationRoom('iris')).messages.length,messagesBefore)
  await api({op:'ack',ids:[irisRoot]},200,tokens.iris)
  const attemptIris=id()
  const claimIris=await api({op:'claim',job:irisJob.id,attempt:attemptIris},200,tokens.iris)
  assert.equal(claimIris.question.body,'WEB-200001 查虚构实验的最高得分。')
  const finishIris=await api({op:'finish',job:irisJob.id,attempt:attemptIris,outcome:'done',
    result:{body:'Mac 回执 test',data:{type:'facts',winner:'LAB-501'}}},200,tokens.iris)
  const statusIris=await call(key,'delegation_status',{request_id:irisRoot})
  assert.equal(statusIris.structuredContent.status,'done')
  assert.equal(statusIris.structuredContent.claimed,true)
  assert.equal(statusIris.structuredContent.start,'cleared')
  assert.equal(statusIris.structuredContent.received,true)
  assert.equal(statusIris.structuredContent.reply.reply_id,finishIris.id)
  assert.equal(statusIris.structuredContent.reply.body,'Mac 回执 test')
  assert.equal(statusIris.structuredContent.target.device,'Mac')
  room=await delegationRoom('iris')
  assert.deepEqual(room.delivery.map(d=>[d.msg,d.bot]),[[irisRoot,'iris']])
  assert.deepEqual(Object.keys(room.rooms.find(r=>r.id===room.room).members),['iris'])
  for(const token of [device,tokens.pico,tokens.quill]){
    await api({op:'view',room:room.room,before:null},404,token)
    await api({op:'ack',ids:[irisRoot]},403,token)
    await api({op:'ack',ids:[finishIris.id]},403,token)
  }
  const draftPico=await call(key,'prepare_delegation',{target_id:'pico',tag:'WEB-200002',metric:'ms'})
  assert.equal(draftPico.structuredContent.status,'confirmation_required')
  const pico=Object.values((await ownerView()).people).find(p=>p.id==='pico')
  await api({op:'actor',key:id(),bot:'pico',status:'revoked',name:pico.name,previous:'active'},200,owner)
  const refusedConfirm=await call(key,'confirm_delegation',{confirmation_id:draftPico.structuredContent.confirmation_id})
  assert.equal(refusedConfirm.isError,true)
  assert.equal(refusedConfirm.structuredContent.reason,'not_allowed')
  assert.equal((await call(key,'list_members',{})).structuredContent.members.some(m=>m.id==='pico'),false)
  assert.equal((await delegationRoom('pico')).jobs.length,0)
  const draftQuill=await call(key,'prepare_delegation',{target_id:'quill',tag:'WEB-200003',metric:'loss'})
  const sentQuill=await call(key,'confirm_delegation',{confirmation_id:draftQuill.structuredContent.confirmation_id})
  const quillRoot=sentQuill.structuredContent.request_id
  room=await delegationRoom('quill')
  const quillJob=room.jobs.find(j=>j.root===quillRoot)
  assert.equal(quillJob.state,'queued')
  const quill=Object.values((await ownerView()).people).find(p=>p.id==='quill')
  await api({op:'actor',key:id(),bot:'quill',status:'revoked',name:quill.name,previous:'active'},200,owner)
  const claimQuill=await post('/ubuntu/v1',tokens.quill,{op:'claim',job:quillJob.id,attempt:id()},403)
  assert.equal(claimQuill.error,'inactive')
  const quillStatus=await call(key,'delegation_status',{request_id:quillRoot})
  assert.equal(quillStatus.structuredContent.status,'cancelled')
  assert.equal(quillStatus.structuredContent.claimed,false)
  assert.equal(quillStatus.structuredContent.reply,null)
  const makeDelegation=async(tag,metric)=>{
    const draft=await call(key,'prepare_delegation',{target_id:'atlas',tag,metric})
    assert.equal(draft.structuredContent.status,'confirmation_required')
    return call(key,'confirm_delegation',{confirmation_id:draft.structuredContent.confirmation_id})
  }
  const sentA=await makeDelegation('WEB-300001','score')
  const sentB=await makeDelegation('WEB-300002','ms')
  const rootA=sentA.structuredContent.request_id,rootB=sentB.structuredContent.request_id
  room=await delegationRoom('atlas')
  const jobA=room.jobs.find(j=>j.root===rootA),jobB=room.jobs.find(j=>j.root===rootB)
  assert.equal(room.jobs.filter(j=>[rootA,rootB].includes(j.root)).length,2)
  await api({op:'ack',ids:[rootA,rootB]},200,device)
  const attemptB=id()
  await api({op:'claim',job:jobB.id,attempt:attemptB},200,device)
  const finB=await api({op:'finish',job:jobB.id,attempt:attemptB,outcome:'done',
    result:{body:'回复 B OK',data:{type:'facts',winner:'LAB-002'}}},200,device)
  const attemptA=id()
  await api({op:'claim',job:jobA.id,attempt:attemptA},200,device)
  const finA=await api({op:'finish',job:jobA.id,attempt:attemptA,outcome:'done',
    result:{body:'回复 A OK',data:{type:'facts',winner:'LAB-001'}}},200,device)
  const stA=await call(key,'delegation_status',{request_id:rootA})
  const stB=await call(key,'delegation_status',{request_id:rootB})
  assert.equal(stA.structuredContent.status,'done')
  assert.equal(stA.structuredContent.reply.reply_id,finA.id)
  assert.equal(stA.structuredContent.reply.body,'回复 A OK')
  assert.equal(stA.structuredContent.received,true)
  assert.equal(stB.structuredContent.status,'done')
  assert.equal(stB.structuredContent.reply.reply_id,finB.id)
  assert.equal(stB.structuredContent.reply.body,'回复 B OK')
  assert.equal((await call(key,'delegation_status',{request_id:id()})).structuredContent.reason,'not_found')
  const reuseTag=await call(key,'prepare_delegation',{target_id:'atlas',tag:'WEB-300001',metric:'loss'})
  assert.equal(reuseTag.isError,true)
  assert.equal(reuseTag.structuredContent.reason,'tag_in_use')
  const finalRoom=await delegationRoom('atlas')
  assert.deepEqual(finalRoom.jobs.map(j=>j.bot),['atlas','atlas'])
  assert.deepEqual(finalRoom.delivery.map(d=>d.bot),['atlas','atlas'])
  const allJobs=[]
  for(const r of finalRoom.rooms) allJobs.push(...(await ownerView(r.id)).jobs)
  assert.deepEqual([...new Set(allJobs.map(j=>j.bot))].sort(),['atlas','iris','quill'])
  const next=await login()
  await rpc(key,'tools/list',{},401)
  assert.equal((await call(next,'delegation_status',{request_id:rootA})).structuredContent.reason,'not_found')
  assert.equal((await call(next,'list_members',{})).structuredContent.members.length,3)
})

for(const action of ['revoke','relogin']){
  test(action+' cancels both undelivered and acknowledged delegations before pickup',async t=>{
    const {login,ctl,call,api,rpc,owner}=await lab(t)
    const key=await login()
    const send=async tag=>{
      const draft=await call(key,'prepare_delegation',{target_id:'atlas',tag,metric:'score'})
      const {confirmation_id}=draft.structuredContent
      return (await call(key,'confirm_delegation',{confirmation_id})).structuredContent.request_id
    }
    const pending=await send('WEB-410001'),acked=await send('WEB-410002')
    await api({op:'ack',ids:[acked]})
    const view=room=>api({op:'view',room,before:null},200,owner)
    const {room}=(await view(null)).pending.find(j=>j.root===pending)
    const before=await view(room)
    const grant=(await ctl('status')).grantUntil
    assert.ok(before.jobs.every(j=>j.until<=grant))
    if(action==='revoke') await ctl('revoke')
    else await login()
    await rpc(key,'tools/list',{},401)
    const after=await view(room)
    assert.deepEqual(after.delivery.map(d=>d.msg),[acked])
    assert.ok(after.delivery[0].acked)
    assert.equal(after.jobs.length,2)
    for(const j of after.jobs){
      assert.deepEqual([j.state,j.reason,j.claimed],['cancelled','policy',null])
      await api({op:'claim',job:j.id,attempt:id()},409)
    }
    await api({op:'ack',ids:[pending]},403)
    assert.equal((await view(room)).pending.length,0)
  })
}

test('two live grants on separate entries finish in reverse order and keep requests, answers and parents apart',async t=>{
  const {login,call,api,post,ctl,rpc,owner,mac,device,iris}=await lab(t)
  await post('/mac-control',mac,{op:'open'})
  const [ubuntu,laptop]=[await login(),await login(true)]
  const macRpc=(name,args,code=200)=>post('/mcp',laptop,{jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}},code)
  const sides={
    ubuntu:{path:'/ubuntu/v1',device,owner,
      ask:async(tag,parent=null,day='today')=>(await call(ubuntu,'ask_experiment',
        {tag,metric:'score',day,rank:1,parent_request_id:parent})).structuredContent,
      read:async request_id=>(await call(ubuntu,'research_status',{request_id})).structuredContent},
    laptop:{path:'/v1',device:iris,owner:mac,
      ask:async tag=>(await macRpc('send_to_mac',{tag,metric:'score'})).result.structuredContent,
      read:async request_id=>(await macRpc('read_mac_message',{request_id})).result.structuredContent}
  }
  const view=side=>post(sides[side].path,sides[side].owner,{op:'view',room:null,before:null})
  const finish=async(side,root,selected_id)=>{
    const s=sides[side],job=(await view(side)).jobs.find(j=>j.root===root).id,attempt=id()
    await post(s.path,s.device,{op:'ack',ids:[root]})
    const task=await post(s.path,s.device,{op:'claim',job,attempt})
    assert.equal(task.question.id,root)
    await post(s.path,s.device,{op:'start',job,attempt})
    const data=side==='laptop'?{type:'facts'}:{type:'ranking',metric:'score',rank:1,
      source:'fixture-abcdef123456',sample_date:'2026-12-28',selected_id,value:90}
    const reply=await post(s.path,s.device,{op:'finish',job,attempt,outcome:'done',
      result:{body:side+' answer '+selected_id,data}})
    return {task,reply:reply.id}
  }
  // Both grants use the same tags at the same time. Each entry keeps its own tags.
  // This says nothing about two ChatGPT conversations that share one grant.
  const [u1,m1,u2,m2]=await Promise.all([sides.ubuntu.ask('WEB-620001'),sides.laptop.ask('WEB-620001'),
    sides.ubuntu.ask('WEB-620002'),sides.laptop.ask('WEB-620002')])
  const asked=[['ubuntu',u1,'LAB-101'],['laptop',m1,'LAB-201'],['ubuntu',u2,'LAB-102'],['laptop',m2,'LAB-202']]
  assert.ok(asked.every(([,r])=>r.status==='queued'))
  assert.equal(new Set(asked.map(([,r])=>r.request_id)).size,4)
  const replies={}
  for(const [i,[side,r,lab]] of [...asked.entries()].reverse()){
    replies[r.request_id]=(await finish(side,r.request_id,lab)).reply
    // Requests submitted earlier are still open, not filled in by a later answer.
    const states=await Promise.all(asked.map(([s,x])=>sides[s].read(x.request_id)))
    assert.deepEqual(states.map(x=>x.status),asked.map((_,n)=>n>=i?'done':'queued'))
  }
  const check=async()=>{
    for(const [side,r,lab] of asked){
      const own=await sides[side].read(r.request_id)
      assert.equal(own.request_id,r.request_id)
      assert.equal(own.tag,r.tag)
      assert.equal(own.message_id,replies[r.request_id])
      assert.equal(own.body,side+' answer '+lab)
    }
  }
  await check()
  for(const [side,r] of asked){
    const other=side==='ubuntu'?'laptop':'ubuntu'
    assert.deepEqual(await sides[other].read(r.request_id),{status:'not_found'})
  }
  const before=(await view('ubuntu')).jobs.length
  for(const parent of [m1.request_id,replies[m1.request_id],replies[u1.request_id]])
    assert.deepEqual(await sides.ubuntu.ask('WEB-620003',parent,'same_batch'),
      {status:'refused',reason:'parent_unavailable'})
  assert.equal((await view('ubuntu')).jobs.length,before)
  // Follow-ups are asked newest parent first and finish the other way round.
  const f2=await sides.ubuntu.ask('WEB-620004',u2.request_id,'same_batch')
  const f1=await sides.ubuntu.ask('WEB-620005',u1.request_id,'same_batch')
  for(const [f,parent,lab] of [[f1,u1,'LAB-111'],[f2,u2,'LAB-112']]){
    const {task}=await finish('ubuntu',f.request_id,lab)
    assert.equal(task.question.parent,replies[parent.request_id])
    assert.equal(task.quote.id,replies[parent.request_id])
    assert.equal(task.quote.root,parent.request_id)
  }
  for(const [f,parent,lab] of [[f1,u1,'LAB-111'],[f2,u2,'LAB-112']]){
    const own=await sides.ubuntu.read(f.request_id)
    assert.deepEqual([own.parent_request_id,own.selected_id],[parent.request_id,lab])
    assert.deepEqual(await sides.laptop.read(f.request_id),{status:'not_found'})
  }
  await check()
  // Ending one grant leaves the other readable.
  await ctl('revoke')
  await rpc(ubuntu,'tools/call',{name:'research_status',arguments:{request_id:u1.request_id}},401)
  assert.equal((await sides.laptop.read(m1.request_id)).body,'laptop answer LAB-201')
  assert.deepEqual((await view('laptop')).jobs.map(j=>j.root).sort(),[m1.request_id,m2.request_id].sort())
})

for(const action of ['revoke','relogin','expiry']){
  test(action+' ends every read and submission of the old grant and hides its work from the next login',
    {timeout:20000},async t=>{
    const {login,get,post,call,api,rpc,ctl,letter,skew,probe,owner,device}=await lab(t,undefined,{clock:true})
    const old=await login(),secret='LAB-777'
    // Leave one minute so that queued and running work is still live when the grant ends.
    if(action==='expiry') await skew(3540000)
    const jobs=async()=>{
      const {rooms}=await api({op:'view',room:null,before:null},200,owner),all=[]
      for(const r of rooms) all.push(...(await api({op:'view',room:r.id,before:null},200,owner)).jobs)
      return all
    }
    const question=(tag,parent=null)=>({tag,metric:'score',day:parent?'same_batch':'today',rank:1,parent_request_id:parent})
    const ask=async(key,tag,parent)=>(await call(key,'ask_experiment',question(tag,parent))).structuredContent
    const claim=async(root,clear=true)=>{
      const job=(await jobs()).find(j=>j.root===root).id,attempt=id()
      await api({op:'ack',ids:[root]})
      await post('/ubuntu/v1',device,{op:'claim',job,attempt})
      if(!clear) return {op:'finish',job,attempt,outcome:'done',result:null}
      await api({op:'start',job,attempt})
      return {op:'finish',job,attempt,outcome:'done',began:Date.now(),result:{body:'answer '+secret,data:{type:'ranking',metric:'score',
        rank:1,source:'fixture-abcdef123456',sample_date:'2026-12-28',selected_id:secret,value:90}}}
    }
    const mail={id:id(),body:'虚构来信 QA-10001'}
    await letter(mail)
    const done=await ask(old,'WEB-630001')
    await api(await claim(done.request_id))
    const running=await ask(old,'WEB-630002'),late=await claim(running.request_id,false)
    const queued=await ask(old,'WEB-630003')
    const {confirmation_id:delegation}=(await call(old,'prepare_delegation',
      {target_id:'atlas',tag:'WEB-630004',metric:'score'})).structuredContent
    const delegated=(await call(old,'confirm_delegation',{confirmation_id:delegation})).structuredContent.request_id
    const {confirmation_id:reply}=(await call(old,'prepare_reply',
      {message_id:mail.id,body:'旧会话回复 '+secret})).structuredContent
    assert.equal((await call(old,'confirm_reply',{confirmation_id:reply})).structuredContent.status,'sent')
    assert.equal((await call(old,'message_status',{message_id:mail.id})).structuredContent.reply.body,'旧会话回复 '+secret)
    const {grantUntil}=await ctl('status')

    const pushed=[],first=Promise.withResolvers(),fresh=Promise.withResolvers()
    let ended=false,ws
    const listen=async()=>{
      ws=(await get('/ubuntu/stream',{headers:{Upgrade:'websocket',...auth(device)}})).webSocket
      ws.addEventListener('message',e=>{
        const p=JSON.parse(e.data)
        if(p.event!=='inbox')return
        if(p.messages.some(m=>m.body.startsWith('WEB-630005')))first.resolve()
        if(p.messages.some(m=>m.body.startsWith('WEB-630010')))fresh.resolve()
        if(ended)pushed.push(p)
      })
      ws.accept()
    }
    await listen()
    try{
      // This call is waiting for the device when its grant ends.
      const waiting=rpc(old,'tools/call',{name:'ask_experiment',arguments:question('WEB-630005')},401)
      await first.promise
      let next
      if(action==='revoke')await ctl('revoke')
      else if(action==='expiry')await skew(3601000)
      else next=await login()
      ended=true
      // An hour without a pulse closes the stream, as for any device that went quiet.
      if(action==='expiry')await listen()
      const total=(await jobs()).length
      assert.equal(total,5)
      const before=await probe()
      // One finished, one claimed and never cleared. Only the finished one started.
      assert.deepEqual([before.requests,before.delegations,before.jobs,before.claims,before.clearances,before.starts_reported],
        [4,1,5,2,1,1])
      const {work}=await ctl('status')
      assert.deepEqual(work,{jobs:5,claims:2,clearances:1,starts_reported:1,results_refused:0})
      if(action==='expiry'){
        // Only the grant ran out. The window has most of its second hour left, so this is not the 410 path.
        const {end,grantUntil:left}=await ctl('status')
        const now=Date.now()+3601000
        assert.equal(left,null)
        assert.ok(grantUntil<=now && end-now>3000000)
      }
      const refusals=[await waiting]
      const old_calls=[['research_status',{request_id:done.request_id}],['research_status',{request_id:running.request_id}],
        ['ask_experiment',question('WEB-630001')],['ask_experiment',question('WEB-630006')],
        ['ask_experiment',question('WEB-630007',done.request_id)],['ask_unknownpc',{tag:'WEB-630008',metric:'hello'}],
        ['delegation_status',{request_id:delegated}],['confirm_delegation',{confirmation_id:delegation}],
        ['prepare_delegation',{target_id:'atlas',tag:'WEB-630009',metric:'score'}],['list_inbox',{}],
        ['read_message',{message_id:mail.id}],['message_status',{message_id:mail.id}],['confirm_reply',{confirmation_id:reply}]]
      for(const [name,args] of old_calls)refusals.push(await rpc(old,'tools/call',{name,arguments:args},401))
      for(const r of refusals)assert.deepEqual(r,{error:'unauthorized'})
      // The device cannot complete work that belonged to the ended grant.
      await api(late,409)
      assert.deepEqual(await probe(),before)
      next??=await login()
      const refused=[]
      for(const root of [done,running,queued].map(r=>r.request_id)){
        refused.push(await call(next,'research_status',{request_id:root}))
        assert.deepEqual(refused.at(-1).structuredContent,{status:'not_found'})
      }
      for(const [name,args,reason] of [
        ['ask_experiment',question('WEB-630007',done.request_id),'parent_unavailable'],
        ['ask_experiment',question('WEB-630001'),'tag_in_use'],
        ['delegation_status',{request_id:delegated},'not_found'],
        ['confirm_delegation',{confirmation_id:delegation},'confirmation_expired'],
        ['confirm_reply',{confirmation_id:reply},'confirmation_expired']]){
        refused.push(await call(next,name,args))
        assert.deepEqual(refused.at(-1).structuredContent,{status:'refused',reason},name)
      }
      // The letter belongs to the window. The reply text belongs to the grant that wrote it.
      const inbox=await call(next,'list_inbox',{})
      const {reply_id}=inbox.structuredContent.messages[0].reply
      for(const message_id of [mail.id,reply_id]){
        const seen=await call(next,'message_status',{message_id})
        assert.equal(seen.structuredContent.body,mail.body)
        assert.equal(seen.structuredContent.status,'replied')
        assert.equal(seen.structuredContent.reply.body,null)
        refused.push(seen)
      }
      refused.push(inbox)
      assert.ok(!JSON.stringify(refused).includes(secret))
      // No refusal added a request, message, task, execution record or start, or reached the device.
      assert.deepEqual(await probe(),before)
      assert.deepEqual(pushed.flatMap(p=>p.jobs),[])
      const settled=await jobs()
      assert.equal(settled.length,total)
      assert.ok(settled.every(j=>j.root===done.request_id?j.state==='done':['cancelled','expired','unknown'].includes(j.state)))
      // The new login works on its own request. No refusal above reached the device as a task.
      const own=call(next,'ask_unknownpc',{tag:'WEB-630010',metric:'hello'})
      await fresh.promise
      assert.equal(new Set(pushed.flatMap(p=>p.jobs.map(j=>j.root))).size,1)
      const root=pushed.flatMap(p=>p.jobs)[0].root
      const finish=await claim(root)
      await api({...finish,result:{body:'new session',data:{type:'greeting'}}})
      const answer=(await own).structuredContent
      assert.deepEqual([answer.request_id,answer.body],[root,'new session'])
      assert.equal((await jobs()).length,total+1)
    }finally{ws.close(1000,'ok')}
  })
}

test('status counts requests, jobs, claims, clearances and reported starts apart',async t=>{
  const {login,post,call,api,ctl,owner,device}=await lab(t)
  const key=await login(),empty={jobs:0,claims:0,clearances:0,starts_reported:0,results_refused:0}
  assert.deepEqual((await ctl('status')).work,empty)
  const take=async tag=>{
    const root=(await call(key,'ask_unknownpc',{tag,metric:'hello'})).structuredContent.request_id
    const job=(await api({op:'view',room:null,before:null},200,owner)).jobs.find(j=>j.root===root).id,attempt=id()
    await api({op:'ack',ids:[root]})
    await post('/ubuntu/v1',device,{op:'claim',job,attempt})
    return {job,attempt}
  }
  const check=async want=>{
    const s=await ctl('status')
    assert.deepEqual([s.requests,s.work],[want.jobs,{...empty,...want}])
  }
  const work=await take('WEB-640001')
  await check({jobs:1,claims:1})
  await api({op:'start',...work})
  await check({jobs:1,claims:1,clearances:1})
  await api({op:'finish',...work,outcome:'done',began:Date.now(),result:{body:'hello',data:{type:'greeting'}}})
  await check({jobs:1,claims:1,clearances:1,starts_reported:1})
  await take('WEB-640002')
  await check({jobs:2,claims:2,clearances:1,starts_reported:1})
  // A member that declines has still run. It counts like any other start and is nobody's refused result.
  const declined=await take('WEB-640003')
  await api({op:'start',...declined})
  await api({op:'finish',...declined,outcome:'done',began:Date.now(),result:{body:'out of scope',data:{type:'refused'}}})
  await check({jobs:3,claims:3,clearances:2,starts_reported:2})
  const branch=async job=>(await api({op:'view',room:null,before:null},200,owner)).jobs.find(j=>j.id===job)
  const said=await branch(declined.job)
  assert.deepEqual([said.state,said.acted,said.refused,said.progress.last],['done','yes',null,'refused'])
  // A result that arrives after the right was withdrawn is refused, but its start still happened.
  const late=await take('WEB-640004')
  await api({op:'start',...late})
  // Cleared, withdrawn, and asked again: this device never used its yes.
  const unused=await take('WEB-640005')
  await api({op:'start',...unused})
  await ctl('revoke')
  await api({op:'finish',...late,outcome:'done',began:Date.now(),result:{body:'hello',data:{type:'greeting'}}},409)
  await api({op:'start',...unused},409)
  await check({jobs:5,claims:5,clearances:4,starts_reported:3,results_refused:1})
  const lost=await branch(late.job),idle=await branch(unused.job)
  assert.deepEqual([lost.state,lost.acted,!!lost.refused,lost.progress.last,lost.progress.next],['cancelled','yes',true,'rejected','check_device'])
  assert.deepEqual([idle.state,idle.start,idle.acted,idle.refused,idle.progress.next,idle.progress.last],['cancelled','unused','no',null,'not_used','unused'])
})

test('a reply stored before grants were marked is neither sent again nor readable after a new login',async t=>{
  const {login,call,letter,probe}=await lab(t,undefined,{clock:true})
  const mail={id:id(),body:'虚构来信 QA-10002'},body='升级前的虚构回复'
  await letter(mail)
  const old=await login()
  const {confirmation_id}=(await call(old,'prepare_reply',{message_id:mail.id,body})).structuredContent
  const {reply_id}=(await call(old,'confirm_reply',{confirmation_id})).structuredContent
  const before=await probe('unmark')
  assert.equal(before.replies,1)
  for(const relogin of [false,true]){
    const key=relogin?await login():old
    const seen=[await call(key,'confirm_reply',{confirmation_id})]
    assert.deepEqual(seen[0].structuredContent,{status:'refused',reason:'confirmation_expired'})
    seen.push(await call(key,'prepare_reply',{message_id:mail.id,body:'再次回复'}))
    assert.equal(seen[1].structuredContent.reason,'already_replied')
    for(const message_id of [mail.id,reply_id]){
      seen.push(await call(key,'message_status',{message_id}))
      const {status,reply}=seen.at(-1).structuredContent
      assert.deepEqual([status,reply.reply_id,reply.body],['replied',reply_id,null])
    }
    seen.push(await call(key,'list_inbox',{}))
    assert.ok(!JSON.stringify(seen).includes(body))
    assert.deepEqual(await probe(),before)
  }
})

test('an unknown outcome tells ChatGPT to check first, only under the grant that asked',async t=>{
  const {login,call,api,post,mac,iris,owner,device}=await lab(t)
  await post('/mac-control',mac,{op:'open'})
  const [web,laptop]=[await login(),await login(true)]
  const onMac=async(name,args)=>(await post('/mcp',laptop,
    {jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:args}})).result.structuredContent
  const onWeb=async(name,args)=>(await call(web,name,args)).structuredContent
  const args={tag:'WEB-630001',metric:'score'}
  const draft=await onWeb('prepare_delegation',{target_id:'atlas',...args,tag:'WEB-630002'})
  const sent=await onWeb('confirm_delegation',{confirmation_id:draft.confirmation_id})
  const cases=[
    ['/ubuntu/v1',owner,device,await onWeb('ask_unknownpc',args),
      request_id=>onWeb('research_status',{request_id}),()=>onWeb('ask_unknownpc',args)],
    ['/ubuntu/v1',owner,device,sent,request_id=>onWeb('delegation_status',{request_id})],
    ['/v1',mac,iris,await onMac('send_to_mac',args),
      request_id=>onMac('read_mac_message',{request_id}),()=>onMac('send_to_mac',args)]]
  for(const [path,boss,bot,{request_id},read,again] of cases){
    assert.doesNotMatch((await read(request_id)).next_step,/may already have run/)
    const all=async()=>(await Promise.all((await post(path,boss,{op:'view',room:null,before:null})).rooms.map(r=>
      post(path,boss,{op:'view',room:r.id,before:null})))).flatMap(v=>v.jobs)
    const count=(await all()).length
    const work={job:(await all()).find(j=>j.root===request_id).id,attempt:id()}
    await post(path,bot,{op:'ack',ids:[request_id]})
    await post(path,bot,{op:'claim',...work})
    await post(path,bot,{op:'start',...work})
    await post(path,bot,{op:'finish',...work,outcome:'unknown',result:null})
    for(const look of [read,...again?[again]:[]]){
      const seen=await look(request_id)
      assert.equal(seen.status,'unknown')
      assert.match(seen.next_step,/may already have run.*Do not send it again/)
      assert.ok(!seen.next_step.includes(work.job))
    }
    assert.equal((await all()).length,count)
  }
  // A grant on the other entry and a later login learn neither the outcome nor the hint.
  assert.deepEqual(await onMac('read_mac_message',{request_id:cases[0][3].request_id}),{status:'not_found'})
  assert.deepEqual(await onWeb('research_status',{request_id:cases[2][3].request_id}),{status:'not_found'})
  const next=await login()
  assert.deepEqual((await call(next,'research_status',{request_id:cases[0][3].request_id})).structuredContent,{status:'not_found'})
  assert.equal('next_step' in (await call(next,'delegation_status',{request_id:sent.request_id})).structuredContent,false)
})

test('the original request shows its last evidence, time and next step without calling delivery or a wait a result',async t=>{
  const {login,call,api,owner}=await lab(t)
  const web=await login()
  const ask=async(name,args)=>(await call(web,name,args)).structuredContent
  const delegate=async tag=>(await ask('confirm_delegation',{confirmation_id:
    (await ask('prepare_delegation',{target_id:'atlas',tag,metric:'score'})).confirmation_id})).request_id
  const direct=async tag=>(await ask('ask_unknownpc',{tag,metric:'score'})).request_id
  for(const [n,[send,tool]] of [[delegate,'delegation_status'],[direct,'research_status']].entries()){
    const read=request_id=>ask(tool,{request_id})
    const [root,refused]=[await send('WEB-64000'+n),await send('WEB-65000'+n)]
    const {rooms}=await api({op:'view',room:null,before:null},200,owner)
    const jobs=(await Promise.all(rooms.map(r=>api({op:'view',room:r.id,before:null},200,owner)))).flatMap(v=>v.jobs)
    const work=r=>({job:jobs.find(j=>j.root===r).id,attempt:id()})
    const at=[]
    const expect=async(r,step,confirmed,next)=>{
      const seen=await read(r)
      assert.deepEqual([seen.last_evidence.step,seen.confirmed],[step,confirmed])
      assert.doesNotMatch(JSON.stringify(seen),/timeline|publish|rights|receipt/)
      assert.equal(new Date(seen.last_evidence.at).toISOString(),seen.last_evidence.at)
      at.push(seen.last_evidence.at)
      if(next) assert.match(seen.next_step,next)
      else assert.equal('next_step' in seen,false)
      return seen
    }
    await expect(root,'stored',false,/not received.*Do not send it again/)
    await api({op:'ack',ids:[root,refused]})
    await expect(root,'delivered',false,/has not started.*Do not send it again/)
    const [a,b]=[work(root),work(refused)]
    await api({op:'claim',...a})
    await expect(root,'cleared',false,/No answer yet.*not a failure.*Do not send it again/)
    await api({op:'claim',...b})
    await api({op:'finish',...b,outcome:'done',result:{body:'缺少依据',data:{type:'refused'}}})
    const no=await expect(refused,'refused',true,/refused this request.*not an answer/)
    assert.doesNotMatch(JSON.stringify(no),/"replied"|answered without/)
    await api({op:'finish',...a,outcome:'done',result:{body:'ok',data:{type:'facts',source:'mock',winner:'LAB-001'}}})
    assert.equal((await expect(root,'replied',true)).status,'done')
    assert.deepEqual(at.slice(0,3),[...at.slice(0,3)].sort())
  }
})
