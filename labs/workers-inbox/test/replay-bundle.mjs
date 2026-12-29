// Test-only, closed engine on a throwaway duplicate of the offline target.
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {readFileSync} from 'node:fs'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const {file,space,end,packets,roots,jobs}=JSON.parse(readFileSync(0,'utf8'))
const db=new DatabaseSync(file)
const s=new Studio({exec:(q,...args)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...args)},space,end,[])
assert.ok(s.draining)
for(let round=0;round<=2;round++) {
  assert.deepEqual(roots.map(root=>{
    const j=s.one('SELECT id,state FROM jobs WHERE root=?',root)
    assert.equal(j.id,jobs[roots.indexOf(root)])
    return j.state
  }),['queued','done','cancelled','unknown'])
  for(const id of ['atlas','iris','pico']) s.authenticate(id)
  assert.throws(()=>s.authenticate('quill'),/inactive/)
  assert.equal(s.one('SELECT count(*) n FROM delivery WHERE acked IS NOT NULL').n,2)
  assert.equal(s.one("SELECT count(*) n FROM messages WHERE kind='answer'").n,1)
  assert.equal(s.one('SELECT count(*) n FROM messages').n,5)
  assert.equal(s.one('SELECT count(*) n FROM jobs').n,4)
  let index=0
  if(round<2) for(const [who,m] of packets) {
    const hash=createHash('sha256').update(JSON.stringify(m)).digest('base64url')
    const answer=s.handle(who,m,hash,Date.now(),[])
    if(m.op==='post') assert.equal(answer.id,roots[index++])
  }
}
db.close()
