/** Offline custody contract, gateway side. See OFFLINE-CUSTODY.md for the matching table.
 * The fault entry below wraps the real Durable Object in workerd. "before" kills the object
 * inside the SQLite transaction, "after" kills it once the commit is on disk and before the
 * response leaves. Neither path exists in the shipped Worker.
 */
import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

const PAGES='https://team.test', ORIGIN='https://gateway.test'
const uid=()=>randomBytes(16).toString('hex')
const grant=()=>randomBytes(32).toString('base64url')
const digest=t=>createHash('sha256').update(t).digest('base64url')
const names=['atlas','iris','quill']
const FAULTS=`
import {AgentMailbox as Real} from './studio.mjs'
export class AgentMailbox extends Real {
  db() {
    const s=super.db()
    if(!s.faulty) {
      s.faulty=true
      const handle=s.handle.bind(s)
      s.handle=(...args)=>{
        const out=handle(...args)
        if(this.fault==='before') { this.ctx.abort('before commit'); throw new Error('before commit') }
        return out
      }
    }
    return s
  }
  async fetch(req) {
    this.fault=req.headers.get('X-Fault')
    const res=await super.fetch(req)
    if(this.fault==='after') { await this.ctx.storage.sync(); this.ctx.abort('after commit') }
    return res
  }
}
export default {fetch:()=>new Response(null,{status:404})}`

async function setup(t) {
  const tokens=Object.fromEntries(['me',...names].map(id=>[id,grant()]))
  const dir=await mkdtemp(join(tmpdir(),'swarm-offline-'))
  const env={PAGES,SPACE:uid(),END:String(Date.now()+600000)}
  const file=n=>({type:'ESModule',path:'src/'+n+'.mjs'})
  const mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,
    handleRuntimeStdio(){},
    workers:[{name:'core',compatibilityDate:'2026-08-01',
      modules:[{type:'ESModule',path:'src/faults.mjs',contents:FAULTS},...['studio','studio-store','shared'].map(file)],
      bindings:{...env,ORIGIN,
        PEOPLE:JSON.stringify(names.map(id=>({id,name:id,device:'sandbox',caps:['research','review','listen']}))),
        ACCESS:JSON.stringify(Object.fromEntries(Object.entries(tokens).map(([id,x])=>[id,digest(x)])))},
      durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
    {name:'web',routes:['team.test/*'],compatibilityDate:'2026-08-01',modules:[file('studio-pages')],
      bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
  await mf.ready
  t.after(async()=>{await mf.dispose();await rm(dir,{recursive:true,force:true})})
  const send=(who,body,fault)=>mf.dispatchFetch(PAGES+'/v1',{method:'POST',body:JSON.stringify(body),
    headers:{'X-SwarmTrail-Version':VERSION,Authorization:'Bearer '+tokens[who],'Content-Type':'application/json',...(fault?{'X-Fault':fault}:{})}})
  const api=async(who,body,code=200)=>{
    const r=await send(who,body), txt=await r.text()
    assert.equal(r.status,code,who+' '+body.op+' '+txt.slice(0,200))
    return JSON.parse(txt)
  }
  // The caller sees only a broken exchange. It cannot tell which side of the commit was lost.
  const crash=async(who,body,when)=>{
    const ok=await send(who,body,when).then(r=>r.ok,()=>false)
    assert.equal(ok,false,'the injected crash must hide the receipt')
  }
  return {api,crash,me:(...a)=>api('me',...a)}
}
const seat=(id,role='research',wake=true)=>({id,role,wake})
const room=(members=[seat('atlas')],kind='dm')=>({op:'new',key:uid(),title:'离线留言',kind,members})
const post=(r,plan=[],extra={})=>({op:'post',key:uid(),room:r.room,rev:r.rev,body:'虚构留言',plan,
  mode:'sequence',ttl:300,parent:null,...extra})
const view=r=>({op:'view',room:r.room,before:null})
const ack=id=>({op:'ack',ids:[id]})
const receipt=m=>({op:'receipt',key:m.key,digest:digest(JSON.stringify(m))})
const member=(r,bot,role,wake,publish=false)=>({op:'member',key:uid(),room:r.room,rev:r.rev,bot,role,wake,publish})
const actor=(bot,status,previous='active')=>({op:'actor',key:uid(),bot,name:bot,status,previous})

test('gateway crash on either side of every commit: original id decides, retry adds nothing',{timeout:30000},async t=>{
  const {api,crash,me}=await setup(t)
  for(const when of ['before','after']) {
    const stored=when==='after'
    await t.test('owner submit, '+when,async()=>{
      const r=await me(room()), m=post(r)
      await crash('me',m,when)
      const found=await me(receipt(m))
      assert.equal(found.status,stored?'stored':'unknown')
      assert.equal((await me(view(r))).messages.length,stored?1:0)
      const again=await me(m)
      assert.equal(!!again.duplicate,stored)
      if(stored) assert.equal(again.id,found.answer.id)
      const s=await me(view(r))
      assert.deepEqual([s.messages.length,s.delivery.length,s.jobs.length],[1,1,0])
      await api('atlas',ack(again.id))
    })
    await t.test('receiver ACK, '+when,async()=>{
      const r=await me(room()), {id}=await me(post(r))
      await crash('atlas',ack(id),when)
      assert.equal((await me(view(r))).messages[0].state,stored?'delivered':'queued')
      await api('atlas',ack(id))
      await api('atlas',ack(id))
      const s=await me(view(r))
      assert.equal(s.messages[0].state,'delivered')
      assert.equal(s.delivery.filter(d=>d.acked).length,1)
    })
    await t.test('device submit, '+when,async()=>{
      let r=await me(room([seat('atlas'),seat('iris')],'group'))
      r=await me(member(r,'atlas','research',false,true))
      const m={op:'notice',key:uid(),room:r.room,rev:r.rev,body:'设备留言',data:null}
      await crash('atlas',m,when)
      assert.equal((await me(view(r))).messages.length,stored?1:0)
      assert.equal(!!(await api('atlas',m)).duplicate,stored)
      const s=await me(view(r))
      assert.deepEqual([s.messages.length,s.delivery.length,s.jobs.length],[1,1,0])
      await api('iris',ack(s.messages[0].id))
    })
    await t.test('claim and finish, '+when,async()=>{
      const r=await me(room()), {id}=await me(post(r,['atlas']))
      await api('atlas',ack(id))
      const job=async()=>(await me(view(r))).jobs[0]
      const c={op:'claim',job:(await job()).id,attempt:uid()}
      await crash('atlas',c,when)
      assert.equal((await job()).state,stored?'running':'queued')
      await api('atlas',c)
      await api('atlas',{...c,attempt:uid()},409)
      await api('atlas',{...c,op:'start'})
      const f={...c,op:'finish',outcome:'done',result:{body:'LAB-101',data:{source:'mock'}}}
      await crash('atlas',f,when)
      assert.equal((await job()).state,stored?'done':'running')
      assert.equal(!!(await api('atlas',f)).duplicate,stored)
      assert.equal((await me(view(r))).messages.length,2)
    })
    await t.test('cancel, '+when,async()=>{
      const r=await me(room()), {id}=await me(post(r))
      const c={op:'cancel',key:uid(),room:r.room,rev:r.rev,id}
      await crash('me',c,when)
      assert.equal((await me(view(r))).messages[0].state,stored?'cancelled':'queued')
      await me(c)
      await api('atlas',ack(id),403)
      // Independent control: a fresh valid note still gets through.
      const next=await me(post(r))
      await api('atlas',ack(next.id))
    })
  }
})

test('a device can recover a lost receipt after the room changed, without posting again',async t=>{
  const {api,me}=await setup(t)
  let r=await me(room([seat('atlas'),seat('iris')],'group'))
  r=await me(member(r,'atlas','research',true,true))
  const m={op:'notice',key:uid(),room:r.room,rev:r.rev,body:'设备留言',data:null}
  const first=await api('atlas',m)
  r=await me(member(r,'iris','review',false))
  assert.deepEqual(await api('atlas',m),{...first,duplicate:true})
  assert.equal((await api('atlas',{...m,body:'另一段内容'},409)).error,'key_conflict')
  assert.equal((await api('atlas',{...m,key:uid()},409)).error,'room_changed')
  assert.equal((await me(view(r))).messages.length,1)
})

test('each bad submission has its own reason and the next valid one is stored',async t=>{
  const {api,me}=await setup(t)
  let r=await me(room([seat('atlas'),seat('iris')],'group'))
  r=await me(member(r,'atlas','research',false,true))
  const good=post(r), note={op:'notice',key:uid(),room:r.room,rev:r.rev,body:'设备留言',data:null}
  const {key,...anonymous}=good, {key:noteKey,...anonymousNote}=note
  await me(good)
  const why=async(who,body,code)=>(await api(who,body,code)).error
  assert.equal(await why('me',anonymous,400),'need_key')
  assert.equal(await why('atlas',anonymousNote,400),'need_key')
  assert.equal(await why('me',{...good,body:'改过'},409),'key_conflict')
  assert.equal(await why('me',{...post(r),ttl:1},400),'bad_post')
  assert.equal(await why('me',post(r,['atlas']),403),'wake_denied')
  assert.equal(await why('iris',{...note,key:uid()},403),'publish_denied')
  await api('atlas',note)
  assert.deepEqual((await me(view(r))).messages.map(m=>m.who),['me','atlas'])
})

test('a stopped recipient keeps its own reason, in both directions, while the others still receive',async t=>{
  const {api,me}=await setup(t)
  let r=await me(room([seat('atlas'),seat('iris'),seat('quill')],'group'))
  r=await me(member(r,'atlas','research',false,true))
  const mine=await me(post(r))
  const theirs=await api('atlas',{op:'notice',key:uid(),room:r.room,rev:r.rev,body:'设备留言',data:null})
  await me(actor('iris','revoked'))
  r=(await me(view(r))).rooms.find(x=>x.id===r.room)
  r={room:r.id,rev:r.rev}
  await me({op:'member',key:uid(),...r,bot:'quill',role:null,wake:false})
  await api('atlas',ack(mine.id))
  const s=await me(view(r))
  const stopped=id=>s.stopped.filter(x=>x.msg===id).map(x=>[x.bot,x.reason]).sort()
  assert.deepEqual(stopped(mine.id),[['iris','policy'],['quill','removed']])
  assert.deepEqual(stopped(theirs.id),[['iris','policy'],['quill','removed']])
  assert.deepEqual(s.delivery.map(d=>[d.msg,d.bot,!!d.acked]),[[mine.id,'atlas',true]])
  assert.equal((await api('atlas',view(r))).stopped,undefined)
  const solo=await me(room()), gone=await me(post(solo))
  await me({op:'cancel',key:uid(),room:solo.room,rev:solo.rev,id:gone.id})
  assert.deepEqual((await me(view(solo))).stopped.map(x=>[x.bot,x.reason]),[['atlas','cancelled']])
})
