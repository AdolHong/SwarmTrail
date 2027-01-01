/** Does the existing gateway store let a member notice something it may not see? Read-only look at ../../workers-inbox.
 * Every probe builds two worlds that differ only in the hidden part, fixes the clock, replaces random ids by their order
 * of appearance and compares every byte the observer got. Run: node probe_existing.mjs
 * Exits 1 if a verdict differs from the one recorded here, so a repaired leak is noticed too. */
import {createHash,randomBytes} from 'node:crypto'
import {DatabaseSync} from 'node:sqlite'
import {Studio} from '../../workers-inbox/src/studio-store.mjs'

const uid=()=>randomBytes(16).toString('hex')
const names=['ann','ben','cat','dan']
function world() {
  const db=new DatabaseSync(':memory:')
  const sql={exec:(q,...a)=>q.includes('CREATE TABLE')?db.exec(q):db.prepare(q).all(...a)}
  const s=new Studio(sql,uid(),10000000,names.map(id=>({id,name:id,device:'sandbox',caps:['research','review','advice','editor','listen']})))
  const revs=new Map(), now=1000
  const call=(who,m)=>{
    try { return s.handle(who,m,createHash('sha256').update(JSON.stringify(m)).digest('base64url'),now,[]) }
    catch(e) { return {error:e.message,status:e.status} }
  }
  const must=(who,m)=>{ const x=call(who,m); if(x.error) throw Error(m.op+' '+x.error); if(x.rev) revs.set(x.room,x.rev); return x }
  const at=room=>({room,rev:revs.get(room)})
  return {
    call,at,
    room:(kind,...ids)=>must('me',{op:'new',key:uid(),title:'虚构',kind,members:ids.map(id=>({id,role:'advice',wake:true}))}).room,
    member:(room,bot,more={})=>must('me',{op:'member',key:uid(),...at(room),bot,role:'advice',wake:true,publish:true,...more}),
    remove:(room,bot)=>must('me',{op:'member',key:uid(),...at(room),bot,role:null,wake:false}),
    say:(room,plan=[],ttl=300)=>must('me',{op:'post',key:uid(),...at(room),body:'虚构',plan,mode:'sequence',ttl,parent:null}).id,
    pin:(room,id)=>must('me',{op:'pin',key:uid(),...at(room),id}),
    note:(who,room,more={})=>call(who,{op:'notice',key:uid(),...at(room),body:'虚构',data:null,...more}),
    ack:(who,...ids)=>must(who,{op:'ack',ids}),
    view:(who,room)=>call(who,{op:'view',room,before:null}),
    pending:who=>s.pending(who),
    receipt:(who,key)=>call(who,{op:'receipt',key}),
    answer:(who,root)=>{
      const job=s.pending(who).jobs.find(j=>j.root===root), base={job:job.id,attempt:uid()}
      must(who,{op:'claim',...base}); must(who,{op:'start',...base})
      return must(who,{op:'finish',...base,outcome:'done',result:{body:'虚构',data:{type:'advice'}}}).id
    }
  }
}
// The same bytes except for random ids, which become #1, #2 … in order of appearance.
function plain(x) {
  const seen=new Map()
  return JSON.stringify(x).replace(/[a-f0-9]{32}/g,id=>seen.get(id)??seen.set(id,'#'+(seen.size+1)).get(id))
}
function paths(a,b,at='') {
  if(JSON.stringify(a)===JSON.stringify(b)) return []
  if(a===null||b===null||typeof a!=='object'||typeof b!=='object') return [at]
  return [...new Set([...Object.keys(a),...Object.keys(b)])].flatMap(k=>paths(a[k],b[k],at+'/'+k))
}
const probes=[
  ['P1','别的会话里的私聊，改变本会话留言的 seq',['seq'],hide=>{
    const x=world(), g=x.room('group','ann','ben'), d=x.room('dm','cat')
    if(hide) x.say(d)
    const m=x.say(g); const pushed=x.pending('ann'); x.ack('ann',m)
    return {pushed,view:x.view('ann',g)}
  }],
  ['P2','加入之前有多少条历史，写在自己的 since 里',['since','seq'],hide=>{
    const x=world(), g=x.room('group','ann')
    if(hide) x.say(g)
    x.member(g,'ben')
    const m=x.say(g); x.ack('ben',m)
    return x.view('ben',g)
  }],
  ['P3','所有者私下采纳一条结论，成员看到 rev 变大',['rev'],hide=>{
    const x=world(), g=x.room('group','ann','ben'), q=x.say(g,['ann'])
    x.ack('ann',q); const a=x.answer('ann',q); x.ack('ben',q,a)
    if(hide) x.pin(g,a)
    return x.view('ben',g)
  }],
  ['P4','全窗口共用 8 次委托，别人那一对用完后我收到 delegation_limit',['error'],hide=>{
    const x=world(), secret=()=>randomBytes(32).toString('base64url')
    const pair=(from,to)=>{
      const g=x.room('group',from,to)
      x.member(g,to,{role:'review'}); x.member(g,from,{delegate:true})
      if(x.call(to,{op:'reviews',epoch:uid(),bytes:8192}).error) throw Error('reviews')
      return ()=>x.call(from,{op:'delegate',key:uid(),...x.at(g),to,body:'虚构',ttl:300,sent:1000,lock:secret()})
    }
    const other=pair('ben','cat'), mine=pair('ann','dan')
    for(let i=0;i<(hide?8:7);i++) if(other().error) throw Error('delegate')
    return {error:mine().error??null}
  }],
  ['P5','全窗口共用 1000 条上限，别人写满后我收到 window_full',['error'],hide=>{
    const x=world(), d=x.room('dm','cat'), g=x.room('group','ann','ben')
    x.member(g,'ann')
    for(let i=0;i<(hide?1000:999);i++) x.say(d)
    const r=x.note('ann',g)
    return {error:r.error??null}
  }],
  ['P6','引用一条存在但没签收的留言，与引用不存在的编号，答复相同',[],hide=>{
    const x=world(), g=x.room('group','ann','ben')
    x.member(g,'ann')
    const m=x.say(g)
    return x.note('ann',g,{parent:hide?m:uid()})
  }],
  ['P7','打开一个存在但不在其中的会话，与不存在的会话，答复相同',[],hide=>{
    const x=world(), d=x.room('dm','cat')
    return x.view('ann',hide?d:uid())
  }],
  ['P8','暂停期间的留言没有投给我，恢复后序号和次数仍能看出',['seq'],hide=>{
    const x=world(), g=x.room('group','ann','ben')
    const actor=(status,previous)=>x.call('me',{op:'actor',key:uid(),bot:'ann',name:'ann',status,previous})
    actor('paused','active')
    const room=()=>x.view('me',g).rooms[0].rev
    const say=()=>x.call('me',{op:'post',key:uid(),room:g,rev:room(),body:'虚构',plan:[],mode:'sequence',ttl:300,parent:null}).id
    if(hide) say()
    actor('active','paused')
    const m=say(); x.ack('ann',m)
    return x.view('ann',g)
  }],
  ['P9','按别人的原号查回执，与查不存在的编号，答复相同',[],hide=>{
    const x=world(), g=x.room('group','ann','ben'), key=uid()
    x.member(g,'ben')
    x.note('ben',g,{key})
    return x.receipt('ann',hide?key:uid())
  }],
  ['P10','别的成员的答复我没签收，任务状态仍显示已完成',['state','finished'],hide=>{
    const x=world(), g=x.room('group','ann','ben'), q=x.say(g,['ann'])
    x.ack('ann',q); x.ack('ben',q)
    if(hide) x.answer('ann',q)
    return x.view('ben',g)
  }],
]
let bad=0
for(const [id,title,expected,run] of probes) {
  const [with_,without]=[true,false].map(h=>JSON.parse(plain(run(h))))
  const found=[...new Set(paths(with_,without).map(p=>p.split('/').at(-1)))].sort()
  const same=found.length===0, ok=expected.length?expected.every(f=>found.includes(f)):same
  if(!ok) bad++
  console.log(`${ok?'':'! '}${id} ${same?'相同':'泄露'} ${title}${same?'':'｜不同的字段：'+found.join('、')}`)
}
process.exitCode=bad?1:0
