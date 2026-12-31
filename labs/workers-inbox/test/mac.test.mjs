import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {randomBytes,createHash} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

const home='https://mac.test'
const id=()=>randomBytes(16).toString('hex')
const gen=()=>randomBytes(32).toString('base64url')
const hash=raw=>createHash('sha256').update(raw).digest('base64url')
const redirect='https://chatgpt.com/connector_platform_oauth_redirect'
const client={client_id:'swarmtrail-chatgpt',redirect_uri:redirect,resource:home+'/mcp',scope:'mac.send mac.read'}
const encode=obj=>new URLSearchParams(obj).toString()
const bearer=token=>token?{'X-SwarmTrail-Version':VERSION,Authorization:'Bearer '+token}:{}
const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))

async function lab(t) {
  const env={PAGES:home,END:String(Date.now()+120000),SPACE:id(),MAC_WEB:'1'}
  const me=gen(),iris=gen()
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,logRequests:false,workers:[
    {name:'core',compatibilityDate:'2026-08-01',modules:modules('mac-worker','studio','studio-store','shared','oauth'),
      bindings:{...env,ORIGIN:'https://core.test',ACCESS:JSON.stringify({me:hash(me),iris:hash(iris)}),
        PEOPLE:JSON.stringify([{id:'iris',name:'Iris',device:'Mac',caps:['research','listen']}])},
      durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
    {name:'web',routes:['mac.test/*'],compatibilityDate:'2026-08-01',modules:modules('studio-pages'),
      bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
  t.after(()=>mf.dispose())
  await mf.ready
  const get=(path,init={})=>mf.dispatchFetch(home+path,{redirect:'manual',...init})
  const post=async (path,token,body,status=200)=>{
    const res=await get(path,{method:'POST',body:JSON.stringify(body),
      headers:{'Content-Type':'application/json',...bearer(token)}})
    const text=await res.text()
    assert.equal(res.status,status,path+' '+(body.op||body.method)+' '+text.slice(0,180))
    return text?JSON.parse(text):{}
  }
  const ctl=(op,extra={},status=200,who=me)=>post('/mac-control',who,{op,...extra},status)
  const rpc=(token,method,params={},status=200)=>post('/mcp',token,{jsonrpc:'2.0',id:1,method,params},status)
  const call=async (key,name,args)=> (await rpc(key,'tools/call',{name,arguments:args})).result
  const api=async(body,status=200,who=iris)=>{
    const got=await post('/v1',who,body,status)
    if(body.op==='claim'&&status===200) await post('/v1',who,{op:'start',job:body.job,attempt:body.attempt})
    return got
  }
  const form=(path,obj,headers={})=>get(path,{method:'POST',body:encode(obj),
    headers:{'Content-Type':'application/x-www-form-urlencoded',...headers}})
  const authorize=async()=>{
    const verifier=gen(),state='a=x% +é&/f'
    const params={...client,response_type:'code',state,code_challenge_method:'S256',code_challenge:hash(verifier)}
    const page=await get('/authorize?'+encode(params))
    assert.equal(page.status,200)
    const pair=(await page.text()).match(/<strong>([0-9a-f]{16})<\/strong>/)[1]
    const cookie=page.headers.get('Set-Cookie').split(';')[0]
    const approve=()=>ctl('approve',{pair})
    const consent=(origin=home)=>form('/authorize',{pair},{Cookie:cookie,Origin:origin})
    const connect=async()=>{
      await approve()
      const output=await consent()
      assert.equal(output.status,303)
      const u=new URL(output.headers.get('Location'))
      assert.equal(u.origin+u.pathname,redirect)
      assert.equal(u.searchParams.get('state'),state)
      assert.equal(u.searchParams.get('iss'),home)
      const data={...client,code:u.searchParams.get('code'),grant_type:'authorization_code',code_verifier:verifier}
      return (extra={})=>form('/token',{...data,...extra})
    }
    return {pair,params,approve,consent,connect}
  }
  const login=async()=>{
    const trade=await (await authorize()).connect()
    const token=await trade()
    assert.equal(token.status,200)
    return (await token.json()).access_token
  }
  const room=await ctl('open')
  return {api,me,iris,get,rpc,login,call,ctl,room,authorize,env}
}

test('Mac profile binds consent to the browser, PKCE, resource and exact return URL',async t=>{
  const {ctl,iris,rpc,get,authorize,api}=await lab(t)
  const resources=await (await get('/.well-known/oauth-protected-resource/mcp')).json()
  assert.equal(resources.resource,home+'/mcp')
  assert.deepEqual(resources.scopes_supported,['mac.read','mac.send'])
  await rpc(null,'tools/list',{},401)
  await rpc(iris,'tools/list',{},401)
  const {params,pair,consent,connect}=await authorize()
  for(const bad of [{redirect_uri:redirect+'x'},{code_challenge_method:'plain'},{resource:home},{scope:'mac.read admin'}])
    assert.equal((await get('/authorize?'+encode({...params,...bad}))).status,400)
  await ctl('approve',{pair},403,iris)
  assert.equal((await consent()).status,403)
  assert.equal((await consent('https://elsewhere.test')).status,403)
  const exchange=await connect()
  assert.equal((await exchange({code_verifier:gen()})).status,400)
  const key=(await (await exchange()).json()).access_token
  assert.equal((await exchange()).status,400)
  assert.equal((await consent()).status,403)
  const tools=(await rpc(key,'tools/list')).result.tools
  assert.deepEqual(tools.map(x=>x.name),['send_to_mac','read_mac_message'])
  await ctl('status',{},403,key)
  await api({op:'view',room:null,before:null},401,key)
  assert.ok(!JSON.stringify(await ctl('status')).includes(key))
  await ctl('revoke')
  await rpc(key,'tools/list',{},401)
})

test('real MCP call queues a fixed request, independent Mac greeting and correlated receipt survive retries',async t=>{
  const {api,me,login,call,room,rpc,ctl}=await lab(t)
  const key=await login()
  const get=async(args={})=>(await call(key,'read_mac_message',args)).structuredContent
  assert.equal((await get()).status,'empty')
  const notice=await api({op:'notice',key:id(),...room,body:'Mac 主动来信 · 虚构代号 MAC-ABCDEF01。',data:null})
  assert.deepEqual(await get(),{status:'found',message_id:notice.id,body:'Mac 主动来信 · 虚构代号 MAC-ABCDEF01。',sender:'Mac'})
  for(const bad of [{tag:'custom',metric:'score'},{tag:'WEB-123456',metric:'admin'},
                    {tag:'WEB-000000',metric:'ms',path:'/private'}])
    assert.equal((await rpc(key,'tools/call',{name:'send_to_mac',arguments:bad})).error.code,-32602)
  const send=async (metric='score')=>(await call(key,'send_to_mac',{tag:'WEB-123456',metric})).structuredContent
  const sent=await send()
  assert.equal(sent.status,'queued')
  assert.equal(sent.mac_received,false)
  assert.equal((await send()).request_id,sent.request_id)
  assert.equal((await send('loss')).reason,'tag_in_use')
  assert.equal((await get({request_id:id()})).status,'not_found')
  const state=await api({op:'view',room:room.room,before:null},200,me)
  assert.equal(state.jobs.length,1)
  const job=state.jobs[0].id,attempt=id()
  await api({op:'ack',ids:[sent.request_id]})
  const task=await api({op:'claim',job,attempt})
  assert.equal(task.question.body,'WEB-123456 查虚构实验的最高得分。')
  assert.equal(task.question.id,sent.request_id)
  const result=await api({op:'finish',job,attempt,outcome:'done',result:{body:'Mac receipt #B',data:{}}})
  const reply=await get({request_id:sent.request_id})
  assert.equal(reply.body,'Mac receipt #B')
  assert.equal(reply.mac_received,true)
  assert.equal(reply.message_id,result.id)
  assert.equal((await send()).duplicate,true)
  assert.equal((await send()).message_id,result.id)
  assert.equal((await get()).body,'Mac 主动来信 · 虚构代号 MAC-ABCDEF01。')
  assert.equal((await ctl('status')).requests,1)
  const newKey=await login()
  await rpc(key,'tools/list',{},401)
  assert.equal((await call(newKey,'read_mac_message',{request_id:sent.request_id})).structuredContent.status,'not_found')
})

test('online Mac receives a push and completes the original MCP request without another read', {timeout:6500},async t=>{
  const {get,api,iris,login,call,ctl}=await lab(t)
  const key=await login()
  const res=await get('/stream',{headers:{...bearer(iris),Upgrade:'websocket'}})
  assert.equal(res.status,101)
  const ws=res.webSocket
  const ready=Promise.withResolvers(),delivery=Promise.withResolvers()
  ws.addEventListener('message',event=>{
    const m=JSON.parse(event.data)
    if(m.event==='ready')ready.resolve(m.who)
    else if(m.jobs?.length)delivery.resolve(m)
  })
  ws.accept()
  try {
    assert.equal(await ready.promise,'iris')
    assert.ok((await ctl('status')).online)
    const sent=call(key,'send_to_mac',{tag:'WEB-987654',metric:'hello'})
    const batch=await delivery.promise
    const [msg]=batch.messages
    assert.equal(msg.body,'WEB-987654 Hello Mac')
    const job=batch.jobs[0].id,attempt=id()
    await api({op:'ack',ids:[msg.id]})
    await api({op:'claim',job,attempt})
    const receipt=await api({op:'finish',job,attempt,outcome:'done',result:{body:'Hello from Mac',data:{}}})
    const actual=(await sent).structuredContent
    assert.equal(actual.request_id,msg.id)
    assert.equal(actual.status,'done')
    assert.equal(actual.message_id,receipt.id)
    assert.equal(actual.body,'Hello from Mac')
  }finally{ws.close(1000,'ok')}
})

test('revoking a grant cancels offline work and the admin path never accepts browser credentials',async t=>{
  const {ctl,api,me,get,room,login,call,rpc}=await lab(t)
  const key=await login()
  const packet=await call(key,'send_to_mac',{tag:'WEB-456780',metric:'ms'})
  assert.equal(packet.structuredContent.status,'queued')
  const res=await get('/mac-control',{method:'POST',headers:{Origin:home,...bearer(me),'Content-Type':'application/json'},
    body:'{"op":"revoke"}'})
  assert.equal(res.status,403)
  await ctl('revoke')
  await rpc(key,'tools/list',{},401)
  const state=await api({op:'view',room:room.room,before:null},200,me)
  assert.equal(state.jobs[0].state,'cancelled')
  assert.deepEqual(state.delivery,[])
})

test('a replacement login drops old work and a general local note cannot escape the trial',async t=>{
  const {api,me,login,call,room}=await lab(t)
  const key=await login()
  await api({op:'notice',key:id(),...room,body:'Out of scope message',data:null})
  const read=await call(key,'read_mac_message',{})
  assert.equal(read.structuredContent.status,'empty')
  assert.ok(!JSON.stringify(read).includes('Out of scope'))
  const send={tag:'WEB-456890',metric:'loss'}
  const job=await call(key,'send_to_mac',send)
  const view=()=>api({op:'view',room:room.room,before:null},200,me)
  const state=await view()
  assert.ok(state.jobs[0].until<=state.until)
  const next=await login()
  assert.notEqual(key,next)
  const after=await view()
  assert.equal(after.jobs[0].state,'cancelled')
  assert.equal(after.delivery.length,0)
  assert.equal((await call(next,'send_to_mac',send)).structuredContent.reason,'tag_in_use')
  assert.equal((await call(next,'read_mac_message',{request_id:job.structuredContent.request_id})).structuredContent.status,'not_found')
})
