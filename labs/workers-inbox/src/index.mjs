import {DurableObject} from 'cloudflare:workers'
import {audit,bearer,check,Denied,digest,equal,exact,input,isID,isSecret,json,respond} from './shared.mjs'
import {authorize,discovery,token} from './oauth.mjs'
import {claim,complete,deliver,queue} from './events.mjs'
import {rpc} from './mcp.mjs'

const empty=()=>({pairs:{},revision:0,log:[],duplicates:0,reads:0})
const prune=(s,now)=>{
  for(const k of Object.keys(s.pairs)) if(s.pairs[k].expires<=now) delete s.pairs[k]
  if(s.code?.expires<=now) delete s.code
  if(s.grant?.expires<=now) delete s.grant
  if(s.sub && (!s.grant || s.sub.expires<=now)) {
    s.revision++
    delete s.sub
    audit(s,'subscription_expired')
  }
  if(s.sub?.oldUntil<=now) {delete s.sub.oldKey;delete s.sub.oldUntil}
  return s
}
function receipt(s) {
  return {
    state:s.stopped?'revoked':'active', tokenUntil:s.grant?.expires||null,
    listenerUntil:s.sub?.expires||null, notes:s.note?1:0, duplicates:s.duplicates, reads:s.reads,
    pending:!!s.pending, acknowledged:!!s.ack, ref:s.ref||null, events:s.log
  }
}
function validRequest(req,env) {
  const url=new URL(req.url)
  const viaPages=env.PAGES && url.origin===env.PAGES
  check(url.origin===env.ORIGIN || (viaPages && url.pathname==='/desk/peer'),404)
  check(url.protocol==='https:' && (url.pathname==='/authorize' && req.method==='GET' || !url.search),400)
  const browser=req.headers.get('Origin')
  check(!browser || [env.ORIGIN,'https://chatgpt.com'].includes(browser),403)
  check(!req.headers.has('Content-Encoding'),415)
  check(isSecret(env.SENDER_HASH) && isSecret(env.OPERATOR_HASH) && env.OPERATOR_HASH!==env.SENDER_HASH,503)
  check(Number.isSafeInteger(Number(env.END)) && Number(env.END)>Date.now(),410,'expired')
  return url
}
function failure(e) {
  if(e instanceof Denied) return json({error:e.message},e.status)
  return json({error:'internal_failure'},500)
}

export class Inbox extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env)
    this.end=Number(env.END)
  }
  // One grant, one subscriber, one note. Only state changes schedule a wakeup:
  // expiry, a pending delivery, or recovery from an interrupted attempt.
  async update(change,allowStopped=false) {
    return this.ctx.storage.transaction(async tx=>{
      const now=Date.now()
      check(now<this.end,410)
      const box=prune((await tx.get('box'))||empty(),now)
      check(!box.stopped || allowStopped,410,'revoked')
      const result=change(box)
      await tx.put('box',box)
      const due=[this.end,box.code?.expires,box.grant?.expires,box.sub?.expires,box.sub?.oldUntil,
        ...Object.values(box.pairs).map(p=>p.expires)]
      if (box.pending && box.sub) due.push(box.pending.due)
      const next=Math.max(now+1,Math.min(...due.filter(Number.isFinite)))
      if (await tx.getAlarm()!==next) await tx.setAlarm(next)
      return result
    })
  }
  async snapshot() {
    return prune((await this.ctx.storage.get('box'))||empty(),Date.now())
  }
  async alarm() {
    if (Date.now()>=this.end) {
      await this.ctx.storage.deleteAll()
      return
    }
    const job=await this.update(claim,true)
    if (!job) return
    const status=await deliver(job)
    if (Date.now()<this.end) await this.update(s=>complete(s,job,status),true)
  }
  async fetch(req) {
    try {
      const {pathname:path,origin}=validRequest(req,this.env)
      const mutate=fn=>this.update(fn)
      if (path==='/control' && req.method==='POST') {
        check(equal(await bearer(req),this.env.OPERATOR_HASH),403)
        const p=await input(req)
        if (exact(p,['op']) && p.op==='status') return json(receipt(await this.snapshot()))
        if (exact(p,['op']) && p.op==='revoke') {
          await this.update(s=>{
            for(const k of Object.keys(s)) delete s[k]
            Object.assign(s,empty(),{stopped:true})
          },true)
          return json({revoked:true})
        }
        check(exact(p,['op','pair']) && p.op==='approve' && typeof p.pair==='string' && /^[a-f0-9]{16}$/.test(p.pair))
        await mutate(s=>{
          check(s.pairs[p.pair] && !s.pairs[p.pair].approved,409)
          s.pairs={[p.pair]:{...s.pairs[p.pair],approved:true}}
          audit(s,'approved')
        })
        return json({approved:true})
      }
      if(path==='/desk/peer' && req.method==='POST'){
        check(equal(await bearer(req),this.env.SENDER_HASH),403)
        const p=await input(req)
        check(exact(p,['op','recipient','id','body']) && p.op==='send' && p.recipient==='web' &&
          isID(p.id) && typeof p.body==='string' && /^虚构信号 [A-Z]{2}-[0-9]{5}$/.test(p.body))
        const ref=(await digest(p.id)).slice(0,16)
        return json(await mutate(s=>{
          const stored=queue(s,p.id,p.body,origin===this.env.PAGES?'pages':'worker')
          s.ref=ref
          return stored
        }))
      }
      if (path==='/authorize') return await authorize(req,origin,mutate)
      if (path==='/token' && req.method==='POST') return await token(req,origin,this.end,mutate)
      if (path==='/mcp') return await rpc(req,origin,()=>this.snapshot(),mutate)
      return respond(null,404)
    } catch(e) { return failure(e) }
  }
}

export default {
  async fetch(req,env) {
    try {
      const {origin,pathname}=validRequest(req,env)
      if (origin!==env.ORIGIN) return respond(null,404)
      if (req.method==='GET') {
        if(pathname==='/healthz') return json({service:'SwarmTrail',stage:'worker'})
        const config=discovery(pathname,origin)
        if(config) return config
      }
      if(!['/authorize','/token','/mcp','/control','/desk/peer'].includes(pathname)) return respond(null,404)
      return await env.INBOX.getByName('blank-inbox').fetch(req)
    } catch(e) { return failure(e) }
  }
}
