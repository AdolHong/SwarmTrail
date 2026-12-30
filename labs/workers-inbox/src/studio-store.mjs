/** One owner, many principals. Only this module changes room, work or delivery state.
 * All calls run synchronously inside one SQLite transaction in the Durable Object.
 */
import {check,exact,hex,isID,isObject,isSecret} from './shared.mjs'

const ACTIVE = "('waiting','queued','running')"
const actorName = /^[a-z][a-z0-9_-]{1,24}$/
const roles = new Set(['research','review','editor','advice','listen'])
const keys = Object.keys
const nowId = () => hex(16)
const label = (s, n = 48) => typeof s === 'string' && s.trim() === s && s.length > 0 &&
  s.length <= n && !/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(s)
const content = (s, n) => typeof s === 'string' && !!s.trim() && s.length <= n &&
  !/[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(s)
const pack = JSON.stringify
const parse = JSON.parse
const roomRow = r => ({...r, archived: !!r.archived, members: parse(r.members)})
const msgRow = m => ({...m, data: m.data ? parse(m.data) : null})
// An answer of these types arrived, but carries no result.
const unanswered = new Set(['missing','refused','conflict'])
const writable = new Set(['new','edit','member','actor','post','cancel','pin'])
// The claiming device promised to ask again before it starts, and was never told yes. Nothing ran.
// The same holds when it asked again, because a device only asks while it has not acted.
const UNSTARTED = `(id IN (SELECT job FROM clearance WHERE cleared IS NULL) OR
  id IN (SELECT job FROM refusals WHERE acted='no'))`
// A yes carried across the lease end is worthless. Below this there is not enough left to act and report.
const MIN_LEFT_MS = 2000
// All members together, per window, whatever became of them. A delegated review spends the receiver's own allowance.
const MAX_DELEGATIONS = 8
// jobs.started keeps its old column name but only ever meant the claim. It is never shown as a start.
// A claim without a clearance row comes from before this check, so its start was not recorded.
export const START = `started AS claimed,c.cleared,c.began,CASE WHEN started IS NULL THEN NULL
  WHEN c.began IS NOT NULL THEN 'began' WHEN f.acted='no' THEN 'unused' WHEN c.cleared IS NOT NULL THEN 'cleared'
  WHEN c.job IS NOT NULL THEN 'none' ELSE 'unrecorded' END AS start,
  CASE WHEN f.acted='no' THEN NULL ELSE f.at END AS refused,CASE WHEN f.acted='no' THEN f.at END AS unused_at,
  CASE WHEN started IS NULL THEN NULL WHEN c.began IS NOT NULL OR state='done' THEN 'yes'
  WHEN f.acted='no' OR (c.job IS NOT NULL AND c.cleared IS NULL) THEN 'no' ELSE 'unknown' END AS acted,
  (SELECT cause FROM refusals d WHERE d.job='door:'||c.job) AS door`
// A device that shut the door behind one claim says so once. The word has a row of its own in `refusals`, under 'door:' and
// the number of the job. No other statement finds it, and an older gateway opens the same window.
const doorOf=cause=>{
  if(typeof cause!=='string' || !cause.startsWith('{')) return null
  try { return parse(cause).door??null } catch { return null }
}
const count=n=>Number.isSafeInteger(n) && n>=0 && n<1000
const STEPS=['reads','requests','other']
/** Why a device's word is no evidence of a stop, or null. The one rule for a first word, a repeated one and one read back later,
 * also one that an earlier gateway took without asking. `told` and `ran` are what the same device had said about the action:
 * 'no' when it gave the permit back, 'unknown' for a refused result without a time, and the time of the action.
 * Its clock is never held against this one: they may be minutes apart, and either may have been set. */
function doorFault(w,told,ran) {
  const time=n=>Number.isSafeInteger(n) && n>0
  if(!isObject(w) || !STEPS.every(k=>count(w[k])) || !time(w.saved) || ('began' in w && !time(w.began)) ||
    !['live','saved','none'].includes(w.basis) || !Array.isArray(w.open) || w.doubt===undefined) return 'invalid_request'
  const total=w.reads+w.requests+w.other, step=n=>time(n) && n<=total
  if(w.open.length>w.requests || !w.open.every(step) || new Set(w.open).size!==w.open.length ||
    !(w.doubt===null || step(w.doubt))) return 'invalid_request'
  const began=w.began??null
  return (
    // One step ends before the next begins, so only the last can be unanswered or in doubt.
    w.open.every(n=>n===total) && (w.doubt===null || w.doubt===total) &&
    // A step in doubt is a request without an answer, unless it may have been something else after a restart.
    (w.doubt===null || w.open.length>0 || w.basis==='saved' && w.reads+w.other>0) &&
    // Nothing written down means no steps. A process that lived to tell knows when its first step took effect.
    (w.basis!=='none' || !total) && (w.basis!=='live' || !total || began!==null) &&
    // Both times are the device's own, and it never saves the stop as earlier than the action.
    (began===null || began<=w.saved) &&
    // It asked for the start after this, so it had not acted.
    (told!=='no' || !total && began===null) &&
    // The time of the action came with the late result as well. It is the same record.
    ((ran??null)===null || began===ran) && (told!=='unknown' || (ran??null)!==null || began===null)
  )?null:'door_mismatch'
}
// What may be shown of it. `door_doubt`: there is a word, and it is no evidence.
function shownDoor({door,refused,unused_at,began}) {
  if(door===null || door===undefined) return {door:null}
  const word=doorOf(door)
  return doorFault(word,unused_at?'no':refused?'unknown':null,began)?{door:null,door_doubt:true}:{door:word}
}
const columns = 'id,room,who,role,kind,body,data,parent,root,created'
const tables = `
CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, name TEXT, device TEXT, caps TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS rooms (
  id TEXT PRIMARY KEY, title TEXT, kind TEXT, rev INTEGER, members TEXT, archived INTEGER,
  touched INTEGER, pinned TEXT);
CREATE TABLE IF NOT EXISTS messages (
  seq INTEGER PRIMARY KEY, id TEXT UNIQUE, room TEXT, who TEXT, role TEXT, kind TEXT,
  body TEXT, data TEXT, parent TEXT, root TEXT, created INTEGER);
CREATE INDEX IF NOT EXISTS conversation ON messages(room,seq);
CREATE TABLE IF NOT EXISTS delivery (
  msg TEXT, bot TEXT, acked INTEGER, PRIMARY KEY(msg,bot));
CREATE INDEX IF NOT EXISTS unread ON delivery(bot,acked);
CREATE TABLE IF NOT EXISTS recipients (msg TEXT PRIMARY KEY, bots TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notice_origin (
  operation TEXT PRIMARY KEY, msg TEXT UNIQUE, digest TEXT, original TEXT, snapshot TEXT);
CREATE TABLE IF NOT EXISTS audience (msg TEXT PRIMARY KEY, total INTEGER);
CREATE TABLE IF NOT EXISTS stopped (
  msg TEXT, bot TEXT, reason TEXT, at INTEGER, PRIMARY KEY(msg,bot));
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, root TEXT, room TEXT, position INTEGER, bot TEXT, role TEXT,
  depends TEXT, state TEXT, until INTEGER, attempt TEXT, started INTEGER, lease INTEGER,
  finished INTEGER, reply TEXT, resultHash TEXT, reason TEXT, UNIQUE(root,bot));
CREATE INDEX IF NOT EXISTS assigned ON jobs(bot,state);
CREATE TABLE IF NOT EXISTS clearance (
  job TEXT PRIMARY KEY, cleared INTEGER, began INTEGER);
CREATE TABLE IF NOT EXISTS refusals (
  job TEXT PRIMARY KEY, at INTEGER, cause TEXT, acted TEXT);
CREATE TABLE IF NOT EXISTS note_state (
  msg TEXT PRIMARY KEY, until INTEGER, state TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS journal (
  id TEXT PRIMARY KEY, digest TEXT, op TEXT, room TEXT, reply TEXT, at INTEGER);
CREATE TABLE IF NOT EXISTS flags (id TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS window_format (version TEXT PRIMARY KEY, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY, at INTEGER, kind TEXT, msg TEXT, room TEXT, bot TEXT, device TEXT,
  old TEXT, new TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS openings (bot TEXT PRIMARY KEY, epoch TEXT, bytes INTEGER);
CREATE TABLE IF NOT EXISTS origins (root TEXT PRIMARY KEY, lock TEXT, epoch TEXT, returned INTEGER);
CREATE INDEX IF NOT EXISTS note_events ON events(msg);
CREATE INDEX IF NOT EXISTS sender_events ON events(bot,msg);
`

/** Last fact on record for one branch, when it happened, and what to do next.
 * Stored, delivered, claimed and cleared are never outcomes, and a claim is never a start.
 * A refusal is final but neither an answer nor a conclusion. `confirmed` means nothing further can happen.
 * `refused` is the member declining the work, `rejected` is the gateway turning a late result away. `began` is when
 * the device wrote its action down, never earlier than the action itself, so it is not offered as the last fact here.
 */
function progress(j,{sent,acked,answer}) {
  const [last,at]=j.reply?[answer==='refused'?'refused':'replied',j.finished]:j.resultHash?['reported',j.finished]:
    j.refused?['rejected',j.refused]:j.unused_at?['unused',j.unused_at]:
    j.cleared?['cleared',j.cleared]:j.claimed?['claimed',j.claimed]:acked?['delivered',acked]:['stored',sent]
  const uncertain=j.state==='unknown'||(j.state==='cancelled'&&!!j.claimed&&!['none','unused'].includes(j.start))
  // Allowed and proven not to have acted is not the same as never allowed.
  const ended=j.start==='unused'?'not_used':'not_run'
  const next=uncertain?'check_device':({waiting:'await_previous',queued:acked?'await_start':'await_device',
    running:{none:'await_clearance',unrecorded:'start_unrecorded'}[j.start]??'await_reply',failed:'review_failure',skipped:'see_previous',expired:ended,cancelled:ended,
    done:answer==='refused'?'read_refusal':unanswered.has(answer)?'read_reason':null})[j.state]
  return {last,at,confirmed:!uncertain&&!['waiting','queued','running'].includes(j.state),
    answered:j.state==='done'&&!unanswered.has(answer),next}
}

// Inspect before DDL, expiry or any other write. Only the known unmarked
// window schema can enter the additive migration path, never offline restore.
const compact=q=>q.replace(' IF NOT EXISTS ',' ').replace(/\s+/g,' ').trim()
const schema=new Map(tables.trim().split(/;\s*/).filter(Boolean).map(q=>[q.match(/^CREATE (?:TABLE|INDEX) IF NOT EXISTS (\w+)/)[1],compact(q)]))
// The optional groups appeared on separate development lines before merging.
const base=['people','rooms','messages','conversation','delivery','unread','jobs','assigned','journal','flags']
const notes=[...base,'note_state']
const stopped=[...notes,'stopped']
const audience=[...stopped,'audience']
const recorded=[...audience,'events','note_events','sender_events']
const cleared=[...recorded,'clearance']
const refusals=[...cleared,'refusals']
const delegation=[...refusals,'openings','origins']
const legacy=[base,notes,stopped,[...stopped,'clearance'],audience,recorded,cleared,refusals,
  delegation,[...delegation,'recipients','notice_origin']]
export function inspectWindow(sql,reader='M2',initialize=false) {
  const requireState=ok=>check(ok,409,'incompatible_state')
  const objects=[...sql.exec(`SELECT name,sql FROM sqlite_master
    WHERE name NOT GLOB 'sqlite_*' AND name NOT GLOB '_cf_*'`)]
  if(!objects.length && initialize && reader==='M2') return null
  const names=new Set(objects.map(o=>o.name))
  requireState(base.every(n=>names.has(n)))
  for(const o of objects) requireState(schema.has(o.name) && schema.get(o.name)===compact(o.sql))
  const flags=new Map([...sql.exec('SELECT id,value FROM flags')].map(r=>[r.id,r.value]))
  for(const name of flags.keys()) requireState(['space','events_since','mac_web','closed','draining'].includes(name)
    && (name!=='draining' || isID(flags.get(name))))
  requireState(isID(flags.get('space')) && reader==='M2')
  if(names.has('window_format')) {
    const rows=[...sql.exec('SELECT version,until FROM window_format')]
    requireState(rows.length===1 && rows[0].version===reader && names.size===schema.size &&
      flags.has('events_since') && Number.isSafeInteger(rows[0].until) && rows[0].until>0)
    flags.set('window_end',rows[0].until)
  } else {
    requireState(initialize && names.has('events')===flags.has('events_since') &&
      legacy.some(shape=>shape.length===names.size && shape.every(n=>names.has(n))))
  }
  // Structural compatibility alone does not establish that we understand
  // every stored state. 'unknown' is a valid terminal outcome.
  for(const [table,column,values] of [
    ['jobs','state',"'waiting','queued','running','done','failed','unknown','skipped','cancelled','expired'"],
    ['people','status',"'active','paused','revoked'"],
    ['rooms','kind',"'dm','group'"],['rooms','archived','0,1'],
    ['messages','kind',"'request','note','answer'"],
    ['note_state','state',"'queued','delivered','cancelled','expired'"],
    ['refusals','acted',"'no','yes','unknown'"],
    ['stopped','reason',"'expired','cancelled','policy','removed','archived','owner','reopened'"],
    ['events','kind',"'stored','push','sent','ack','claim','clear','submit','end','stop','status','rights','expired','cancelled','returned'"],
    ['journal','op',"'new','edit','member','actor','post','cancel','pin','notice','delegate'"]
  ]) if(names.has(table)) check(![...sql.exec(
    `SELECT 1 FROM ${table} WHERE ${column} IS NULL OR ${column} NOT IN (${values}) LIMIT 1`
  )].length,409,'unknown_state')
  check(![...sql.exec("SELECT 1 FROM delivery WHERE acked IS NOT NULL AND (typeof(acked)<>'integer' OR acked<=0) LIMIT 1")].length,
    409,'unknown_state')
  return flags
}

export class Studio {
  constructor(sql, space, end, people) {
    this.sql = sql
    this.end = end
    check(isID(space) && Number.isSafeInteger(end) && end>0,409,'incompatible_state')
    const flag=inspectWindow(sql,'M2',true)
    if(flag) {
      this.draining=flag.get('draining')
      check(flag.get('space')===space,403)
      check(!flag.has('window_end') || flag.get('window_end')===end,409,'incompatible_state')
    }
    this.sql.exec(tables)
    if(!flag?.has('window_end')) sql.exec("INSERT INTO window_format VALUES('M2',?)",end)
    // Earlier events of an existing window were never recorded. Remember where the record starts.
    sql.exec("INSERT OR IGNORE INTO flags VALUES('events_since',?)",String(flag?Date.now():0))
    if (flag) {
      // Retire the old shared delegation room before any device can reconnect.
      // Keep owner history and existing receipts, never replay its pending data.
      const web=this.one("SELECT value FROM flags WHERE id='mac_web'")
      const state=web && parse(web.value)
      if(state?.delegateRoom) {
        const room=this.room(state.delegateRoom)
        const now=Date.now()
        this.stopRoom(room,now,'archived')
        room.archived=true
        room.members={}
        this.save(room,now)
        delete state.delegateRoom
        state.delegationDrafts={}
        this.sql.exec("UPDATE flags SET value=? WHERE id='mac_web'",pack(state))
      }
      return
    }
    check(Array.isArray(people) && people.length >= 1 && people.length <= 12, 503)
    for (const p of people) {
      check(actorName.test(p.id) && !Object.hasOwn(Object.prototype,p.id) && p.id !== 'me' &&
        label(p.name,24) && label(p.device,32) && Array.isArray(p.caps) &&
        p.caps.includes('listen') && p.caps.every(role => roles.has(role)), 503)
      sql.exec("INSERT INTO people VALUES(?,?,?,?,'active')",p.id,p.name,p.device,pack(p.caps))
    }
    sql.exec("INSERT INTO flags VALUES('space',?)",space)
  }
  all(q,...args) { return [...this.sql.exec(q,...args)] }
  one(q,...args) { return this.all(q,...args)[0] }
  person(id) {
    check(typeof id==='string' && actorName.test(id),400,'bad_actor')
    const p=this.one('SELECT * FROM people WHERE id=?',id)
    check(p,403,'not_allowed')
    return {...p,caps:parse(p.caps)}
  }
  authenticate(who) {
    check(!this.one("SELECT 1 FROM flags WHERE id='closed'"),410,'closed')
    if(who!=='me') check(this.person(who).status==='active',403,'inactive')
  }
  room(id,who='me') {
    check(isID(id),400,'bad_room')
    const r=this.one('SELECT * FROM rooms WHERE id=?',id)
    check(r,404,'room_unavailable')
    const room=roomRow(r)
    check(who==='me' || Object.hasOwn(room.members,who),404,'room_unavailable')
    return room
  }
  allowed(p,role,wake) {
    check(p.status==='active' && roles.has(role) && p.caps.includes(role),403,'capability')
    check(typeof wake==='boolean' && !(role==='listen' && wake),400,'wake_not_allowed')
  }
  next() { return this.one('SELECT coalesce(max(seq),0)+1 AS n FROM messages').n }
  save(r,now) {
    this.sql.exec('UPDATE rooms SET title=?,archived=?,rev=rev+1,members=?,touched=?,pinned=? WHERE id=?',
      r.title,+r.archived,pack(r.members),now,r.pinned,r.id)
  }
  record(kind,now,{msg=null,room=null,bot=null,old=null,to=null,by=null}) {
    // Owner-only and append-only. The sequence keeps the true order inside one millisecond.
    this.sql.exec(`INSERT INTO events(at,kind,msg,room,bot,device,old,new,by)
      VALUES(?,?,?,?,?,(SELECT device FROM people WHERE id=?),?,?,?)`,now,kind,msg,room,bot,bot,old,to,by)
  }
  pushed(bot,ids,now) {
    // Written to an open connection, which is not proof of receipt. Keep the first and the last attempt.
    for(const msg of ids) {
      const prior=this.all("SELECT seq,new FROM events WHERE msg=? AND bot=? AND kind='push' ORDER BY seq",msg,bot)
      if(prior.length>1) this.sql.exec('DELETE FROM events WHERE seq=?',prior[1].seq)
      this.record('push',now,{msg,bot,to:String(Number(prior.at(-1)?.new??0)+1)})
    }
  }
  ended(root,now) {
    // Every branch that ended without its own report, whoever ended it. Written once per branch.
    this.sql.exec(`INSERT INTO events(at,kind,msg,bot,device,old,new)
      SELECT ?,'end',root,bot,(SELECT device FROM people WHERE id=bot),reason,state FROM jobs
      WHERE root=? AND finished=? AND state IN ('unknown','skipped','expired','cancelled')
      AND NOT EXISTS (SELECT 1 FROM events e WHERE e.msg=root AND e.bot=jobs.bot AND e.kind IN ('submit','end'))
      ORDER BY jobs.rowid`,now,root,now)
  }
  changes(e,request,cause) {
    // One saved change can touch several rights. For a note only the sender's right to post matters.
    const row={at:e.at,clock:'gateway',who:e.bot,device:e.device,by:e.by}
    if(e.kind==='status') return [{...row,kind:'status',from:e.old,to:e.new}]
    const [old,now]=[e.old,e.new].map(parse), left=now===null, out=[]
    const flip=right=>{if(!!old?.[right]!==!!now?.[right]) out.push({...row,kind:right,on:!!now?.[right],left})}
    if(!request) flip('publish')
    else {
      flip('wake')
      if(old&&now&&old.role!==now.role) out.push({...row,kind:'role',from:old.role,to:now.role})
      if(!out.length&&!old!==!now) out.push({...row,kind:'member',on:!!now})
      if(!out.length&&cause) {flip('delegate');flip('publish');if(!out.length) out.push({...row,kind:'kept'})}
    }
    return out
  }
  timeline(m,{events,rights,delivery,stopped,note,since,jobs}) {
    const request=m.kind==='request'
    const seen=(kind,bot)=>events.some(e=>e.kind===kind&&(!bot||e.bot===bot))
    const device=id=>this.one('SELECT device FROM people WHERE id=?',id)?.device??null
    const base=(at,kind,bot,rest={})=>({at,clock:'gateway',kind,who:bot,device:device(bot),...rest})
    const sent=events.find(e=>e.kind==='sent')
    const rows=[], unknown=[]
    // Times kept by an older version. They carry no sequence, so they come first inside one instant.
    if(!seen('stored')) rows.push([m.created,-2,base(m.created,'stored',m.who)])
    for(const d of delivery) if(d.acked&&!seen('ack',d.bot)) rows.push([d.acked,-1,base(d.acked,'ack',d.bot)])
    for(const d of stopped) if(!seen('stop',d.bot)) rows.push([d.at,-1,base(d.at,'stop',d.bot,{reason:d.reason})])
    for(const j of jobs) {
      // The same for work, in the order one branch goes through them.
      const reported=['reported','replied','refused'].includes(j.progress.last)
      if(j.claimed&&!seen('claim',j.bot)) rows.push([j.claimed,-1,base(j.claimed,'claim',j.bot)])
      if(j.cleared&&!seen('clear',j.bot)) rows.push([j.cleared,-1,base(j.cleared,'clear',j.bot)])
      // The gateway's own time. What the device did, and when it wrote that down, is the `began` line.
      if(j.refused) rows.push([j.refused,Number.MAX_SAFE_INTEGER,base(j.refused,'reject',j.bot,{acted:j.acted})])
      if(j.door) rows.push([j.door.at,Number.MAX_SAFE_INTEGER,base(j.door.at,'door',j.bot)])
      if(j.finished&&!seen('submit',j.bot)&&!seen('end',j.bot)) rows.push([j.finished,-1,reported?
        base(j.finished,'submit',j.bot,{outcome:j.state}):base(j.finished,'end',j.bot,{state:j.state,reason:j.reason})])
    }
    // A change for any member stops the work in a room. Name it when it did, otherwise keep to those asked.
    const ends=events.filter(e=>e.kind==='end'&&['policy','removed'].includes(e.old))
    const causes=new Set(ends.map(e=>rights.findLast(r=>r.seq<e.seq&&r.at===e.at)))
    const from=events.find(e=>e.kind==='stored')?.seq
    const concerns=e=>request?causes.has(e)||jobs.some(j=>j.bot===e.bot)&&(from?e.seq>from:e.at>=m.created):
      e.bot===m.who&&e.at>=Math.min(m.created,sent?.at??m.created)
    for(const e of rights.filter(concerns)) for(const row of this.changes(e,request,causes.has(e))) rows.push([e.at,e.seq,row])
    for(const e of events) {
      if(e.kind==='sent') continue
      const row={at:e.at,clock:'gateway',kind:e.kind,who:e.bot??'gateway',device:e.device}
      if(e.kind==='push') row.nth=Number(e.new)
      if(e.kind==='stop') row.reason=e.new
      if(e.kind==='submit') row.outcome=e.new
      if(e.kind==='end') Object.assign(row,{state:e.new,reason:e.old})
      if(e.kind==='cancelled') Object.assign(row,{who:e.by,by:e.by})
      rows.push([e.at,e.seq,row])
    }
    const out=rows.sort((a,b)=>a[0]-b[0]||a[1]-b[1]).map(x=>x[2])
    const lost={}, open={}
    for(const e of out) {
      const j=jobs.find(j=>j.bot===e.who)
      if(e.kind==='submit') Object.assign(e,{answered:j?.progress.answered,refused:j?.progress.last==='refused'})
      if(['claim','clear'].includes(e.kind)) open[e.who]={step:e.kind,at:e.at}
      const loss=['wake','delegate','role','member'].includes(e.kind)&&!e.on||e.kind==='status'&&e.to!=='active'
      if(open[e.who]&&(loss||e.kind==='end')) {
        const {step,at}=open[e.who]
        e.during={step,ms:e.at-at,start:j.start}
      }
      if(loss||['submit','end'].includes(e.kind)) delete open[e.who]
      if(request) continue
      if(e.kind==='publish') e.on?delete lost.publish:lost.publish??=e.at
      if(e.kind==='status') e.to==='active'?delete lost.status:lost.status??=e.at
      const [first]=Object.entries(lost).sort((a,b)=>a[1]-b[1])
      if(e.kind==='ack'&&first) e.after={right:first[0],ms:e.at-first[1]}
    }
    // Every message repeats later rights changes. Cut a long list openly to keep one page small.
    const changes=out.filter(e=>['publish','status','wake','delegate','role','member','kept'].includes(e.kind)&&!e.during).slice(40)
    for(const e of changes) out.splice(out.indexOf(e),1)
    // Another machine's clock is shown, never sorted against ours.
    const own={kind:'sent',who:m.who,device:sent?.device??device(m.who),clock:m.who==='me'?'owner':'device'}
    if(sent) out.unshift({at:sent.at,...own})
    else unknown.push({at:null,...own})
    for(const j of jobs) if(j.claimed) {
      // Placed behind the clearance it followed. Its own clock proves no order against the lines around it.
      const start={at:j.start==='began'?j.began:null,clock:'device',kind:'began',who:j.bot,device:device(j.bot),start:j.start}
      if(j.start==='began') out.splice(out.findLastIndex(e=>e.kind==='clear'&&e.who===j.bot)+1,0,start)
      // Still running without a clearance: nothing is missing yet, and nothing is ruled out.
      else if(j.state!=='running'||!['none','unused'].includes(j.start)) {
        if(j.start==='unrecorded') unknown.push(base(null,'clear',j.bot))
        unknown.push(start)
      }
    }
    for(const d of [...delivery,...stopped]) if(!seen('push',d.bot)&&(d.acked||m.created<since))
      unknown.push(base(null,'push',d.bot))
    if(['cancelled','expired'].includes(note?.state)&&!seen(note.state)&&!stopped.length) unknown.push(base(null,note.state,'gateway'))
    if(m.created<since) unknown.push({at:null,clock:'gateway',kind:'gap',until:since})
    if(changes.length) unknown.push({at:null,clock:'gateway',kind:'more',count:changes.length})
    return [...out,...unknown]
  }
  stopDelivery(reason,now,where,...args) {
    // Never drop a waiting copy without a trace. Each recipient keeps its own reason.
    this.sql.exec(`INSERT OR REPLACE INTO stopped SELECT msg,bot,?,? FROM delivery
      WHERE acked IS NULL AND ${where}`,reason,now,...args)
    this.sql.exec(`INSERT INTO events(at,kind,msg,bot,device,new)
      SELECT ?,'stop',msg,bot,(SELECT device FROM people WHERE id=bot),? FROM delivery
      WHERE acked IS NULL AND ${where} ORDER BY delivery.rowid`,now,reason,...args)
    this.sql.exec(`DELETE FROM delivery WHERE acked IS NULL AND ${where}`,...args)
  }
  closeWork(root,reason,now) {
    // Undelivered questions must not reappear as tasks or in a later history.
    this.sql.exec(`UPDATE jobs SET state=CASE WHEN state='running' AND ?='timeout' AND NOT ${UNSTARTED} THEN 'unknown'
      ELSE ? END,finished=?,reason=? WHERE root=? AND state IN ${ACTIVE}`,
      reason,reason==='timeout'?'expired':'cancelled',now,reason,root)
    this.ended(root,now)
    this.stopDelivery(reason==='timeout'?'expired':reason,now,'msg=?',root)
  }
  stopRoom(r,now,reason,bot=null) {
    for (const {root} of this.all(`SELECT DISTINCT root FROM jobs WHERE room=? AND state IN ${ACTIVE}`,r.id)) {
      this.closeWork(root,reason,now)
    }
    if(bot || reason==='archived') {
      this.stopDelivery(reason,now,`msg IN
        (SELECT id FROM messages WHERE room=?) AND (? IS NULL OR bot=?)`,r.id,bot,bot)
      this.sql.exec(`UPDATE note_state SET state='cancelled',reason=?
        WHERE state='queued' AND msg IN (SELECT id FROM messages WHERE room=? AND kind='note')
        AND NOT EXISTS (SELECT 1 FROM delivery WHERE msg=note_state.msg AND acked IS NULL)`,reason,r.id)
    }
  }
  expire(now) {
    const expired=this.all(`SELECT DISTINCT root FROM jobs WHERE state IN ${ACTIVE}
      AND (until<=? OR (lease IS NOT NULL AND lease<=?))`,now,now)
    for(const {root} of expired) {
      // A branch lease ends independently. Only the common deadline (or
      // exhaustion of all runnable branches) closes the whole request.
      const live=this.one(`SELECT 1 FROM jobs WHERE root=? AND state IN ('queued','running')
        AND until>? AND (lease IS NULL OR lease>?)`,root,now,now)
      if(!live) this.closeWork(root,'timeout',now)
      else {
        this.sql.exec(`UPDATE jobs SET state=CASE WHEN ${UNSTARTED} THEN 'expired' ELSE 'unknown' END,reason='timeout',finished=?
          WHERE root=? AND state='running' AND lease<=?`,now,root,now)
        // A panel or audit summary requires every branch to have succeeded.
        this.sql.exec(`UPDATE jobs SET state='skipped',reason='previous_unknown',finished=?
          WHERE root=? AND state='waiting' AND depends='all'`,now,root)
        this.ended(root,now)
      }
    }
    const notes=this.all(`SELECT msg FROM note_state n WHERE state='queued' AND until<=?
      AND EXISTS (SELECT 1 FROM delivery d WHERE d.msg=n.msg AND d.acked IS NULL)`,now)
    for(const row of notes) {
      this.sql.exec("UPDATE note_state SET state='expired',reason='expired' WHERE msg=?",row.msg)
      this.record('expired',now,{msg:row.msg})
      this.stopDelivery('expired',now,'msg=?',row.msg)
    }
    return expired.length+notes.length
  }
  alarmTime() {
    const row=this.one(`SELECT min(coalesce(lease,until)) AS t FROM jobs WHERE state IN ${ACTIVE}`)
    const note=this.one(`SELECT min(until) AS t FROM note_state n WHERE state='queued'
      AND EXISTS (SELECT 1 FROM delivery d WHERE d.msg=n.msg AND d.acked IS NULL)`)
    return Math.min(this.end,row.t ?? this.end,note.t ?? this.end)
  }
  insert(r,{id,who,role,kind,body,data=null,parent=null,root},now,deliver=true) {
    const seq=this.next()
    check(seq<=1000,429,'window_full')
    this.sql.exec(`INSERT INTO messages(seq,${columns}) VALUES(?,?,?,?,?,?,?,?,?,?,?)`,
      seq,id,r.id,who,role,kind,body,data===null?null:pack(data),parent,root,now)
    this.record('stored',now,{msg:id,bot:who})
    const targets=[]
    if(deliver) for(const bot of keys(r.members)) {
      if(bot===who || this.person(bot).status!=='active') continue
      this.sql.exec('INSERT INTO delivery VALUES(?,?,NULL)',id,bot)
      targets.push(bot)
    }
    this.sql.exec('INSERT INTO recipients VALUES(?,?)',id,pack(targets.sort()))
    this.sql.exec('INSERT INTO audience VALUES(?,?)',id,targets.length)
    this.sql.exec('UPDATE rooms SET touched=? WHERE id=?',now,r.id)
  }
  consistent(id,delivery,stopped,events) {
    const targets=this.one('SELECT bots FROM recipients WHERE msg=?',id)
    const actual=[...delivery,...stopped].map(x=>x.bot)
    if(!targets || new Set(actual).size!==actual.length || pack(actual.sort())!==targets.bots) return false
    const facts=events.filter(e=>e.kind==='ack'||e.kind==='stop')
    const signed=delivery.filter(d=>d.acked!==null)
    return facts.length===signed.length+stopped.length &&
      signed.every(d=>Number.isSafeInteger(d.acked)&&d.acked>0&&facts.some(e=>e.kind==='ack'&&e.bot===d.bot&&e.at===d.acked)) &&
      stopped.every(d=>facts.some(e=>e.kind==='stop'&&e.bot===d.bot&&e.at===d.at&&e.new===d.reason))
  }
  receipt(id,note,delivery,stopped,events) {
    // Judge against the recipients at send time. Later stops must not shrink the total.
    const acked=delivery.filter(d=>d.acked!==null).length, waiting=delivery.length-acked
    const saved=this.one('SELECT total FROM audience WHERE msg=?',id)?.total
    const total=saved===delivery.length+stopped.length&&this.consistent(id,delivery,stopped,events)?saved:null
    let reasons=[...new Set(stopped.map(x=>x.reason))], state
    if(waiting) state='waiting'
    else if(total===null) {
      // Written before the total was kept. A signature proves only itself.
      state=!acked&&['cancelled','expired'].includes(note?.state)?note.state:'unknown'
      if(state!=='unknown'&&!reasons.length) reasons=[note.reason]
    } else if(total===0) state='none'
    else if(acked===total) state='all'
    else if(acked) state='partial'
    else state=reasons.every(x=>x==='expired')?'expired':'cancelled'
    return {state,acked,total,reasons}
  }
  canReference(r,ref,bot) {
    // Sequence alone is insufficient. A paused bot may never have been a recipient.
    return ref && ref.seq>=r.members[bot].since && (ref.who===bot ||
      !!this.one('SELECT 1 FROM delivery WHERE msg=? AND bot=?',ref.id,bot))
  }
  // One rule for what a member may name or be shown a number of: its own message, or one its device signed for,
  // since it joined. An outstanding delivery, or a message written to its connection, is no evidence.
  holds(r,id,who) {
    return !!this.one(`SELECT 1 FROM messages m WHERE id=? AND room=? AND seq>=? AND (who=? OR
      EXISTS (SELECT 1 FROM delivery WHERE msg=m.id AND bot=? AND acked IS NOT NULL))`,id,r.id,r.members[who].since,who,who)
  }
  // A message as this member gets it. A reference to something it does not hold is left out, and the row then
  // looks like one that never had any. `beside` names the originals that travel in the same answer.
  shown(r,m,who,beside=[]) {
    const row=msgRow(m), knows=id=>id===m.id||beside.includes(id)||this.holds(r,id,who)
    if(!knows(row.root)) row.root=row.id
    if(row.parent && !knows(row.parent)) row.parent=row.root===row.id?null:row.root
    return row
  }
  post(r,m,now) {
    check(exact(m,['op','key','room','rev','body','plan','mode','ttl','parent']))
    check(content(m.body,1200) && ['sequence','parallel','panel','audit'].includes(m.mode) &&
      Array.isArray(m.plan) && m.plan.length<=4 && new Set(m.plan).size===m.plan.length &&
      Number.isInteger(m.ttl) && m.ttl>=5 && m.ttl<=3600,400,'bad_post')
    const ids=keys(r.members)
    check(ids.some(id=>this.person(id).status==='active'),403,'inactive')
    if(m.mode==='panel') {
      check(m.plan.length>=3 && r.members[m.plan.at(-1)]?.role==='editor',400,'need_editor')
    }
    if(m.mode==='audit') {
      check(m.plan.length===4 && ['research','review','review','editor'].every(
        (role,index)=>r.members[m.plan[index]]?.role===role),400,'need_reviewers')
    }
    if(m.parent!==null) {
      check(isID(m.parent))
      const ref=this.one('SELECT id,seq,who FROM messages WHERE id=? AND room=?',m.parent,r.id)
      check(ref && ids.every(bot=>this.person(bot).status!=='active'||this.canReference(r,ref,bot)),403,'private_reference')
    }
    const id=nowId()
    const until=Math.min(this.end,now+m.ttl*1000)
    if(m.plan.length) {
      check(until-now>=3000,410,'closing')
      const active=this.one(`SELECT count(*) AS n FROM jobs WHERE state IN ${ACTIVE}`).n
      check(active+m.plan.length<=32,429,'busy')
      let depends=null
      for(const [index,bot] of m.plan.entries()) {
        const p=this.person(bot)
        check(Object.hasOwn(r.members,bot) && r.members[bot].wake,403,'wake_denied')
        const {role}=r.members[bot]
        this.allowed(p,role,true)
        const job=nowId()
        if((m.mode==='panel'||m.mode==='audit') && index===m.plan.length-1) depends='all'
        this.sql.exec(`INSERT INTO jobs(id,root,room,position,bot,role,depends,state,until)
              VALUES(?,?,?,?,?,?,?,?,?)`,job,id,r.id,index,bot,role,depends,depends?'waiting':'queued',until)
        if(m.mode==='sequence'||(m.mode==='audit'&&index===0)) depends=job
      }
    }
    this.insert(r,{id,who:'me',role:'owner',kind:m.plan.length?'request':'note',body:m.body,
      parent:m.parent,root:id,data:m.plan.length?{mode:m.mode,until}:null},now)
    if(!m.plan.length) this.sql.exec("INSERT INTO note_state VALUES(?,?,?,?)",id,until,'queued',null)
    return {id,room:r.id}
  }
  manage(m,now) {
    if(m.op==='new') {
      check(exact(m,['op','key','title','kind','members']) && label(m.title) && ['dm','group'].includes(m.kind))
      check(Array.isArray(m.members) && m.members.length>0 && m.members.length<=8 &&
        (m.kind==='group' || m.members.length===1),400,'bad_members')
      check(this.one('SELECT COUNT(*) AS n FROM rooms').n<48,429,'room_limit')
      const members={}
      for(const x of m.members) {
        check(exact(x,['id','role','wake']) && !Object.hasOwn(members,x.id))
        this.allowed(this.person(x.id),x.role,x.wake)
        members[x.id]={role:x.role,wake:x.wake,publish:false,since:this.next()}
      }
      const id=nowId()
      this.sql.exec('INSERT INTO rooms VALUES(?,?,?,1,?,0,?,NULL)',id,m.title,m.kind,pack(members),now)
      return {room:id,rev:1}
    }
    if(m.op==='actor') {
      check(exact(m,['op','key','bot','status','name','previous']) && label(m.name,24) &&
        ['active','paused','revoked'].includes(m.status))
      const p=this.person(m.bot)
      check(m.previous===p.status && p.status!=='revoked',409,'actor_changed')
      check(!this.one('SELECT 1 FROM people WHERE name=? AND id<>?',m.name,m.bot),409,'name_in_use')
      if(m.status!==p.status) {
        this.record('status',now,{bot:p.id,old:p.status,to:m.status,by:'me'})
        for(const r of this.all('SELECT * FROM rooms').map(roomRow)) {
          if(!Object.hasOwn(r.members,p.id)) continue
          if(m.status==='revoked') this.record('rights',now,{room:r.id,bot:p.id,old:pack(r.members[p.id]),to:'null',by:'me'})
          // Pausing the runner leaves the identity in place, but blocks delivery
          // and invalidates the current chain. A revoked ID cannot be reactivated.
          this.stopRoom(r,now,'policy',p.id)
          if (m.status==='revoked') delete r.members[p.id]
          this.save(r,now)
        }
      }
      this.sql.exec('UPDATE people SET name=?,status=? WHERE id=?',m.name,m.status,p.id)
      return {bot:p.id,status:m.status}
    }
    const r=this.room(m.room)
    check(m.rev===r.rev,409,'room_changed')
    if(m.op==='edit') {
      check(exact(m,['op','key','room','rev','title','archived']) && label(m.title) && typeof m.archived==='boolean')
      if(!r.archived && m.archived) this.stopRoom(r,now,'archived')
      r.title=m.title
      r.archived=m.archived
    } else {
      check(!r.archived,409,'archived')
      if(m.op==='post') return this.post(r,m,now)
      if(m.op==='member') {
        const fields=['op','key','room','rev','bot','role','wake']
        check(exact(m,fields)||exact(m,[...fields,'publish'])||exact(m,[...fields,'publish','delegate']))
        const publish=m.publish??false, delegate=m.delegate??false
        check(typeof delegate==='boolean'&&(!delegate||(m.role!==null&&m.role!=='listen')),400,'delegate_denied')
        check(typeof publish==='boolean'&&(!publish||(m.role!==null&&m.role!=='listen')),400,'publish_denied')
        const bot=this.person(m.bot)
        const prev=r.members[bot.id]
        const log=to=>this.record('rights',now,{room:r.id,bot:bot.id,old:pack(prev??null),to:pack(to),by:'me'})
        if (m.role===null) {
          check(prev && r.kind==='group' && m.wake===false,400,'fixed_dm')
          log(null)
          this.stopRoom(r,now,'removed',bot.id)
          delete r.members[bot.id]
        } else {
          check(prev || (r.kind==='group' && keys(r.members).length<8),400,'fixed_dm')
          this.allowed(bot,m.role,m.wake)
          const next={role:m.role,wake:m.wake,publish,...(delegate?{delegate}:{}),since:prev?.since??this.next()}
          log(next)
          this.stopRoom(r,now,'policy')
          r.members[bot.id]=next
        }
      } else if(m.op==='pin') {
        check(exact(m,['op','key','room','rev','id']) && (m.id===null || isID(m.id)),400,'bad_pin')
        if(m.id!==null) {
          const candidate=this.one("SELECT data FROM messages WHERE room=? AND id=? AND kind='answer'",r.id,m.id)
          check(candidate && !unanswered.has(parse(candidate.data).type),400,'bad_pin')
        }
        r.pinned=m.id
      } else {
        check(m.op==='cancel' && exact(m,['op','key','room','rev','id']) && isID(m.id))
        const active=this.one(`SELECT 1 FROM jobs WHERE root=? AND room=? AND state IN ${ACTIVE}`,m.id,r.id)
        if(active) {
          this.closeWork(m.id,'owner',now)
          return {room:r.id,id:m.id}
        }
        const note=this.one("SELECT id FROM messages WHERE id=? AND room=? AND kind='note' AND who='me'",m.id,r.id)
        check(note,409,'already_final')
        this.cancelNote('me',m.id,now)
        return {room:r.id,id:m.id,state:'cancelled'}
      }
    }
    this.save(r,now)
    return {room:r.id,rev:r.rev+1}
  }
  cancelNote(who,id,now) {
    const meta=this.one('SELECT state FROM note_state WHERE msg=?',id)
    check(meta?.state==='queued',409,'already_final')
    this.sql.exec("UPDATE note_state SET state='cancelled',reason='cancelled' WHERE msg=?",id)
    this.record('cancelled',now,{msg:id,by:who})
    this.stopDelivery('cancelled',now,'msg=?',id)
  }
  cancelNotice(who,m,now) {
    // Only the authenticated publisher's original operation can name a notice.
    // No room, sender, recipient selection or access to the owner's job controls.
    check(exact(m,['op','key','id']) && isID(m.key) && isID(m.id),403,'owner_only')
    const evidence=this.noteEvidence(who,m.key)
    check(evidence?.answer.id===m.id,404,'notice_unavailable')
    const r=this.room(evidence.answer.room,who), member=r.members[who]
    check(this.holds(r,m.id,who),404,'notice_unavailable')
    check(!r.archived && member.publish===true && member.role!=='listen',403,'publish_denied')
    const result={id:m.id,state:'cancelled'}
    if(this.one("SELECT 1 FROM events WHERE msg=? AND kind='cancelled' AND by=?",m.id,who))
      return {...result,duplicate:true}
    check(evidence.state==='waiting',409,'already_final')
    // Older notices have no deadline row. Only a verified outstanding
    // delivery may acquire one, in this same cancellation transaction.
    this.sql.exec("INSERT OR IGNORE INTO note_state VALUES(?,?,?,?)",m.id,this.end,'queued',null)
    this.cancelNote(who,m.id,now)
    return result
  }
  notice(who,m,digest,now,original=digest) {
    // An explicit, room-scoped right to post a note. No plans, cross-posting or forwarding.
    check(isID(m.key),400,'need_key')
    // `sent` is the device's own clock. Older devices leave it out.
    // `parent` is only there on a reply. Neither field changes the digest of a note without it.
    const timed=Object.hasOwn(m,'sent'), reply=Object.hasOwn(m,'parent')
    const limited=Object.hasOwn(m,'ttl')
    check(!limited || Number.isInteger(m.ttl) && m.ttl>=5 && m.ttl<=3600,400,'bad_ttl')
    check(exact(m,['op','key','room','rev','body','data',...(timed?['sent']:[]),...(reply?['parent']:[]),
      ...(limited?['ttl']:[])]) && content(m.body,1200) &&
      (!timed || Number.isSafeInteger(m.sent) && m.sent>0))
    const r=this.room(m.room,who)
    const member=r.members[who]
    check(!r.archived && member.publish===true && member.role!=='listen',403,'publish_denied')
    if(m.data!==null) {
      check(member.role==='research' && exact(m.data,['type','metric','winner','records','source']) &&
        m.data.type==='facts' && ['score','ms','loss'].includes(m.data.metric) &&
        typeof m.data.source==='string' && /^fixture-[a-f0-9]{12}$/.test(m.data.source) &&
        typeof m.data.winner==='string' && /^LAB-[0-9]{3}$/.test(m.data.winner) &&
        Array.isArray(m.data.records) && m.data.records.length===3 && pack(m.data).length<=1200,400,'bad_report')
    }
    const key='note:'+who+':'+m.key
    const prior=this.one('SELECT digest,reply FROM journal WHERE id=?',key)
    if(prior) {
      check(prior.digest===digest,409,'key_conflict')
      return {...this.noteEvidence(who,m.key).answer,duplicate:true}
    }
    // After the replay lookup. A stored note must stay traceable when the room moves on.
    check(r.rev===m.rev,409,'room_changed')
    if(reply) {
      // Only mail this member's device signed for, in this conversation, since it joined. One answer for everything else.
      check(isID(m.parent) && this.holds(r,m.parent,who) &&
        !this.one('SELECT 1 FROM messages WHERE id=? AND who=?',m.parent,who),404,'reply_unavailable')
    }
    check(this.one("SELECT count(*) AS n FROM messages WHERE who=? AND kind='note'",who).n<32,429,'notice_limit')
    const id=nowId()
    if(timed) this.record('sent',m.sent,{msg:id,bot:who})
    this.insert(r,{id,who,role:member.role,kind:'note',body:m.body,data:m.data,parent:m.parent??null,root:id},now)
    // Legitimate, the owner may be the only reader, but it must never look like a delivery.
    // Say only that much. A count would tell the device which other members are paused.
    this.sql.exec('INSERT INTO notice_origin VALUES(?,?,?,?,?)',key,id,digest,original,this.noteSnapshot(id))
    const nobody=this.one('SELECT total FROM audience WHERE msg=?',id).total===0
    // Without an explicit limit keep the previous lifetime of the window.
    const until=limited?Math.min(this.end,now+m.ttl*1000):this.end
    if(!nobody) this.sql.exec("INSERT INTO note_state VALUES(?,?,?,?)",id,until,'queued',null)
    const result={room:r.id,id,...(nobody?{no_recipient:true}:{})}
    this.sql.exec('INSERT INTO journal VALUES(?,?,?,?,?,?)',key,digest,m.op,r.id,pack(result),now)
    return result
  }
  reviews(who,m,now) {
    // The device says from when on it takes delegated reviews. A new number each time, so no clock has to agree.
    // Work let in under an earlier number ends here, unless it was already told to start.
    check(exact(m,['op','epoch','bytes']) && (m.epoch===null ? m.bytes===null :
      isID(m.epoch) && Number.isInteger(m.bytes) && m.bytes>0 && m.bytes<=8192),400,'bad_opening')
    check(this.person(who).caps.includes('review'),403,'capability')
    const old=this.all(`SELECT root FROM jobs JOIN origins USING(root) WHERE bot=? AND epoch IS NOT ?
      AND (state='queued' OR (state='running' AND ${UNSTARTED}))`,who,m.epoch)
    for(const {root} of old) this.closeWork(root,'reopened',now)
    this.sql.exec('DELETE FROM openings WHERE bot=?',who)
    if(m.epoch) this.sql.exec('INSERT INTO openings VALUES(?,?,?)',who,m.epoch,m.bytes)
    return {epoch:m.epoch,closed:old.length}
  }
  delegate(who,m,digest,now) {
    // One member names one other for one review of these words. No plan, role, path or command comes from here.
    // `lock` belongs to the conversation that asks. Only its opposite, never stored here, can look the answer up.
    check(exact(m,['op','key','room','rev','to','body','ttl','sent','lock']) && isID(m.key) && content(m.body,1200) &&
      typeof m.to==='string' && Number.isSafeInteger(m.sent) && m.sent>0 && isSecret(m.lock) &&
      Number.isInteger(m.ttl) && m.ttl>=5 && m.ttl<=3600,400,'bad_delegation')
    const key='delegate:'+who+':'+m.key
    const prior=this.one('SELECT digest,reply FROM journal WHERE id=?',key)
    if(prior) {
      check(prior.digest===digest,409,'key_conflict')
      return {...parse(prior.reply),duplicate:true}
    }
    const r=this.room(m.room,who)
    const member=r.members[who]
    check(!r.archived && member.delegate===true && member.role!=='listen',403,'delegate_denied')
    check(r.rev===m.rev,409,'room_changed')
    // Every message reaches the whole room, so a third member would receive the request.
    check(keys(r.members).length===2,409,'pair_only')
    // Unknown, elsewhere, paused, not open for work or not turned on: the asker must not be able to tell which.
    const other=keys(r.members).find(id=>id!==who), target=r.members[other], p=this.person(other)
    const opening=this.one('SELECT epoch,bytes FROM openings WHERE bot=?',other)
    check(m.to===other && target.wake && target.role==='review' && p.status==='active' &&
      p.caps.includes('review') && opening,403,'target_unavailable')
    check(new TextEncoder().encode(pack(m.body)).length<=opening.bytes,413,'delegation_large')
    check(this.one("SELECT count(*) AS n FROM messages WHERE who<>'me' AND kind='request'").n<MAX_DELEGATIONS,429,'delegation_limit')
    check(this.one('SELECT count(*) AS n FROM journal').n<1800,429,'window_full')
    check(this.one(`SELECT count(*) AS n FROM jobs WHERE state IN ${ACTIVE}`).n<32,429,'busy')
    const id=nowId(), until=Math.min(this.end,now+m.ttl*1000)
    check(until-now>=3000,410,'closing')
    this.sql.exec(`INSERT INTO jobs(id,root,room,position,bot,role,depends,state,until)
      VALUES(?,?,?,0,?,'review',NULL,'queued',?)`,nowId(),id,r.id,other,until)
    this.sql.exec('INSERT INTO origins VALUES(?,?,?,NULL)',id,m.lock,opening.epoch)
    this.record('sent',m.sent,{msg:id,bot:who})
    this.insert(r,{id,who,role:member.role,kind:'request',body:m.body,data:{mode:'delegate',until,epoch:opening.epoch},root:id},now)
    const result={room:r.id,id}
    this.sql.exec('INSERT INTO journal VALUES(?,?,?,?,?,?)',key,digest,m.op,r.id,pack(result),now)
    return result
  }
  delegation(who,m,opened,now) {
    // For the asking conversation alone, by its own number. Any other gets the same answer as for no such number.
    // `opened` is the digest of m.open. Creates no work and tells no reason or other right.
    check(exact(m,['op','key','open']) && isID(m.key) && isSecret(m.open),400,'need_key')
    const prior=this.one('SELECT room,reply FROM journal WHERE id=?','delegate:'+who+':'+m.key)
    const id=prior&&parse(prior.reply).id
    const origin=id&&this.one('SELECT lock,returned FROM origins WHERE root=?',id)
    if(origin?.lock!==opened) return {status:'unknown'}
    const r=this.room(prior.room,who)
    const j=this.one(`SELECT bot,state,until,reply,${START} FROM jobs LEFT JOIN clearance c ON c.job=jobs.id
      LEFT JOIN refusals f ON f.job=jobs.id WHERE root=?`,id)
    const a=j.reply&&this.one('SELECT * FROM messages WHERE id=? AND seq>=?',j.reply,r.members[who].since)
    if(a&&!origin.returned) {
      this.sql.exec('UPDATE origins SET returned=? WHERE root=?',now,id)
      this.record('returned',now,{msg:id,bot:who})
    }
    // `returned` is the earlier time, null when this is the first answer to go back.
    return {status:'stored',id,room:r.id,to:j.bot,state:j.state,until:j.until,ran:j.acted??'no',returned:origin.returned,
      answer:a?{id:a.id,body:a.body,data:parse(a.data)}:null}
  }
  write(m,digest,now) {
    check(writable.has(m.op) && isID(m.key),400,'need_key')
    const prior=this.one('SELECT digest,reply FROM journal WHERE id=?',m.key)
    if(prior) {
      check(prior.digest===digest,409,'key_conflict')
      return {...parse(prior.reply),duplicate:true}
    }
    check(this.one('SELECT count(*) AS n FROM journal').n<1800,429,'window_full')
    const result=this.manage(m,now)
    this.sql.exec('INSERT INTO journal VALUES(?,?,?,?,?,?)',m.key,digest,m.op,result.room||null,pack(result),now)
    return result
  }
  rooms(who) {
    const mine=who==='me'
    const rooms=this.all('SELECT * FROM rooms ORDER BY archived,touched DESC,rowid DESC').map(roomRow)
      .filter(r=>mine || Object.hasOwn(r.members,who))
    // Private pins, earlier membership boundaries and the rights of others never leak.
    if(!mine) for(const r of rooms) {
      r.pinned=null
      for(const [id,b] of Object.entries(r.members)) if(id!==who) r.members[id]={role:b.role}
    }
    return rooms
  }
  view(who,m,online) {
    check(exact(m,['op','room','before']) && (m.room===null || isID(m.room)) &&
          (m.before===null || Number.isSafeInteger(m.before) && m.before>0))
    const mine=who==='me'
    const rooms=this.rooms(who)
    const inScope=new Set(rooms.flatMap(r=>keys(r.members)))
    const people=this.all('SELECT * FROM people ORDER BY rowid').filter(p=>mine || inScope.has(p.id))
      .map(p=>({...p,caps:parse(p.caps),online:p.status==='active' && online.includes(p.id)}))
    if(!mine) for(const p of people) if(p.id!==who) delete p.status
    const room=m.room===null?rooms[0]:rooms.find(r=>r.id===m.room)
    check(m.room===null || room,404,'room_unavailable')
    const out={who,rooms,people,room:room?.id??null,messages:[],jobs:[],delivery:[],next:null,until:this.end}
    if(mine) {
      out.pending=this.all(`SELECT room,root,bot,state,until FROM jobs WHERE state IN ${ACTIVE}
        ORDER BY rowid`)
    }
    if(!room) return out
    const visible=mine?'':' AND seq>=? AND (who=? OR EXISTS (SELECT 1 FROM delivery WHERE bot=? AND msg=messages.id AND acked IS NOT NULL))'+
      // A member's own requests are delegations. They belong to one conversation, not to everyone who holds this credential.
      " AND NOT (who=? AND kind='request')"
    const params=mine?[]:[room.members[who].since,who,who,who]
    const msgs=this.all(`SELECT * FROM messages WHERE room=? AND seq<? ${visible} ORDER BY seq DESC LIMIT 61`,
      room.id,m.before??Number.MAX_SAFE_INTEGER,...params)
    if(msgs.length>60) {
      msgs.pop()
      out.next=msgs.at(-1).seq
    }
    const noteStates=new Map()
    if(msgs.length) {
      const vars=msgs.map(()=>'?').join(',')
      for(const n of this.all(`SELECT msg,until,state,reason FROM note_state WHERE msg IN (${vars})`,
        ...msgs.map(x=>x.id))) noteStates.set(n.msg,n)
    }
    out.messages=msgs.reverse().map(m=>{
      const row=mine?msgRow(m):this.shown(room,m,who), note=noteStates.get(m.id)
      // Device notices expose only the existing aggregate receipt to the sender.
      if(note && (mine || m.who==='me')) Object.assign(row,{until:note.until,state:note.state,reason:note.reason})
      return row
    })
    if (mine && room.pinned) {
      out.highlight=msgRow(this.one('SELECT * FROM messages WHERE room=? AND id=?',room.id,room.pinned))
    }
    if(msgs.length) {
      const ids=msgs.map(x=>x.id)
      const vars=ids.map(()=>'?').join(',')
      // A member learns that another one took the work, not when it was cleared or began.
      out.jobs=mine?this.branches(`j.root IN (${vars})`,...ids):this.all(`SELECT id,root,position,bot,role,state,until,lease,finished,reply,reason,${START}
        FROM jobs LEFT JOIN clearance c ON c.job=jobs.id LEFT JOIN refusals f ON f.job=jobs.id WHERE root IN (${vars}) ORDER BY jobs.rowid`,...ids)
        .map(({cleared,began,start,refused,unused_at,acted,door,...j})=>j.bot===who?{...j,cleared,began,start,refused,unused_at,acted,...shownDoor({door,refused,unused_at,began})}:
          {...j,reply:j.reply&&this.holds(room,j.reply,who)?j.reply:null})
      if(mine) {
        out.delivery=this.all(`SELECT msg,bot,acked FROM delivery WHERE msg IN (${vars})`,...ids)
        out.stopped=this.all(`SELECT msg,bot,reason,at FROM stopped WHERE msg IN (${vars}) ORDER BY rowid`,...ids)
        const events=this.all(`SELECT * FROM events WHERE msg IN (${vars}) ORDER BY seq`,...ids)
        const rights=this.all(`SELECT * FROM events WHERE msg IS NULL AND (room=? OR kind='status') ORDER BY seq`,room.id)
        const since=Number(this.one("SELECT value FROM flags WHERE id='events_since'").value)
        const of=(rows,m)=>rows.filter(x=>x.msg===m.id)
        for(const m of out.messages) if(m.kind!=='answer') m.timeline=this.timeline(m,{events:of(events,m),rights,jobs:out.jobs.filter(j=>j.root===m.id),
          delivery:of(out.delivery,m),stopped:of(out.stopped,m),note:noteStates.get(m.id),since})
        for(const m of out.messages) m.receipt=this.receipt(m.id,noteStates.get(m.id),
          out.delivery.filter(d=>d.msg===m.id),out.stopped.filter(d=>d.msg===m.id),of(events,m))
      }
    }
    return out
  }
  branches(where,...args) {
    return this.all(`SELECT j.id,j.root,j.position,j.bot,j.role,j.state,j.until,j.lease,j.finished,
      j.reply,j.reason,j.resultHash,${START},q.created AS sent,d.acked,json_extract(a.data,'$.type') AS answer
      FROM jobs j JOIN messages q ON q.id=j.root LEFT JOIN delivery d ON d.msg=j.root AND d.bot=j.bot
      LEFT JOIN clearance c ON c.job=j.id LEFT JOIN refusals f ON f.job=j.id LEFT JOIN messages a ON a.id=j.reply WHERE ${where} ORDER BY j.rowid`,...args)
      .map(({sent,acked,answer,...j})=>{
        const {resultHash,...job}=j
        Object.assign(job,shownDoor(j))
        return {...job,progress:progress(j,{sent,acked,answer})}
      })
  }
  work() {
    // Window totals. The gateway only knows a start the device reported, so its own record decides.
    return this.one(`SELECT count(*) AS jobs,count(started) AS claims,count(c.cleared) AS clearances,
      count(c.began) AS starts_reported,count(CASE WHEN started IS NOT NULL AND c.job IS NULL THEN 1 END) AS starts_unrecorded,
      count(CASE WHEN f.acted<>'no' THEN 1 END) AS results_refused
      FROM jobs LEFT JOIN clearance c ON c.job=jobs.id LEFT JOIN refusals f ON f.job=jobs.id`)
  }
  pending(who) {
    const rows=this.all(`SELECT m.* FROM delivery d JOIN messages m ON d.msg=m.id
      WHERE d.bot=? AND d.acked IS NULL ORDER BY m.seq LIMIT 24`,who)
    // The oldest go first, so an original that is still waiting is always in the same push as its reply.
    const beside=rows.map(m=>m.id), rooms=new Map()
    const room=id=>rooms.get(id)??rooms.set(id,this.room(id,who)).get(id)
    // The job list spans the entire window, but this delivery contains only the oldest page.
    // Do not announce a later request by its number before the device gets the request itself.
    const work=this.all(`SELECT j.id,j.root,j.room,j.state,d.acked FROM jobs j
      JOIN delivery d ON d.msg=j.root AND d.bot=j.bot
      WHERE j.bot=? AND j.state IN ('queued','running') ORDER BY j.rowid`,who)
      .filter(j=>j.acked!==null||beside.includes(j.root)).map(({acked,...job})=>job)
    return {event:'inbox',messages:rows.map(m=>this.shown(room(m.room),m,who,beside)),jobs:work}
  }
  ack(who,m,now) {
    check(exact(m,['op','ids']) && Array.isArray(m.ids) && m.ids.length>0 && m.ids.length<=24 && m.ids.every(isID))
    for(const id of m.ids) {
      const d=this.one('SELECT acked FROM delivery WHERE msg=? AND bot=?',id,who)
      check(d,403,'not_deliverable')
      if(d.acked===null) {
        this.sql.exec('UPDATE delivery SET acked=? WHERE msg=? AND bot=?',now,id,who)
        this.record('ack',now,{msg:id,bot:who})
        this.sql.exec(`UPDATE note_state SET state='delivered',reason=NULL
          WHERE msg=? AND state='queued'
          AND NOT EXISTS (SELECT 1 FROM delivery WHERE msg=? AND acked IS NULL)`,id,id)
      }
    }
    const more=!!this.one('SELECT 1 FROM delivery WHERE bot=? AND acked IS NULL LIMIT 1',who)
    return {acked:m.ids.length,more}
  }
  run(who,m,hash,now) {
    const finish=m.op==='finish', base=['op','job','attempt']
    check((finish?exact(m,[...base,'outcome','result'])||
        (exact(m,[...base,'outcome','result','began']) && Number.isSafeInteger(m.began) && m.began>0):
      exact(m,base)||(m.op==='claim' && m.guarded===true && (exact(m,[...base,'guarded'])||
        (exact(m,[...base,'guarded','session']) && (m.session===true || isID(m.session)))))) &&
      isID(m.job) && isID(m.attempt))
    const j=this.one('SELECT * FROM jobs WHERE id=? AND bot=?',m.job,who)
    check(j,403,'not_assigned')
    // Proof for a device killed around its question: this claim is over and was never told yes.
    check(m.op!=='claim' || j.attempt!==m.attempt || ['queued','running'].includes(j.state) ||
      !this.one('SELECT 1 FROM clearance WHERE job=? AND cleared IS NULL',j.id),409,'never_cleared')
    const r=this.room(j.room,who)
    const member=r.members[who]
    check(!r.archived && member.wake && member.role===j.role,403,'policy')
    this.allowed(this.person(who),member.role,true)
    if(finish && j.resultHash) {
      check(j.resultHash===hash && j.attempt===m.attempt,409,'already_final')
      return {id:j.reply,state:j.state,duplicate:true}
    }
    check(['queued','running'].includes(j.state) && j.until>now &&
      (j.lease===null || j.lease>now),409,'unavailable')
    check(j.attempt===null || j.attempt===m.attempt,409,'claimed')
    const q=this.one('SELECT * FROM messages WHERE id=?',j.root)
    check(q.seq>=member.since && this.one('SELECT 1 FROM delivery WHERE msg=? AND bot=? AND acked IS NOT NULL',j.root,who),
      409,'ack_required')
    const guard=this.one('SELECT cleared FROM clearance WHERE job=?',j.id)
    if(parse(q.data).mode==='delegate') {
      // Only a device that opens a separate session may take it. An older one would answer from its sample.
      check(m.op!=='claim' || isID(m.session),409,'session_required')
      // Only under the number it was let in with. Work that was already told to start may still be asked about.
      const epoch=this.one('SELECT epoch FROM origins WHERE root=?',j.root)?.epoch
      check(finish || m.op==='claim' && guard?.cleared || epoch && (m.op==='start' || m.session===epoch) &&
        this.one('SELECT epoch FROM openings WHERE bot=?',who)?.epoch===epoch,409,'review_closed')
      // Every change of rights already ends the work. Ask again anyway at the two moments that count.
      check(finish || r.members[q.who]?.delegate===true && this.person(q.who).status==='active',403,'policy')
    } else check(m.session===undefined,409,'not_delegated')
    if(m.op==='start') {
      // The right was checked again above, for this claim. The lease is neither renewed nor extended.
      check(guard && j.state==='running' && j.attempt===m.attempt,409,'unavailable')
      const left=j.lease-now
      check(left>=MIN_LEFT_MS,409,'lease_ending')
      this.sql.exec('DELETE FROM refusals WHERE job=?',j.id)
      if(guard.cleared===null) {
        this.sql.exec('UPDATE clearance SET cleared=? WHERE job=?',now,j.id)
        this.record('clear',now,{msg:j.root,bot:who})
      }
      return {id:j.id,lease:j.lease,left}
    }
    // Once promised, no start may skip the question.
    check(!guard || (finish?guard.cleared!==null:m.guarded),409,'start_required')
    if(!finish) {
      // A running device repeats its claim before a later step, once its last yes is over 10 ms old, to learn whether it still holds. Keep that free of writes.
      if(j.state==='queued') {
        // Only with the claim itself. Work claimed by an older device may already have run.
        if(m.guarded) this.sql.exec('INSERT OR IGNORE INTO clearance VALUES(?,NULL,NULL)',j.id)
        this.sql.exec("UPDATE jobs SET state='running',attempt=?,started=?,lease=? WHERE id=?",
          m.attempt,now,Math.min(j.until,now+120000),j.id)
        this.record('claim',now,{msg:j.root,bot:who})
      }
      // In the two-reviewer plan each review receives only the original research.
      // Even after a reconnect the other review will not enter its model input.
      const paired=parse(q.data).mode==='audit' && j.role==='review'
      const before=this.all(`SELECT m.* FROM messages m JOIN jobs j ON j.reply=m.id
        WHERE j.root=? AND j.position<? AND j.state='done' AND m.seq>=?
        AND (?=0 OR j.id=?) ORDER BY j.position`,j.root,j.position,member.since,+paired,j.depends)
      const quote=q.parent?this.one('SELECT * FROM messages WHERE id=? AND room=? AND seq>=?',q.parent,r.id,member.since):null
      const given=this.canReference(r,quote,who)?quote:null, beside=[q,given,...before].filter(Boolean).map(x=>x.id)
      return {id:j.id,role:j.role,room:j.room,question:this.shown(r,q,who,beside),quote:given?this.shown(r,given,who,beside):null,
        previous:j.depends?before.map(x=>this.shown(r,x,who,beside)):[],lease:j.lease??Math.min(j.until,now+120000),
        ...(guard?{cleared:guard.cleared}:{})}
    }
    check(j.state==='running' && j.lease>now,409,'unavailable')
    check(['done','failed','unknown'].includes(m.outcome))
    let reply=null
    if(m.outcome==='done') {
      check(exact(m.result,['body','data']) && content(m.result.body,1400) && isObject(m.result.data) &&
        pack(m.result.data).length<=2400,400,'bad_result')
      reply=nowId()
      const parent=j.depends && j.depends!=='all'?this.one("SELECT reply FROM jobs WHERE id=? AND state='done'",j.depends)?.reply:j.root
      check(parent,409,'missing_parent')
      this.insert(r,{id:reply,who,role:j.role,kind:'answer',body:m.result.body,
        data:m.result.data,parent,root:j.root},now,parse(q.data).mode!=='delegate')
    } else check(m.result===null)
    this.sql.exec('UPDATE jobs SET state=?,finished=?,reply=?,resultHash=? WHERE id=?',
      m.outcome,now,reply,hash,j.id)
    this.record('submit',now,{msg:j.root,bot:who,to:m.outcome})
    if(m.began) this.sql.exec('UPDATE clearance SET began=? WHERE job=?',m.began,j.id)
    const noBasis=reply && unanswered.has(m.result.data.type)
    if(!reply || noBasis) {
      // Keep independent siblings running. No model should be woken to repeat an absence of evidence.
      this.sql.exec("UPDATE jobs SET state='skipped',reason=?,finished=? WHERE root=? AND state='waiting'",
        noBasis?'no_evidence':'previous_failed',now,j.root)
      this.ended(j.root,now)
    } else {
      this.sql.exec("UPDATE jobs SET state='queued' WHERE depends=? AND state='waiting'",j.id)
      if(!this.one("SELECT 1 FROM jobs WHERE root=? AND (depends IS NULL OR depends!='all') AND state!='done'",j.root)) {
        this.sql.exec("UPDATE jobs SET state='queued' WHERE root=? AND depends='all' AND state='waiting'",j.root)
      }
    }
    return {id:reply,state:m.outcome}
  }
  noteSnapshot(id) {
    const row=this.one('SELECT * FROM messages WHERE id=?',id)
    return row && pack([row.seq,row.room,row.who,row.kind,row.role,row.body,row.data,row.parent,row.root,row.created])
  }
  noteEvidence(who,key,owner=false) {
    const operation='note:'+who+':'+key
    const prior=this.one('SELECT * FROM journal WHERE id=?',operation)
    const origin=this.one('SELECT * FROM notice_origin WHERE operation=?',operation)
    if(!prior && !origin) return null
    if(prior && !owner && !Object.hasOwn(this.room(prior.room).members,who)) return null
    const answer=prior&&parse(prior.reply)
    const id=answer?.id
    check(origin && prior?.op==='notice' && isID(id) && origin.msg===id && prior.digest===origin.digest &&
      answer.room===prior.room && origin.snapshot===this.noteSnapshot(id) &&
      this.one("SELECT 1 FROM messages WHERE id=? AND room=? AND who=? AND kind='note' AND root=? AND created=?",
        id,prior.room,who,id,prior.at),409,'incomplete_receipt')
    const delivery=this.all('SELECT bot,acked FROM delivery WHERE msg=?',id)
    const stopped=this.all('SELECT bot,reason,at FROM stopped WHERE msg=?',id)
    const events=this.all('SELECT * FROM events WHERE msg=?',id)
    const receipt=this.receipt(id,null,delivery,stopped,events)
    check(receipt.total!==null && (receipt.total===0?answer.no_recipient===true:!Object.hasOwn(answer,'no_recipient')),
      409,'incomplete_receipt')
    return {answer,digest:origin.original,state:receipt.state}
  }
  mine(who,m) {
    const verify=Object.hasOwn(m,'verify')
    check(exact(m,verify?['op','key','verify']:['op','key']) && isID(m.key))
    const evidence=this.noteEvidence(who,m.key)
    if(!evidence) return {status:'unknown'}
    const {answer:{id,room},state,digest}=evidence
    // No recipient list, count, stop reason or original digest leaves the gateway.
    const delivery={waiting:'waiting',all:'delivered'}[state]??'stopped'
    const {parent}=this.shown(this.room(room),this.one('SELECT * FROM messages WHERE id=?',id),who)
    if(verify) {
      const v=m.verify
      check(isObject(v)&&isSecret(v.original)&&exact(v,['id','delivery','original','parent'])&&v.id===id&&v.delivery===delivery&&
        v.original===digest&&v.parent===(parent??null),409,'incomplete_receipt')
      return {status:'verified'}
    }
    return {status:'stored',id,delivery,...(parent?{parent}:{})}
  }
  refused(who,m,reason,now) {
    // A refused result does not mean that nothing ran. A device that asks to start has not acted yet.
    if(!isID(m.job) || !isID(m.attempt)) return false
    const j=this.one(`SELECT c.cleared FROM jobs JOIN clearance c ON c.job=jobs.id
      WHERE id=? AND bot=? AND attempt=? AND resultHash IS NULL`,m.job,who,m.attempt)
    if(!j || j.cleared===null || ['ack_required','invalid_request'].includes(reason)) return false
    const began=m.op==='finish' && Number.isSafeInteger(m.began) && m.began>0
    if(began) this.sql.exec('UPDATE clearance SET began=coalesce(began,?) WHERE job=?',m.began,m.job)
    this.sql.exec('INSERT OR IGNORE INTO refusals VALUES(?,?,?,?)',m.job,now,reason,
      m.op==='start'?'no':began?'yes':'unknown')
    // The proof that nothing ran can arrive after the deadline. Then the job expired, its outcome is not unknown.
    const late=m.op==='start' && this.one("SELECT root FROM jobs WHERE id=? AND state='unknown' AND reason='timeout'",m.job)
    if(late) {
      this.sql.exec("UPDATE jobs SET state='expired' WHERE id=?",m.job)
      this.sql.exec("UPDATE events SET new='expired' WHERE kind='end' AND msg=? AND bot=? AND new='unknown'",late.root,who)
      if(!this.one("SELECT 1 FROM jobs WHERE root=? AND state='unknown'",late.root))
        this.sql.exec("UPDATE jobs SET reason='previous_failed' WHERE root=? AND state='skipped' AND reason='previous_unknown'",late.root)
    }
    return true
  }
  /** The device says that nothing more will start under this claim, and what had. Kept once, for work that has ended.
   * Paused and revoked members may say it too. They learn nothing but their own number and whether it is on record. */
  door(who,m,now) {
    const fields=['op','job','attempt',...STEPS,'open','doubt','basis','saved',...(isObject(m) && 'v' in m?['v']:[])]
    // A device that names version 2 is refused by the two gateways that took such a word for more than evidence.
    check((!fields.includes('v') || m.v===2) && (exact(m,fields)||exact(m,[...fields,'began'])) &&
      isID(m.job) && isID(m.attempt) && doorFault(m,null,null)!=='invalid_request')
    check(!this.one("SELECT 1 FROM flags WHERE id='closed'"),410,'closed')
    const j=this.one(`SELECT j.state,c.cleared,c.began,q.data FROM jobs j JOIN clearance c ON c.job=j.id JOIN messages q ON q.id=j.root
      WHERE j.id=? AND j.bot=? AND j.attempt=? AND j.resultHash IS NULL`,m.job,who,m.attempt)
    // A review runs in a process of its own. The order of steps in this one proves nothing about it.
    if(!j || j.cleared===null || parse(j.data)?.mode==='delegate') return false
    check(j.state!=='running',409,'not_ended')
    if(!['cancelled','expired','unknown'].includes(j.state)) return false
    // Evidence of a stop, and nothing else. What the job, its times, its refusal and the steps after it say was written by
    // others and stays as it is, whatever this word claims. Its own row has a key that no job can have.
    const key='door:'+m.job, kept=this.one('SELECT cause FROM refusals WHERE job=?',key)
    const told=this.one('SELECT acted FROM refusals WHERE job=?',m.job)?.acted
    const word=Object.fromEntries([...STEPS,'open','doubt','basis','saved',...('began' in m?['began']:[])].map(k=>[k,m[k]]))
    if(kept) {
      // Taken by a gateway that did not compare. It is neither confirmed now nor replaced, the original stays for whoever looks.
      const first=doorOf(kept.cause)
      check(!doorFault(first,told,j.began),409,'door_mismatch')
      return pack({...first,at:now})===pack({...word,at:now})
    }
    check(!doorFault(word,told,j.began),409,'door_mismatch')
    this.sql.exec("INSERT INTO refusals VALUES(?,?,?,'unknown')",key,now,pack({door:{...word,at:now}}))
    return 'new'
  }
  handle(who,m,hash,now,online,original) {
    this.authenticate(who)
    check(isObject(m) && typeof m.op==='string')
    if(m.op==='view') return this.view(who,m,online)
    if(who==='me') {
      if(m.op==='receipt' && Object.hasOwn(m,'bot')) {
        // A device note by its original number. Exact match, owner only, no body and no write.
        check(isID(m.key),400,'need_key')
        check(exact(m,['op','key','bot']))
        const evidence=this.noteEvidence(this.person(m.bot).id,m.key,true)
        return evidence?{status:'stored',answer:evidence.answer}:{status:'unknown'}
      }
      if(m.op==='receipt') {
        check(exact(m,['op','key','digest']) && isID(m.key) && isSecret(m.digest))
        const prior=this.one('SELECT digest,reply FROM journal WHERE id=?',m.key)
        if(!prior) return {status:'unknown'}
        check(prior.digest===m.digest,409,'key_conflict')
        return {status:'stored',answer:parse(prior.reply)}
      }
      if(m.op==='close') {
        check(exact(m,['op','space']) && m.space===this.one("SELECT value FROM flags WHERE id='space'").value)
        for(const table of ['messages','delivery','stopped','audience','recipients','notice_origin','rooms','jobs','people','journal','note_state','clearance','refusals','events','openings','origins']) this.sql.exec('DELETE FROM '+table)
        this.sql.exec("DELETE FROM flags WHERE id='mac_web'")
        this.sql.exec("INSERT OR REPLACE INTO flags VALUES('closed','1')")
        return {closed:true}
      }
      return this.write(m,hash,now)
    }
    if(m.op==='delegate') return this.delegate(who,m,hash,now)
    if(m.op==='delegation') return this.delegation(who,m,hash,now)
    if(m.op==='reviews') return this.reviews(who,m,now)
    if(m.op==='cancel') return this.cancelNotice(who,m,now)
    if(m.op==='notice') return this.notice(who,m,hash,now,original)
    if(m.op==='ack') return this.ack(who,m,now)
    if(m.op==='receipt' && !Object.hasOwn(m,'digest') && !Object.hasOwn(m,'bot')) return this.mine(who,m)
    check(['claim','start','finish'].includes(m.op),403,'owner_only')
    return this.run(who,m,hash,now)
  }
}
