// What the present desk does in the places where RULES.md says it differs. It changes nothing and needs no service:
// node labs/m3_rules/approvals/probe_current.mjs
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../../workers-inbox/src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex'), sha=x=>createHash('sha256').update(x).digest('base64url')
const names=['atlas','iris','quill']
function setup() {
  const db=new DatabaseSync(':memory:')
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const s=new Studio(sql,uid(),10_000_000,names.map(id=>({id,name:id,device:'sandbox',caps:['review','advice','listen']})))
  const call=(who,m)=>s.handle(who,m,sha(JSON.stringify(m)),1000,[])
  const {room}=call('me',{op:'new',key:uid(),title:'虚构',kind:'group',members:names.map(id=>({id,role:'review',wake:true}))})
  const rev=()=>call('me',{op:'view',room,before:null}).rooms.find(r=>r.id===room).rev
  const member=(bot,rights)=>call('me',{op:'member',key:uid(),room,rev:rev(),bot,role:'review',wake:true,...rights})
  return {s,db,call,room,rev,member}
}

{ // 1. A note that is stored but not handed over, and then the sender loses the right to post.
  const {s,call,room,rev,member}=setup()
  member('atlas',{publish:true})
  const {id}=call('atlas',{op:'notice',key:uid(),room,rev:rev(),body:'虚构留言',data:null})
  member('atlas',{publish:false})
  const still=s.pending('iris').messages.some(m=>m.id===id)
  console.log('withdrawn sender, note still handed over:',still)
  assert.equal(still,true)
}
{ // 2. Work of iris is under way, and only the right of quill to post is changed.
  const {db,call,room,rev,member}=setup()
  call('me',{op:'post',key:uid(),room,rev:rev(),body:'请复核',plan:['iris'],mode:'sequence',parent:null,ttl:300})
  const states=()=>db.prepare('SELECT state FROM jobs').all().map(x=>x.state)
  const before=states()
  member('quill',{publish:true})
  console.log('unrelated right changed, work of another member:',before,'->',states())
  assert.deepEqual([before,states()],[['queued'],['cancelled']])
}
{ // 3. The whole identity of the sender is revoked while its note is stored and not handed over.
  const {s,call,room,rev,member}=setup()
  member('atlas',{publish:true})
  const {id}=call('atlas',{op:'notice',key:uid(),room,rev:rev(),body:'虚构留言',data:null})
  call('me',{op:'actor',key:uid(),bot:'atlas',name:'atlas',status:'revoked',previous:'active'})
  const still=s.pending('iris').messages.some(m=>m.id===id)
  console.log('revoked identity, note still handed over:',still)
  assert.equal(still,true)
}
