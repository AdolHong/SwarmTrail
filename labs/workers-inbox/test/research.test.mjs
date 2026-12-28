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
const auth=token=>token?{Authorization:'Bearer '+token}:{}
const modules=(...names)=>names.map(name=>({type:'ESModule',path:'src/'+name+'.mjs'}))
const redirect='https://chatgpt.com/connector_platform_oauth_redirect'
const scopes='research.read research.submit desk.notify desk.read'

async function lab(t,outboundService=()=>{throw Error('unexpected outbound request')}) {
  const owner=gen(),device=gen(),mac=gen(),iris=gen()
  const env={PAGES:site,MAC_WEB:'1',SPACE:id(),END:String(Date.now()+120000),
    RESEARCH_SPACE:id(),RESEARCH_END:String(Date.now()+150000)}
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,logRequests:false,workers:[
    {name:'core',compatibilityDate:'2026-08-01',outboundService,
      modules:modules('research-worker','mac-worker','mcp','events','studio','studio-store','shared','oauth'),
      bindings:{...env,ORIGIN:'https://core.test',ACCESS:JSON.stringify({me:hash(mac),iris:hash(iris)}),
        RESEARCH_ACCESS:JSON.stringify({me:hash(owner),atlas:hash(device)}),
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
    return res.json()
  }
  const form=(path,body,headers={})=>get(path,{method:'POST',body:new URLSearchParams(body).toString(),
    headers:{'Content-Type':'application/x-www-form-urlencoded',...headers}})
  const ctl=(op,extra={},key=owner,code=200)=>post('/ubuntu/control',key,{op,...extra},code)
  const rpc=(key,method,params={},code=200)=>post('/ubuntu/mcp',key,{jsonrpc:'2.0',id:1,method,params},code)
  const call=async(key,name,args)=>(await rpc(key,'tools/call',{name,arguments:args})).result
  const api=(value,code=200,key=device)=>post('/ubuntu/v1',key,value,code)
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
  return {room,owner,mac,device,iris,env,get,post,ctl,rpc,call,api,login}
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
  assert.deepEqual((await rpc(web,'tools/list')).result.tools.map(t=>t.name),['ask_unknownpc','research_status','read_message'])
  assert.equal((await rpc(web,'events/list')).result.events[0].name,'message.created')
  await ctl('revoke')
  await rpc(web,'tools/list',{},401)
  await post('/mcp',macLogin,list)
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
    assert.deepEqual(await read(),{request_id,status:'done',device_received:true,tag:'WEB-234518',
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
