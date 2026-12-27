import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash, randomBytes} from 'node:crypto'
import {Miniflare, convertV4MiniflareOptions} from 'miniflare'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {setTimeout as wait} from 'node:timers/promises'

const PAGES='https://team.test', ORIGIN='https://gateway.test'
const uid=()=>randomBytes(16).toString('hex')
const grant=()=>randomBytes(32).toString('base64url')
const auth={me:grant(),atlas:grant(),iris:grant(),quill:grant(),pico:grant()}
const digest=t=>createHash('sha256').update(t).digest('base64url')
const access=JSON.stringify(Object.fromEntries(Object.entries(auth).map(([id,t])=>[id,digest(t)])))
const bots=Object.keys(auth).slice(1).map(id=>({id,name:id,device:'sandbox',
  caps:id==='pico'?['listen']:['research','review','editor','advice','listen']}))
const member=(id,role='review',wake=true)=>({id,role,wake})
const team=[member('atlas','research'),member('iris'),member('quill','editor')]
const newRoom=(members=team,kind='group')=>({op:'new',key:uid(),title:'决策记录',kind,members})
const view=(room=null,before=null)=>({op:'view',room,before})
const post=(r,plan=[],extra={})=>({op:'post',key:uid(),...r,body:'查一下 R-01 的最新分数',
  plan,mode:'sequence',ttl:300,parent:null,...extra})
const claim=(job,attempt=uid())=>({op:'claim',job,attempt})
const reply=(m,body='LAB-01')=>({...m,op:'finish',outcome:'done',result:{body,data:{source:'mock'}}})
const add=(r,bot,role='review',wake=true)=>({op:'member',key:uid(),...r,bot,role,wake})
const ack=id=>({op:'ack',ids:[id]})

async function setup(t,{extraEditor=false}={}) {
  const credentials=extraEditor?{...auth,editor:grant()}:auth
  const profiles=extraEditor?[...bots,{id:'editor',name:'Ed',device:'sandbox',caps:['editor','listen']}]:bots
  const hashes=extraEditor?JSON.stringify({...JSON.parse(access),editor:digest(credentials.editor)}):access
  const dir=await mkdtemp(join(tmpdir(),'swarm-studio-'))
  const env={PAGES,SPACE:uid(),END:String(Date.now()+7200000)}
  let mf
  const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  const start=async()=>{
    if(mf) await mf.dispose()
    mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,
      workers:[{name:'core',compatibilityDate:'2026-08-01',modules:modules('studio','studio-store','shared'),
        bindings:{...env,ORIGIN,PEOPLE:JSON.stringify(profiles),ACCESS:hashes},
        durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}},
      {name:'web',routes:['team.test/*'],compatibilityDate:'2026-08-01',modules:modules('studio-pages'),
        bindings:env,durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}}]}))
    await mf.ready
  }
  await start()
  t.after(async()=>{await mf.dispose();await rm(dir,{recursive:true,force:true})})
  const api=async (who,body,code=200,headers={})=>{
    const r=await mf.dispatchFetch(PAGES+'/v1',{method:'POST',headers:{Authorization:'Bearer '+(credentials[who]||grant()),
      'Content-Type':'application/json',...headers},body:JSON.stringify(body)})
    const txt=await r.text()
    assert.equal(r.status,code,who+' '+body.op+' '+txt.slice(0,220))
    return txt?JSON.parse(txt):{}
  }
  const connect=async(who,expected=101)=>{
    const r=await mf.dispatchFetch(PAGES+'/stream',{headers:{Upgrade:'websocket',Authorization:'Bearer '+credentials[who]}})
    assert.equal(r.status,expected,r.status===101?'':await r.text())
    if(r.status!==101) return
    const ws=r.webSocket, pending=[], listeners=[]
    ws.addEventListener('message',e=>{
      const data=JSON.parse(e.data)
      if(listeners.length) listeners.shift()(data)
      else pending.push(data)
    })
    ws.accept()
    const next=()=>pending.length?pending.shift():new Promise(resolve=>listeners.push(resolve))
    assert.equal((await next()).who,who)
    return {ws,next,close:()=>ws.close(1000,'ok')}
  }
  return {api,connect,start,owner:(...args)=>api('me',...args),space:env.SPACE}
}

test('offline note survives eviction, no automatic work, receipt and idempotent owner send', {timeout:10000}, async t=>{
  const {start,api,connect,owner}=await setup(t)
  const r=await owner(newRoom())
  const m=post(r)
  const first=await owner(m)
  assert.deepEqual(await owner(m),{...first,duplicate:true})
  assert.equal((await owner({...m,body:'different'},409)).error,'key_conflict')
  await start()
  const ws=await connect('atlas')
  const pending=await ws.next()
  assert.deepEqual(pending.jobs,[])
  assert.equal(pending.messages[0].body,m.body)
  assert.equal(pending.messages[0].id,first.id)
  await connect('atlas',409)
  ws.close()
  await wait(40)
  const ws2=await connect('atlas')
  assert.equal((await ws2.next()).messages[0].id,first.id)
  await api('atlas',ack(first.id))
  assert.equal((await api('atlas',view(r.room))).messages.length,1)
  assert.equal((await owner(view(r.room))).delivery.filter(d=>d.acked).length,1)
  ws2.close()
})

test('one task moves through three independent identities in order and survives replay',async t=>{
  const {owner,api}=await setup(t)
  const r=await owner(newRoom())
  const q=await owner(post(r,['atlas','iris','quill']))
  const state=await owner(view(r.room))
  assert.deepEqual(state.jobs.map(j=>j.state),['queued','waiting','waiting'])
  const calls=state.jobs.map(j=>claim(j.id))
  await api('iris',calls[0],403)
  await api('atlas',calls[0],409)
  await api('iris',ack(q.id))
  await api('iris',calls[1],409)
  let last=q.id
  for (const [i,step] of state.jobs.entries()) {
    await api(step.bot,ack(q.id))
    const detail=await api(step.bot,calls[i])
    assert.equal(detail.previous.length,i)
    await api(step.bot,claim(step.id),409)
    const finish=reply(calls[i],'step '+i)
    const result=await api(step.bot,finish)
    assert.equal((await api(step.bot,finish)).duplicate,true)
    await api(step.bot,reply(calls[i],'edited'),409)
    const latest=(await owner(view(r.room))).messages.at(-1)
    assert.equal(latest.parent,last)
    assert.equal(latest.root,q.id)
    assert.equal(result.id,latest.id)
    last=result.id
  }
  const end=await owner(view(r.room))
  assert.deepEqual(end.jobs.map(j=>j.state),['done','done','done'])
  assert.equal(end.messages.length,4)
  assert.equal(end.pending.length,0)
  await owner({op:'pin',key:uid(),...r,id:last})
  assert.equal((await owner(view(r.room))).highlight.id,last)
})

test('parallel replies can finish in reverse order without sharing previous answers', async t=>{
  const {owner,api}=await setup(t)
  const r=await owner(newRoom())
  const q=await owner(post(r,['iris','atlas'],{mode:'parallel'}))
  const state=await owner(view(r.room))
  for(const j of state.jobs.reverse()) {
    const m=claim(j.id)
    await api(j.bot,ack(q.id))
    assert.equal((await api(j.bot,m)).previous.length,0)
    await api(j.bot,reply(m))
  }
  const list=(await owner(view(r.room))).messages
  assert.deepEqual(list.map(m=>m.who),['me','atlas','iris'])
  assert.ok(list.slice(1).every(m=>m.parent===q.id))
})
test('DM privacy, no retroactive access on late join or rejoin, stale audience is rejected', async t=>{
  const {api,owner}=await setup(t)
  const dm=await owner(newRoom([team[0]],'dm'))
  const privateNote=await owner(post(dm,[],{body:'雪线-888'}))
  await api('iris',view(dm.room),404)
  await api('iris',ack(privateNote.id),403)
  await owner(add(dm,'iris'),400)
  await owner(add(dm,'atlas',null,false),400)
  const g=await owner(newRoom(team.slice(0,2)))
  await owner(post(g,[],{parent:privateNote.id}),403)
  const pre=await owner(post(g))
  const r=await owner(add(g,'quill'))
  assert.equal((await owner(post(g),409)).error,'room_changed')
  await api('quill',ack(pre.id),403)
  assert.equal((await api('quill',view(g.room))).messages.length,0)
  await owner(post(r,[],{parent:pre.id}),403)
  const m=await owner(post(r))
  await api('quill',ack(m.id))
  assert.equal((await api('quill',view(g.room))).messages.length,1)
  const without=await owner(add(r,'quill',null,false))
  await api('quill',view(g.room),404)
  await owner(add(without,'quill'))
  const restored=await api('quill',view(g.room))
  assert.deepEqual(restored.messages,[])
  assert.ok(!JSON.stringify(restored).includes('雪线'))
})

test('wake, sender, capability, duplicate steps, management and origin checks',async t=>{
  const {owner,api}=await setup(t)
  await api('nobody',view(),401)
  await owner(view(),404,{Origin:'https://elsewhere.test'})
  await owner(view(),404,{Cookie:'no=1'})
  await owner(newRoom([member('pico','editor')]),403)
  await owner(newRoom([member('pico','listen',true)]),400)
  const r=await owner(newRoom([member('pico','listen',false),member('iris','review',false),team[0]]))
  await owner(post(r,['pico']),403)
  await owner(post(r,['iris']),403)
  await owner(post(r,['quill']),403)
  await owner(post(r,['atlas','atlas']),400)
  await owner(post(r,['atlas'],{from:'pico'}),400)
  await owner(post(r,['atlas'],{key:undefined}),400)
  await api('atlas',post(r,['pico']),403)
  await api('pico',add(r,'pico','research'),403)
  await api('iris',newRoom(),403)
  assert.equal((await owner(view(r.room))).messages.length,0)
  await owner(post(r))
  assert.equal((await owner(view(r.room))).messages.length,1)
})

test('cancel, archive and role changes stop pending and reject stale completions',async t=>{
  const {api,owner}=await setup(t)
  let r=await owner(newRoom())
  let q=await owner(post(r,['atlas','iris']))
  await owner({op:'cancel',key:uid(),...r,id:q.id})
  await api('atlas',ack(q.id),403)
  q=await owner(post(r,['atlas']))
  await api('atlas',ack(q.id))
  const j=claim((await owner(view(r.room))).jobs.at(-1).id)
  await api('atlas',j)
  r=await owner(add(r,'atlas','review',false))
  await api('atlas',reply(j),403)
  q=await owner(post(r,['iris']))
  r=await owner({op:'edit',key:uid(),...r,title:'归档组',archived:true})
  await api('iris',ack(q.id),403)
  await owner(post(r),409)
  r=await owner({op:'edit',key:uid(),...r,title:'再复核',archived:false})
  assert.equal((await owner(view(r.room))).pending.length,0)
  await owner(post(r,['iris']))
})

test('pausing or revoking one identity blocks its credentials, unrelated rooms still run',async t=>{
  const {api,owner,space,connect}=await setup(t)
  const first=await owner(newRoom([team[0]],'dm'))
  const other=await owner(newRoom([team[1]],'dm'))
  const actor=(status,previous)=>({op:'actor',key:uid(),bot:'atlas',name:'Atlas',status,previous})
  const q=await owner(post(first,['atlas']))
  await owner(actor('paused','active'))
  await api('atlas',view(),403)
  await connect('atlas',403)
  await owner(post(other,['iris']))
  await owner(actor('active','paused'))
  await api('atlas',ack(q.id),403)
  await owner(actor('revoked','active'))
  await owner(actor('active','revoked'),409)
  await api('atlas',view(),403)
  await owner({op:'close',space:'fake'},400)
  await api('quill',{op:'close',space},403)
  assert.equal((await owner({op:'close',space})).closed,true)
  await owner(view(),410)
  await connect('quill',410)
})

test('lease expiry and offline TTL are final, no late wake or double execution',async t=>{
  const {DatabaseSync}=await import('node:sqlite')
  const {Studio}=await import('../src/studio-store.mjs')
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...args)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)}
  const s=new Studio(sql,uid(),1000000,bots)
  let now=1000
  const call=(who,m)=>s.handle(who,m,digest(JSON.stringify(m)),now,[])
  const r=call('me',newRoom())
  call('me',post(r,['atlas'],{ttl:5}))
  const sent=call('me',post(r,['iris','quill']))
  const queued=s.pending('iris').jobs[0]
  call('iris',ack(sent.id))
  const j=claim(queued.id)
  call('iris',j)
  assert.equal(s.alarmTime(),6000)
  now+=5001
  assert.equal(s.expire(now),1)
  assert.equal(s.pending('atlas').jobs.length,0)
  assert.equal(s.pending('atlas').messages.length,1)
  now+=120000
  assert.equal(s.expire(now),1)
  assert.throws(()=>call('iris',reply(j)),/unavailable/)
  assert.deepEqual(call('me',view()).jobs.map(j=>j.state),['expired','unknown','expired'])
  assert.equal(s.pending('quill').jobs.length,0)
})

test('history remains addressable when inbox batches and history pages differ',async t=>{
  const {api,owner}=await setup(t)
  const r=await owner(newRoom([team[0]],'dm'))
  for(let i=0;i<62;i++) await owner(post(r,[],{body:'note '+i}))
  const state=await owner(view(r.room))
  assert.equal(state.messages.length,60)
  const older=await owner(view(r.room,state.next))
  assert.deepEqual(older.messages.map(x=>x.body),['note 0','note 1'])
  assert.equal(older.next,null)
  await api('atlas',{op:'ack',ids:state.messages.slice(-25).map(x=>x.id)},400)
  assert.equal((await api('atlas',{op:'ack',ids:state.messages.slice(-24).map(x=>x.id)})).more,true)
})
test('panel joins both independently answered branches in the declared order',async t=>{
  const {owner,api}=await setup(t)
  const r=await owner(newRoom())
  await owner(post(r,['atlas','iris'],{mode:'panel'}),400)
  const q=await owner(post(r,['atlas','iris','quill'],{mode:'panel'}))
  const [a,i,e]=(await owner(view(r.room))).jobs.map(j=>claim(j.id))
  for(const bot of ['atlas','iris','quill']) await api(bot,ack(q.id))
  await api('iris',i)
  await api('iris',reply(i,'second'))
  await api('quill',e,409)
  assert.deepEqual((await api('atlas',a)).previous,[])
  await api('atlas',reply(a,'first'))
  const joined=await api('quill',e)
  assert.deepEqual(joined.previous.map(x=>x.body),['first','second'])
  await api('quill',reply(e,'combined'))
  assert.equal((await owner(view())).messages.at(-1).parent,q.id)
})
test('do not start other models to restate missing evidence',async t=>{
  const {owner,api}=await setup(t)
  const r=await owner(newRoom())
  const q=await owner(post(r,['atlas','iris','quill']))
  await api('atlas',ack(q.id))
  const m=claim((await owner(view())).jobs[0].id)
  await api('atlas',m)
  const response=reply(m,'no data')
  response.result.data.type='missing'
  await api('atlas',response)
  const st=await owner(view())
  assert.deepEqual(st.jobs.map(j=>j.state),['done','skipped','skipped'])
  assert.deepEqual(st.pending,[])
})
test('a separate grant allows a bot to post in just one room without creating more work', async t=>{
  const {api,owner,connect}=await setup(t)
  const first=await owner(newRoom())
  const second=await owner(newRoom())
  const notice=(room)=>({op:'notice',...room,key:uid(),body:'来自 Ubuntu 的虚构记录',data:null})
  await api('atlas',notice(first),403)
  const r=await owner({...add(first,'atlas','research',false),publish:true})
  await api('atlas',notice(second),403)
  await api('iris',notice(r),403)
  await api('atlas',{...notice(r),plan:['iris']},400)
  await api('atlas',{...notice(r),who:'me'},400)
  await api('atlas',{...notice(r),data:{type:'summary'}},400)
  await owner({...add(r,'atlas','listen',false),publish:true},400)
  await owner(post(r,['atlas']),403)
  const m=notice(r)
  const sent=await api('atlas',m)
  assert.deepEqual(await api('atlas',m),{...sent,duplicate:true})
  await api('atlas',{...m,body:'换成别的文字'},409)
  const stream=await connect('iris')
  const batch=await stream.next()
  assert.equal(batch.messages.length,1)
  assert.deepEqual(batch.jobs,[])
  assert.equal(batch.messages[0].id,sent.id)
  assert.equal(batch.messages[0].who,'atlas')
  await api('iris',ack(sent.id))
  stream.close()
  assert.equal((await owner(view(r.room))).pending.length,0)
  const out=await owner({...add(r,'atlas','research'),publish:false})
  await api('atlas',notice(out),403)
  await api('atlas',m,403)
})

test('paused or cancelled recipients cannot acquire skipped content by quoting it later',async t=>{
  const {owner,api}=await setup(t)
  const first=await owner(newRoom())
  const actor=(status,previous)=>({op:'actor',key:uid(),bot:'atlas',name:'Atlas',status,previous})
  const updated=async()=>({room:first.room,rev:(await owner(view(first.room))).rooms[0].rev})
  await owner(actor('paused','active'))
  const off=await owner(post(await updated(),[],{body:'不应传给暂停成员'}))
  await owner(actor('active','paused'))
  const current=await updated()
  await owner(post(current,['atlas'],{parent:off.id}),403)
  const q=await owner(post(current,['atlas']))
  await owner({op:'cancel',key:uid(),...current,id:q.id})
  await owner(post(current,['iris'],{parent:q.id}),403)
  assert.equal((await api('atlas',view(current.room))).messages.length,0)
})

test('a missing result is retained as evidence but cannot become an adopted conclusion',async t=>{
  const {owner,api}=await setup(t)
  const r=await owner(newRoom())
  const q=await owner(post(r,['atlas']))
  await api('atlas',ack(q.id))
  const job=claim((await owner(view(r.room))).jobs[0].id)
  await api('atlas',job)
  const result=await api('atlas',{...reply(job),result:{body:'缺少记录',data:{type:'missing'}}})
  await owner({op:'pin',key:uid(),...r,id:result.id},400)
  assert.ok(!(await owner(view(r.room))).highlight)
})
test('one request fans out to two reviewers and joins only after both, including after eviction',async t=>{
  const {api,owner,start}=await setup(t,{extraEditor:true})
  const participants=[team[0],team[1],member('quill','review'),member('editor','editor')]
  const r=await owner(newRoom(participants))
  const plan=participants.map(p=>p.id)
  await owner(post(r,plan.slice(0,3),{mode:'audit'}),400)
  await owner(post(r,[...plan].reverse(),{mode:'audit'}),400)
  const q=await owner(post(r,plan,{mode:'audit'}))
  const snapshot=()=>owner(view(r.room))
  const jobs=(await snapshot()).jobs
  const states=async()=> (await snapshot()).jobs.map(j=>j.state)
  const calls=jobs.map(x=>claim(x.id))
  for(const id of plan) await api(id,ack(q.id))
  assert.deepEqual(await states(),['queued','waiting','waiting','waiting'])
  await api('atlas',calls[0])
  const facts=await api('atlas',reply(calls[0]))
  assert.deepEqual(await states(),['done','queued','queued','waiting'])
  const review2=await api('quill',calls[2])
  assert.deepEqual(review2.previous.map(m=>m.id),[facts.id])
  const second=await api('quill',reply(calls[2]))
  await start()
  assert.deepEqual(await states(),['done','queued','done','waiting'])
  await api('editor',calls[3],409)
  const review1=await api('iris',calls[1])
  assert.deepEqual(review1.previous.map(m=>m.id),[facts.id])
  const first=await api('iris',reply(calls[1]))
  const editor=await api('editor',calls[3])
  assert.deepEqual(editor.previous.map(m=>m.id),[facts.id,first.id,second.id])
  await api('editor',reply(calls[3]))
  assert.deepEqual(await states(),['done','done','done','done'])
  assert.equal((await snapshot()).messages.length,5)
})
