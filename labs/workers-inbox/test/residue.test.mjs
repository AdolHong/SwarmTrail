/** Whether the text of a note can still be found in the files of the service after its end. Local workerd only: what the real platform
 * keeps on its disks, in its copies and for its own recovery cannot be seen from here. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readdir,readFile} from 'node:fs/promises'
import {join} from 'node:path'
import {MODULES,service} from './issued-service.mjs'

const MARKS={signed:'签收标记甲乙丙',long:'长信标记甲乙丙',cancelled:'取消标记甲乙丙'}
const files=async dir=>(await readdir(dir,{recursive:true,withFileTypes:true})).filter(f=>f.isFile()).map(f=>join(f.parentPath,f.name))
async function found(dir) {
  const all=await Promise.all((await files(dir)).map(f=>readFile(f).catch(()=>Buffer.alloc(0))))
  return Object.keys(MARKS).filter(k=>all.some(b=>b.includes(MARKS[k])))
}
/** The log beside a database holds every older state of it. It goes when the service lets the database rest, about ten seconds later. */
async function rested(dir) {
  for(const end=Date.now()+40_000;Date.now()<end;await new Promise(r=>setTimeout(r,500)))
    if(!(await files(dir)).some(f=>f.endsWith('.sqlite-wal') && !f.endsWith('metadata.sqlite-wal'))) return
  assert.fail('the log is still there')
}
async function course(t,modules) {
  const s=await service(t,modules), p=await s.paired()
  await s.say(p,'bot-a',MARKS.signed); await s.say(p,'bot-a',MARKS.long.repeat(570))      // The long one fills pages of its own.
  const {key}=await s.say(p,'bot-a',MARKS.cancelled)
  const b=await s.line(p,'bot-b'), got=await b.notes(3)
  assert.deepEqual(await found(s.dir),Object.keys(MARKS),'the search does not see what is there')
  await s.ack(p,'bot-b',got[0],got[1])
  await s.ask(p.ends['bot-a'],{op:'cancel',key})
  assert.deepEqual((await s.lever({pairing:p.id,sql:'SELECT body FROM notes'})).map(r=>r.body),[null,null,null])
  await rested(s.dir)
  return found(s.dir)
}

test('after a signature or a cancelling the text is not in the files of the local service either',{concurrency:true},async t=>{
  const gone=t.test('as it is',async t=>assert.deepEqual(await course(t),[]))
  // The control: the same without the zeros. The records say NULL just the same, and texts are still there.
  const left=t.test('without the zeros',async t=>{
    const path='src/mailbox.mjs', lines=(await readFile(path,'utf8')).split('\n'), kept=lines.filter(l=>!l.includes('zeroblob'))
    assert.equal(lines.length-kept.length,1)
    assert.ok((await course(t,MODULES.map(m=>m.path===path?{...m,contents:kept.join('\n')}:m))).includes('long'))
  })
  await Promise.all([gone,left])
})
