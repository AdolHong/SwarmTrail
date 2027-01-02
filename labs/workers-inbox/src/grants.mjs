/** Who may contact and who may ask to wake: requests, grants with their versions, limits, and on which grant each thing was handed
 * over. The rules are those of ../../m3_rules/approvals, and its model.py is the reference. ../GRANTS.md says what is built of it.
 * All calls run synchronously on the storage of the gateway. Nothing here reads a clock: whoever calls says what time it is.
 */
import {check,exact,isID,isObject} from './shared.mjs'

export const OWNER='owner'
// How long a wake that was let go may still be handed to an assistant. Fixed by ../connector/PROTOCOL.md, and the Connector keeps to it
// on its own clock. Here it only says what may still start.
export const VALID=30_000
// Two rights to wake, each asked for and granted alone: hand a letter to a session that is there, or ask for a new one.
export const ACTIONS=['contact','wake.session','wake.new']
// In the rules, but not built. Whoever asks for one of these is told so, and nothing is ever allowed by it.
const LATER=['read','forward','observe.collect','observe.query','observe.subscribe']
const LATER_EVENTS=['approvers','role','assign','leave','lost','found']
const LAYERS=['owner','space','local']
const OPEN="('pending','granted','spent')", LIVE="('granted','spent')"
const KEPT=200                  // Lines of history for one request. What comes after that still counts, it is only not written down.
const PAGE=100

const pack=JSON.stringify, parse=JSON.parse
const name=x=>typeof x==='string' && x.length>0 && x.length<=80 && x.trim()===x && !x.includes('*')
const count=x=>x===null || Number.isSafeInteger(x) && x>0
const bounds=(x,more)=>exact(x,[...more,'resources','until','uses']) && Array.isArray(x.resources) && x.resources.length>0 && x.resources.length<=32 &&
  x.resources.every(name) && count(x.until) && count(x.uses)
const PLACE=['space','subject','object','action']
const place=x=>['space','subject','object'].every(k=>name(x[k])) && x.subject!==x.object
const sorted=x=>[...new Set(x)].sort()
const least=(...all)=>{ const x=all.filter(v=>v!==null); return x.length?Math.min(...x):null }
// The merge key: all of the content. Only order and repetition of the resources do not matter.
const mark=w=>pack([w.space,w.subject,w.object,w.action,sorted(w.resources),w.until,w.uses])
const SHAPE={apply:['request','want'],approve:['request'],reject:['request'],revoke:['request'],withdraw:['request'],
  limit:['layer',...PLACE,'allow'],remove:['who'],use:['use','ask','until'],deliver:['use'],cancel:['use'],tick:[]}

/** What is wrong with an event, or null. */
function wrong(e) {
  if(!isObject(e)) return 'bad_event'
  if(LATER_EVENTS.includes(e.do)) return 'not_supported'
  if(!Object.hasOwn(SHAPE,e.do)) return 'bad_event'
  const fields=['do','at','by',...SHAPE[e.do]]
  if(!exact(e,Object.hasOwn(e,'via')?[...fields,'via']:fields) || !Number.isSafeInteger(e.at) || e.at<0 || !name(e.by)) return 'bad_event'
  if(Object.hasOwn(e,'via') && !name(e.via)) return 'bad_event'
  const about=e.do==='apply'?e.want:e.do==='use'?e.ask:e.do==='limit'?e:null
  if(about) {
    if(!isObject(about)) return 'bad_event'
    if(LATER.includes(about.action)) return 'not_supported'
    if(!ACTIONS.includes(about.action) || !place(about)) return 'bad_event'
  }
  const ok={apply:()=>name(e.request) && !e.request.includes('/') && bounds(e.want,PLACE),
    use:()=>name(e.use) && exact(e.ask,[...PLACE,'resource']) && name(e.ask.resource) && e.until!==null && count(e.until),
    limit:()=>LAYERS.includes(e.layer) && (e.allow===null || bounds(e.allow,[])),tick:()=>true}[e.do]
  return (ok?ok():SHAPE[e.do].every(k=>name(e[k])))?null:'bad_event'
}

export class Grants {
  /** `all` and `run` send one statement to the storage. `whole` runs a function as one transaction, or not at all. */
  constructor({all,run,whole,fresh=()=>crypto.randomUUID().replaceAll('-','')}) {
    Object.assign(this,{all,run,whole,fresh})
  }
  static tables=[
    `CREATE TABLE IF NOT EXISTS grant_requests (seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, space TEXT NOT NULL,
      subject TEXT NOT NULL, object TEXT NOT NULL, action TEXT NOT NULL, want TEXT NOT NULL, mark TEXT NOT NULL, status TEXT NOT NULL,
      ends INTEGER, version INTEGER NOT NULL DEFAULT 0, used INTEGER NOT NULL DEFAULT 0, made INTEGER NOT NULL, by TEXT, via TEXT,
      approved INTEGER, closed INTEGER, denied INTEGER NOT NULL DEFAULT 0)`,
    `CREATE INDEX IF NOT EXISTS grant_places ON grant_requests(space,subject,object,action,seq)`,
    `CREATE INDEX IF NOT EXISTS grant_ends ON grant_requests(ends) WHERE status IN ${OPEN}`,
    `CREATE TABLE IF NOT EXISTS grant_numbers (id TEXT PRIMARY KEY, request TEXT NOT NULL) WITHOUT ROWID`,
    `CREATE TABLE IF NOT EXISTS grant_versions (request TEXT NOT NULL, version INTEGER NOT NULL, at INTEGER NOT NULL, resources TEXT NOT NULL,
      until INTEGER, uses INTEGER, PRIMARY KEY(request,version)) WITHOUT ROWID`,
    `CREATE TABLE IF NOT EXISTS grant_limits (layer TEXT NOT NULL, space TEXT NOT NULL, subject TEXT NOT NULL, object TEXT NOT NULL,
      action TEXT NOT NULL, allow TEXT NOT NULL, PRIMARY KEY(layer,space,subject,object,action)) WITHOUT ROWID`,
    `CREATE TABLE IF NOT EXISTS grant_uses (seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, space TEXT NOT NULL,
      subject TEXT NOT NULL, object TEXT NOT NULL, action TEXT NOT NULL, resource TEXT NOT NULL, until INTEGER NOT NULL, request TEXT,
      version INTEGER, status TEXT NOT NULL, why TEXT NOT NULL, let_in INTEGER NOT NULL, at INTEGER, standing TEXT, claim TEXT, turn INTEGER,
      ended INTEGER, reason TEXT, next INTEGER, whose TEXT)`,
    `CREATE INDEX IF NOT EXISTS grant_waiting ON grant_uses(until) WHERE status='waiting'`,
    `CREATE UNIQUE INDEX IF NOT EXISTS grant_turns ON grant_uses(turn) WHERE turn IS NOT NULL`,
    `CREATE INDEX IF NOT EXISTS grant_woken ON grant_uses(ended) WHERE status='delivered' AND action<>'contact'`,
    `CREATE INDEX IF NOT EXISTS grant_used ON grant_uses(request,status)`,
    `CREATE TABLE IF NOT EXISTS grant_removed (who TEXT PRIMARY KEY, at INTEGER NOT NULL) WITHOUT ROWID`,
    `CREATE TABLE IF NOT EXISTS grant_history (seq INTEGER PRIMARY KEY, request TEXT NOT NULL, at INTEGER NOT NULL,
      what TEXT NOT NULL, result TEXT NOT NULL, by TEXT NOT NULL, via TEXT)`,
    `CREATE INDEX IF NOT EXISTS grant_story ON grant_history(request,seq)`,
    `CREATE TABLE IF NOT EXISTS grant_clock (id INTEGER PRIMARY KEY CHECK(id=1), now INTEGER NOT NULL)`]
  create() { for(const q of Grants.tables) this.run(q) }
  /** For good, together with the pairing it belongs to, at most so many rows at a time. True once nothing is left. */
  clear(most=Number.MAX_SAFE_INTEGER) {
    for(const [t,key] of Object.entries({uses:'seq',history:'seq',versions:'request,version',numbers:'id',requests:'seq',limits:'layer,space,subject,object,action',removed:'who',clock:'id'})) {
      const part=`(SELECT ${key} FROM grant_${t} LIMIT ?)`, {n}=this.one('SELECT count(*) AS n FROM '+part,most)
      if(n) this.run(`DELETE FROM grant_${t} WHERE (${key}) IN ${part}`,most)
      most-=n
      if(this.one(`SELECT 1 FROM grant_${t} LIMIT 1`)) return false
    }
    return true
  }
  one(q,...args) { return this.all(q,...args)[0]??null }

  /** One event, all of it or nothing. Gives the one word that the reference gives. */
  step(e) { return this.whole(()=>this.take(e)) }
  /** The same inside a transaction that the caller has open. */
  take(e) {
    const no=wrong(e)
    if(no) return no
    this.sweep(e.at)
    const result=this.one('SELECT 1 FROM grant_removed WHERE who=?',e.by)?'not_yours':this[e.do](e)
    this.sweep(e.at)
    return result
  }
  tick() { return 'ok' }
  now() { return this.one('SELECT now FROM grant_clock')?.now??0 }

  /** Ends what is over. A clock that goes back gives nobody more time. */
  sweep(at) {
    const before=this.now(), now=Math.max(before,at)
    if(now>before) this.run('INSERT INTO grant_clock VALUES(1,?) ON CONFLICT(id) DO UPDATE SET now=excluded.now',now)
    for(const r of this.all(`SELECT id FROM grant_requests WHERE status IN ${OPEN} AND ends<=?`,now)) this.end(r.id,'expired')
    this.run("UPDATE grant_uses SET status='expired',why='own_term',ended=until WHERE status='waiting' AND until<=?",now)
    // A note was let in once and for all. Anything else needs its grant until the moment it is handed over.
    for(const u of this.all(`SELECT u.id,u.resource,r.status,v.resources FROM grant_uses u JOIN grant_requests r ON r.id=u.request
      JOIN grant_versions v ON v.request=r.id AND v.version=r.version WHERE u.status='waiting' AND u.action<>'contact'`))
      if(!['granted','spent'].includes(u.status) || !parse(u.resources).includes(u.resource))
        this.run("UPDATE grant_uses SET status='stopped',why=?,ended=? WHERE id=?",u.status,now,u.id)
  }

  // Requests
  request(number) { return this.one('SELECT r.* FROM grant_numbers n JOIN grant_requests r ON r.id=n.request WHERE n.id=?',number) }
  end(id,status,by='gateway',via=null) {
    this.run('UPDATE grant_requests SET status=?,closed=? WHERE id=?',status,this.now(),id)
    if(by==='gateway') this.note(id,'end',status,by,via)
  }
  note(request,what,result,by,via) {
    if(this.one('SELECT count(*) AS n FROM grant_history WHERE request=?',request).n>=KEPT) return
    this.run('INSERT INTO grant_history(request,at,what,result,by,via) VALUES(?,?,?,?,?,?)',request,this.now(),what,result,by,via??null)
  }
  apply({request:n,want:w,by,via}) {
    if(by!==w.subject) return 'not_yours'
    return this.ask(n,w,by,via)
  }
  ask(n,w,by,via) {
    const known=this.request(n), m=mark(w)
    if(known) return known.mark===m?'known':'number_used'
    if(this.one('SELECT 1 FROM grant_removed WHERE who IN (?,?)',w.object,w.subject)) return 'removed'
    if(w.until!==null && this.now()>=w.until) return 'too_late'
    // Waiting, or granted and still exactly what was asked: the first version has never been cut.
    const first=this.one(`SELECT id FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND mark=? AND
      (status='pending' OR status='granted' AND version=1) ORDER BY seq`,w.space,w.subject,w.object,w.action,m)
    this.run('INSERT INTO grant_numbers VALUES(?,?)',n,first?.id??n)
    if(first) { this.note(first.id,'apply','merged',by,via); return 'merged' }
    this.run('INSERT INTO grant_requests(id,space,subject,object,action,want,mark,status,ends,made) VALUES(?,?,?,?,?,?,?,?,?,?)',
      n,w.space,w.subject,w.object,w.action,pack({resources:sorted(w.resources),until:w.until,uses:w.uses}),m,'pending',w.until,this.now())
    this.note(n,'apply','pending',by,via)
    return 'pending'
  }
  /** One word about a request that is known, written into its history. */
  judged(e,f) {
    const r=this.request(e.request)
    if(!r) return 'unknown'
    const result=f(r)
    this.note(r.id,e.do,result,e.by,e.via)
    return result
  }
  // There is one owner, and only the owner judges. So whatever was rejected comes back through nobody else.
  approve(e) {
    return this.judged(e,r=>{
      if(e.by!==OWNER) return 'not_yours'
      if(!['pending','granted','spent'].includes(r.status)) return 'closed'
      if(r.status!=='pending') return 'already'
      const w=parse(r.want)
      if(!this.within(r,w)) return 'over_limit'
      this.version(r,w)
      this.run("UPDATE grant_requests SET status='granted',by=?,via=?,approved=? WHERE id=?",e.by,e.via??null,this.now(),r.id)
      return 'granted'
    })
  }
  reject(e) { return this.close(e) }
  revoke(e) { return this.close(e) }
  close(e) {
    return this.judged(e,r=>{
      if(e.by!==OWNER) return 'not_yours'
      if(!['pending','granted','spent'].includes(r.status)) return 'closed'
      const status=r.status==='pending'?'rejected':'revoked'
      this.end(r.id,status,e.by)
      if(r.status==='pending' || e.do==='reject') this.run('UPDATE grant_requests SET denied=1 WHERE id=?',r.id)
      return status
    })
  }
  withdraw(e) {
    return this.judged(e,r=>{
      if(e.by!==r.subject) return 'not_yours'
      if(!['pending','granted','spent'].includes(r.status)) return 'closed'
      this.end(r.id,'withdrawn',e.by)
      return 'withdrawn'
    })
  }
  /** The owner gives without having been asked. On record it is the request and the yes, both by the owner. */
  give(n,w,at,via) {
    return this.whole(()=>{
      const no=wrong({do:'apply',at,by:w?.subject,request:n,want:w})
      if(no) return no
      this.sweep(at)
      const asked=this.ask(n,w,OWNER,via)
      if(!['pending','merged','known'].includes(asked)) return asked
      const result=this.approve({do:'approve',by:OWNER,request:n,via})
      this.sweep(at)
      return result
    })
  }

  // Limits. Each can only take away, and what it took does not come back by itself.
  lines(x) { return LAYERS.map(l=>this.one('SELECT allow FROM grant_limits WHERE layer=? AND space=? AND subject=? AND object=? AND action=?',l,x.space,x.subject,x.object,x.action)) }
  within(r,w) {
    return this.lines(r).every(x=>{
      if(!x) return false
      const a=parse(x.allow)
      return w.resources.every(y=>a.resources.includes(y)) && ['until','uses'].every(k=>a[k]===null || w[k]!==null && w[k]<=a[k])
    })
  }
  version(r,g) {
    this.run('INSERT INTO grant_versions VALUES(?,?,?,?,?,?)',r.id,r.version+1,this.now(),pack(g.resources),g.until,g.uses)
    this.run('UPDATE grant_requests SET version=?,ends=? WHERE id=?',r.version+1,g.until,r.id)
  }
  content(id,version) {
    const v=this.one('SELECT * FROM grant_versions WHERE request=? AND version=?',id,version)
    return v && {version:v.version,at:v.at,resources:parse(v.resources),until:v.until,uses:v.uses}
  }
  limit(e) {
    if(!{owner:e.by===OWNER,space:e.by===OWNER,local:e.by===e.object}[e.layer]) return 'not_yours'
    const at=[e.layer,...PLACE.map(k=>e[k])]
    if(e.allow) this.run('INSERT OR REPLACE INTO grant_limits VALUES(?,?,?,?,?,?)',...at,pack({...e.allow,resources:sorted(e.allow.resources)}))
    else this.run('DELETE FROM grant_limits WHERE layer=? AND space=? AND subject=? AND object=? AND action=?',...at)
    for(const r of this.all(`SELECT * FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND status IN ${LIVE}`,...at.slice(1))) {
      const was=this.content(r.id,r.version), lines=this.lines(r)
      const now={resources:was.resources,until:was.until,uses:was.uses}
      for(const x of lines) {
        const a=x?parse(x.allow):{resources:[],until:null,uses:null}
        now.resources=now.resources.filter(y=>a.resources.includes(y))
        now.until=least(now.until,a.until); now.uses=least(now.uses,a.uses)
      }
      if(!now.resources.length) this.end(r.id,'limited')
      else if(pack(now)!==pack({resources:was.resources,until:was.until,uses:was.uses})) {
        this.version(r,now)
        if(now.uses!==null && r.used>=now.uses) this.run("UPDATE grant_requests SET status='spent' WHERE id=?",r.id)
        this.note(r.id,'limit','narrowed',e.by,e.via)
      }
    }
    return 'set'
  }
  /** A whole computer is out, for good. This stands above the single grants: both directions end, also the notes that were let in. */
  remove(e) {
    if(e.by!==OWNER) return 'not_yours'
    if(e.who===OWNER) return 'bad_event'
    this.run('INSERT OR IGNORE INTO grant_removed VALUES(?,?)',e.who,this.now())
    for(const r of this.all(`SELECT id FROM grant_requests WHERE status IN ${OPEN} AND (subject=? OR object=?)`,e.who,e.who)) this.end(r.id,'removed')
    this.run("UPDATE grant_uses SET status='stopped',why='removed',ended=? WHERE status='waiting' AND (subject=? OR object=?)",this.now(),e.who,e.who)
    return 'set'
  }

  // Using a grant
  /** The one present answer. One whole grant has to cover the question, the one that ends first. */
  answer(q) {
    if(LATER.includes(q.action)) return {allowed:false,reason:'not_supported',request:null}
    if(!ACTIONS.includes(q.action)) return {allowed:false,reason:'no_such_right',request:null}
    const of=PLACE.map(k=>q[k])
    for(const r of this.all(`SELECT id,version FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND status='granted'
      ORDER BY ends IS NULL,ends,seq`,...of))
      if(this.content(r.id,r.version).resources.includes(q.resource)) return {allowed:true,reason:'granted',request:r.id}
    for(const r of this.all('SELECT id,status,want FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? ORDER BY seq DESC',...of))
      if(parse(r.want).resources.includes(q.resource)) return {allowed:false,reason:r.status==='granted'?'limited':r.status,request:r.id}
    return {allowed:false,reason:'never_asked',request:null}
  }
  use({use:n,ask:q,until,by}) {
    if(by!==q.subject) return 'not_yours'
    const old=this.one('SELECT * FROM grant_uses WHERE id=?',n)
    if(old) return old.until===until && old.resource===q.resource && PLACE.every(k=>old[k]===q[k])?'known':'number_used'
    if(this.now()>=until) return 'too_late'
    const a=this.answer(q), r=a.allowed?this.request(a.request):null
    // A refusal is written down as well. The same number is never judged a second time.
    this.run(`INSERT INTO grant_uses(id,space,subject,object,action,resource,until,request,version,status,why,let_in) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)`,
      n,...PLACE.map(k=>q[k]),q.resource,until,r?.id??null,r?.version??null,r?'waiting':'refused',a.reason,this.now())
    if(!r) return 'refused'
    const used=r.used+1, {uses}=this.content(r.id,r.version)
    this.run('UPDATE grant_requests SET used=?,status=? WHERE id=?',used,uses!==null && used>=uses?'spent':'granted',r.id)
    return 'waiting'
  }
  deliver(e) {
    const u=this.one('SELECT * FROM grant_uses WHERE id=?',e.use)
    if(!u) return 'unknown'
    if(e.by!==u.object) return 'not_yours'
    if(u.status!=='waiting') return 'closed'
    const r=this.request(u.request)
    // A note goes by what counted when it was let in, a wake by what counts at the moment it is handed over.
    this.run("UPDATE grant_uses SET status='delivered',version=?,at=?,ended=?,standing=?,turn=(SELECT coalesce(max(turn),0)+1 FROM grant_uses WHERE turn IS NOT NULL) WHERE id=?",
      u.action==='contact'?u.version:r.version,this.now(),this.now(),r.status,u.id)
    return 'delivered'
  }
  /** The same for a wake that is let go once. `claim` is a number that the asking program has just made up. Whoever asks later gets
   * the claim of the first time, and sees by it that the first time was not its own. */
  hand(n,by,claim,at) {
    return this.whole(()=>{
      const result=this.take({do:'deliver',at,by,use:n})
      if(result==='delivered') this.run('UPDATE grant_uses SET claim=? WHERE id=?',claim,n)
      const u=this.one('SELECT * FROM grant_uses WHERE id=? AND object=?',n,by)
      return u?{result,status:u.status,request:u.request,at:u.at,claim:u.claim}:{result:'unknown'}
    })
  }
  /** The writer takes back what is not handed over yet. It has been counted and stays counted. */
  cancel(e) {
    const u=this.one('SELECT * FROM grant_uses WHERE id=?',e.use)
    if(!u) return 'unknown'
    if(e.by!==u.subject) return 'not_yours'
    if(u.status!=='waiting') return 'closed'
    this.run("UPDATE grant_uses SET status='cancelled',why='cancelled',ended=? WHERE id=?",this.now(),u.id)
    return 'cancelled'
  }
  /** A wake that is not asked for at all, because there is no right to it or a limit is reached. It counts nowhere, and like every
   * refusal it is never judged again. `reason`, `next` and `whose` are for the one who wrote the letter. */
  refuse(n,q,until,{reason,next=null,whose}) {
    const now=this.now()
    this.run(`INSERT INTO grant_uses(id,space,subject,object,action,resource,until,status,why,let_in,ended,reason,next,whose) VALUES(?,?,?,?,?,?,?,'refused',?,?,?,?,?,?)`,
      n,...PLACE.map(k=>q[k]),q.resource,until,this.answer(q).allowed?reason:this.answer(q).reason,now,now,reason,next,whose)
  }
  /** One end pauses waking. What still waits stops now and for good, and the grants stay. null is everybody. Gives how many. */
  pause(action,subject,object,whose) {
    const which="status='waiting' AND action=? AND (? IS NULL OR subject=?) AND (? IS NULL OR object=?)", fit=[action,subject,subject,object,object]
    const {n}=this.one('SELECT count(*) AS n FROM grant_uses WHERE '+which,...fit)
    this.run("UPDATE grant_uses SET status='stopped',why='wake_paused',reason='wake_paused',whose=?,ended=? WHERE "+which,whose,this.now(),...fit)
    return n
  }
  /** Wakes that were let go. `live`: no longer ago than VALID, so they may still start. Of the others none starts any more, but what
   * started before may still run. Nobody here knows either. null is everybody, every action or every grant. */
  letGo(now,{subject=null,object=null,action=null,request=null}={}) {
    return this.one(`SELECT coalesce(sum(ended>?),0) AS live,count(*) AS permitted FROM grant_uses WHERE status='delivered' AND action<>'contact'
      AND (? IS NULL OR subject=?) AND (? IS NULL OR object=?) AND (? IS NULL OR action=?) AND (? IS NULL OR request=?)`,now-VALID,subject,subject,object,object,action,action,request,request)
  }
  /** Ends one wake with its letter, whose own clock may be behind this one. */
  lapse(n,at) { this.run("UPDATE grant_uses SET status='expired',why='own_term',ended=? WHERE id=? AND status='waiting'",at,n) }
  /** Together with the letters they belong to. `which` is a subquery in brackets that names them. */
  forget(which,...args) { this.run('DELETE FROM grant_uses WHERE id IN '+which,...args) }
  /** The grants for one action that hold now, the oldest first. `spent` also has those with nothing left. */
  live(space,subject,object,action,spent=false) {
    return this.all(`SELECT * FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND status IN ${spent?LIVE:"('granted')"} ORDER BY seq`,space,subject,object,action)
  }

  // To be read
  /** What was rejected before for the same two and the same action: with this very content, and with any other. */
  earlier(r) {
    const found={same:[],similar:[]}
    for(const x of this.all('SELECT id,mark FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND denied=1 AND id<>? ORDER BY seq',
      r.space,r.subject,r.object,r.action,r.id)) found[x.mark===r.mark?'same':'similar'].push(x.id)
    return found
  }
  shown(r) {
    const now=r.version?this.content(r.id,r.version):null, want=parse(r.want)
    return {id:r.id,subject:r.subject,object:r.object,action:r.action,status:r.status,asked:want,
      granted:now && {version:now.version,resources:now.resources,until:now.until,uses:now.uses},used:r.used,
      made_at:r.made,approved_at:r.approved,approved_via:r.via,closed_at:r.closed,rejected:!!r.denied,earlier:r.status==='pending'?this.earlier(r):null}
  }
  /** What was handed over on a grant. A wake that is handed over reached the other computer as a request. Nobody here knows whether
   * anybody woke up, and nothing says so. */
  evidence(id=null) {
    return this.all(`SELECT u.*,r.by,r.approved,r.via FROM grant_uses u JOIN grant_requests r ON r.id=u.request WHERE u.status='delivered'
      ${id===null?'':'AND u.request=?'} ORDER BY u.turn`,...(id===null?[]:[id])).map(u=>{
      const v=this.content(u.request,u.version)
      return {use:u.id,kind:u.action==='contact'?'note':'wake',action:u.action,to:u.object,let_in:u.let_in,at:u.at,request:u.request,
        version:u.version,resources:v.resources,until:v.until,approved_by:u.by,approved_at:u.approved,right:u.standing}
    })
  }

  // For one computer of a pairing. The computer that receives decides, for the owner. The one that wants to send can only ask.
  /** What a new pairing allows: notes both ways until somebody revokes. Waking needs a yes of its own. */
  open(space,computers,resources,at) {
    return this.whole(()=>{
      for(const subject of computers) for(const object of computers) if(subject!==object) {
        for(const action of ACTIONS) for(const layer of LAYERS)
          this.take({do:'limit',at,by:layer==='local'?object:OWNER,layer,space,subject,object,action,allow:{resources,until:null,uses:null}})
        this.give(this.fresh(),{space,subject,object,action:'contact',resources,until:null,uses:null},at,object)
      }
    })
  }
  mine(me,id) {
    const r=isID(id)?this.request(id):null
    check(r && (r.subject===me || r.object===me),404,'grant_unavailable')
    return r
  }
  operate(space,me,m,now) {
    return this.whole(()=>{
      this.sweep(now)
      if(m.op==='grants') {
        check(exact(m,['op','before']) && (m.before===null || isID(m.before)))
        const before=m.before===null?Number.MAX_SAFE_INTEGER:this.mine(me,m.before).seq
        const rows=this.all('SELECT * FROM grant_requests WHERE space=? AND (subject=? OR object=?) AND seq<? ORDER BY seq DESC LIMIT ?',space,me,me,before,PAGE+1)
        return {now:this.now(),grants:rows.slice(0,PAGE).map(r=>this.shown(r)),more:rows.length>PAGE}
      }
      if(m.op==='grant') {
        check(exact(m,['op','id']))
        const r=this.mine(me,m.id), counts=Object.fromEntries(this.all('SELECT status,count(*) AS n FROM grant_uses WHERE request=? GROUP BY status',r.id).map(x=>[x.status,x.n]))
        const handed=this.evidence(r.id)
        return {now:this.now(),grant:this.shown(r),numbers:this.all('SELECT id FROM grant_numbers WHERE request=? ORDER BY id<>request,id',r.id).map(x=>x.id),
          versions:this.all('SELECT version FROM grant_versions WHERE request=? ORDER BY version',r.id).map(x=>this.content(r.id,x.version)),
          history:this.all('SELECT at,what,result,by,via FROM grant_history WHERE request=? ORDER BY seq',r.id),
          counts:{notes:handed.filter(h=>h.kind==='note').length,wakes:handed.filter(h=>h.kind==='wake').length,waiting:counts.waiting??0,
            live:this.letGo(now,{request:r.id}).live,stopped:counts.stopped??0,expired:counts.expired??0,cancelled:counts.cancelled??0},handed:handed.slice(-PAGE)}
      }
      if(m.op==='grant_ask') {
        check(exact(m,['op','id','object','action','resources','until','uses']) && isID(m.id))
        const {op,id,...want}=m, result=this.take({do:'apply',at:now,by:me,via:me,request:id,want:{...want,space,subject:me}})
        return this.answered(result,id,now)
      }
      check(m.op==='grant_decide' && exact(m,['op','id','decision']) && ['approve','reject','revoke','withdraw'].includes(m.decision))
      const r=this.mine(me,m.id)
      // Nobody lets himself in, also not on the computer of the same owner: the yes comes from the side that receives.
      check(m.decision==='withdraw'?r.subject===me:r.object===me,403,'not_yours')
      return this.answered(this.take({do:m.decision,at:now,by:m.decision==='withdraw'?me:OWNER,via:me,request:m.id}),m.id,now)
    })
  }
  answered(result,id,now) {
    const r=this.request(id)
    return {now:this.now(),result,grant:r && !['number_used','bad_event','not_supported'].includes(result)?this.shown(r):null,let_go:this.letGo(now,{request:r?.id??''})}
  }
}
export const OPERATIONS=['grants','grant','grant_ask','grant_decide']
