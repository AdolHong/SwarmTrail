import {DurableObject} from 'cloudflare:workers'
import {audit,bearer,check,Denied,equal,exact,input,isID,isSecret,json,respond} from './shared.mjs'

const peers = ['mac','unknownpc']
const peerOf = role => role==='mac'?'unknownpc':'mac'
const fresh = () => ({messages:[],log:[],duplicates:0})
const tell = (ws,packet) => ws.send(JSON.stringify(packet))
const stamp = m => ({id:m.id.slice(0,12),from:m.from,messageKind:m.kind})
const errorResponse = e => e instanceof Denied ? json({error:e.message},e.status) : json({error:'internal_failure'},500)
const closed = () => respond(null,404)

function verifyRoute(request,env) {
  const u = new URL(request.url)
  check(u.protocol==='https:' && (u.origin===env.ORIGIN || u.origin===env.PAGES) && !u.search,404)
  check(!request.headers.has('Origin') && !request.headers.has('Cookie'),403)
  check([env.MAC_HASH,env.UBUNTU_HASH,env.CONTROL_HASH].every(isSecret) &&
        new Set([env.MAC_HASH,env.UBUNTU_HASH,env.CONTROL_HASH]).size===3,503)
  check(Number.isSafeInteger(+env.END) && Date.now()<+env.END,410,'expired')
  return u
}

function accept(box,role,m) {
  check(exact(m,['op','id','to','kind','parent','text']) && m.op==='send' && isID(m.id))
  check(m.to===peerOf(role) && typeof m.text==='string' && m.text.trim() &&
        m.text.length<=640 && !/[\x00-\x1f\x7f]/.test(m.text))
  check((m.kind==='question' && m.parent===null) || (m.kind==='answer' && isID(m.parent)))
  const prev=box.messages.find(old=>old.id===m.id)
  if(prev) {
    check(prev.from===role && prev.to===m.to && prev.kind===m.kind &&
      prev.parent===m.parent && prev.text===m.text,409,'id_conflict')
    box.duplicates++
    audit(box,'duplicate',stamp(prev))
    return {note:prev,duplicate:true}
  }
  check(box.messages.length<12,429,'full')
  if(m.parent) {
    const parent=box.messages.find(old=>old.id===m.parent)
    check(parent?.kind==='question' && parent.to===role && parent.acked,403,'wrong_thread')
    check(!box.messages.some(old=>old.parent===m.parent),409,'already_answered')
  }
  const note={id:m.id,from:role,to:m.to,kind:m.kind,parent:m.parent,text:m.text,
    created:Date.now(),acked:false,offers:0}
  box.messages.push(note)
  return {note,duplicate:false}
}

function receipt(s) {
  return {
    state:s.stopped?'revoked':'active', duplicates:s.duplicates,
    messages:s.messages.map(m=>({...stamp(m),parent:m.parent?.slice(0,12)||null,acked:m.acked,offers:m.offers})),
    events:s.log
  }
}

// Both HTTPS origins bind directly to this one SQLite-backed object. No HTTP relay
// between origins. No timer scans the inbox. An alarm only erases the expiring lab.
export class AgentMailbox extends DurableObject {
  current() { return this.ctx.storage.kv.get('box') || fresh() }
  change(fn) {
    return this.ctx.storage.transactionSync(()=>{
      const box=this.current()
      check(!box.stopped && Date.now()<+this.env.END,410,'revoked')
      const result=fn(box)
      this.ctx.storage.kv.put('box',box)
      return result
    })
  }
  online(role) {
    return this.ctx.getWebSockets(role).find(socket=>socket.readyState===1 &&
      socket.deserializeAttachment()?.window===this.env.WINDOW)
  }
  disconnect() {
    for(const ws of this.ctx.getWebSockets()) {
      try { ws.close(1000,'window closed') } catch {}
    }
  }
  async alarm() {
    if(Date.now()<+this.env.END) return
    this.disconnect()
    await this.ctx.storage.deleteAll()
  }
  async fetch(req) {
    try {
      const u=verifyRoute(req,this.env)
      const proof=await bearer(req)
      if (u.pathname==='/control' && u.origin===this.env.ORIGIN && req.method==='POST') {
        check(equal(this.env.CONTROL_HASH,proof),403)
        const cmd=await input(req)
        check(exact(cmd,['op']))
        if(cmd.op==='status') return json(receipt(this.current()))
        check(cmd.op==='revoke')
        this.ctx.storage.kv.put('box',{...fresh(),stopped:true})
        this.disconnect()
        return json({revoked:true})
      }
      check(u.pathname==='/agents' && req.method==='GET',404)
      const role=equal(proof,this.env.MAC_HASH)?'mac':equal(proof,this.env.UBUNTU_HASH)?'unknownpc':null
      check(role,401,'unauthorized')
      check(req.headers.get('Upgrade')?.toLowerCase()==='websocket',426)
      await this.ctx.storage.setAlarm(+this.env.END)
      check(!this.online(role),409,'already_connected')
      const route=u.origin===this.env.PAGES?'pages':'worker'
      const pending=this.change(box=>{
        audit(box,'online',{role,route})
        const unread=box.messages.filter(m=>m.to===role && !m.acked)
        for(const m of unread) {
          m.offers++
          audit(box,'recovered',{...stamp(m),attempt:m.offers})
        }
        return unread
      })
      const [client,server]=Object.values(new WebSocketPair())
      this.ctx.acceptWebSocket(server,[role])
      server.serializeAttachment({role,window:this.env.WINDOW})
      tell(server,{op:'ready',role,route,unread:pending.length,until:+this.env.END})
      for(const m of pending) this.offer(server,m)
      return new Response(null,{status:101,webSocket:client})
    } catch(e) { return errorResponse(e) }
  }
  offer(ws,m) {
    const {id,from,to,kind,parent,text,created,offers}=m
    try { tell(ws,{op:'message',id,from,to,kind,parent,text,created,attempt:offers}) }
    catch { try { ws.close(1011,'resume from inbox') } catch {} }
  }
  webSocketMessage(ws,frame) {
    try {
      const a=ws.deserializeAttachment()
      check(a && a.window===this.env.WINDOW && peers.includes(a.role) && this.online(a.role)===ws,403)
      const role=a.role
      check(typeof frame==='string' && frame.length<=4096)
      let m
      try { m=JSON.parse(frame) } catch {throw new Denied()}
      if(m?.op==='ack') {
        check(exact(m,['op','id']) && isID(m.id))
        const rec=this.change(box=>{
          const note=box.messages.find(old=>old.id===m.id)
          check(note && note.to===role && note.offers>0,403)
          if(!note.acked) {
            note.acked=true
            audit(box,'ack',stamp(note))
          }
          return note.id
        })
        tell(ws,{op:'acked',id:rec})
        return
      }
      const peer=this.online(peerOf(role))
      const {note,duplicate}=this.change(box=>{
        const result=accept(box,role,m)
        if(!result.duplicate) {
          if(peer) result.note.offers++
          audit(box,'stored',{...stamp(result.note),online:!!peer})
        }
        return result
      })
      // Output gates stop both frames until the SQLite commit is durable.
      if(!duplicate && peer) this.offer(peer,note)
      tell(ws,{op:'stored',id:note.id,online:!!peer,duplicate,acked:note.acked})
    } catch(e) {
      tell(ws,{op:'error',error:e instanceof Denied?e.message:'internal_failure'})
      if(!(e instanceof Denied) || e.status===410) ws.close(1008,'denied')
    }
  }
  webSocketClose(ws,code) {
    if (code!==1006 && ws.readyState<3) ws.close(1000,'closed')
  }
  webSocketError(ws) {
    try { ws.close(1011,'connection failed') } catch {}
  }
}

export default {
  async fetch(req,env) {
    try {
      const u=verifyRoute(req,env)
      if (u.origin!==env.ORIGIN) return closed()
      if (u.pathname==='/healthz' && req.method==='GET')
        return json({service:'SwarmTrail',stage:'agents',route:'worker'})
      if (!['/agents','/control'].includes(u.pathname)) return closed()
      return await env.MAIL.getByName(env.WINDOW).fetch(req)
    } catch(e) { return errorResponse(e) }
  }
}
