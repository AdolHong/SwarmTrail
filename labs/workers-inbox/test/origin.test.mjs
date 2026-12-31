import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

const site='https://team.test',stamp='X-SwarmTrail-Window'
const hash=s=>createHash('sha256').update(s).digest('base64url')
const key=()=>randomBytes(32).toString('base64url'),id=()=>randomBytes(16).toString('hex')
const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))

test('every answer by a window names that window, and pages answered elsewhere never do',async t=>{
  const [me,iris,owner,atlas]=[key(),key(),key(),key()],END=String(Date.now()+600000)
  const env={PAGES:site,MAC_WEB:'1',SPACE:id(),END,RESEARCH_SPACE:id(),RESEARCH_END:END}
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,logRequests:false,workers:[
    {name:'core',compatibilityDate:'2026-08-01',
      modules:modules('research-worker','mac-worker','mcp','events','studio','studio-store','shared','oauth'),
      bindings:{...env,ORIGIN:'https://core.test',ACCESS:JSON.stringify({me:hash(me),iris:hash(iris)}),
        RESEARCH_ACCESS:JSON.stringify({me:hash(owner),atlas:hash(atlas)}),
        PEOPLE:JSON.stringify([{id:'iris',name:'Iris',device:'Mac',caps:['research','listen']}])},
      durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
    {name:'pages',routes:['team.test/*'],compatibilityDate:'2026-08-01',modules:modules('studio-pages'),
      bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
  t.after(()=>mf.dispose())
  await mf.ready
  const send=async(path,token,body)=>mf.dispatchFetch(site+path,{method:'POST',body:JSON.stringify(body),
    headers:{'X-SwarmTrail-Version':VERSION,'Content-Type':'application/json',Authorization:'Bearer '+token}})
  const connect=async(path,token)=>mf.dispatchFetch(site+path,{headers:{'X-SwarmTrail-Version':VERSION,Upgrade:'websocket',Authorization:'Bearer '+token}})
  const view={op:'view',room:null,before:null}
  const seen=async(res,status,error,space)=>{
    assert.equal(res.status,status)
    assert.equal(res.headers.get(stamp),space&&hash(space))
    if(error) assert.equal((await res.json()).error,error)
    else await res.arrayBuffer()
  }
  for(const [prefix,space,boss,bot] of [['',env.SPACE,me,iris],['/ubuntu',env.RESEARCH_SPACE,owner,atlas]]){
    await seen(await send(prefix+'/v1',key(),view),401,'unauthorized',space)
    await seen(await send(prefix+'/v1',bot,{op:'new',key:id()}),403,'owner_only',space)
    await seen(await connect(prefix+'/stream',key()),401,'unauthorized',space)
    const live=await connect(prefix+'/stream',bot)
    assert.equal(live.status,101)
    live.webSocket.accept()
    await seen(await connect(prefix+'/stream',bot),409,'already_connected',space)
    live.webSocket.close(1000,'ok')
    await seen(await send(prefix+(prefix?'/control':'/mac-control'),bot,{op:'status'}),403,'denied',space)
    await seen(await send(prefix+'/v1',boss,view),200,null,space)
    await seen(await send(prefix+'/v1',boss,{op:'close',space}),200,null,space)
    await seen(await send(prefix+'/v1',boss,view),410,'closed',space)
  }
  // Pages answers these itself, without asking the window.
  await seen(await mf.dispatchFetch(site+'/elsewhere'),404,null,null)
  await seen(await mf.dispatchFetch(site+'/v1',{method:'POST',body:'{}'}),401,null,null)
})
