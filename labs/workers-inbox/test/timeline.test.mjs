/** What the owner can reconstruct about one note: whose clock, which device, and what was never recorded. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const names=['atlas','iris','quill']
function lab(t) {
  const db=new DatabaseSync(':memory:')
  t.after(()=>db.close())
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const people=names.map(id=>({id,name:id,device:'dev-'+id,caps:['research','listen']})), space=uid()
  const x={now:1000,db}
  x.open=()=>{x.s=new Studio(sql,space,10_000_000,people)}
  x.open()
  x.call=(who,m)=>x.s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),x.now,[])
  const me=x.me=m=>x.call('me',m)
  x.room=me({op:'new',key:uid(),title:'群留言',kind:'group',members:names.map(id=>({id,role:'research',wake:false}))})
  x.member=(bot,publish,role='research')=>{x.room=me({op:'member',key:uid(),...x.room,bot,role,wake:false,publish})}
  x.actor=(status,previous,bot='atlas')=>{me({op:'actor',key:uid(),bot,name:bot,status,previous});x.room.rev++}
  x.note=(extra={sent:900})=>x.call('atlas',{op:'notice',key:uid(),...x.room,body:'虚构留言',data:null,...extra}).id
  x.push=(who,id)=>x.s.pushed(who,[id],x.now)
  x.ack=(who,id)=>x.call(who,{op:'ack',ids:[id]})
  x.view=(who='me')=>x.call(who,{op:'view',room:x.room.room,before:null})
  x.line=id=>x.view().messages.find(m=>m.id===id).timeline
  // Compact form: time kind who detail
  x.brief=id=>x.line(id).map(e=>[e.at,e.kind,e.who,e.on??e.to??e.reason??(e.after?`${e.after.right}+${e.after.ms}`:'')].join(' ').trim())
  x.now=500;x.member('atlas',true);x.now=1000
  return x
}

test('stored, revoked, then delivered: the delay after the revocation is explicit',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.now=5000;x.member('atlas',false)
  x.now=184000;x.push('iris',id)
  x.now=185000;x.ack('iris',id)
  assert.deepEqual(x.brief(id),['900 sent atlas','2000 stored atlas','5000 publish atlas false',
    '184000 push iris','185000 ack iris publish+180000'])
  const line=x.line(id)
  assert.deepEqual(line.map(e=>e.clock),['device','gateway','gateway','gateway','gateway'])
  assert.deepEqual(line.map(e=>e.device),['dev-atlas','dev-atlas','dev-atlas','dev-iris','dev-iris'])
  assert.equal(line[2].by,'me')
})

test('delivered, then revoked: nothing claims a late delivery',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.now=3000;x.push('iris',id);x.ack('iris',id)
  x.now=5000;x.member('atlas',false)
  assert.deepEqual(x.brief(id).slice(1),['2000 stored atlas','3000 push iris','3000 ack iris','5000 publish atlas false'])
})

test('revoked and restored twice: each change stays, and only a right missing at delivery is counted',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  for(const [at,on] of [[3000,false],[4000,true],[5000,false],[6000,true]]){x.now=at;x.member('atlas',on)}
  x.now=7000;x.ack('iris',id)
  x.now=8000;x.member('atlas',null,null)
  x.now=9000;x.ack('quill',id)
  assert.deepEqual(x.brief(id).slice(2),['3000 publish atlas false','4000 publish atlas true','5000 publish atlas false',
    '6000 publish atlas true','7000 ack iris','8000 publish atlas false','9000 ack quill publish+1000',
    'push iris','push quill'])
})

test('very many rights changes are cut with an explicit count, without losing the delivery',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  for(let i=0;i<50;i++){x.now+=1000;x.member('atlas',i%2===1)}
  x.member('atlas',false);x.now+=1000;x.ack('iris',id)
  const line=x.line(id)
  assert.equal(line.filter(e=>e.kind==='publish').length,40)
  assert.deepEqual(line.find(e=>e.kind==='ack').after,{right:'publish',ms:1000})
  assert.equal(line.at(-1).count,11)
})

test('a paused sender is told apart from a withdrawn right, and the earlier loss counts',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.now=3000;x.actor('paused','active')
  x.now=4000;x.actor('active','paused')
  x.now=5000;x.actor('revoked','active')
  x.now=6000;x.ack('iris',id)
  assert.deepEqual(x.brief(id).slice(2,-1),['3000 status atlas paused','4000 status atlas active',
    '5000 status atlas revoked','5000 publish atlas false','6000 ack iris status+1000'])
})

test('two recipients: one receives, one is stopped with its own reason; repeated attempts keep first and last',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.now=3000;for(const who of ['iris','quill']) x.push(who,id)
  x.now=3500;x.push('quill',id)
  x.now=4000;x.push('quill',id);x.ack('iris',id)
  x.now=5000;x.member('quill',null,null)
  assert.deepEqual(x.brief(id).slice(2),['3000 push iris','3000 push quill','4000 push quill','4000 ack iris','5000 stop quill removed'])
  assert.deepEqual(x.line(id).filter(e=>e.kind==='push'&&e.who==='quill').map(e=>e.nth),[1,3])
})

test('cancelled and expired notes keep the time of the decision and of each stop',t=>{
  const x=lab(t)
  const post=ttl=>x.me({op:'post',key:uid(),...x.room,body:'虚构留言',plan:[],mode:'sequence',ttl,parent:null}).id
  x.now=2000;const a=post(300),b=post(5)
  x.now=3000;x.me({op:'cancel',key:uid(),...x.room,id:a})
  x.now=7500;x.s.expire(x.now)
  assert.deepEqual(x.brief(a),['2000 stored me','3000 cancelled me',...names.map(n=>'3000 stop '+n+' cancelled'),'sent me'])
  assert.deepEqual(x.brief(b),['2000 stored me','7500 expired gateway',...names.map(n=>'7500 stop '+n+' expired'),'sent me'])
})

test('events in the same instant keep the order in which they happened, also after a restart',t=>{
  const x=lab(t)
  x.now=2000
  const id=x.note()
  x.push('iris',id);x.member('atlas',false);x.member('atlas',true);x.push('quill',id);x.ack('iris',id);x.member('atlas',false);x.ack('quill',id)
  const seen=x.brief(id)
  assert.deepEqual(seen.slice(2),['push iris','publish atlas false','publish atlas true','push quill','ack iris',
    'publish atlas false','ack quill publish+0'].map(s=>'2000 '+s))
  x.open()
  assert.deepEqual(x.brief(id),seen)
})

test('an upgraded database shows kept times and marks the rest as not recorded',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.push('iris',id);x.now=3000;x.ack('iris',id);x.member('atlas',false)
  x.db.exec(`DROP TABLE window_format; DROP TABLE recipients; DROP TABLE notice_origin; DROP TABLE openings;
    DROP TABLE origins; DROP TABLE refusals; DROP TABLE clearance;
    DROP TABLE events; DELETE FROM flags WHERE id='events_since'`)
  const before=Date.now()
  x.open()
  const line=x.line(id)
  assert.deepEqual(line.map(e=>[e.at,e.kind,e.who]),[[2000,'stored','atlas'],[3000,'ack','iris'],
    [null,'sent','atlas'],[null,'push','iris'],[null,'push','quill'],[null,'gap',undefined]])
  assert.ok(line.at(-1).until>=before)
  // A second start must not move the line between unrecorded and recorded.
  x.open()
  assert.deepEqual(x.line(id),line)
  x.now=line.at(-1).until+10;x.ack('quill',id)
  assert.equal(x.brief(id)[2],x.now+' ack quill')
})

test('only the owner sees rights changes, attempts and other recipients',t=>{
  const x=lab(t)
  x.now=2000;const id=x.note()
  x.ack('iris',id)
  x.member('atlas',false);x.actor('paused','active','quill')
  const seen=x.view('iris')
  assert.equal(seen.messages[0].id,id)
  assert.doesNotMatch(JSON.stringify(seen),/timeline|"publish":true|paused|receipt|\b900\b/)
  assert.deepEqual(Object.keys(seen.rooms[0].members.atlas),['role'])
  assert.throws(()=>x.call('iris',{op:'receipt',key:uid(),bot:'atlas'}),/owner_only/)
})

test('a device clock is optional, checked, and never ordered against the gateway clock',t=>{
  const x=lab(t)
  x.now=2000
  assert.deepEqual(x.brief(x.note({sent:999_999})),['999999 sent atlas','2000 stored atlas'])
  assert.deepEqual(x.brief(x.note({})),['2000 stored atlas','sent atlas'])
  for(const sent of [-1,'x',null,1.5]) assert.throws(()=>x.note({sent}),/invalid_request/)
})
