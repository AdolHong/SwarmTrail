/** Windows written by older gateways, opened by this one. fixtures/old-windows.json was produced by running
 * the studio-store.mjs of each commit once: no migration (5ee21ef, e0540fa), clearance only (63a5166), events only (8c7433e). */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {readFile} from 'node:fs/promises'
import {Studio} from '../src/studio-store.mjs'

const old=JSON.parse(await readFile(new URL('./fixtures/old-windows.json',import.meta.url),'utf8'))
const uid=()=>randomBytes(16).toString('hex')
for(const [rev,{open,gone,note,attempt,sql:dump}] of Object.entries(old)) test('a window from '+rev+' keeps its facts, gains both records and invents nothing',t=>{
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  db.exec(dump.join('\n'))
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const boot=()=>new Studio(sql,'f'.repeat(32),9e12,['atlas','iris','quill'].map(id=>({id,name:id,device:'dev-'+id,caps:['research','review','listen']})))
  const before=Date.now()
  let s=boot(),now=7000
  const call=(who,m)=>s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),now,[])
  const room=sql.exec('SELECT id FROM rooms')[0].id
  const view=()=>call('me',{op:'view',room,before:null})
  const line=id=>view().messages.find(m=>m.id===id).timeline
  const facts=(id,who)=>line(id).filter(e=>e.who===who&&!['push','gap','status'].includes(e.kind)).map(e=>`${e.at??'-'} ${e.kind}${e.start?' '+e.start:''}`)
  const guarded=rev==='63a5166',recorded=rev==='8c7433e'

  assert.deepEqual(facts(open,'iris'),guarded?['3000 ack','4000 claim','4500 clear','4600 began began','5000 submit']:
    ['3000 ack','4000 claim','5000 submit','- clear','- began unrecorded'])
  assert.deepEqual(facts(open,'atlas'),guarded?['3000 ack','4000 claim','4500 clear','- began cleared']:
    ['3000 ack','4000 claim','- clear','- began unrecorded'])
  assert.deepEqual(facts(gone,'atlas'),guarded?['3000 ack','4000 claim','6000 end','- began none']:
    ['3000 ack','4000 claim','6000 end','- clear','- began unrecorded'])
  assert.deepEqual(facts(open,'quill'),[])
  assert.equal(line(note)[0].kind,'stored')
  // Only a window that already kept events may claim a complete record of rights and pushes.
  const gap=line(open).find(e=>e.kind==='gap')
  if(recorded) assert.equal(gap,undefined)
  else assert.ok(gap.until>=before)
  const next=Object.fromEntries(view().jobs.filter(j=>j.root===open).map(j=>[j.bot,[j.start,j.progress.last,j.progress.next]]))
  assert.deepEqual(next,{atlas:guarded?['cleared','cleared','await_reply']:['unrecorded','claimed','start_unrecorded'],
    iris:[guarded?'began':'unrecorded','replied',null],quill:[null,'stored','await_device']})

  const seen=view()
  s=boot()
  assert.deepEqual(view(),seen)

  // Work from before finishes, and new work gets the full record.
  now=8000
  const atlas=seen.jobs.find(j=>j.root===open&&j.bot==='atlas'),quill=seen.jobs.find(j=>j.root===open&&j.bot==='quill')
  call('atlas',{op:'finish',job:atlas.id,attempt,outcome:'done',result:{body:'新回信',data:{type:'facts'}}})
  call('quill',{op:'ack',ids:[open]})
  const mine=uid()
  call('quill',{op:'claim',job:quill.id,attempt:mine,guarded:true})
  assert.throws(()=>call('quill',{op:'finish',job:quill.id,attempt:mine,outcome:'failed',result:null}),/start_required/)
  now=10_000
  const {rev:version}=seen.rooms[0]
  call('me',{op:'member',key:uid(),room,rev:version,bot:'quill',role:'research',wake:false})
  const change=line(open).find(e=>e.kind==='wake')
  assert.deepEqual([change.who,change.during],['quill',{step:'claim',ms:2000,start:'none'}])
  assert.equal(view().jobs.find(j=>j.id===atlas.id).state,'done')
  call('me',{op:'close',space:'f'.repeat(32)})
  for(const table of ['events','clearance','audience']) assert.equal(sql.exec('SELECT count(*) AS n FROM '+table)[0].n,0)
})
