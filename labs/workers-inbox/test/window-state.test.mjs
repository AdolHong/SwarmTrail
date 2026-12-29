import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {copyFileSync,mkdtempSync,readFileSync,readdirSync,rmSync,statSync,writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {Studio} from '../src/studio-store.mjs'
import {windowState} from '../studio/window-state.mjs'

const uid=()=>randomBytes(16).toString('hex')
const bots=['atlas','iris','quill','pico']
const people=bots.map(id=>({id,name:id,device:'demo',caps:['listen','review']}))
function lab(t,end=Date.now()+600000) {
  const dir=mkdtempSync(join(tmpdir(),'offline-'))
  t.after(()=>rmSync(dir,{recursive:true,force:true}))
  const [current,copy,target]=['current','copy','target'].map(n=>join(dir,n))
  const space=uid()
  function open(file) {
    const db=new DatabaseSync(file)
    let writes=0
    const sql={exec(q,...args) {
      if(!q.trimStart().startsWith('SELECT')) writes++
      return q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)
    }}
    const boot=(id=space,until=end)=>new Studio(sql,id,until,people)
    return {db,boot,writes:()=>writes}
  }
  const x=open(current)
  x.boot()
  x.db.close()
  copyFileSync(current,copy)
  function unchanged(fn) {
    const inventory=()=>readdirSync(dir).map(n=>{
      const file=join(dir,n)
      return [n,statSync(file,{bigint:true}).ctimeNs,readFileSync(file)]
    })
    const before=inventory(),ctime=statSync(dir,{bigint:true}).ctimeNs
    assert.throws(fn)
    assert.deepEqual(inventory(),before)
    assert.equal(statSync(dir,{bigint:true}).ctimeNs,ctime)
  }
  const restore=(reader='M2')=>windowState(['restore',reader,copy,current,target])
  return {open,current,copy,target,restore,unchanged,space,end}
}

for(const [why,change] of Object.entries({
  future:"UPDATE window_format SET version='M3'",
  older:"UPDATE window_format SET version='M1'",
  missing:"DELETE FROM window_format",
  unrecognized:"DROP TABLE window_format; DROP TABLE recipients",
  incomplete:'DROP TABLE delivery',
  unfamiliar:'CREATE TABLE other(x)',
  altered:'ALTER TABLE people ADD COLUMN extra TEXT'
})) test('reject '+why+' state before even the first write',t=>{
  const x=lab(t),a=x.open(x.copy)
  a.db.exec(change)
  x.unchanged(()=>a.boot())
  assert.equal(a.writes(),0)
  a.db.close()
  x.unchanged(()=>x.restore())
})

test('older reader, wrong window, extended grant, sidecar or existing target cannot change the copy',t=>{
  const x=lab(t),a=x.open(x.copy)
  x.unchanged(()=>a.boot(uid()))
  x.unchanged(()=>a.boot(x.space,x.end+1))
  assert.equal(a.writes(),0)
  a.db.close()
  windowState(['check','M2',x.copy])
  x.unchanged(()=>windowState(['check','M1',x.copy]))
  x.unchanged(()=>x.restore('M1'))
  x.unchanged(()=>windowState(['restore','M2',x.copy,x.copy,x.target]))
  writeFileSync(x.target,'occupied')
  x.unchanged(()=>x.restore())
  rmSync(x.target)
  writeFileSync(x.copy+'-wal','pending')
  x.unchanged(()=>x.restore())
})
test('an expired or closed window cannot be restored',t=>{
  const x=lab(t,Date.now()-1)
  x.unchanged(()=>x.restore())
  const y=lab(t),a=y.open(y.current)
  a.boot().handle('me',{op:'close',space:y.space},'',Date.now(),[])
  a.db.close()
  copyFileSync(y.current,y.copy)
  y.unchanged(()=>y.restore())
})

test('cold restore retains four original requests, grants, two receipts and one answer across replay',t=>{
  const x=lab(t),a=x.open(x.current)
  let s=a.boot()
  const call=(who,m)=>s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),Date.now(),[])
  const packets=[],ids=[]
  for(const id of bots) {
    const r=call('me',{op:'new',key:uid(),kind:'dm',title:id,members:[{id,role:'review',wake:true}]})
    const post={op:'post',key:uid(),...r,body:'虚构',plan:[id],mode:'sequence',ttl:300,parent:null}
    const root=call('me',post).id
    packets.push(['me',post])
    ids.push(root)
    if(id==='iris'||id==='pico') {
      const ack={op:'ack',ids:[root]}
      call(id,ack)
      const claim={job:s.one('SELECT id FROM jobs WHERE root=?',root).id,attempt:uid()}
      call(id,{op:'claim',...claim,guarded:true})
      call(id,{op:'start',...claim})
      const finish={op:'finish',...claim,outcome:id==='iris'?'done':'unknown',
        result:id==='iris'?{body:'虚构答复',data:{}}:null}
      call(id,finish)
      packets.push([id,ack],[id,finish])
    }
  }
  copyFileSync(x.current,x.copy)
  call('me',{op:'actor',key:uid(),bot:'quill',previous:'active',status:'revoked',name:'quill'})
  const facts=()=>ids.map(root=>s.one('SELECT id,root,state,reply FROM jobs WHERE root=?',root))
  const before=facts()
  assert.deepEqual(before.map(r=>r.state),['queued','done','cancelled','unknown'])
  a.db.close()
  x.unchanged(()=>x.restore()) // still valid structurally, but predates revocation
  copyFileSync(x.current,x.copy)
  const bytes=readFileSync(x.current)
  x.restore()
  assert.deepEqual(readFileSync(x.target),bytes)
  const b=x.open(x.target)
  s=b.boot()
  for(let round=0;round<3;round++) {
    assert.deepEqual(facts(),before)
    for(const id of ['atlas','iris','pico']) s.authenticate(id)
    assert.throws(()=>s.authenticate('quill'),/inactive/)
    assert.equal(s.one('SELECT count(*) n FROM delivery WHERE acked IS NOT NULL').n,2)
    assert.equal(s.one("SELECT count(*) n FROM messages WHERE kind='answer'").n,1)
    assert.equal(s.one('SELECT count(*) n FROM messages').n,5)
    if(round<2) for(const [who,m] of packets) call(who,m)
  }
  b.db.close()
  for(const file of [x.copy,x.current]) assert.deepEqual(readFileSync(file),bytes)
})

for(const [name,mutation] of Object.entries({
  job:"INSERT INTO jobs(id,state) VALUES ('first','unknown'),('second','future')",
  absent:"INSERT INTO jobs(id,state) VALUES ('bad',NULL)",
  note:"INSERT INTO note_state(msg,state) VALUES ('bad','future')",
  member:"UPDATE people SET status='future' WHERE id='iris'",
  room:"INSERT INTO rooms(id,kind,archived) VALUES ('bad','dm',2)",
  message:"INSERT INTO messages(id,kind) VALUES ('bad','future')",
  event:"INSERT INTO events(kind) VALUES ('future')",
  stop:"INSERT INTO stopped(msg,bot,reason) VALUES ('bad','iris','future')",
  receipt:"INSERT INTO delivery(msg,bot,acked) VALUES ('bad','iris','future')",
  journal:"INSERT INTO journal(id,op) VALUES ('bad','future')",
  refusal:"INSERT INTO refusals(job,acted) VALUES ('bad','future')"
})) test('unknown row stops initialization, check and restore: '+name,t=>{
  const x=lab(t),a=x.open(x.current)
  a.db.exec(mutation)
  copyFileSync(x.current,x.copy)
  x.unchanged(()=>a.boot())
  assert.equal(a.writes(),0)
  a.db.close()
  x.unchanged(()=>windowState(['check','M2',x.copy]))
  x.unchanged(()=>x.restore())
})
