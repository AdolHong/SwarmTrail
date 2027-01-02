/** The grants through the real mailbox: each place where it asks or tells them, and the same with that place gone. GRANTS.md has the
list. The module itself is in grants.test.mjs, letting go once in requests*.test.mjs. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {A,B,allow,ask,changed,look,permit,request} from './requests-case.mjs'
import {DAY,service,uid} from './issued-service.mjs'

const eq=assert.deepEqual
async function lab(t,modules) {
  const s=await service(t,modules), p=await s.aside(), talk=p.conversation.id
  const list=async who=>(await ask(s,p,who,{op:'grants',before:null})).grants
  const decide=(who,id,decision,code=null,status)=>ask(s,p,who,{op:'grant_decide',id,decision,code},status)
  const want=async(x={},who=A,to=B)=>{ const id=uid(); await ask(s,p,who,{op:'grant_ask',id,object:p.ends[to].id,action:'wake.session',resources:[talk],until:null,uses:null,...x}); return id }
  const contact=async who=>(await list(who)).find(g=>g.action==='contact' && g.object===p.ends[who].id).id
  return {s,p,list,decide,want,contact,show:async(id,who=B)=>ask(s,p,who,{op:'grant',id})}
}
const cases={
  async 'a new pairing lets letters go both ways and wakes nobody'(t,m) {
    const d=await lab(t,m), all=await d.list(A)
    eq(all.map(g=>[g.action,g.status,g.asked.until,g.asked.uses]),[['contact','granted',null,null],['contact','granted',null,null]])
    for(const who of [A,B]) await d.s.say(d.p,who)
    eq((await request(d.s,d.p)).request.to.map(x=>[x.state,x.right,x.reason,x.next,x.whose]),[['refused',null,'no_right',null,'receiver']])
  },
  async 'only the code lets a wake be approved, counted with every other use of it, and a no needs none'(t,m) {
    const d=await lab(t,m), one=await d.want(), two=await d.want({uses:1}), state=async id=>(await d.show(id)).grant.status
    for(const [code,left] of [[uid(),4],[null,3]]) eq(await d.decide(B,one,'approve',code,403),{error:'wrong_code',left})
    eq(await state(one),'pending')
    // From the other side, and for a letter, the code is no question at all.
    eq((await d.decide(A,one,'approve',null,403)).error,'not_yours')
    eq((await d.decide(B,await d.want({action:'contact',uses:5}),'approve')).result,'granted')
    await d.decide(B,one,'reject',d.p.code,400)
    for(const left of [2,1,0]) eq((await allow(d.s,d.p,{code:uid()},403)).left,left)
    eq((await d.decide(B,one,'approve',d.p.code,429)).error,'code_locked')
    eq((await d.decide(B,two,'reject')).result,'rejected')
    await d.s.go(3600_001)
    eq((await d.decide(B,one,'approve',d.p.code)).result,'granted')
    eq((await d.decide(B,one,'revoke')).result,'revoked')
  },
  async 'without a grant no letter and no reply, before any limit is asked, and what was let in still arrives'(t,m) {
    const d=await lab(t,m), {s,p}=d, b=await s.line(p,B), first=await s.say(p,A,'一'), [got]=await b.notes(1)
    await s.ack(p,B,got)
    const late=await s.say(p,A,'二')
    await ask(s,p,B,{op:'limit',other:null,way:'in',action:'letter',most:0})
    const id=await d.contact(B)
    await d.decide(B,id,'revoke')
    eq(await s.say(p,A,'三',{status:403}),{error:'no_grant',next:null,whose:'receiver'})
    // The other direction has a grant of its own, and a reply needs that one.
    await d.decide(A,await d.contact(A),'revoke')
    eq((await s.say(p,B,'答',{in_reply_to:first.id,status:403})).error,'no_grant')
    await s.ack(p,B,(await b.notes(2))[1])
    eq([(await s.status(p,A,late.key))[0].to[0].state,(await d.show(id)).counts.notes,(await d.show(id)).handed.map(h=>h.right)],['acked',2,['granted','revoked']])
    eq(await s.lever({pairing:p.id,sql:"SELECT count(*) AS n FROM grant_uses WHERE action='contact'"}),[{n:2}])
  },
  async 'a limit that keeps a wake back uses nothing of the grant, and its reason stays'(t,m) {
    const d=await lab(t,m), {s,p}=d, id=await d.want({uses:5})
    await d.decide(B,id,'approve',p.code)
    const told=[]
    for(let i=0;i<4;i++) told.push((await request(s,p)).request.to[0])
    eq(told.map(x=>[x.state,x.reason,x.whose]),[['waiting',null,null],['waiting',null,null],['waiting',null,null],['refused','wake_limit','gateway']])
    assert.ok(told[3].next>s.now())
    eq([(await d.show(id)).grant.used,(await d.show(id)).counts.waiting],[3,3])
  },
  async 'the number of times and the end of a grant hold for waking, and the letter goes on'(t,m) {
    const d=await lab(t,m), {s,p}=d
    await d.decide(B,await d.want({uses:1}),'approve',p.code)
    eq([(await request(s,p)).request.to[0].state,(await request(s,p)).request.to[0].reason],['waiting','no_right'])
    const end=await d.want({until:s.now()+600_000})
    await d.decide(B,end,'approve',p.code)
    const {note,request:r}=await request(s,p,{ttl:7200}); eq(r.to[0].right,end)
    await s.ack(p,B,note)
    await s.go(600_001)
    eq((await look(s,p,note.key)).to[0].state,'stopped')
    eq((await permit(s,p,note.id)).state,'stopped')
    eq((await request(s,p)).request.to[0].reason,'no_right')
  },
  async 'allowing keeps a grant that is there, and withdrawing ends every one of that kind'(t,m) {
    const d=await lab(t,m), {s,p}=d, one=await d.want({uses:2})
    await d.decide(B,one,'approve',p.code)
    eq((await allow(s,p)).id,one)
    eq((await ask(s,p,B,{op:'rights'})).rights.map(r=>r.id),[one])
    await d.decide(B,await d.want({uses:3}),'approve',p.code)
    await request(s,p)
    eq(await allow(s,p,{op:'disallow'}),{sender:p.ends[A].id,kind:'session',stopped:1,permitted:0,live:0})
    eq([(await ask(s,p,B,{op:'rights'})).rights,(await request(s,p)).request.to[0].reason],[[],'no_right'])
  },
  async 'however it is withdrawn: before letting go nothing is let go any more, afterwards it stays let go and is counted'(t,m) {
    const none={live:0,permitted:0}
    // Each way gives the two numbers in its own answer.
    const ways={
      'the grant':async(d,id)=>(await d.decide(B,id,'revoke')).let_go,
      'a late rejection':async(d,id)=>(await d.decide(B,id,'reject')).let_go,
      'given up by the sender':async(d,id)=>(await d.decide(A,id,'withdraw')).let_go,
      'the Connector, disabled or removed':async d=>(({live,permitted})=>({live,permitted}))(await allow(d.s,d.p,{op:'disallow'})),
      'a pause by the receiver':async d=>(await ask(d.s,d.p,B,{op:'limit',other:null,way:'in',action:'wake',most:0})).let_go,
      'a pause by the sender':async d=>(await ask(d.s,d.p,A,{op:'limit',other:d.p.ends[B].id,way:'out',action:'session',most:0})).let_go,
      'the computer that receives':async d=>(await ask(d.s,d.p,A,{op:'revoke',endpoint:d.p.ends[B].id,code:d.p.code})).let_go.in,
      'the computer that sends':async d=>(await ask(d.s,d.p,B,{op:'revoke',endpoint:d.p.ends[A].id,code:d.p.code})).let_go.out}
    for(const [name,way] of Object.entries(ways)) for(const late of [false,true]) {
      const d=await lab(t,m), {s,p}=d, id=await d.want(), claim=uid()
      await d.decide(B,id,'approve',p.code)
      const {note}=await request(s,p); await s.ack(p,B,note)
      const first=late && await permit(s,p,note.id,claim)
      eq(await way(d,id),late?{live:1,permitted:1}:none,name)
      if(name==='the computer that receives') { eq((await look(s,p,note.key)).to[0].state,late?'permitted':'stopped',name); continue }
      const after=await permit(s,p,note.id)
      if(late) eq(after,first,name); else eq([after.state,after.claim],['stopped',null],name)
    }
  },
  async 'what was let go may start for thirty seconds by the clock of the gateway, and the number is asked for at any time'(t,m) {
    const d=await lab(t,m), {s,p}=d, seen=async who=>(({valid,in:i,out:o})=>[valid,i,o])(await ask(s,p,who,{op:'let_go'}))
    await allow(s,p)
    for(let i=0;i<2;i++) { const {note}=await request(s,p); await s.ack(p,B,note); await permit(s,p,note.id) }
    const two={live:2,permitted:2}, past={live:0,permitted:2}, none={live:0,permitted:0}
    eq([await seen(B),await seen(A)],[[30000,two,none],[30000,none,two]])
    await s.go(25_000); eq((await seen(B))[1],two)
    await s.go(5_000); eq((await seen(B))[1],past)
    eq((await allow(s,p,{op:'disallow'})).live,0)
    // One grant is used up and not over, another was revoked a moment ago. What that one let go counts as well.
    const go=async id=>{ await d.decide(B,id,'approve',p.code); const {note}=await request(s,p); await s.ack(p,B,note); await permit(s,p,note.id) }
    await s.go(700_000); await go(await d.want({uses:1})); await s.go(40_000)
    const late=await d.want({uses:7}); await go(late); await d.decide(B,late,'revoke')
    eq(await allow(s,p,{op:'disallow'}),{sender:p.ends[A].id,kind:'session',stopped:0,permitted:4,live:1})
    // With a clock that was set back nobody can tell, so it counts as one that may still start.
    await s.go(-3600_000); eq((await seen(B))[1].live,4)
  },
  async 'however often the other end asks, this one can still give, and each has a count of its own'(t,m) {
    const d=await lab(t,m), {s,p}=d
    for(let i=0;i<200;i++) await d.want({uses:1+i})
    eq((await ask(s,p,A,{op:'grant_ask',id:uid(),object:p.ends[B].id,action:'wake.new',resources:[p.conversation.id],until:null,uses:null},429)).error,'daily_limit')
    for(let i=0;i<200;i++) { await allow(s,p); await allow(s,p,{op:'disallow'}) }
    eq((await allow(s,p,{},429)).error,'daily_limit')
    await s.go(DAY+1); await allow(s,p)
  },
  async 'a clock set back does not keep a wake waiting beyond its letter'(t,m) {
    const d=await lab(t,m), {s,p}=d
    await allow(s,p)
    await s.go(5*DAY); await s.status(p,A,uid()); await s.go(-4*DAY)
    const {note}=await request(s,p,{ttl:3600}); await s.ack(p,B,note)
    eq((await look(s,p,note.key)).to[0].state,'waiting')
    await s.go(3601_000)
    eq((await permit(s,p,note.id)).state,'expired')
  }
}
const names=Object.keys(cases)
for(const name of names) test(name,t=>cases[name](t))

test('failure controls: each place where the mailbox asks or tells the grants is missed when it is gone',async t=>{
  const missed=[]
  for(const [n,...pairs] of [
    [0,["this.grants.open(p.id,p.endpoints.map(e=>e.id),[p.conversation.id],Date.now())",'']],
    [1,["if(wakes) await this.proven(me,code,now)",'']],
    [1,["check(wakes || code===null)",'']],
    [2,["to=to.filter(id=>may(id,'contact'))",'']],
    [2,["if(state==='acked') this.grants.take(",'if(false) this.grants.take(']],
    [3,["may:wants==='note'?[]:to.filter(id=>may(id,'wake.'+wants))","may:to"],["else this.grants.refuse(use(m.key,w.receiver,'wake'),about(w.receiver,'wake.'+wants),until,w)","else taken(w.receiver,'wake','wake.'+wants)"]],
    [4,["may:wants==='note'?[]:to.filter(id=>may(id,'wake.'+wants))","may:to"]],
    [5,["for(const r of live) this.grants.take","for(const r of live.slice(0,1)) this.grants.take"]],
    [5,["if(!this.right(m.sender,me.id,m.kind)) {","{"]],
    [8,["this.few(this.gives(me,now))","this.few(this.one('SELECT count(*) AS n FROM grant_requests WHERE object=? AND made>?',me.id,now-DAY).n)"]],
    [6,["if(r.state==='waiting') {","if(r.state==='waiting' || r.state==='stopped') {"],["if(u.status!=='waiting') return 'closed'\n    const r","const r",'grants']],
    [6,["for(const k in let_go) let_go[k]+=n[k]",'']],
    [7,["...this.grants.letGo(now,{subject:m.sender,object:me.id,action:'wake.'+m.kind})","...this.grants.letGo(now,{request:last[0]?.id??''})"]],
    [7,["sum(ended>?)","sum(ended>0*?)",'grants']],
    [9,["if(this.grants.now()>now) for","if(false) for"]]]) {
    try { await cases[names[n]](t,changed(...pairs)); missed.push(pairs[0][0]) } catch(e) { if(e.code!=='ERR_ASSERTION') throw e }
  }
  eq(missed,[])
})
