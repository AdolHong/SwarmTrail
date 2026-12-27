import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {setTimeout as delay} from 'node:timers/promises'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
const ORIGIN='https://swarm.test', PAGES='https://devices.test'
const mac='m'.repeat(43), ubuntu='u'.repeat(43), control='c'.repeat(43)
const hash=t=>createHash('sha256').update(t).digest('base64url')
const random=()=>randomBytes(16).toString('hex')
const question={op:'send',id:random(),to:'unknownpc',kind:'question',parent:null,text:'请比较测试分数。'}
const answer={op:'send',id:random(),to:'mac',kind:'answer',parent:question.id,text:'乙更高。'}
function start(path,end=Date.now()+3600000) {
  const common={compatibilityDate:'2026-08-01'}
  const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  const env={PAGES,WINDOW:'lab-unit-test',END:String(end)}
  return new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:path, cf:false,logRequests:false,workers:[
    {...common,name:'gateway',modules:modules('agents','shared'),
      bindings:{...env,ORIGIN,MAC_HASH:hash(mac),UBUNTU_HASH:hash(ubuntu),CONTROL_HASH:hash(control)},
      durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
    {...common,name:'ingress',routes:['devices.test/*'],modules:modules('agents-pages'),
      bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'gateway',useSQLite:true}}}
  ]}))
}
function dial(mf,key,domain=ORIGIN) {
  return mf.dispatchFetch(domain+'/agents',{headers:{Upgrade:'websocket',Authorization:'Bearer '+key}})
}
function admin(mf,op='status',key=control,domain=ORIGIN) {
  return mf.dispatchFetch(domain+'/control',{method:'POST',headers:{Authorization:'Bearer '+key,
    'Content-Type':'application/json'},body:JSON.stringify({op})})
}
async function connect(mf,key,domain) {
  const r=await dial(mf,key,domain)
  assert.equal(r.status,101,r.status===101?'':await r.text())
  const ws=r.webSocket
  const pending=[],acks=[]
  ws.addEventListener('message',e=>{
    const msg=JSON.parse(e.data)
    if (acks.length) acks.shift()(msg)
    else pending.push(msg)
  })
  ws.accept()
  const recv=async()=>pending.length?pending.shift():new Promise(resolve=>acks.push(resolve))
  const send=async o=>{ws.send(JSON.stringify(o));return recv()}
  const ready=await recv()
  assert.equal(ready.op,'ready')
  return {ready,recv,send,close:()=>ws.close(1000,'done')}
}

test('offline DT persistence, redelivery until ACK, duplicates, direct reply, bounded access',{timeout:9000},async t=>{
  const dir=await mkdtemp(join(tmpdir(),'st-actors-'))
  let mf=start(dir)
  t.after(async()=>{await mf.dispose();await rm(dir,{recursive:true,force:true})})
  assert.equal((await dial(mf,control)).status,401)
  assert.equal((await dial(mf,random(),PAGES)).status,401)
  assert.equal((await admin(mf,'status',mac)).status,403)
  assert.equal((await admin(mf,'status',control,PAGES)).status,404)
  const mac1=await connect(mf,mac)
  assert.equal(mac1.ready.role,'mac')
  assert.equal((await dial(mf,mac)).status,409)
  assert.equal((await mac1.send({...question,from:'unknownpc'})).op,'error')
  assert.equal((await mac1.send({...question,to:'mac'})).op,'error')
  const written=await mac1.send(question)
  assert.deepEqual(written,{op:'stored',id:question.id,online:false,duplicate:false,acked:false})
  assert.equal((await mac1.send(question)).duplicate,true)
  assert.equal((await mac1.send({...question,text:'different'})).error,'id_conflict')
  assert.equal((await mac1.send({op:'ack',id:question.id})).op,'error')
  mac1.close()
  await mf.dispose()
  mf=start(dir)
  const first=await connect(mf,ubuntu,PAGES)
  assert.equal(first.ready.unread,1)
  assert.equal((await first.recv()).attempt,1)
  assert.equal((await first.send(answer)).error,'wrong_thread')
  first.close()
  await delay(45)
  const second=await connect(mf,ubuntu,PAGES)
  const recovered=await second.recv()
  assert.equal(recovered.attempt,2)
  assert.equal(recovered.id,question.id)
  assert.equal(recovered.text,question.text)
  assert.equal((await second.send({op:'ack',id:question.id})).op,'acked')
  const receiver=await connect(mf,mac,PAGES)
  assert.equal((await second.send(answer)).online,true)
  const pushed=await receiver.recv()
  assert.equal(pushed.parent,question.id)
  assert.equal(pushed.text,answer.text)
  assert.equal((await receiver.send({op:'ack',id:answer.id})).op,'acked')
  assert.equal((await second.send(answer)).duplicate,true)
  assert.equal((await second.send({...answer,id:random()})).error,'already_answered')
  const state=await (await admin(mf)).json()
  assert.deepEqual(state.messages.map(m=>m.acked),[true,true])
  assert.deepEqual(state.messages.map(m=>m.offers),[2,1])
  assert.equal(state.duplicates,2)
  assert.deepEqual(state.events.filter(e=>e.kind==="stored").map(e=>e.online),[false,true])
  assert.equal(state.events.filter(e=>e.kind==="ack").length,2)
  assert.ok(!JSON.stringify(state).includes(question.text))
  second.close()
  await delay(45)
  const next=await connect(mf,ubuntu,PAGES)
  assert.equal(next.ready.unread,0)
  assert.equal((await admin(mf,'revoke')).status,200)
  assert.equal((await dial(mf,ubuntu,PAGES)).status,410)
  assert.equal((await (await admin(mf)).json()).messages.length,0)
})

test('expired window rejects both public addresses', async t=>{
  const mf=start(undefined,Date.now()-1)
  t.after(()=>mf.dispose())
  assert.equal((await dial(mf,mac)).status,410)
  assert.equal((await dial(mf,ubuntu,PAGES)).status,404)
})
