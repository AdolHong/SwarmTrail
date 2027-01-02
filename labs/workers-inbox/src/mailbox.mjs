// The mailbox of one long-lived pairing. LOCAL-ISSUER.md has the contract and the names.
// Who may do what follows from the endpoints that the pairing was opened with, never from their number.
import {DurableObject} from 'cloudflare:workers'
import {Grants,OPERATIONS,OWNER,VALID} from './grants.mjs'
import * as limits from './limits.mjs'
import {Denied,VERSION,bearer,check,digest,equal,exact,input,isID,isObject,isSecret,json,sameVersion,stamped} from './shared.mjs'

const HOUR=3600_000, DAY=24*HOUR
export const KEEP=30*DAY          // How long an unsigned note stays here at most, and all records of a revoked pairing.
export const RECORD=365*DAY       // How long the record of a settled note stays.
const QUIET=90_000                // Three missed heartbeats.
const PER_DAY=200, LONGEST=4000   // Provisional guards against a runaway program, not a quota anybody was promised.
const TRIES=5, BATCH=20, ASK=50
const HANDLING=['session','new']   // What a letter can ask for besides being kept. ../connector/PROTOCOL.md has the contract.
// Removing counts as writing, and the account has 100,000 rows a day for everything in it. At most one full part every PACE, so four of
// them stay within 70,000. A letter that asked to wake takes 7 rows: itself, its delivery, three counts and two uses of grants.
const PACE=6*HOUR, EACH=7
export const CHUNK=2500, PART=CHUNK*EACH

const failure=e=>e instanceof Denied?json({error:e.message,...e.more},e.status):json({error:'internal_failure'},500)
const refuse=(status,reason,more)=>{ throw Object.assign(new Denied(status,reason),{more}) }
const send=(ws,body)=>{ try { ws.send(JSON.stringify(body)); return true } catch { return false } }
const close=(ws,code,why)=>{ try { ws.close(code,why) } catch {} }
/** The name of one letter to one receiver, or of its asking to wake, among the uses of the grants. */
const use=(key,endpoint,what)=>key+':'+endpoint+':'+what
export const codeOf=(pairing,code)=>digest('swarmtrail-revoke\n'+pairing+'\n'+code)

export class Mailbox extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env)
    // Answered by the platform. It wakes nobody and keeps the object asleep between notes.
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('pulse','pulse'))
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS pairing (id TEXT PRIMARY KEY, version TEXT NOT NULL, digest TEXT,
        code TEXT, over INTEGER, issuer_out INTEGER, purged INTEGER, dropped INTEGER);
      CREATE TABLE IF NOT EXISTS endpoints (id TEXT PRIMARY KEY, identity TEXT NOT NULL, sys TEXT NOT NULL, key TEXT NOT NULL,
        issuer INTEGER NOT NULL, revoked INTEGER, by TEXT, stopped TEXT);
      CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS notes (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, op TEXT NOT NULL UNIQUE,
        conversation TEXT NOT NULL, endpoint TEXT NOT NULL, in_reply_to TEXT, digest TEXT NOT NULL, stored INTEGER NOT NULL,
        until INTEGER NOT NULL, settled INTEGER, body TEXT, auto TEXT);
      CREATE INDEX IF NOT EXISTS sent ON notes(endpoint,stored);
      CREATE INDEX IF NOT EXISTS due ON notes(until) WHERE settled IS NULL;
      CREATE INDEX IF NOT EXISTS done ON notes(settled) WHERE settled IS NOT NULL;
      CREATE INDEX IF NOT EXISTS left_over ON notes(seq) WHERE settled IS NOT NULL AND body IS NOT NULL;
      CREATE TABLE IF NOT EXISTS deliveries (seq INTEGER NOT NULL, endpoint TEXT NOT NULL, state TEXT NOT NULL, pushed INTEGER,
        at INTEGER, PRIMARY KEY(seq,endpoint)) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS waiting ON deliveries(endpoint,seq) WHERE state='waiting';
      CREATE TABLE IF NOT EXISTS tries (endpoint TEXT NOT NULL, at INTEGER NOT NULL);`)
    limits.prepare(this)
    // On the same storage and inside the same transactions as the letters. GRANTS.md has the rules.
    this.grants=new Grants({all:(q,...a)=>this.all(q,...a),run:(q,...a)=>this.run(q,...a),whole:f=>this.whole(f)})
    this.grants.create()
  }
  all(q,...args) { return [...this.ctx.storage.sql.exec(q,...args)] }
  one(q,...args) { return this.all(q,...args)[0]??null }
  run(q,...args) { this.ctx.storage.sql.exec(q,...args) }
  whole(f) { return this.ctx.storage.transactionSync(f) }
  endpoints() { return this.all('SELECT * FROM endpoints ORDER BY rowid') }

  // For the front of the service only. No request reaches these by itself.
  open(p) {
    return this.whole(()=>{
      const cur=this.one('SELECT * FROM pairing')
      if(cur) return cur.id===p.id && cur.digest===p.digest
      this.run('INSERT INTO pairing VALUES(?,?,?,?,NULL,NULL,NULL,NULL)',p.id,VERSION,p.digest,p.code)
      this.run('INSERT INTO conversations VALUES(?,?)',p.conversation.id,p.conversation.title)
      for(const e of p.endpoints) this.run('INSERT INTO endpoints VALUES(?,?,?,?,?,NULL,NULL,NULL)',e.id,e.identity,e.sys,e.key,+(e.id===p.issuer))
      // Letters both ways until somebody revokes. Waking needs a yes of its own.
      this.grants.open(p.id,p.endpoints.map(e=>e.id),[p.conversation.id],Date.now())
      return true
    })
  }
  standing() {
    const p=this.one('SELECT over,issuer_out FROM pairing')
    return {open:!!p,over:!!p?.over,issuer:!p?.issuer_out}
  }

  // Time. Everything here goes by this clock alone, and nothing that happens later gives a note more of it.
  settle(seq,now) {
    if(this.one("SELECT 1 FROM deliveries WHERE seq=? AND state='waiting'",seq)) return
    // Zeros of the same length first, while the row still has its size and is written over in place. `settled` makes it longer, which
    // moves it and leaves the old bytes behind. One transaction with the end of the note: nothing is lost without that.
    this.run('UPDATE notes SET body=CAST(zeroblob(length(CAST(body AS BLOB))) AS TEXT) WHERE seq=? AND settled IS NULL AND body IS NOT NULL',seq)
    this.run('UPDATE notes SET settled=? WHERE seq=? AND settled IS NULL',now,seq)
  }
  /** Ends what is still waiting of these notes. What had been handed over before keeps that mark: nobody knows its fate. */
  end(rows,state,at) {
    for(const {seq,endpoint} of rows) {
      this.run("UPDATE deliveries SET state=?,at=? WHERE seq=? AND endpoint=? AND state='waiting'",state,at,seq,endpoint)
      // A signed letter goes on asking. One that was taken back asks for nothing any more. Its deadline and a revoked computer end both
      // in sweep() and revoke().
      const n=this.one('SELECT op,endpoint FROM notes WHERE seq=?',seq)
      if(state==='acked') this.grants.take({do:'deliver',at,by:endpoint,use:use(n.op,endpoint,'note')})
      if(state==='cancelled') for(const what of ['note','wake']) this.grants.take({do:'cancel',at,by:n.endpoint,use:use(n.op,endpoint,what)})
      this.settle(seq,at)
    }
    return [...new Set(rows.map(r=>r.seq))]
  }
  sweep(now) {
    const p=this.one('SELECT * FROM pairing')
    if(!p) return []
    if(p.over && now>=p.over+KEEP) {
      // From here on nobody is let in any more, also while the rest of a very long record is still being removed.
      if(!p.purged) {
        for(const t of ['conversations','endpoints','tries','rules']) this.run('DELETE FROM '+t)
        this.run('UPDATE pairing SET digest=NULL,code=NULL,purged=1')
      }
      this.drop(now,'ORDER BY seq')
      return []
    }
    const changed=[]
    for(const {seq,until} of this.all('SELECT seq,until FROM notes WHERE settled IS NULL AND until<=?',now))
      changed.push(...this.end(this.all("SELECT seq,endpoint FROM deliveries WHERE seq=? AND state='waiting'",seq),'expired',until))
    this.grants.sweep(now)
    // A grant never gets time back, a letter goes by the clock as it is. After a clock was set back the two differ.
    if(this.grants.now()>now) for(const {id} of this.all("SELECT id FROM grant_uses WHERE status='waiting' AND action<>'contact'")) {
      const n=this.one('SELECT until FROM notes WHERE op=?',id.split(':')[0])
      if(n.until<=now) this.grants.lapse(id,n.until)
    }
    this.drop(now,'WHERE settled<=? ORDER BY settled',now-RECORD)
    return changed
  }
  /** One part of what is over. After a full one nothing more is removed for a while, whoever asks in between. */
  drop(now,which,...args) {
    const {dropped,purged}=this.one('SELECT dropped,purged FROM pairing')
    if(dropped!==null && now>=dropped && now<dropped+PACE) return
    const seqs='(SELECT seq FROM notes '+which+' LIMIT '+CHUNK+')', {n}=this.one('SELECT count(*) AS n FROM '+seqs,...args)
    let full=n===CHUNK
    // The grants of a pairing that is over go after its letters, with the rows that this part has left.
    if(purged && !full) full=!this.grants.clear((CHUNK-n)*EACH)
    if(full || dropped!==null) this.run('UPDATE pairing SET dropped=?',full?now:null)
    if(!n) return
    limits.forget(this,seqs,...args)
    for(const what of ['note','wake']) this.grants.forget(`(SELECT n.op||':'||d.endpoint||':${what}' FROM notes n JOIN deliveries d ON d.seq=n.seq WHERE n.seq IN ${seqs})`,...args)
    this.run('DELETE FROM deliveries WHERE seq IN '+seqs,...args)
    this.run('DELETE FROM notes WHERE seq IN '+seqs,...args)
  }
  /** Bodies go only after the reason for it is on disk. Stopped in between, the next request or alarm does it. */
  async clear() {
    if(!this.one('SELECT 1 FROM notes INDEXED BY left_over WHERE settled IS NOT NULL AND body IS NOT NULL LIMIT 1')) return
    await this.ctx.storage.sync()
    this.run('UPDATE notes INDEXED BY left_over SET body=NULL WHERE settled IS NOT NULL AND body IS NOT NULL')
  }
  async schedule() {
    const p=this.one('SELECT over,purged,dropped FROM pairing')
    if(!p) return
    if(p.purged) { if(p.dropped!==null) await this.ctx.storage.setAlarm(Math.max(Date.now(),p.dropped+PACE)); return }
    const due=this.one('SELECT min(until) AS at FROM notes WHERE settled IS NULL').at
    const old=this.one('SELECT min(settled) AS at FROM notes WHERE settled IS NOT NULL').at
    const at=Math.min(due??Infinity,old===null?Infinity:Math.max(Date.now(),Math.ceil((old+RECORD)/HOUR)*HOUR,p.dropped===null?0:p.dropped+PACE),p.over?p.over+KEEP:Infinity)
    const next=await this.ctx.storage.getAlarm()
    // An alarm that comes too early finds nothing and sets the right one. Only an earlier need is worth a write.
    if(at<Infinity && (next===null || at<next)) await this.ctx.storage.setAlarm(at)
  }
  async alarm() {
    const changed=this.whole(()=>this.sweep(Date.now()))
    this.tell(changed)
    await this.clear()
    await this.schedule()
  }

  // Connections
  sockets() {
    const now=Date.now()
    return this.ctx.getWebSockets().filter(ws=>{
      if(ws.readyState!==1) return false
      const heard=Math.max(ws.deserializeAttachment().at,this.ctx.getWebSocketAutoResponseTimestamp(ws)?.getTime()??0)
      if(now-heard<QUIET) return true
      close(ws,4000,'quiet')
      return false
    })
  }
  others(id,body) { for(const ws of this.sockets()) if(ws.deserializeAttachment().endpoint!==id) send(ws,body) }
  /** The senders hear how their notes ended. Whoever is away asks after connecting again. */
  tell(seqs) {
    if(!seqs.length) return
    const rows=seqs.map(seq=>this.one('SELECT * FROM notes WHERE seq=?',seq)).filter(Boolean)
    for(const ws of this.sockets()) {
      const mine=rows.filter(n=>n.endpoint===ws.deserializeAttachment().endpoint)
      if(mine.length) send(ws,{event:'settled',notes:mine.map(n=>this.record(n))})
    }
  }
  /** What this connection has not been given yet. The mark is written with the handing over, before anybody can have read it. */
  pump() {
    for(const ws of this.sockets()) {
      const meta=ws.deserializeAttachment()
      const rows=this.all(`SELECT n.* FROM deliveries d JOIN notes n ON n.seq=d.seq
        WHERE d.endpoint=? AND d.state='waiting' AND d.seq>? ORDER BY d.seq LIMIT ?`,meta.endpoint,meta.last,BATCH)
      if(!rows.length) continue
      this.whole(()=>{ for(const n of rows) this.run('UPDATE deliveries SET pushed=? WHERE seq=? AND endpoint=? AND pushed IS NULL',Date.now(),n.seq,meta.endpoint) })
      ws.serializeAttachment({...meta,last:rows.at(-1).seq})
      send(ws,{event:'notes',notes:rows.map(({seq,op,settled,auto,...n})=>({...n,key:op}))})
    }
  }
  webSocketMessage(ws) { close(ws,1008,'closed') }
  webSocketClose(ws,code) {
    if(code!==1006) close(ws,1000,'closed')
    this.others(ws.deserializeAttachment().endpoint,{event:'change'})
  }
  webSocketError(ws) { close(ws,1011,'closed') }

  // Requests
  record(n) {
    return {key:n.op,id:n.id,conversation:n.conversation,endpoint:n.endpoint,in_reply_to:n.in_reply_to,digest:n.digest,stored:n.stored,until:n.until,
      to:this.all('SELECT endpoint,state,pushed,at FROM deliveries WHERE seq=?',n.seq).map(d=>({...d,pushed:d.pushed!==null}))}
  }
  say(me,m,now) {
    check(exact(m,['op','key','conversation','in_reply_to','body','ttl','auto']))
    return this.store(me,m,now,'note')
  }
  async store(me,m,now,wants) {
    check(isID(m.key) && isID(m.conversation) &&
      (m.in_reply_to===null || isID(m.in_reply_to)) && typeof m.body==='string' && m.body.trim() && [...m.body].length<=LONGEST &&
      Number.isSafeInteger(m.ttl) && m.ttl>=5 && m.ttl*1000<=KEEP && (m.auto===null || m.auto==='unknown' || isID(m.auto)))
    const mark=await digest([m.key,m.conversation,m.in_reply_to??'',m.body].join('\n'))
    return this.whole(()=>{
      const before=this.one('SELECT * FROM notes WHERE op=?',m.key)
      if(before) {
        check(before.endpoint===me.id && before.digest===mark && before.auto===m.auto && this.wants(before)===wants,409,'key_conflict')
        return this.record(before)
      }
      check(this.one('SELECT 1 FROM conversations WHERE id=?',m.conversation),404,'conversation_unavailable')
      let to=this.endpoints().filter(e=>e.id!==me.id && !e.revoked).map(e=>e.id), reply=null
      check(to.length,409,'no_recipient')
      if(m.in_reply_to) {
        const n=this.one('SELECT seq,conversation,endpoint FROM notes WHERE id=?',m.in_reply_to)
        check(n,404,'reply_gone')
        check(n.conversation===m.conversation && this.one("SELECT 1 FROM deliveries WHERE seq=? AND endpoint=? AND state='acked'",n.seq,me.id),404,'reply_unavailable')
        // Back to the one who wrote it, and to nobody else.
        reply=n.seq; to=to.filter(id=>id===n.endpoint)
        check(to.length,409,'no_recipient')
      }
      // First whether it may go at all, then how much. Both before anything is written.
      const about=(id,action)=>({space:this.space(),subject:me.id,object:id,action,resource:m.conversation}), may=(id,action)=>this.grants.answer(about(id,action)).allowed
      to=to.filter(id=>may(id,'contact'))
      if(!to.length) refuse(403,'no_grant',{next:null,whose:'receiver'})
      const room=this.room(me,now)
      if(room.left<1) refuse(429,'daily_limit',{next:room.next})
      // Judged, stored and counted in this one step, without an await in between. See LIMITS.md.
      const said=limits.judge(this,{from:me.id,to,reply,wants,may:wants==='note'?[]:to.filter(id=>may(id,'wake.'+wants)),auto:m.auto===null?null:{after:this.signed(m.auto,me)}},now)
      if(!said.ok) refuse(429,said.reason,{next:said.next,whose:said.whose??'gateway'})
      const seq=this.one(`INSERT INTO notes(id,op,conversation,endpoint,in_reply_to,digest,stored,until,body,auto) VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING seq`,
        crypto.randomUUID().replaceAll('-',''),m.key,m.conversation,me.id,m.in_reply_to,mark,now,now+m.ttl*1000,m.body,m.auto).seq
      const until=Math.max(now,this.grants.now())+m.ttl*1000, taken=(id,what,action)=>
        { if(this.grants.take({do:'use',at:now,by:me.id,use:use(m.key,id,what),ask:about(id,action),until})!=='waiting') throw Error('grants: not let in') }
      for(const id of said.to) {
        this.run("INSERT INTO deliveries VALUES(?,?,'waiting',NULL,NULL)",seq,id)
        taken(id,'note','contact')
      }
      // Settled here for good. Without the right, or over a limit, the letter is a plain one for that receiver, and the sender is told.
      for(const w of said.wakes) if(w.ok) taken(w.receiver,'wake','wake.'+wants); else this.grants.refuse(use(m.key,w.receiver,'wake'),about(w.receiver,'wake.'+wants),until,w)
      limits.enter(this,seq,said,now)
      return this.record(this.one('SELECT * FROM notes WHERE seq=?',seq))
    })
  }

  /** The number here of a letter that `me` has signed, or null, whatever the reason. */
  signed(id,me) { return this.one("SELECT n.seq FROM notes n JOIN deliveries d ON d.seq=n.seq WHERE n.id=? AND d.endpoint=? AND d.state='acked'",id,me.id)?.seq??null }
  /** What one end sets for what it sends and gets itself. A pause stops what is still waiting in the same step. See LIMITS.md. */
  limit(me,m,now) {
    check(exact(m,['op','other','way','action','most']) && (m.other===null || isID(m.other)))
    return this.whole(()=>{
      check(m.other===null || (m.other!==me.id && this.one('SELECT 1 FROM endpoints WHERE id=?',m.other)),404,'endpoint_unavailable')
      const said=limits.restrict(this,me.id,m,now)
      if(!said.ok) refuse(said.reason==='bad_rule'?400:429,said.reason,{next:said.next})
      let stopped=0
      const let_go={live:0,permitted:0}
      for(const kind of said.stop?.kinds??[]) {
        const {sender,receiver}=said.stop, action='wake.'+kind, n=this.grants.letGo(now,{subject:sender,object:receiver,action})
        stopped+=this.grants.pause(action,sender,receiver,m.way==='in'?'receiver':'sender')
        for(const k in let_go) let_go[k]+=n[k]
      }
      return {now,rule:limits.shown(said.rule),stopped,let_go}
    })
  }
  limits(me,m,now) {
    check(exact(m,['op']))
    const others=this.endpoints().filter(e=>e.id!==me.id && !e.revoked).map(e=>e.id)
    return {now,general:limits.LIMITS,...limits.overview(this,me.id,others,now)}
  }

  // Requests to hand a letter to an assistant. See ../connector/PROTOCOL.md.
  // The records are those of the grants, see GRANTS.md: a right is a grant to wake, a request is one use of it.
  space() { return this.one('SELECT id FROM pairing').id }
  right(sender,receiver,kind) { const r=this.grants.live(this.space(),sender,receiver,'wake.'+kind)[0]; return r && {id:r.id,since:r.approved} }
  wake(n,endpoint) {
    const u=this.one('SELECT * FROM grant_uses WHERE id=?',use(n.op,endpoint,'wake'))
    return u && {wants:u.action.slice(5),endpoint,state:u.status==='delivered'?'permitted':u.status,right:u.request,at:u.ended,reason:u.reason,next:u.next,whose:u.whose,claim:u.claim}
  }
  wakes(n) { return this.all('SELECT endpoint FROM deliveries WHERE seq=?',n.seq).map(d=>this.wake(n,d.endpoint)).filter(Boolean) }
  wants(n) { return this.wakes(n)[0]?.wants??'note' }
  /** The sender sees every receiver, a receiver only itself. */
  asked(n,me) {
    return {key:n.op,id:n.id,wants:this.wants(n),to:this.wakes(n).filter(r=>n.endpoint===me.id || r.endpoint===me.id).map(({wants,claim,...r})=>r)}
  }
  async request(me,m,now) {
    check(exact(m,['op','key','conversation','in_reply_to','body','ttl','auto','wants']) && HANDLING.includes(m.wants))
    const note=await this.store(me,m,now,m.wants)
    return {note,request:this.asked(this.one('SELECT * FROM notes WHERE op=?',m.key),me)}
  }
  requests(me,m) {
    check(exact(m,['op','keys']) && Array.isArray(m.keys) && m.keys.length>0 && m.keys.length<=ASK && m.keys.every(isID))
    return {requests:m.keys.map(key=>{
      const n=this.one('SELECT * FROM notes WHERE op=?',key)
      const mine=n && (n.endpoint===me.id || this.one('SELECT 1 FROM deliveries WHERE seq=? AND endpoint=?',n.seq,me.id))
      return mine?this.asked(n,me):{key,state:'unknown'}
    })}
  }
  rights(me,m,now) {
    check(exact(m,['op']))
    return {now,rights:this.all("SELECT * FROM grant_requests WHERE status='granted' AND action<>'contact' AND (subject=? OR object=?) ORDER BY seq",me.id,me.id)
      .map(r=>({id:r.id,sender:r.subject,receiver:r.object,kind:r.action.slice(5),since:r.approved}))}
  }
  /** Somebody may have revoked this one while its code was being checked. */
  still(me) { check(!this.one('SELECT revoked FROM endpoints WHERE id=?',me.id).revoked,410,'revoked') }
  /** A guard against a runaway program, like the one for letters. */
  few(n) { check(n<PER_DAY,429,'daily_limit') }
  /** What one end asked for, or gave by itself. Neither takes a place of the other. */
  made(side,by,me,now) { return this.one(`SELECT count(*) AS n FROM grant_requests r WHERE ${side}=? AND made>? AND
    EXISTS (SELECT 1 FROM grant_history h WHERE h.request=r.id AND h.what='apply' AND h.by=?)`,me.id,now-DAY,by).n }
  asks(me,now) { return this.made('subject',me.id,me,now) }
  gives(me,now) { return this.made("action<>'contact' AND object",OWNER,me,now) }
  /** Only ever for letters to the one who says it, and only with the person's code. Whatever right there is already stays as it is, also
      one with an end or a number. The same again, after a lost answer, is the same right. */
  async allow(me,m,now) {
    check(exact(m,['op','sender','kind','code']) && isID(m.sender) && HANDLING.includes(m.kind))
    await this.proven(me,m.code,now)
    return this.whole(()=>{
      this.still(me)
      check(m.sender!==me.id && this.one('SELECT 1 FROM endpoints WHERE id=? AND revoked IS NULL',m.sender),404,'endpoint_unavailable')
      if(!this.right(m.sender,me.id,m.kind)) {
        this.few(this.gives(me,now))
        const resources=this.all('SELECT id FROM conversations').map(c=>c.id)
        const said=this.grants.give(this.grants.fresh(),{space:this.space(),subject:m.sender,object:me.id,action:'wake.'+m.kind,resources,until:null,uses:null},now,me.id)
        check(said==='granted',409,said)
      }
      return {sender:m.sender,kind:m.kind,...this.right(m.sender,me.id,m.kind),now}
    })
  }
  /** What is still waiting stops in the same step. What was let go before stays so, and is counted. The letters themselves go on. */
  disallow(me,m,now) {
    check(exact(m,['op','sender','kind']) && isID(m.sender) && HANDLING.includes(m.kind))
    return this.whole(()=>{
      const space=this.space(), of=[space,m.sender,me.id,'wake.'+m.kind], live=this.grants.live(...of,true)
      for(const r of live) this.grants.take({do:'revoke',at:now,by:OWNER,via:me.id,request:r.id})
      const last=live.length?live:this.all('SELECT id FROM grant_requests WHERE space=? AND subject=? AND object=? AND action=? AND approved IS NOT NULL ORDER BY seq DESC LIMIT 1',...of)
      const count=status=>last.reduce((n,r)=>n+this.one('SELECT count(*) AS n FROM grant_uses WHERE request=? AND status=?',r.id,status).n,0)
      return {sender:m.sender,kind:m.kind,stopped:count('stopped'),
        // Under every grant of this kind there ever was: one that ended a moment ago may have let something go too.
        ...this.grants.letGo(now,{subject:m.sender,object:me.id,action:'wake.'+m.kind})}
    })
  }
  /** Once and for all. `claim` is a number that the asking program has just made up. Whoever asks later, with whatever number, gets
      the answer of the first time, and sees by the number in it that the first time was not its own. */
  permit(me,m,now) {
    check(exact(m,['op','id','claim']) && isID(m.id) && isID(m.claim))
    return this.whole(()=>{
      const n=this.one('SELECT seq,op FROM notes WHERE id=?',m.id)
      const r=n && this.wake(n,me.id)
      check(r,404,'request_unavailable')
      if(r.state==='waiting') {
        check(this.one("SELECT 1 FROM deliveries WHERE seq=? AND endpoint=? AND state='acked'",n.seq,me.id),409,'not_signed')
        this.grants.hand(use(n.op,me.id,'wake'),me.id,m.claim,now)
      }
      const {wants,state,right,at,claim}=this.wake(n,me.id)
      return {id:m.id,wants,state,right,at,claim}
    })
  }

  /** What may still start after it was let go, and what was let go before that, for both directions of this end. */
  let_go(me,m,now) {
    check(exact(m,['op']))
    return {now,valid:VALID,in:this.grants.letGo(now,{object:me.id}),out:this.grants.letGo(now,{subject:me.id})}
  }

  // To look at grants, ask for them and decide. GRANTS.md has the contract.
  async grant_op(me,m,now) {
    if(m.op==='grant_ask') return this.whole(()=>{ this.few(this.asks(me,now)); return this.grants.operate(this.space(),me.id,m,now) })
    if(m.op!=='grant_decide') return this.grants.operate(this.space(),me.id,m,now)
    check(exact(m,['op','id','decision','code']))
    const {code,...rest}=m, r=this.grants.mine(me.id,m.id), wakes=m.decision==='approve' && r.object===me.id && r.action!=='contact'
    check(wakes || code===null)
    // A yes to waking needs the person, in the same way and with the same count as allow(). A no never does.
    if(wakes) await this.proven(me,code,now)
    return this.whole(()=>{ this.still(me); return this.grants.operate(this.space(),me.id,rest,now) })
  }

  /** New notes of one endpoint, each counted for 24 hours from the moment it was stored. */
  room(me,now) {
    const {n,first}=this.one('SELECT count(*) AS n,min(stored) AS first FROM notes WHERE endpoint=? AND stored>?',me.id,now-DAY)
    return {max:PER_DAY,left:Math.max(0,PER_DAY-n),next:n<PER_DAY?null:first+DAY,longest:LONGEST}
  }
  ack(me,m,now) {
    check(exact(m,['op','notes']) && Array.isArray(m.notes) && m.notes.length>0 && m.notes.length<=ASK &&
      m.notes.every(x=>exact(x,['id','digest']) && isID(x.id) && isSecret(x.digest)))
    const changed=[]
    const notes=this.whole(()=>m.notes.map(x=>{
      const n=this.one('SELECT seq,digest FROM notes WHERE id=?',x.id)
      const d=n && this.one('SELECT state FROM deliveries WHERE seq=? AND endpoint=?',n.seq,me.id)
      if(!d) return {id:x.id,state:'unknown'}
      if(n.digest!==x.digest) return {id:x.id,state:'other_content'}
      if(d.state==='waiting') changed.push(...this.end([{seq:n.seq,endpoint:me.id}],'acked',now))
      return {id:x.id,state:d.state==='waiting'?'acked':d.state}
    }))
    this.tell(changed)
    return {notes}
  }
  status(me,m) {
    check(exact(m,['op','keys']) && Array.isArray(m.keys) && m.keys.length>0 && m.keys.length<=ASK && m.keys.every(isID))
    return {notes:m.keys.map(key=>{
      const n=this.one('SELECT * FROM notes WHERE op=?',key)
      return n?this.record(n):{key,state:'unknown'}
    })}
  }
  cancel(me,m,now) {
    check(exact(m,['op','key']) && isID(m.key))
    const changed=this.whole(()=>{
      const n=this.one('SELECT seq FROM notes WHERE op=? AND endpoint=?',m.key,me.id)
      check(n,404,'note_unavailable')
      const rows=this.all("SELECT seq,endpoint FROM deliveries WHERE seq=? AND state='waiting'",n.seq)
      check(rows.length || this.one("SELECT 1 FROM deliveries WHERE seq=? AND state='cancelled'",n.seq),409,'already_final')
      return this.end(rows,'cancelled',now)
    })
    this.tell(changed)
    return this.record(this.one('SELECT * FROM notes WHERE op=?',m.key))
  }
  view(me,m,now) {
    check(exact(m,['op']))
    const live=new Set(this.sockets().map(ws=>ws.deserializeAttachment().endpoint)), p=this.one('SELECT * FROM pairing')
    return {pairing:p.id,me:me.id,now,over:p.over,conversations:this.all('SELECT * FROM conversations'),room:this.room(me,now),
      endpoints:this.endpoints().map(e=>({endpoint:e.id,identity:e.identity,sys:e.sys,issuer:!!e.issuer,online:live.has(e.id),
        revoked:e.revoked?{at:e.revoked,by:e.by,...JSON.parse(e.stopped)}:null}))}
  }
  /** The person's own code. Every caller has its own count of failures, so a found computer cannot lock the other one out. */
  async proven(me,code,now) {
    const given=typeof code==='string' && /^[0-9a-f]{32}$/.test(code)?await codeOf(this.one('SELECT id FROM pairing').id,code):null
    const result=this.whole(()=>{
      this.run('DELETE FROM tries WHERE at<=?',now-HOUR)
      const {n,first}=this.one('SELECT count(*) AS n,min(at) AS first FROM tries WHERE endpoint=?',me.id)
      if(n>=TRIES) return {reason:'code_locked',next:first+HOUR}
      if(given && equal(given,this.one('SELECT code FROM pairing').code)) return null
      this.run('INSERT INTO tries VALUES(?,?)',me.id,now)
      return {reason:'wrong_code',left:TRIES-1-n}
    })
    if(result) { const {reason,...more}=result; refuse(reason==='wrong_code'?403:429,reason,more) }
  }
  async revoke(me,m,now) {
    check(exact(m,['op','endpoint','code']) && isID(m.endpoint))
    await this.proven(me,m.code,now)
    const {gone,changed}=this.whole(()=>{
      const e=this.one('SELECT * FROM endpoints WHERE id=?',m.endpoint)
      check(e,404,'endpoint_unavailable')
      if(e.revoked) return {gone:e,changed:[]}
      const to=this.all("SELECT seq,endpoint,pushed FROM deliveries WHERE endpoint=? AND state='waiting'",e.id)
      const from=this.all("SELECT d.seq,d.endpoint,d.pushed FROM notes n JOIN deliveries d ON d.seq=n.seq WHERE n.settled IS NULL AND n.endpoint=? AND d.state='waiting'",e.id)
      const count=rows=>({unsent:rows.filter(r=>r.pushed===null).length,unsure:rows.filter(r=>r.pushed!==null).length})
      this.run('UPDATE endpoints SET revoked=?,by=?,stopped=? WHERE id=?',now,me.id,JSON.stringify({to:count(to),from:count(from)}),e.id)
      const changed=this.end([...to,...from],'stopped',now)
      this.grants.take({do:'remove',at:now,by:OWNER,who:e.id})
      if(e.issuer) this.run('UPDATE pairing SET issuer_out=?',now)
      // With nobody left to talk to, the pairing is over, and its records have their last 30 days.
      if(this.endpoints().filter(x=>!x.revoked).length<2) this.run('UPDATE pairing SET over=? WHERE over IS NULL',now)
      return {gone:this.one('SELECT * FROM endpoints WHERE id=?',e.id),changed}
    })
    for(const ws of this.ctx.getWebSockets()) if(ws.deserializeAttachment().endpoint===gone.id) close(ws,4003,'revoked')
    this.tell(changed)
    this.others(gone.id,{event:'change'})
    return {endpoint:gone.id,identity:gone.identity,sys:gone.sys,issuer:!!gone.issuer,at:gone.revoked,by:gone.by,...JSON.parse(gone.stopped),
      let_go:{in:this.grants.letGo(now,{object:gone.id}),out:this.grants.letGo(now,{subject:gone.id})}}
  }
  async recode(me,m,now) {
    check(exact(m,['op','code','next']) && isSecret(m.next))
    check(me.issuer,403,'issuer_only')
    await this.proven(me,m.code,now)
    this.run('UPDATE pairing SET code=?',m.next)
    return {changed:true}
  }
  connect(me,now) {
    check(!this.sockets().some(ws=>ws.deserializeAttachment().endpoint===me.id),409,'already_connected')
    const [client,ws]=Object.values(new WebSocketPair())
    this.ctx.acceptWebSocket(ws)
    ws.serializeAttachment({endpoint:me.id,at:now,last:0})
    send(ws,{event:'ready',endpoint:me.id,space:this.one('SELECT id FROM pairing').id,version:VERSION})
    this.others(me.id,{event:'change'})
    this.pump()
    return new Response(null,{status:101,webSocket:client})
  }
  async fetch(req) {
    const claims=JSON.parse(req.headers.get('X-SwarmTrail-Claims'))
    return stamped(req,claims.pairing,async r=>{
      try {
        const now=Date.now(), p=this.one('SELECT * FROM pairing')
        check(p,403,'not_paired')
        this.tell(this.whole(()=>this.sweep(now)))
        // By itself, so that it also stays when the request is refused.
        this.whole(()=>limits.steady(this,now))
        check(!this.one('SELECT purged FROM pairing').purged,410,'pairing_gone')
        const me=this.one('SELECT * FROM endpoints WHERE id=?',claims.endpoint)
        check(me && equal(me.key,claims.key) && me.identity===claims.identity && equal(await bearer(r),me.key),403,'wrong_grant')
        // Before anything is read or written for it.
        check(!me.revoked,410,'revoked')
        check(sameVersion(p.version),409,'stored_version')
        await this.clear()
        if(new URL(r.url).pathname==='/stream') return this.connect(me,now)
        const m=await input(r)
        check(isObject(m) && ['say','ack','status','cancel','view','revoke','recode','request','requests','rights','allow','disallow','permit','limit','limits','let_go',...OPERATIONS].includes(m.op),400,'bad_operation')
        const result=await (OPERATIONS.includes(m.op)?this.grant_op(me,m,now):this[m.op](me,m,now))
        await this.clear()
        await this.schedule()
        if(['say','request','ack'].includes(m.op)) this.pump()
        return json(result,200,m.op==='revoke' && result.issuer?{'X-SwarmTrail-Retire':'1'}:{})
      } catch(e) { return failure(e) }
    })
  }
}
