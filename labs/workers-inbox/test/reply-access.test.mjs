/** Who may name an original, and who is shown its number. Judged by device receipts, at every output for a member. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const names=['atlas','iris','quill']
function setup(t) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const people=names.map(id=>({id,name:id,device:'sandbox',caps:['research','review','advice','listen']}))
  const space=uid(), open=()=>new Studio(sql,space,10000000,people), clock={now:1000}
  let s=open()
  const call=(who,m)=>s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),clock.now,[])
  const me=m=>call('me',m)
  const member=(r,bot,more={})=>me({op:'member',key:uid(),...r,bot,role:'advice',wake:true,publish:true,...more})
  let r=me({op:'new',key:uid(),title:'三人',kind:'group',members:names.map(id=>({id,role:'advice',wake:true}))})
  for(const id of names) r=member(r,id)
  const packet=(parent,more={})=>({op:'notice',key:uid(),...r,body:'虚构回复',data:null,...(parent===undefined?{}:{parent}),...more})
  const note=(who,parent,more)=>call(who,packet(parent,more)).id
  const post=(plan=[],parent=null)=>me({op:'post',key:uid(),...r,body:'虚构问题',plan,mode:'sequence',ttl:300,parent}).id
  const ack=(who,...ids)=>call(who,{op:'ack',ids})
  const view=who=>call(who,{op:'view',room:r.room,before:null})
  const actor=(bot,status,previous)=>{
    me({op:'actor',key:uid(),bot,name:bot,status,previous})
    r={room:r.room,rev:me({op:'view',room:r.room,before:null}).rooms[0].rev}     // Pausing changes the revision.
  }
  const row=(who,id)=>view(who).messages.find(m=>m.id===id)
  const pushed=(who,id)=>s.pending(who).messages.find(m=>m.id===id)
  const count=what=>db.prepare('SELECT count(*) AS n FROM '+what).get().n
  return {db,clock,call,me,packet,note,post,ack,view,actor,row,pushed,count,open:()=>{s=open()},set:x=>{r=x},get r(){return r},get s(){return s}}
}
// A hidden reference must leave nothing behind: same fields and the same values as a message that never had one.
function plain(x,m) {
  const usual=x.note(m.who)
  const like=x.pushed('quill',usual), same=o=>Object.keys(o).map(k=>[k,['id','seq','created','body','root'].includes(k)?typeof o[k]:o[k]])
  assert.deepEqual(same({...m,...(m.until===undefined?{}:{until:undefined})}),same(like))
  assert.equal(m.root,m.id)
}

test('without a device receipt a reference is refused exactly like an unknown one, and stores nothing',t=>{
  const x=setup(t)
  const asked=x.note('atlas'), late=x.post()
  x.clock.now+=1
  const before=[x.count('messages'),x.count('journal'),x.count('events')]
  const refusal=(who,parent)=>{ try { x.note(who,parent) } catch(e) { return [e.message,e.status] } }
  for(const bad of [asked,late,uid(),'short',null,7]) assert.deepEqual(refusal('iris',bad),['reply_unavailable',404])
  // Being pushed over a connection is no receipt.
  x.s.pushed('iris',[asked],x.clock.now)
  assert.deepEqual(refusal('iris',asked),['reply_unavailable',404])
  x.db.exec("DELETE FROM events WHERE kind='push'")
  assert.deepEqual([x.count('messages'),x.count('journal'),x.count('events')],before)
  x.ack('iris',asked)
  assert.equal(x.row('me',x.note('iris',asked)).parent,asked)
  // One device's receipt says nothing about another device.
  assert.deepEqual(refusal('quill',asked),['reply_unavailable',404])
})

test('a lost receipt is signed again by the original number, then the reply goes through once',t=>{
  const x=setup(t)
  const asked=x.note('atlas')
  const m=x.packet(asked)
  assert.throws(()=>x.call('iris',m),/reply_unavailable/)
  for(let i=0;i<3;i++) x.ack('iris',asked)
  const first=x.call('iris',m)
  for(let i=0;i<2;i++) { x.ack('iris',asked); assert.deepEqual(x.call('iris',m),{...first,duplicate:true}) }
  assert.equal(x.count(`messages WHERE parent='${asked}'`),1)
  assert.equal(x.count(`events WHERE kind='ack' AND bot='iris' AND msg='${asked}'`),1)
  // The sender finds its reply by number, and the refused attempts left no other trace.
  assert.deepEqual(x.call('iris',{op:'receipt',key:m.key}),{status:'stored',id:first.id,delivery:'waiting',parent:asked})
})

test('push, catch-up, history and queries hide a reference from a member without the original',t=>{
  const x=setup(t)
  // Four ways to miss the original: paused, expired, joined later, and simply not signed.
  x.actor('quill','paused','active')
  const paused=x.note('atlas')
  x.actor('quill','active','paused')
  x.ack('iris',paused)
  const a=x.note('iris',paused)
  const expired=x.post()
  x.ack('iris',expired)
  x.clock.now+=301000
  x.s.expire(x.clock.now)
  const b=x.note('iris',expired)
  for(const [reply,original] of [[a,paused],[b,expired]]) {
    plain(x,x.pushed('quill',reply))
    assert.doesNotMatch(JSON.stringify(x.s.pending('quill')),new RegExp(original))
    x.ack('quill',reply)
    assert.doesNotMatch(JSON.stringify(x.view('quill')),new RegExp(original))
    assert.throws(()=>x.note('quill',original),/reply_unavailable/)
    // Everybody who holds the original, and the owner, still sees where it belongs.
    for(const who of ['me','iris']) assert.equal(x.row(who,reply).parent,original)
  }
  assert.equal(x.row('atlas',a)??x.pushed('atlas',a).parent,paused)
  const signed=x.note('atlas')
  x.ack('iris',signed)
  const c=x.note('iris',signed)
  // Both are waiting and travel together, so the reference points into the same push. In the history nothing is proven yet.
  assert.equal(x.pushed('quill',c).parent,signed)
  x.ack('quill',c)
  assert.equal(x.row('quill',c).parent,null)
  assert.doesNotMatch(JSON.stringify(x.view('quill')),new RegExp(signed))
  x.ack('quill',signed)
  assert.equal(x.row('quill',c).parent,signed)
  // Leaving and coming back starts over.
  let r=x.me({op:'member',key:uid(),...x.r,bot:'quill',role:null,wake:false})
  r=x.me({op:'member',key:uid(),...r,bot:'quill',role:'advice',wake:true,publish:true})
  x.set(r)
  const d=x.note('iris',signed)
  plain(x,x.pushed('quill',d))
  assert.throws(()=>x.note('quill',signed),/reply_unavailable/)
})

test('an answer names neither the request nor another answer to a member that got neither',t=>{
  const x=setup(t)
  const root=x.post(['atlas','iris'])
  // Pausing a member would end the work, so its missing copy is taken away directly.
  x.db.exec(`DELETE FROM delivery WHERE msg='${root}' AND bot='quill'`)
  for(const who of ['atlas','iris']) x.ack(who,root)
  const work=(who)=>{
    const job=x.db.prepare('SELECT id FROM jobs WHERE bot=? AND root=?').get(who,root).id, attempt=uid()
    const task=x.call(who,{op:'claim',job,attempt})
    x.call(who,{op:'start',job,attempt})
    return [task,x.call(who,{op:'finish',job,attempt,outcome:'done',result:{body:'虚构答复',data:{type:'advice'}}}).id]
  }
  const [,one]=work('atlas'), [task,two]=work('iris')
  // The worker still gets everything its step needs, with numbers that point into the same answer.
  assert.deepEqual([task.question.id,task.previous.map(m=>[m.id,m.parent,m.root])],[root,[[one,root,root]]])
  // Both answers wait in the same push, so the second may point at the first. The request is not there.
  assert.deepEqual([one,two].map(id=>x.pushed('quill',id)).map(m=>[m.parent,m.root]),[[null,one],[one,two]])
  assert.doesNotMatch(JSON.stringify(x.s.pending('quill')),new RegExp(root))
  x.ack('quill',two)
  assert.deepEqual([x.row('quill',two).parent,x.row('quill',two).root],[null,two])
  assert.doesNotMatch(JSON.stringify(x.view('quill')),new RegExp(root+'|'+one))
  // Atlas holds the request but has not signed for the second answer: its number is not in the list of steps.
  assert.deepEqual(x.view('atlas').jobs.map(j=>[j.state,j.reply]),[['done',one],['done',null]])
  x.ack('atlas',two)
  assert.deepEqual(x.view('atlas').jobs.map(j=>j.reply),[one,two])
  assert.deepEqual([x.row('atlas',two).parent,x.row('me',two).parent],[one,one])
})

test('a quote that the worker was never sent is left out of its task together with its number',t=>{
  const x=setup(t)
  x.actor('quill','paused','active')
  const quoted=x.post()
  const root=x.post(['atlas'],quoted)
  const job=x.db.prepare('SELECT id FROM jobs WHERE root=?').get(root).id
  x.ack('atlas',quoted,root)
  const claim={op:'claim',job,attempt:uid()}
  assert.deepEqual([x.call('atlas',claim).quote.id,x.call('atlas',claim).question.parent],[quoted,quoted])
  x.db.exec(`DELETE FROM delivery WHERE msg='${quoted}' AND bot='atlas'`)
  const task=x.call('atlas',claim)
  assert.deepEqual([task.quote,task.question.parent],[null,null])
})

test('the owner sees every reference and quotes as before; plain notes and withdrawn senders are untouched',t=>{
  const x=setup(t)
  const asked=x.note('atlas')
  const quote=x.post([],asked)                    // Signed by nobody. The owner's own right to quote is unchanged.
  assert.equal(x.row('me',quote).parent,asked)
  x.ack('iris',asked)
  const reply=x.note('iris',asked), bare=x.note('iris')
  x.set(x.me({op:'member',key:uid(),...x.r,bot:'iris',role:'advice',wake:true,publish:false}))
  assert.throws(()=>x.note('iris',asked),/publish_denied/)
  assert.deepEqual([x.pushed('atlas',reply).parent,x.pushed('atlas',bare).parent],[asked,null])
  x.ack('atlas',reply,bare)
  assert.deepEqual([x.row('atlas',reply).parent,x.row('me',reply).parent],[asked,asked])
})

test('a window and devices from before this rule: references without a receipt are hidden, notes without the field work',t=>{
  const x=setup(t)
  const asked=x.note('atlas')
  x.ack('iris',asked)
  const m=x.packet(asked), {id}=x.call('iris',m)
  // As the earlier gateway could leave it: the reply is stored, but the replier's device never signed.
  x.db.exec(`UPDATE delivery SET acked=NULL WHERE msg='${asked}' AND bot='iris'`)
  x.open()
  assert.equal(x.row('iris',id).parent,null)
  assert.deepEqual(x.call('iris',{op:'receipt',key:m.key}),{status:'stored',id,delivery:'waiting'})
  assert.deepEqual(x.call('iris',m),{id,room:x.r.room,duplicate:true})
  assert.throws(()=>x.note('iris',asked),/reply_unavailable/)
  assert.deepEqual([x.row('me',id).parent,x.pushed('atlas',id).parent],[asked,asked])
  x.ack('iris',asked)
  assert.equal(x.row('iris',id).parent,asked)
  // No record of a recipient at all is no evidence either.
  x.db.exec(`DELETE FROM delivery WHERE msg='${asked}'`)
  assert.equal(x.row('iris',id).parent,null)
  assert.throws(()=>x.note('iris',asked),/reply_unavailable/)
  // An older device sends neither field.
  assert.equal(x.pushed('atlas',x.note('iris')).parent,null)
})

test('a job cannot disclose the next page of unreceived mail',t=>{
  const x=setup(t)
  const older=Array.from({length:24},()=>x.post())
  const later=x.post(['atlas'])
  assert.doesNotMatch(JSON.stringify(x.s.pending('atlas')),new RegExp(later))
  x.ack('atlas',...older)
  const page=x.s.pending('atlas')
  assert.deepEqual([page.messages[0].id,page.jobs[0].root],[later,later])
  assert.throws(()=>x.note('atlas',later),/reply_unavailable/)
  x.ack('atlas',later)
  assert.equal(x.s.pending('atlas').jobs[0].root,later)
  assert.equal(x.row('me',x.note('atlas',later)).parent,later)
})
