import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash, createHmac, randomBytes} from 'node:crypto'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {setTimeout as delay} from 'node:timers/promises'
import {Miniflare, convertV4MiniflareOptions} from 'miniflare'

const origin='https://trial.test'
const pages='https://trial.pages.test'
const callback='https://connectors.api.openai.com/synthetic-only'
const scope='desk.notify desk.read'
const rand=()=>randomBytes(32).toString('base64url')
const digest=s=>createHash('sha256').update(s).digest('base64url')
const operator=rand(),device=rand()
const api='application/json',form='application/x-www-form-urlencoded'
const msg={op:'send',recipient:'web',id:randomBytes(16).toString('hex'),body:'虚构信号 TS-23381'}
const secret=randomBytes(32)
const event={name:'message.created',arguments:{sender:'unknownpc'},
  delivery:{mode:'webhook',url:callback,secret:'whsec_'+secret.toString('base64')},cursor:null}

function start(folder,handle=()=>{throw Error('Unexpected outbound request')}) {
  const durableObjects={INBOX:{className:'Inbox',useSQLite:true}}
  const bindings={OPERATOR_HASH:digest(operator),SENDER_HASH:digest(device),ORIGIN:origin,
    PAGES:pages,END:String(Date.now()+3600000)}
  const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  const common={compatibilityDate:'2026-08-01'}
  return new Miniflare(convertV4MiniflareOptions({
    resourcePersistencePath:folder||undefined, cf:false, logRequests:false,
    workers:[
      {...common,name:'trial',modules:modules('index','shared','mcp','oauth','events'),bindings,durableObjects,outboundService:handle},
      {...common,name:'pages',modules:modules('pages'),routes:['trial.pages.test/*'],
        bindings:{PAGES:pages,END:bindings.END},
        durableObjects:{INBOX:{className:'Inbox',scriptName:'trial',useSQLite:true}}}
    ]
  }))
}
function harness(mf) {
  const get=(path,o=origin)=>mf.dispatchFetch(o+path,{redirect:'manual'})
  const post=(path,data,token,o=origin)=>mf.dispatchFetch(o+path,{method:'POST',
    headers:{'Content-Type':api,...(token?{Authorization:'Bearer '+token}:{})},body:JSON.stringify(data)})
  const rpc=async (token,method,params={})=>{
    const response=await post('/mcp',{jsonrpc:'2.0',id:22,method,params},token)
    assert.equal(response.status,200,'MCP '+method)
    return response.json()
  }
  const send=(m=msg,route=pages)=>post('/desk/peer',m,device,route)
  const status=async()=> (await post('/control',{op:'status'},operator)).json()
  return {get,post,rpc,send,status}
}
async function login(mf,checks=false) {
  const {get,post}=harness(mf)
  const v=rand(), state='a+/%= 测试'
  const base={client_id:'swarmtrail-chatgpt',redirect_uri:'https://chatgpt.com/connector_platform_oauth_redirect',resource:origin+'/mcp'}
  const p={...base,scope,state,response_type:'code',code_challenge_method:'S256',code_challenge:digest(v)}
  const auth=fields=>get('/authorize?'+new URLSearchParams(fields))
  if(checks){
    for (const wrong of [{scope:'desk.read other'},{code_challenge_method:'plain'},
      {redirect_uri:base.redirect_uri+'x'},{resource:origin+'/other'},{iss:'https://not.test'}])
      assert.equal((await auth({...p,...wrong})).status,400)
  }
  const r=await auth(p)
  assert.equal(r.status,200)
  const pair=(await r.text()).match(/<strong>([0-9a-f]{16})<\/strong>/)[1]
  const cookie=r.headers.get('set-cookie').split(';')[0]
  const submit=(host=origin)=>mf.dispatchFetch(origin+'/authorize',{
    method:'POST',headers:{'Content-Type':form,Origin:host,Cookie:cookie},body:'pair='+pair,redirect:'manual'})
  if (checks) {
    assert.equal((await submit()).status,403)
    assert.equal((await post('/control',{op:'approve',pair},device)).status,403)
  }
  assert.equal((await post('/control',{op:'approve',pair},operator)).status,200)
  if(checks) assert.equal((await submit('https://other.test')).status,403)
  const accept=await submit()
  assert.equal(accept.status,303)
  const u=new URL(accept.headers.get('location'))
  assert.equal(u.origin+u.pathname,base.redirect_uri)
  assert.equal(u.searchParams.get('state'),state)
  assert.equal(u.searchParams.get('iss'),origin)
  const grant={...base,grant_type:'authorization_code',code:u.searchParams.get('code'),code_verifier:v}
  const take=changes=>mf.dispatchFetch(origin+'/token',{method:'POST',headers:{'Content-Type':form},
    body:new URLSearchParams({...grant,...changes}).toString()})
  if(checks){
    assert.equal((await take({code_verifier:rand()})).status,400)
    assert.equal((await take({resource:origin+'/other'})).status,400)
  }
  const reply=await take()
  assert.equal(reply.status,200)
  const data=await reply.json()
  assert.equal(data.scope,scope)
  if(checks) assert.equal((await take()).status,400)
  return data.access_token
}
function verifySignature(req,body,key=secret){
  assert.equal(req.url,callback)
  const id=req.headers.get('webhook-id'),ts=req.headers.get('webhook-timestamp')
  const signed=createHmac('sha256',key).update(id+'.'+ts+'.'+body).digest('base64')
  assert.ok(req.headers.get('webhook-signature').split(' ').includes('v1,'+signed))
  assert.ok(req.headers.get('x-mcp-subscription-id').startsWith('sub_'))
  assert.equal(req.headers.get('authorization'),null)
  const payload=JSON.parse(body)
  if(payload.type!=='verification') assert.equal(payload.eventId,id)
  return payload
}

test('OAuth, discovery, get-only scope, Pages boundary, revoke',async t=>{
  const mf=start(false); t.after(()=>mf.dispose())
  const {post,get,send,rpc,status}=harness(mf)
  assert.equal((await get('/healthz',pages)).status,200)
  assert.equal((await get('/.well-known/oauth-authorization-server',pages)).status,404)
  assert.equal((await get('/.well-known/oauth-authorization-server')).status,200)
  const probe=await mf.dispatchFetch(origin+'/mcp',{method:'POST'})
  assert.equal(probe.status,401)
  assert.ok(probe.headers.get('www-authenticate').includes(origin+'/.well-known/oauth-protected-resource/mcp'))
  const token=await login(mf,true)
  assert.equal((await post('/mcp',{},device)).status,401)
  assert.equal((await post('/desk/peer',msg,token)).status,403)
  assert.equal((await post('/control',{op:'status'},token)).status,403)
  assert.equal((await send({...msg,body:'not a synthetic message'})).status,400)
  assert.equal((await send({...msg,recipient:'other'})).status,400)
  assert.deepEqual((await rpc(token,'tools/list')).result.tools.map(t=>t.name),['read_message'])
  assert.equal((await rpc(token,'events/list')).result.events[0].name,'message.created')
  assert.equal((await rpc(token,'events/subscribe',{...event,arguments:{sender:'mac'}})).error.code,-32602)
  for(const url of ['https://127.0.0.1/','http://connectors.api.openai.com/x',callback+'#a',
    'https://connectors.api.openai.com@other.test/','https://connectors.api.openai.com.other.test/path']){
    assert.equal((await rpc(token,'events/subscribe',{...event,delivery:{...event.delivery,url}})).error.code,-32602)
  }
  assert.equal((await send()).status,200)
  assert.equal((await status()).notes,1)
  assert.equal((await post('/control',{op:'revoke'},operator)).status,200)
  assert.equal((await post('/mcp',{},token)).status,401)
  assert.equal((await send()).status,410)
  assert.equal((await status()).notes,0)
})

test('offline retention through process restart, one signature-verified retry and one read', {timeout:20000}, async t=>{
  const dir=await mkdtemp(join(tmpdir(),'st-inbox-'))
  let mf=start(dir)
  t.after(async()=>{ await mf.dispose(); await rm(dir,{recursive:true,force:true}) })
  const before=harness(mf)
  const writes=await Promise.all([before.send(),before.send(msg,origin),before.send()])
  assert.deepEqual((await Promise.all(writes.map(r=>r.json()))).map(x=>x.duplicate).sort(),[false,true,true])
  assert.equal((await before.send({...msg,body:'虚构信号 CD-12225'})).status,409)
  const first=await before.status()
  assert.equal(first.notes,1)
  assert.equal(first.duplicates,2)
  assert.equal(first.pending,true)
  assert.equal(first.listenerUntil,null)
  await mf.dispose()
  const received=[],done=Promise.withResolvers()
  mf=start(dir,async req=>{
    try{
      const raw=await req.text()
      const p=verifySignature(req,raw)
      if (p.type==='verification') return Response.json({challenge:p.challenge})
      assert.deepEqual(p.data,{sender:'unknownpc',message_id:msg.id})
      assert.equal(raw.includes(msg.body),false)
      received.push(raw)
      if(received.length===1) return new Response('temporary outage',{status:503})
      done.resolve()
      return new Response(null,{status:204})
    } catch(e) {done.reject(e);throw e}
  })
  const after=harness(mf),token=await login(mf)
  assert.equal((await after.status()).ref,first.ref)
  const sub=await after.rpc(token,'events/subscribe',event)
  assert.ok(sub.result?.id,JSON.stringify(sub.error))
  await done.promise
  await delay(100)
  const read=id=>after.rpc(token,'tools/call',{name:'read_message',arguments:{message_id:id}})
  assert.equal((await read('0'.repeat(32))).result.isError,true)
  const response=(await read(msg.id)).result
  assert.equal(response.structuredContent.body,msg.body)
  assert.deepEqual(JSON.parse(response.content[0].text),response.structuredContent)
  assert.equal((await (await after.send()).json()).duplicate,true)
  const status=await after.status()
  assert.equal(status.acknowledged,true)
  assert.equal(status.notes,1)
  assert.equal(status.pending,false)
  assert.equal(status.duplicates,3)
  assert.equal(status.reads,1)
  assert.equal(status.events.filter(e=>e.kind==='webhook_ack').length,1)
  assert.equal(received.length,2)
  assert.equal(received[0],received[1])
  const off={...event,delivery:{url:callback,mode:'webhook'}}
  assert.deepEqual((await after.rpc(token,'events/unsubscribe',off)).result,{})
  assert.equal((await after.status()).listenerUntil,null)
})

test('unverified echo cannot subscribe, 3xx cannot redirect and no new messages are sent',async t=>{
  let attempts=0
  const mf=start(false,async req=>{
    assert.equal(req.url,callback)
    attempts++
    return attempts===1?Response.json({challenge:'wrong'}):new Response(null,{status:307,headers:{Location:'https://other.test'}})
  })
  t.after(()=>mf.dispose())
  const {rpc,status,send}=harness(mf)
  const token=await login(mf)
  for(let i=0;i<2;i++) assert.equal((await rpc(token,'events/subscribe',event)).error.code,-32015)
  assert.equal(attempts,2)
  assert.equal((await send()).status,200)
  assert.equal((await status()).listenerUntil,null)
})

test('revocation during callback verification blocks late activation',async t=>{
  const seen=Promise.withResolvers(),release=Promise.withResolvers()
  const mf=start(false,async req=>{
    const data=verifySignature(req,await req.text())
    seen.resolve()
    await release.promise
    return Response.json({challenge:data.challenge})
  })
  t.after(()=>mf.dispose())
  const {post,status}=harness(mf)
  const token=await login(mf)
  const request=post('/mcp',{id:1,jsonrpc:'2.0',method:'events/subscribe',params:event},token)
  await seen.promise
  try { assert.equal((await post('/control',{op:'revoke'},operator)).status,200) }
  finally { release.resolve() }
  assert.ok([401,410].includes((await request).status))
  assert.equal((await status()).listenerUntil,null)
})
