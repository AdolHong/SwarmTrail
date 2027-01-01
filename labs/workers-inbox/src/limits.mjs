// How much one end may send another, and when a letter may wake an assistant. LIMITS.md has the rules and where the gateway calls this.
// Nothing here reads a request or an answer of the protocol, and no clock: whoever calls says who asks, for what, and when.
//
// `db` is the mailbox itself, or anything with the same all(), one() and run(). Everything is synchronous. judge(), then the letter,
// then enter() belong in ONE transaction without an await in between, or two at the same moment both find the last place free.

const MINUTE=60_000, DAY=24*60*MINUTE
export const LIMITS=Object.freeze({
  recipients:4,                   // of one letter
  hands:2,                        // how often a letter may be passed on, each time at least one less
  passes:4,                       // how many get one copy in hand passed on, ever
  replies:8, autoReplies:4,       // in one exchange, ever. Automatic ones leave the rest to people.
  letters:32, autoLetters:16,     // from one to one other in 24 hours. Replies have their own count above.
  wakes:12,                       // from one to one other in 24 hours
  burst:3, pause:10*MINUTE,       // and so many of them within ten minutes
  chain:4,                        // the letter that is so many automatic steps away from a person wakes nobody
  loosened:100})                  // times one end may loosen its own rules in 24 hours. Tightening always works.
export const WINDOW=DAY
const ACTIONS={letter:LIMITS.letters,wake:LIMITS.wakes,session:LIMITS.wakes,new:LIMITS.wakes}
const WAKES=['session','new']
const marks=list=>list.map(()=>'?').join()

/** One row for each letter and receiver, in the order of the gateway. `guest` is the one that the exchange was opened with. */
export function prepare(db) {
  for(const q of [`CREATE TABLE IF NOT EXISTS counted (seq INTEGER NOT NULL, receiver TEXT NOT NULL, sender TEXT NOT NULL, root INTEGER NOT NULL,
      guest TEXT NOT NULL, reply INTEGER NOT NULL, auto INTEGER NOT NULL, chain INTEGER NOT NULL, hands INTEGER NOT NULL,
      passed INTEGER NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(seq,receiver)) WITHOUT ROWID`,
    'CREATE INDEX IF NOT EXISTS counted_pair ON counted(sender,receiver,at) WHERE reply=0',
    'CREATE INDEX IF NOT EXISTS counted_at ON counted(at)',
    'CREATE INDEX IF NOT EXISTS counted_root ON counted(root,guest)',
    `CREATE TABLE IF NOT EXISTS exchanges (root INTEGER NOT NULL, guest TEXT NOT NULL, replies INTEGER NOT NULL, auto INTEGER NOT NULL,
      PRIMARY KEY(root,guest)) WITHOUT ROWID`,
    `CREATE TABLE IF NOT EXISTS wakes (seq INTEGER NOT NULL, receiver TEXT NOT NULL, sender TEXT NOT NULL, kind TEXT NOT NULL,
      at INTEGER NOT NULL, PRIMARY KEY(seq,receiver)) WITHOUT ROWID`,
    'CREATE INDEX IF NOT EXISTS wakes_pair ON wakes(sender,receiver,at)',
    'CREATE INDEX IF NOT EXISTS wakes_at ON wakes(at)',
    // Never changed and never removed while the pairing lasts: the record of who set what, for whom and from when.
    `CREATE TABLE IF NOT EXISTS rules (id INTEGER PRIMARY KEY AUTOINCREMENT, by TEXT NOT NULL, other TEXT, way TEXT NOT NULL,
      action TEXT NOT NULL, most INTEGER, before INTEGER, since INTEGER NOT NULL)`]) db.run(q)
}

/** Before every request, in a step of its own that also stays when the request is refused. A clock that was set back finds letters
    from the future. They count from now: nobody gets his places back early, and nobody waits longer than a full window. */
export function steady(db,now) {
  for(const t of ['counted','wakes']) db.run('UPDATE '+t+' SET at=? WHERE at>?',now,now)
}

/** Full, and until when. Each one counts until exactly `within` after it was stored. With a lower limit than there are letters,
    more than the oldest has to run out first. */
function full(ats,most,within,now) {
  const live=ats.filter(at=>at>now-within)
  if(live.length<most) return null
  return most>0?{next:live[live.length-most]+within}:{next:null}
}
const later=(a,b)=>!a?b:!b?a:a.next===null?a:b.next===null||b.next>a.next?b:a

/** The rules of the two ends that fit: each speaks only for what it sends and what it gets itself. The last word on a scope counts. */
function own(db,from,to,action) {
  const actions=WAKES.includes(action)?[action,'wake']:[action]
  return db.all(`SELECT by,action,most FROM rules WHERE id IN (SELECT max(id) FROM rules
      WHERE ((by=? AND way='out' AND (other=? OR other IS NULL)) OR (by=? AND way='in' AND (other=? OR other IS NULL)))
        AND action IN (${marks(actions)}) GROUP BY by,other,way,action) AND most IS NOT NULL`,from,to,to,from,...actions)
}
/** What an end has set for itself: {reason,next,whose}, or null. */
function held(db,from,to,action,rows,now) {
  let found=null
  for(const r of own(db,from,to,action)) {
    const f=full(rows.filter(x=>r.action==='letter' || r.action==='wake' || x.kind===r.action).map(x=>x.at),r.most,DAY,now)
    if(f) found=later(found,{reason:r.most?(action==='letter'?'letter_limit':'wake_limit'):(action==='letter'?'letter_paused':'wake_paused'),...f,
      whose:r.by===from?'sender':'receiver'})
  }
  return found
}

const no=(reason,next=null,more={})=>({ok:false,reason,next,...more})

/**
 * May this be stored, and whom may it wake? Changes nothing.
 * ask: from       who sends
 *      to         all receivers, for a reply exactly the sender of the letter it answers
 *      reply      seq of the letter it answers, or null
 *      forward    seq of the letter it passes on, or null
 *      hands      how often the receivers may pass it on
 *      auto       null for a person. {after:seq} for a program that the letter `seq` has set to work, {after:null} if that is not known
 *      wants      'note', 'session' or 'new'
 *      may        receivers that have given `from` the right to wake them in this way
 * Refused: {ok:false,reason,next,...}. Nothing may be stored. `next` is the time from which the same is possible, null for never.
 * Stored:  {ok:true,to,left,wakes,...}. `left` are receivers that do not get it because of a rule of one end.
 *          `wakes` has one entry for each of `to` when something was asked for. ok:false there: the letter goes, the request does not.
 */
export function judge(db,ask,now) {
  const {from,to,reply=null,forward=null,hands=0,auto=null,wants='note',may=[]}=ask
  if(!to.length || new Set(to).size!==to.length || to.includes(from) || (reply!==null && forward!==null) || !Number.isSafeInteger(hands) || hands<0)
    throw Error('limits: wrong question')
  if(to.length>LIMITS.recipients) return no('recipient_limit',null,{most:LIMITS.recipients})
  const mine=seq=>db.one('SELECT * FROM counted WHERE seq=? AND receiver=?',seq,from)

  // How far it still goes.
  const source=reply===null && forward===null?null:mine(reply??forward)
  if((reply!==null || forward!==null) && !source) return no('letter_unavailable')
  if(hands>(forward!==null?source.hands-1:reply!==null?source.hands:LIMITS.hands) || (forward!==null && source.hands<1)) return no('hands_limit')
  if(forward!==null && source.passed+to.length>LIMITS.passes) return no('passes_limit',null,{left:LIMITS.passes-source.passed})

  // How far it is from a person. By the gateway's own records, so a restart, a new session or a new exchange changes nothing.
  // A cause that it cannot see is taken for the worst.
  let chain=0
  if(auto) {
    const cause=auto.after===null?null:mine(auto.after)
    chain=cause?Math.min(LIMITS.chain,Math.max(cause.chain,source?.chain??0)+1):LIMITS.chain
  }

  const sent=new Map(to.map(r=>[r,db.all('SELECT at,auto FROM counted WHERE sender=? AND receiver=? AND reply=0 AND at>? ORDER BY at',from,r,now-DAY)]))
  if(reply!==null) {
    if(to.length!==1 || to[0]!==source.sender) throw Error('limits: a reply goes back to the sender')
    const x=db.one('SELECT replies,auto FROM exchanges WHERE root=? AND guest=?',source.root,source.guest)
    if(x.replies>=LIMITS.replies) return no('reply_limit')
    if(auto && x.auto>=LIMITS.autoReplies) return no('auto_reply_limit')
  } else {
    // Over the limit that holds for everybody, all of it stays here, never a part.
    const over=(reason,rows,most)=>{
      let worst=null
      const who=to.filter(r=>{ const f=full(rows(r).map(x=>x.at),most,DAY,now); worst=later(worst,f); return f })
      return who.length?no(reason,worst.next,{receivers:who}):null
    }
    const stop=over('letter_limit',r=>sent.get(r),LIMITS.letters) ?? (auto && over('auto_letter_limit',r=>sent.get(r).filter(x=>x.auto),LIMITS.autoLetters))
    if(stop) return stop
  }

  // What one end has set for itself keeps its own letters back, not those to the others. Replies have no count per day, only a pause.
  const left=[]
  for(const r of to) {
    const f=held(db,from,r,'letter',sent.get(r),now)
    if(f && (reply===null || f.reason==='letter_paused')) left.push({receiver:r,...f})
  }
  const goes=to.filter(r=>!left.some(x=>x.receiver===r))
  if(!goes.length) return no(left[0].reason,left.reduce((a,x)=>later(a,x),null).next,{receivers:to,whose:left[0].whose})

  const wakes=wants==='note'?[]:goes.map(receiver=>{
    const stop=(reason,next=null,whose='gateway')=>({receiver,ok:false,reason,next,whose})
    if(!may.includes(receiver)) return stop('no_right',null,'receiver')
    if(chain>=LIMITS.chain) return stop('auto_limit')
    const rows=db.all('SELECT at,kind FROM wakes WHERE sender=? AND receiver=? AND at>? ORDER BY at',from,receiver,now-DAY), ats=rows.map(x=>x.at)
    let f=later(full(ats,LIMITS.wakes,DAY,now),full(ats,LIMITS.burst,LIMITS.pause,now))
    f=later(f && {reason:'wake_limit',...f,whose:'gateway'},held(db,from,receiver,wants,rows,now))
    return f?stop(f.reason,f.next,f.whose):{receiver,ok:true}
  })
  return {ok:true,to:goes,left,wakes,from,reply,forward,hands,auto:+!!auto,chain,wants,root:reply===null?null:source.root,guest:reply===null?null:source.guest}
}

/** Right after the letter itself, in the same transaction. `seq` is its number there. A second time for one number fails, and all of it. */
export function enter(db,seq,said,now) {
  if(!said.ok) throw Error('limits: refused')
  for(const r of said.to) {
    db.run('INSERT INTO counted VALUES(?,?,?,?,?,?,?,?,?,0,?)',seq,r,said.from,said.root??seq,said.guest??r,+(said.reply!==null),said.auto,said.chain,said.hands,now)
    if(said.reply===null) db.run('INSERT INTO exchanges VALUES(?,?,0,0)',seq,r)
  }
  if(said.reply!==null) db.run('UPDATE exchanges SET replies=replies+1,auto=auto+? WHERE root=? AND guest=?',said.auto,said.root,said.guest)
  if(said.forward!==null) db.run('UPDATE counted SET passed=passed+? WHERE seq=? AND receiver=?',said.to.length,said.forward,said.from)
  for(const w of said.wakes) if(w.ok) db.run('INSERT INTO wakes VALUES(?,?,?,?,?)',seq,w.receiver,said.from,said.wants,now)
}

/** When the gateway forgets letters. `seqs` is a subquery in brackets, run before the letters are gone. An exchange stays as long as
    one letter in it can still be answered. */
export function forget(db,seqs,...args) {
  const roots=db.all('SELECT DISTINCT root,guest FROM counted WHERE seq IN '+seqs,...args)
  for(const t of ['counted','wakes']) db.run('DELETE FROM '+t+' WHERE seq IN '+seqs,...args)
  for(const {root,guest} of roots) db.run(`DELETE FROM exchanges WHERE root=? AND guest=? AND NOT EXISTS
    (SELECT 1 FROM counted WHERE counted.root=exchanges.root AND counted.guest=exchanges.guest)`,root,guest)
}

/**
 * One end tightens or loosens what it sends ('out') or gets ('in') itself. In one transaction.
 * rule: other   the other end, or null for everybody, each with a count of his own
 *       way     'in' or 'out'
 *       action  'letter', 'wake', or only 'session' or 'new'
 *       most    0 pauses, a number below the general limit tightens, null takes the rule back
 * Returns {ok,rule,stop}. `stop` names the requests that wait and are stopped for good in the same step, or is null.
 */
export function restrict(db,by,{other=null,way,action,most},now) {
  if(!['in','out'].includes(way) || !Object.hasOwn(ACTIONS,action) || other===by || !(most===null || (Number.isSafeInteger(most) && most>=0 && most<ACTIONS[action])))
    return no('bad_rule')
  const before=db.one('SELECT * FROM rules WHERE by=? AND other IS ? AND way=? AND action=? ORDER BY id DESC LIMIT 1',by,other,way,action)
  const was=before?.most??null
  const stop=most===0 && action!=='letter'?{sender:way==='in'?other:by,receiver:way==='in'?by:other,kinds:action==='wake'?WAKES:[action]}:null
  if(was===most) return {ok:true,rule:before,stop}
  // Only loosening is counted. Whoever wants to close must always be able to, and can only go down so many steps in between.
  if(was!==null && (most===null || most>was)) {
    const f=full(db.all('SELECT since AS at FROM rules WHERE by=? AND before IS NOT NULL AND (most IS NULL OR most>before) AND since>? ORDER BY since',by,now-DAY).map(x=>x.at),LIMITS.loosened,DAY,now)
    if(f) return no('rule_limit',f.next)
  }
  db.run('INSERT INTO rules(by,other,way,action,most,before,since) VALUES(?,?,?,?,?,?,?)',by,other,way,action,most,was,now)
  return {ok:true,rule:db.one('SELECT * FROM rules ORDER BY id DESC LIMIT 1'),stop}
}
/** Every change that `by` has made, in order. Nobody else's. */
export const history=(db,by)=>db.all('SELECT * FROM rules WHERE by=? ORDER BY id',by)
export const shown=({other,way,action,most,before,since})=>({other,way,action,most,before,since})
/** For one end: what it has set and is still good, the last changes, and what the last 24 hours have used up in each direction.
    `next` is when the general limit has a place again, null while it has one. What the other end has set is not in it. */
export function overview(db,by,others,now) {
  const all=history(db,by), last=new Map(all.map(r=>[JSON.stringify([r.other,r.way,r.action]),r]))
  const used=others.flatMap(other=>['in','out'].map(way=>{
    const pair=way==='in'?[other,by]:[by,other], ats=q=>db.all(q,...pair,now-DAY).map(x=>x.at)
    const letters=ats('SELECT at FROM counted WHERE reply=0 AND sender=? AND receiver=? AND at>? ORDER BY at')
    const wakes=ats('SELECT at FROM wakes WHERE sender=? AND receiver=? AND at>? ORDER BY at')
    return {other,way,letters:{used:letters.length,next:full(letters,LIMITS.letters,DAY,now)?.next??null},
      wakes:{used:wakes.length,next:later(full(wakes,LIMITS.wakes,DAY,now),full(wakes,LIMITS.burst,LIMITS.pause,now))?.next??null}}
  }))
  return {rules:[...last.values()].filter(r=>r.most!==null).map(shown),changes:all.slice(-50).map(shown),used}
}
