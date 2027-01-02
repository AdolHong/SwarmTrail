/** The grants on the storage of a real workerd: killed in the middle of every step, started again, and opposite words at the same time. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {execFileSync} from 'node:child_process'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {memory,load} from './grants-case.mjs'

// `hang`: stop for good before the n-th write of this event. `torn`: as if every write were put on the disk by itself.
const WORKER=`import {DurableObject} from 'cloudflare:workers'
import {Grants} from './grants.mjs'
export class Box extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env)
    this.g=new Grants({all:(q,...a)=>[...ctx.storage.sql.exec(q,...a)],run:(q,...a)=>{ctx.storage.sql.exec(q,...a)},whole:f=>ctx.storage.transactionSync(f)})
    this.g.create()
  }
  async fetch(req) {
    const m=await req.json(), g=this.g, run=g.run, storage=this.ctx.storage, sql=storage.sql
    if(m.dump) return Response.json(Object.fromEntries([...sql.exec("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'grant_%' ORDER BY name")].map(({name})=>[name,[...sql.exec('SELECT * FROM '+name)]])))
    if(m.hang===undefined) return Response.json({result:m.hand?g.hand(...m.hand):g.step(m.event)})
    const stuck=()=>{ for(;;); }
    if(m.torn) {
      const writes=[]
      try { storage.transactionSync(()=>{ g.run=(...a)=>{ writes.push(a); run(...a) }; g.step(m.event); throw 0 }) } catch(e) { if(e!==0) throw e }
      for(const w of writes.slice(0,m.hang)) { run(...w); await storage.sync() }
      stuck()
    }
    let left=m.hang
    g.run=(...a)=>{ if(left--===0) stuck(); run(...a) }
    return Response.json({result:g.step(m.event),finished:true})
  }
}
export default {fetch:(req,env)=>env.BOX.getByName('box').fetch(req)}`

/** The workerd that this very process has started, and no other. */
function child() {
  for(const line of execFileSync('ps',['-A','-o','pid=,ppid=,stat=,comm='],{encoding:'utf8'}).split('\n')) {
    const [,pid,parent,state,name]=/^\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/.exec(line)??[]
    if(Number(parent)===process.pid && name.split('/').at(-1)==='workerd' && !state.startsWith('Z')) return Number(pid)
  }
}
async function lab(t) {
  const dir=await mkdtemp(join(tmpdir(),'gd-'))
  let mf
  const start=async()=>{
    mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,workers:[{name:'grants',compatibilityDate:'2026-08-01',
      modules:[{type:'ESModule',path:'src/_grants-test.mjs',contents:WORKER},...['grants','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))],
      durableObjects:{BOX:{className:'Box',useSQLite:true}}}]}))
    await mf.ready
  }
  await start()
  t.after(async()=>{ await mf.dispose().catch(()=>{}); await rm(dir,{recursive:true,force:true}) })
  const ask=async m=>(await mf.dispatchFetch('http://x/',{method:'POST',body:JSON.stringify(m)})).json()
  return {ask,start,
    /** Kills it while it stands still inside this event. Gives false if the event had fewer writes and came to its end. */
    async kill(m) {
      const over=ask(m).then(x=>x,()=>null)
      const first=await Promise.race([over,new Promise(r=>setTimeout(r,400,'stuck'))])
      if(first!=='stuck') { assert.equal(first?.finished,true,JSON.stringify(first)); return false }
      process.kill(child(),'SIGKILL')
      assert.equal(await over,null)
      await mf.dispose().catch(()=>{})
      await start()
      return true
    }}
}
const want=(x={})=>({space:'room',subject:'a',object:'b',action:'wake.session',resources:['t'],until:null,uses:null,...x})
const line=(action,layer)=>({do:'limit',at:1,by:layer==='local'?'b':'owner',layer,space:'room',subject:'a',object:'b',action,allow:{resources:['t'],until:null,uses:null}})
const given=['contact','wake.session','wake.new'].flatMap(a=>['owner','space','local'].map(l=>line(a,l)))
const apply=(request,x,at=2)=>({do:'apply',at,by:'a',request,want:want(x)}), on=(what,request,at=3)=>({do:what,at,by:what==='withdraw'?'a':'owner',request})
const use=(n,at=4,action='wake.session')=>({do:'use',at,by:'a',use:n,ask:{space:'room',subject:'a',object:'b',action,resource:'t'},until:1000}), deliver=(n,at=5)=>({do:'deliver',at,by:'b',use:n})

test('killed before every single write of every step: nothing of the step is there, and it can be done again',async t=>{
  const s=await lab(t), {g}=memory(await load())
  const steps=[apply('r1',{uses:2}),on('approve','r1'),use('w1'),deliver('w1'),use('w2',5),on('revoke','r1',6),apply('r2',{},7),on('reject','r2',8),apply('r3',{},9)]
  let killed=0
  for(const e of given) { await s.ask({event:e}); g.step(e) }
  for(const event of steps) for(let hang=0;;hang++) {
    const before=await s.ask({dump:true})
    if(await s.kill({event,hang})) { killed++; assert.deepEqual(await s.ask({dump:true}),before,event.do+' '+hang); continue }
    assert.ok(hang>=2,event.do)
    g.step(event)
    const after=await s.ask({dump:true})
    for(const [name,rows] of Object.entries(after)) assert.deepEqual(rows,g.all('SELECT * FROM '+name),event.do+' '+name)
    break
  }
  t.diagnostic(killed+' kills')
  assert.ok(killed>=25)
})

test('noticed: a step whose writes reach the disk one by one',async t=>{
  const s=await lab(t)
  for(const e of [...given,apply('r1')]) await s.ask({event:e})
  const before=await s.ask({dump:true})
  await s.kill({event:on('approve','r1'),hang:3,torn:true})
  const after=await s.ask({dump:true})
  assert.notDeepEqual(after,before)
  // A version without a yes: the very half that must never be seen.
  assert.deepEqual([after.grant_versions.length,after.grant_requests[0].status],[1,'pending'])
})

test('opposite words at the same time have one order, both sides see the same, and a no is never lost',async t=>{
  const s=await lab(t), m=await load(), seen=new Set()
  for(const e of given) await s.ask({event:e})
  const all=x=>Promise.all(x.map(event=>s.ask({event}))).then(r=>r.map(x=>x.result))
  for(let i=0;i<40;i++) {
    const r='r'+i, at=10+i*10, flip=x=>i%2?x:x.toReversed()
    await s.ask({event:apply(r,{until:10000+i},at)})
    const words=flip([on('approve',r,at+1),on(i%4<2?'reject':'withdraw',r,at+1)]), got=await all(words)
    const yes=got[words.findIndex(w=>w.do==='approve')], no=got[words.findIndex(w=>w.do!=='approve')]
    assert.ok(yes==='granted' && ['revoked','withdrawn'].includes(no) || yes==='closed' && ['rejected','withdrawn'].includes(no),got.join())
    seen.add(yes)
    const row=(await s.ask({dump:true})).grant_requests.find(x=>x.id===r)
    assert.equal(row.status,no)
  }
  assert.equal(seen.size,2)
  // Two programs ask for the same wake while the right is taken back. At most one is let go, and both are told the same.
  for(let i=0;i<30;i++) {
    const r='x'+i, w='w'+i, at=1000+i*10, claims=['one','two']
    await s.ask({event:apply(r,{until:20000+i},at)}); await s.ask({event:on('approve',r,at+1)}); await s.ask({event:{...use(w,at+2),until:30000}})
    const calls=[()=>s.ask({hand:[w,'b',claims[0],at+3]}),()=>s.ask({event:on('revoke',r,at+3)}),()=>s.ask({hand:[w,'b',claims[1],at+3]})]
    const order=[[0,1,2],[1,0,2],[2,0,1]][i%3], back=[]
    await Promise.all(order.map(async k=>{ back[k]=(await calls[k]()).result }))
    assert.equal(back[1],'revoked')
    const [a,,b]=back, {result:_,...told}=a, {result:__,...again}=b
    const now=(await s.ask({hand:[w,'b','late',at+4]})).result
    assert.equal([a,b].filter(x=>x.result==='delivered').length,now.status==='delivered'?1:0)
    if(now.status==='delivered') { assert.deepEqual(told,again); assert.ok(claims.includes(now.claim)) } else assert.deepEqual([now.status,now.claim],['stopped',null])
    seen.add(now.status)
  }
  assert.ok(seen.has('delivered') && seen.has('stopped'))
})
