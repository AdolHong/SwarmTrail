import {DurableObject} from 'cloudflare:workers'
import {isID,check,bearer,isSecret,equal,json,input,digest,stamped,Denied} from './shared.mjs'
import {Studio,inspectWindow} from './studio-store.mjs'

const HEARTBEAT_MS=8000
const QUIET_MS=3*HEARTBEAT_MS

export function livePeer(meta,space,now) {
  // Pre-upgrade attachments have no deadline field. Retire them once.
  return meta?.space===space && (meta.deadline===null || meta.deadline>now)
}

function error(e) {
  return e instanceof Denied ? json({error:e.message},e.status) : json({error:'internal_failure'},500)
}
function route(req,env) {
  const u=new URL(req.url)
  const local=env.LOCAL==='1' && u.protocol==='http:' && u.hostname==='127.0.0.1'
  check((local || u.protocol==='https:') && u.origin===env.PAGES && !u.search,404)
  check(!req.headers.has('Origin') && !req.headers.has('Cookie'),403)
  check(Date.now()<Number(env.END),410,'expired')
  check((u.pathname==='/v1' && req.method==='POST') ||
    (u.pathname==='/stream' && req.method==='GET' && req.headers.get('Upgrade')?.toLowerCase()==='websocket'),404)
  return u.pathname
}
function safeClose(ws,code=1000) {
  try { ws.close(code,'closed') } catch {}
}
function send(ws,body) {
  try { ws.send(JSON.stringify(body)); return true } catch { safeClose(ws,1011); return false }
}

// Keep the existing SQLite class and deployment. A fresh space name isolates each trial.
export class AgentMailbox extends DurableObject {
  db() {
    if(!this.studio) this.studio=this.ctx.storage.transactionSync(()=>
      new Studio(this.ctx.storage.sql,this.env.SPACE,Number(this.env.END),JSON.parse(this.env.PEOPLE)))
    return this.studio
  }
  sockets() {
    const now=Date.now()
    return this.ctx.getWebSockets().filter(ws=>{
      if(ws.readyState!==1) return false
      if(livePeer(ws.deserializeAttachment(),this.env.SPACE,now)) return true
      safeClose(ws,4000)
      return false
    })
  }
  online() {
    return this.sockets().map(ws=>ws.deserializeAttachment().who)
  }
  schedule() {
    const at=this.db().alarmTime()
    if(this.next!==at) {
      this.next=at
      this.ctx.waitUntil(this.ctx.storage.setAlarm(at))
    }
  }
  notify(targets=null) {
    const db=this.db()
    if(db.draining) return
    for(const ws of this.sockets()) {
      const {who}=ws.deserializeAttachment()
      if(targets && !targets.includes(who)) continue
      try {
        // A paused bot gets no data. Keeping its already established connection
        // lets a resume work without an SSH call or a polling loop.
        if(who!=='me' && db.person(who).status==='paused') continue
        db.authenticate(who)
        if(who==='me') send(ws,{event:'change'})
        else {
          if(ws.deserializeAttachment().rooms) this.sendRooms(ws,who)
          const pending=db.pending(who)
          if((pending.messages.length || pending.jobs.length) && send(ws,pending))
            db.pushed(who,pending.messages.map(m=>m.id),Date.now())
        }
      } catch { safeClose(ws,1008) }
    }
  }
  // A device that asks for it keeps the numbers of its own rooms, the same ones `view` shows. No message, no right.
  sendRooms(ws,who) {
    const rooms=this.db().rooms(who).map(({id,title,rev,archived,members})=>({id,title,rev,archived,members}))
    const text=JSON.stringify(rooms.sort((a,b)=>a.id<b.id?-1:1))
    this.told??=new WeakMap()
    if(this.told.get(ws)!==text && send(ws,{event:'rooms',rooms})) this.told.set(ws,text)
  }
  async alarm() {
    this.next=null
    if(Date.now()>=Number(this.env.END) ||
       this.ctx.id.toString()!==this.env.MAIL.idFromName(this.env.SPACE).toString()) {
      for(const ws of this.ctx.getWebSockets()) safeClose(ws)
      await this.ctx.storage.deleteAll()
      this.studio=null
      return
    }
    const db=this.db()
    if(db.draining) return
    if(this.ctx.storage.transactionSync(()=>db.expire(Date.now()))) this.notify()
    this.schedule()
  }
  async fetch(req) { return stamped(req,this.env.SPACE,r=>this.answer(r)) }
  async answer(req) {
    let who,m
    try {
      const path=route(req,this.env)
      const token=await bearer(req)
      const auth=JSON.parse(this.env.ACCESS)
      check(isSecret(token) && Object.values(auth).every(isSecret) &&
        new Set(Object.values(auth)).size===Object.keys(auth).length,401,'unauthorized')
      who=Object.keys(auth).find(id=>equal(auth[id],token))
      check(who,401,'unauthorized')
      // Retain the exact wire digest for local receipt verification. Parsing and
      // re-encoding a numeric report can otherwise change its representation.
      const copy=path==='/v1'?req.clone():null
      m=copy?await input(req):null
      const original=m?.op==='notice'?await digest(await copy.text()):undefined
      const fingerprint=await digest(m?.op==='delegation' && isSecret(m.open)?m.open:JSON.stringify(m))
      const now=Date.now()
      check(now<Number(this.env.END),410,'expired')
      const db=this.db()
      if(m?.op==='door' && who!=='me') {
        // Before the check of rights: whoever lost them has to be able to say that its work has stopped, and only that.
        check(!db.draining,409,'draining')
        if(this.ctx.storage.transactionSync(()=>db.expire(now))) this.notify()
        this.schedule()
        const noted=this.ctx.storage.transactionSync(()=>db.door(who,m,now))
        if(noted==='new') this.notify(['me'])
        return json({id:m.job,noted:!!noted})
      }
      db.authenticate(who)
      if(m?.op==='quiesce') {
        check(this.env.LOCAL==='1' && who==='me' && m.space===this.env.SPACE && isID(m.nonce),403)
        if(!db.draining) {
          this.ctx.storage.transactionSync(()=>{
            inspectWindow(db.sql)
            db.sql.exec("INSERT INTO flags VALUES('draining',?)",m.nonce)
          })
          db.draining=m.nonce
        }
        // Keep accepting the reports of prior claims. Never turn a timeout into proof of completion.
        const busy=!!db.one("SELECT 1 FROM jobs WHERE state='running' OR (state='cancelled' AND lease>?) LIMIT 1",now)
        return json({nonce:db.draining,busy})
      }
      if(db.draining && m?.op!=='close' && !(m?.op==='finish' && isID(m.job) &&
         db.one("SELECT 1 FROM jobs WHERE id=? AND bot=? AND state='running'",m.job,who))) {
        return json({error:'draining'},409)
      }
      if(this.ctx.storage.transactionSync(()=>db.expire(now))) this.notify()
      this.schedule()
      if(path==='/stream') {
        const peers=this.sockets().filter(ws=>ws.deserializeAttachment().who===who)
        check(peers.length<(who==='me'?6:1),409,'already_connected')
        const [client,ws]=Object.values(new WebSocketPair())
        this.ctx.acceptWebSocket(ws,[who])
        const pulse=who!=='me' && req.headers.get('X-SwarmTrail-Pulse')==='1'
        ws.serializeAttachment({who,space:this.env.SPACE,deadline:pulse?now+QUIET_MS:null,
          ...(who!=='me' && req.headers.get('X-SwarmTrail-Rooms')==='1'?{rooms:true}:{})})
        send(ws,{event:'ready',who,space:this.env.SPACE,until:Number(this.env.END),
          ...(pulse?{heartbeat:HEARTBEAT_MS}:{}),
          ...(who!=='me'?{1:{door:true},2:{door:2}}[req.headers.get('X-SwarmTrail-Door')]??{}:{})})
        if(who!=='me') this.notify([who,'me'])
        return new Response(null,{status:101,webSocket:client})
      }
      const result=this.ctx.storage.transactionSync(()=>db.handle(who,m,fingerprint,now,this.online(),original))
      this.schedule()
      if(m.op==='close') {
        for(const ws of this.sockets()) safeClose(ws)
      } else if(m.op==='ack') this.notify(result.more?[who,'me']:['me'])
      else if(m.op==='claim' || m.op==='start') this.notify(['me'])
      else if(!['view','receipt','delegation'].includes(m.op) && !result.duplicate) this.notify()
      return json(result)
    } catch(e) {
      // The refusal rolled everything back. Keep only that it happened and what the device's record says.
      if(e instanceof Denied && ['start','finish'].includes(m?.op) &&
        this.ctx.storage.transactionSync(()=>this.db().refused(who,m,e.message,Date.now()))) this.notify(['me'])
      return error(e)
    }
  }
  // Only a negotiated heartbeat may refresh presence. It cannot renew a job or grant.
  webSocketMessage(ws,body) {
    const meta=ws.deserializeAttachment(),now=Date.now()
    if(body!=='pulse' || meta?.deadline==null || now>=Number(this.env.END) ||
       !livePeer(meta,this.env.SPACE,now)) return safeClose(ws,1008)
    ws.serializeAttachment({...meta,deadline:now+QUIET_MS})
  }
  webSocketClose(ws,code) {
    if(code!==1006 && ws.readyState<3) safeClose(ws)
    if(ws.deserializeAttachment()?.who!=='me' && Date.now()<Number(this.env.END)) this.notify(['me'])
  }
  webSocketError(ws) { safeClose(ws,1011) }
}

export default {
  fetch(req,env) {
    const u=new URL(req.url)
    if(u.origin===env.ORIGIN && u.pathname==='/healthz' && !u.search &&
        req.method==='GET' && Date.now()<Number(env.END)) {
      return json({service:'SwarmTrail',stage:'studio',route:'worker'})
    }
    return new Response(null,{status:404})
  }
}
