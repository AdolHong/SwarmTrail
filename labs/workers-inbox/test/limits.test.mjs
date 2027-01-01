/** How much one end may send another, and when a letter may wake an assistant. Every scene runs twice: on SQLite in memory and in real
    workerd on stored data. Then each rule is broken, and the scene that is there for it has to notice. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {LIMITS,WINDOW as DAY} from '../src/limits.mjs'
import {DESK,SOURCE,broken,run} from './limits-host.mjs'

const MINUTE=60_000, eq=assert.deepEqual
const yes=x=>{ assert.equal(x.ok,true,JSON.stringify(x)); return x }
const no=(x,reason,next=null)=>{ eq([x.ok,x.reason,x.next],[false,reason,next]); return x }
const woke=x=>yes(x).wakes.map(w=>w.ok?'yes':w.reason).join()
const many=async(n,f)=>{ for(let i=0;i<n;i++) await f(i) }

const SCENES={
  async 'letters: 31, 32 and not 33, and nobody else is touched'(d) {
    await many(31,()=>d.send('a','b').then(yes))
    const first=d.now()
    yes(await d.send('a','b',{key:'last'}))
    no(await d.send('a','b'),'letter_limit',first+DAY)
    eq(await d.count('notes'),32)
    yes(await d.send('b','a')); yes(await d.send('a','c')); yes(await d.send('c','b'))
    // An answer has a count of its own.
    yes(await d.send('b','a',{reply:'last',key:'r'})); yes(await d.send('a','b',{reply:'r'}))
    // To several at once: all of it or nothing, and it says who is full.
    eq(no(await d.send('a',['c','b']),'letter_limit',first+DAY).receivers,['b'])
    eq((await d.sql("SELECT count(*) AS n FROM counted WHERE sender='a' AND receiver='c'"))[0].n,1)
  },
  async '24 hours: each place comes back at its own moment, not a millisecond before'(d) {
    const first=d.now()
    await many(32,async()=>{ yes(await d.send('a','b')); d.go(1000) })
    d.go(first+DAY-1-d.now())
    no(await d.send('a','b'),'letter_limit',first+DAY)
    d.go(1)
    yes(await d.send('a','b'))
    no(await d.send('a','b'),'letter_limit',first+1000+DAY)
    await d.restart()
    d.go(999); no(await d.send('a','b'),'letter_limit',first+1000+DAY)
    d.go(1); yes(await d.send('a','b'))
  },
  async 'replies: eight in one exchange from both sides, and never again'(d) {
    yes(await d.send('a',['b','c'],{key:'q'}))
    let last='q'
    await many(8,async i=>{ yes(await d.send(i%2?'a':'b',i%2?'b':'a',{reply:last,key:'r'+i})); last='r'+i })
    no(await d.send('b','a',{reply:last}),'reply_limit')
    no(await d.send('a','b',{reply:'r0'}),'reply_limit')
    // The same letter to somebody else is another exchange.
    yes(await d.send('c','a',{reply:'q'}))
    await d.restart()
    d.go(200*DAY)
    no(await d.send('b','a',{reply:last}),'reply_limit')
    // The question is forgotten, its answers are not yet.
    await d.sql("UPDATE notes SET stored=stored+1 WHERE op<>'q'")
    await d.drop(d.now()-200*DAY+1)
    eq(await d.count("notes WHERE op='q'"),0)
    no(await d.send('b','a',{reply:last}),'reply_limit')
    yes(await d.send('a','b',{key:'new'})); yes(await d.send('b','a',{reply:'new'}))
    await d.drop(d.now()+1)
    eq([await d.count('counted'),await d.count('exchanges'),await d.count('wakes')],[0,0,0])
  },
  async 'receivers: four, and five get nothing at all'(d) {
    yes(await d.send('a',['b','c','d','e']))
    no(await d.send('a',['b','c','d','e','f']),'recipient_limit')
    eq(await d.count('counted'),4)
  },
  async 'passing on: two hands, each time one less, and an answer goes no further than its question'(d) {
    no(await d.send('a','b',{hands:3}),'hands_limit')
    yes(await d.send('a','b',{hands:2,key:'q'}))
    no(await d.send('b','c',{forward:'q',hands:2}),'hands_limit')
    yes(await d.send('b','c',{forward:'q',hands:1,key:'f'}))
    no(await d.send('c','d',{forward:'f',hands:1}),'hands_limit')
    yes(await d.send('c','d',{forward:'f',hands:0,key:'g'}))
    no(await d.send('d','e',{forward:'g',hands:0}),'hands_limit')
    no(await d.send('d','c',{reply:'g',hands:1}),'hands_limit')
    yes(await d.send('d','c',{reply:'g'}))
    no(await d.send('e','d',{forward:'g'}),'letter_unavailable')
  },
  async 'passing on: one copy reaches four, in however many parts, and the copy of another counts for itself'(d) {
    yes(await d.send('a',['b','z'],{hands:2,key:'q'}))
    yes(await d.send('b',['c','d','e'],{forward:'q'}))
    eq(no(await d.send('b',['f','g'],{forward:'q'}),'passes_limit').left,1)
    yes(await d.send('b','f',{forward:'q'}))
    await d.restart(); d.go(40*DAY)
    no(await d.send('b','g',{forward:'q'}),'passes_limit')
    yes(await d.send('z',['c','d','e','f'],{forward:'q'}))
  },
  async 'waking: three in ten minutes, twelve in 24 hours, and the letter arrives all the same'(d) {
    await d.allow(['a','b'],['a','c'],['b','a'])
    const ask=(x={})=>d.send('a','b',{wants:'session',...x}), first=d.now()
    await many(3,async i=>eq(woke(await ask({wants:i%2?'new':'session'})),'yes'))
    const fourth=yes(await ask({key:'late'}))
    eq(fourth.wakes,[{receiver:'b',ok:false,reason:'wake_limit',next:first+10*MINUTE,whose:'gateway'}])
    eq(await d.sql("SELECT state FROM requests WHERE seq=4"),[{state:'refused'}])
    d.go(10*MINUTE-1); eq(woke(await ask()),'wake_limit')
    eq(woke(await d.send('a','c',{wants:'session'})),'yes'); eq(woke(await d.send('b','a',{wants:'session'})),'yes')
    d.go(1)
    await many(9,async i=>{ if(i && i%3===0) d.go(10*MINUTE); eq(woke(await ask()),'yes') })
    // Both are full: the later of the two times.
    eq(yes(await ask()).wakes[0].next,first+DAY)
    d.go(10*MINUTE)
    eq(yes(await ask()).wakes[0].next,first+DAY)
    await d.restart()
    d.go(first+DAY-d.now()-1); eq(woke(await ask()),'wake_limit')
    d.go(1); eq(woke(await ask()),'yes')
    // What was refused stays so, however often it is asked for.
    eq([(await ask({key:'late'})).again,await d.sql("SELECT state FROM requests WHERE seq=4")],[true,[{state:'refused'}]])
  },
  async 'waking and letters: neither uses up the other'(d) {
    await d.allow(['a','b'])
    await many(20,async()=>{ yes(await d.send('a','b',{wants:'session'})) })
    eq(await d.count('wakes'),3)
    await many(12,()=>d.send('a','b').then(yes))
    no(await d.send('a','b',{wants:'session'}),'letter_limit',d.now()+DAY)
    eq(await d.count('wakes'),3)
    d.go(10*MINUTE)
    // An answer may still ask, with no place left for a new letter.
    yes(await d.send('b','a',{key:'q'}))
    eq(woke(await d.send('a','b',{reply:'q',wants:'session'})),'yes')
    eq(woke(await d.send('b','a',{wants:'session'})),'no_right')
    eq(await d.count('wakes'),4)
  },
  async 'two programs that answer each other stop, through restarts, new exchanges and days, and people go on'(d) {
    await d.allow(['a','b'],['b','a'])
    let who='a', last='p', woken=0
    const other=x=>x==='a'?'b':'a'
    let said=yes(await d.send('a','b',{key:'p',wants:'session'}))
    for(let i=0;said.wakes[0].ok;i++) {
      assert.ok(++woken<20,'it goes on')
      who=other(who); d.go(3*60*MINUTE); await d.restart()
      // Every other time it opens a new letter in place of an answer.
      said=yes(await d.send(who,other(who),{key:'m'+i,auto:last,reply:i%2?null:last,wants:i%2?'new':'session'}))
      last='m'+i
    }
    eq([woken,said.wakes[0].reason,said.wakes[0].next],[LIMITS.chain,'auto_limit',null])
    who=other(who); d.go(40*DAY); await d.restart()
    eq(woke(await d.send(who,other(who),{auto:last,wants:'session'})),'auto_limit')
    // Naming an older letter as the cause of an answer does not make it younger.
    eq(woke(await d.send(who,other(who),{auto:who==='b'?'p':'m0',reply:last,wants:'session'})),'auto_limit')
    // A person writes, answers, and may wake again.
    yes(await d.send(who,other(who),{reply:last}))
    eq(woke(await d.send(who,other(who),{reply:last,wants:'session',key:'person'})),'yes')
    eq(woke(await d.send(other(who),who,{reply:'person',auto:'person',wants:'session'})),'yes')
  },
  async 'three programs in a circle stop as well'(d) {
    await d.allow(['a','b'],['b','c'],['c','a'])
    const ring=['a','b','c']
    let said=yes(await d.send('a','b',{key:'c0',wants:'new'})), i=0
    while(said.wakes[0].ok) {
      assert.ok(++i<20,'it goes on'); d.go(60*MINUTE)
      said=yes(await d.send(ring[i%3],ring[(i+1)%3],{key:'c'+i,auto:'c'+(i-1),wants:'new'}))
    }
    eq([i,said.wakes[0].reason],[LIMITS.chain,'auto_limit'])
  },
  async 'a cause that the gateway cannot see wakes nobody, and the letter arrives'(d) {
    await d.allow(['a','b'],['b','a'])
    yes(await d.send('c','a',{key:'x'}))
    for(const auto of ['nowhere','x']) eq(woke(await d.send('b','a',{auto,wants:'session'})),'auto_limit')
    eq(await d.count('wakes'),0)
  },
  async 'automatic letters take half, and the other half stays for people'(d) {
    yes(await d.send('b','a',{key:'q'}))
    await many(4,()=>d.send('a','b',{auto:'q',reply:'q'}).then(yes))
    no(await d.send('a','b',{auto:'q',reply:'q'}),'auto_reply_limit')
    await many(4,()=>d.send('a','b',{reply:'q'}).then(yes))
    no(await d.send('a','b',{reply:'q'}),'reply_limit')
    await many(16,()=>d.send('a','b',{auto:'q'}).then(yes))
    no(await d.send('a','b',{auto:'q'}),'auto_letter_limit',d.now()+DAY)
    await many(16,()=>d.send('a','b').then(yes))
    no(await d.send('a','b'),'letter_limit',d.now()+DAY)
  },
  async 'an end tightens one person, one direction or one kind, and nobody else notices'(d) {
    await d.allow(['a','b'],['c','b'],['b','a'])
    const first=d.now()
    yes(await d.rule('b',{other:'a',way:'in',action:'letter',most:2}))
    yes(await d.send('a','b')); d.go(MINUTE); yes(await d.send('a','b',{key:'q'}))
    eq(no(await d.send('a','b'),'letter_limit',first+DAY).whose,'receiver')
    // In a letter to several only this one is left out.
    const some=yes(await d.send('a',['b','c']))
    eq([some.to,some.left],[['c'],[{receiver:'b',reason:'letter_limit',next:first+DAY,whose:'receiver'}]])
    await many(3,()=>d.send('c','b').then(yes)); await many(3,()=>d.send('b','a').then(yes))
    // An answer goes, until letters are paused.
    yes(await d.send('b','a',{reply:'q',key:'r'})); yes(await d.send('a','b',{reply:'r'}))
    yes(await d.rule('b',{other:'a',way:'in',action:'letter',most:0}))
    no(await d.send('a','b',{reply:'r'}),'letter_paused')
    // With more letters there than the new limit, the oldest alone does not make room.
    yes(await d.rule('c',{way:'in',action:'letter',most:5}))
    const t=[]
    await many(5,async()=>{ t.push(d.now()); yes(await d.send('b','c')); d.go(MINUTE) })
    yes(await d.rule('c',{way:'in',action:'letter',most:2}))
    no(await d.send('b','c'),'letter_limit',t[3]+DAY)
    // What one end says for itself is nobody else's.
    yes(await d.rule('a',{way:'out',action:'wake',most:0}))
    eq(woke(await d.send('c','b',{wants:'session'})),'yes'); eq(woke(await d.send('b','a',{wants:'session'})),'yes')
    // One kind.
    yes(await d.rule('b',{other:'c',way:'in',action:'new',most:0}))
    eq(woke(await d.send('c','b',{wants:'new'})),'wake_paused'); eq(woke(await d.send('c','b',{wants:'session'})),'yes')
    for(const most of [32,-1,1.5]) no(await d.rule('b',{other:'a',way:'in',action:'letter',most}),'bad_rule')
    no(await d.rule('b',{other:'a',way:'in',action:'wake',most:13}),'bad_rule'); no(await d.rule('b',{other:'b',way:'in',action:'wake',most:1}),'bad_rule')
  },
  async 'only waking paused: what waits stops, letters go, nothing is made up for later, and every change is on record'(d) {
    await d.allow(['a','b'],['c','b'])
    eq(woke(await d.send('a','b',{wants:'session'})),'yes'); eq(woke(await d.send('c','b',{wants:'session'})),'yes')
    const at=d.now()
    yes(await d.rule('b',{other:'a',way:'in',action:'wake',most:0}))
    eq((await d.sql('SELECT state FROM requests ORDER BY seq')).map(x=>x.state),['stopped','waiting'])
    eq(woke(await d.send('a','b',{wants:'session',key:'late'})),'wake_paused'); yes(await d.send('a','b'))
    await d.restart(); d.go(3*DAY)
    eq(woke(await d.send('a','b',{wants:'new'})),'wake_paused')
    // The wider rule goes, the narrower one still holds.
    yes(await d.rule('b',{way:'in',action:'wake',most:1})); yes(await d.rule('b',{way:'in',action:'wake',most:null}))
    eq(woke(await d.send('a','b',{wants:'new'})),'wake_paused')
    yes(await d.rule('b',{other:'a',way:'in',action:'wake',most:null}))
    eq((await d.sql('SELECT state FROM requests ORDER BY seq')).map(x=>x.state),['stopped','waiting','refused','refused','refused'])
    yes(await d.send('a','b',{wants:'session',key:'late'}))
    eq((await d.sql('SELECT state FROM requests WHERE seq=3'))[0].state,'refused')
    eq(woke(await d.send('a','b',{wants:'session'})),'yes')
    // The same again is no change.
    yes(await d.rule('b',{other:'a',way:'in',action:'wake',most:null}))
    eq((await d.history('b')).map(r=>[r.by,r.other,r.way,r.action,r.before,r.most,r.since]),[['b','a','in','wake',null,0,at],['b',null,'in','wake',null,1,d.now()],
      ['b',null,'in','wake',1,null,d.now()],['b','a','in','wake',0,null,d.now()]])
    eq(await d.history('a'),[])
  },
  async 'closing is always possible, only opening is counted'(d) {
    const rule=most=>d.rule('b',{way:'in',action:'wake',most})
    await many(LIMITS.loosened,async()=>{ yes(await rule(0)); yes(await rule(null)) })
    yes(await rule(3)); yes(await rule(0))
    no(await rule(null),'rule_limit',d.now()+DAY)
    d.go(DAY); yes(await rule(null))
  },
  async 'the same number again is looked up, also when no place is left'(d) {
    await d.allow(['a','b'])
    const m={key:'one',wants:'session'}
    yes(await d.send('a','b',m))
    await many(40,async()=>eq([(await d.send('a','b',m)).again,woke(await d.send('a','b',m))],[true,'yes']))
    eq([await d.count('counted'),await d.count('wakes')],[1,1])
    await many(31,()=>d.send('a','b').then(yes))
    eq((await d.send('a','b',m)).again,true)
    no(await d.send('a','b',{...m,body:'另一封'}),'key_conflict')
    no(await d.send('a','b'),'letter_limit',d.now()+DAY)
  },
  async 'a clock set back gives no place back early and locks nobody out for longer than a day'(d) {
    await d.allow(['a','b'])
    await many(32,i=>d.send('a','b',{wants:i<3?'session':'note'}).then(yes))
    d.go(-30*DAY)
    const back=d.now()
    no(await d.send('a','b',{}),'letter_limit',back+DAY)
    d.go(DAY-1); no(await d.send('a','b'),'letter_limit',back+DAY)
    d.go(1); eq(woke(await d.send('a','b',{wants:'session'})),'yes')
    // Ahead by mistake and back again: what was sent before still counts.
    await many(31,()=>d.send('a','b').then(yes))
    d.go(DAY/2); d.go(2*DAY); yes(await d.send('a','c')); d.go(-2*DAY)
    no(await d.send('a','b'),'letter_limit',back+2*DAY)
  },
  async 'a stop between the letter and its count leaves neither'(d) {
    await d.allow(['a','b'])
    await assert.rejects(d.send('a','b',{key:'x',wants:'session',fail:true}),/stopped here/)
    await d.restart()
    eq([await d.count('notes'),await d.count('counted'),await d.count('requests'),await d.count('wakes')],[0,0,0,0])
    eq(woke(await d.send('a','b',{key:'x',wants:'session'})),'yes')
  },
  async 'at the same moment, as many get in as there are places'(d) {
    await d.allow(['a','b'])
    await many(28,()=>d.send('a','b').then(yes))
    const all=await Promise.all([...Array(20)].map(()=>d.send('a','b',{wants:'session'})))
    eq([all.filter(x=>x.ok).length,all.filter(x=>x.ok && x.wakes[0].ok).length],[4,3])
    eq(await d.count("counted WHERE sender='a'"),32)
    const same=await Promise.all([...Array(20)].map(()=>d.send('b','a',{key:'same'})))
    eq([same.filter(x=>x.ok).length,same.filter(x=>x.again).length,await d.count("counted WHERE sender='b'")],[20,19,1])
    const replies=await Promise.all([...Array(20)].map(()=>d.send('a','b',{reply:'same'})))
    eq(replies.filter(x=>x.ok).length,8)
  },
  async 'control: an ordinary week of two people and their assistants is never refused'(d) {
    await d.allow(['a','b'],['b','a'])
    for(let day=0;day<7;day++) {
      for(let i=0;i<6;i++) {
        const q='w'+day+'-'+i, [x,y]=i%2?['a','b']:['b','a']
        eq(woke(await d.send(x,y,{key:q,wants:i%3?'session':'new'})),'yes'); d.go(5*MINUTE)
        yes(await d.send(y,x,{key:q+'a',reply:q,auto:q})); d.go(20*MINUTE)
        yes(await d.send(x,y,{key:q+'b',reply:q+'a'})); yes(await d.send(y,x,{reply:q+'b'})); d.go(50*MINUTE)
      }
      d.go(DAY-d.now()%DAY)
    }
  },
}

for(const [name,scene] of Object.entries(SCENES)) for(const real of [false,true]) test((real?'workerd: ':'')+name,async t=>scene(await run(t,{real})))

test('the numbers are those of the rules for more than two',()=>{
  const {targets,onward,replies,quota}=JSON.parse(readFileSync(new URL('../../m3_rules/visibility/cases.json',import.meta.url))).limits
  eq([LIMITS.recipients,LIMITS.passes,LIMITS.hands,LIMITS.replies,LIMITS.letters],[targets,targets,onward,replies,quota])
})

// [scene, text in limits.mjs, what stands there instead]
const WRONG=[
  ['letters: 31','if(live.length<most) return null','if(live.length<=most) return null'],
  ['letters: 31','if(live.length<most) return null','if(live.length<most-1) return null'],
  ['letters: 31','WHERE sender=? AND receiver=? AND reply=0 AND at>? ORDER','WHERE sender=? AND ?<>0 AND reply=0 AND at>? ORDER'],
  ['automatic letters','WHERE sender=? AND receiver=? AND reply=0','WHERE sender=? AND receiver=? AND reply>=0'],
  ['24 hours','DAY=24*60*MINUTE','DAY=24*60*MINUTE+1'],
  ['24 hours','DAY=24*60*MINUTE','DAY=24*60*MINUTE-1'],
  ['waking: three','at>now-within','at>=now-within'],
  ['waking: three','at>now-within','at>now-within+1'],
  ['replies: eight','if(x.replies>=LIMITS.replies)','if(x.replies>LIMITS.replies)'],
  ['replies: eight','if(x.replies>=LIMITS.replies)','if(x.replies>=LIMITS.replies && source.at>now-DAY)'],
  ['replies: eight',"AND NOT EXISTS\n    (SELECT 1 FROM counted WHERE counted.root=exchanges.root AND counted.guest=exchanges.guest)",''],
  ['receivers: four','to.length>LIMITS.recipients','to.length>LIMITS.recipients+1'],
  ['passing on: two hands','source.hands-1:','source.hands:'],
  ['passing on: two hands','reply!==null?source.hands:','reply!==null?9:'],
  ['passing on: one copy','SET passed=passed+?','SET passed=0*?'],
  ['passing on: one copy','source.passed+to.length>LIMITS.passes','to.length>LIMITS.passes'],
  ['waking: three','full(ats,LIMITS.burst,LIMITS.pause,now)','null'],
  ['waking: three','full(ats,LIMITS.wakes,DAY,now)','null'],
  ['waking: three','b.next>a.next?b:a','b.next<a.next?b:a'],
  ['waking and letters','for(const w of said.wakes) if(w.ok)','for(const w of said.wakes)'],
  ['two programs','if(chain>=LIMITS.chain) return','if(false) return'],
  ['two programs','Math.max(cause.chain,source?.chain??0)+1','(reply===null?0:cause.chain)+1'],
  ['two programs','Math.max(cause.chain,source?.chain??0)+1','cause.chain+1'],
  ['two programs','let chain=0','let chain=source?.chain??0'],
  ['three programs','Math.max(cause.chain,source?.chain??0)+1','(cause.sender===to[0]?cause.chain:0)+1'],
  ['a cause that','cause?Math.min(LIMITS.chain,Math.max(cause.chain,source?.chain??0)+1):LIMITS.chain','Math.min(LIMITS.chain,Math.max(cause?.chain??0,source?.chain??0)+1)'],
  ['automatic letters','if(auto && x.auto>=LIMITS.autoReplies)','if(false)'],
  ['automatic letters',"(auto && over('auto_letter_limit',r=>sent.get(r).filter(x=>x.auto),LIMITS.autoLetters))",'null'],
  ['an end tightens',"(by=? AND way='in' AND (other=? OR other IS NULL))","(by=? AND way='in' AND (other=? OR 1))"],
  ['an end tightens',"((by=? AND way='out'","((? IS NOT NULL AND way='out'"],
  ['an end tightens','live[live.length-most]+within','live[0]+within'],
  ['an end tightens','WAKES.includes(action)?[action,\'wake\']:[action]',"WAKES.includes(action)?['session','new','wake']:[action]"],
  ['an end tightens','if(!goes.length) return','if(left.length) return'],
  ['an end tightens','most<ACTIONS[action]','most<99'],
  ['only waking paused','SELECT max(id) FROM rules','SELECT min(id) FROM rules'],
  ['only waking paused','const stop=most===0 &&','const stop=false &&'],
  ['only waking paused','if(was===most) return','if(false) return'],
  ['only waking paused','sender:way===\'in\'?other:by','sender:null'],
  ['only waking paused','most,was,now)','most,null,now)'],
  ['closing is always','if(was!==null && (most===null || most>was))','if(true)'],
  ['closing is always',"if(f) return no('rule_limit',f.next)",''],
  ['a clock set back',"db.run('UPDATE '+t+' SET at=? WHERE at>?',now,now)",';'],
  ['a clock set back',"db.run('UPDATE '+t+' SET at=? WHERE at>?',now,now)","db.run('DELETE FROM '+t+' WHERE at>?',now)"],
  ['a clock set back',"db.run('UPDATE '+t+' SET at=? WHERE at>?',now,now)","{ db.run('UPDATE '+t+' SET at=? WHERE at>?',now,now); db.run('DELETE FROM '+t+' WHERE at<=?',now-DAY) }"],
]
// The same for the steps of the gateway around it.
const ORDER=[
  ['the same number again','if(before) return before.endpoint','if(before && 0) return before.endpoint'],
  ['waking: three',"w.ok?'waiting':'refused'","'waiting'"],
]
const scene=name=>{ const all=Object.keys(SCENES).filter(x=>x.startsWith(name)); assert.equal(all.length,1,name); return SCENES[all[0]] }
// Only a wrong result counts, not a program that does not run.
const noticed=(f,what)=>assert.rejects(f,e=>{ if(e.code!=='ERR_ASSERTION' && !/UNIQUE|goes on|null \(reading 'replies'\)/.test(e.message)) throw e; return true },'not noticed: '+what)

test('failure controls: each rule broken is noticed by its own scene',async t=>{
  const missed=[]
  for(const [name,from,to,where] of [...WRONG,...ORDER.map(x=>[...x,'desk'])]) try {
    await noticed(async()=>scene(name)(await run(t,where?{desk:broken(DESK,from,to)}:{limits:broken(SOURCE,from,to)})),name+': '+from+' → '+to)
  } catch(e) { missed.push(e.message) }
  eq(missed,[])
})

test('failure controls in workerd: outside one transaction too many get in, and a stop leaves a letter without a count',async t=>{
  // Judged, then waited for something, then written: the mistake that one step without an await rules out.
  const split=broken(broken(broken(DESK,'store(m,now,fail) {\n    return this.db.whole(()=>{','async store(m,now,fail) {\n    {'),
    "if(!said.ok) return said\n","if(!said.ok) return said\n      await new Promise(r=>setTimeout(r,5))\n"),'return said\n    })\n  }\n  rule','return said\n    }\n  }\n  rule')
  await noticed(async()=>scene('at the same moment')(await run(t,{real:true,desk:split})),'two steps')
  await noticed(async()=>scene('a stop between')(await run(t,{real:true,desk:split})),'no transaction')
})
