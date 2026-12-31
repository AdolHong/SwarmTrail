// One dedicated service. It is installed once and keeps only the public half of the owner's signing key.
// Every window is opened by grants signed on the owner's machine. See LOCAL-ISSUER.md for the contract.
import {DurableObject} from 'cloudflare:workers'
import {AgentMailbox} from './studio.mjs'
import {Denied,bearer,check,digest,encoder,equal,exact,input,isID,isObject,isSecret,json,stamped} from './shared.mjs'

const MEMBERS=['me','bot-a','bot-b','bot-c']
// The owner and end A, and with them every end that was invited: one or two others, in this order.
const complete=ids=>ids.length>2 && ids[0]==='me' && ids[1]==='bot-a' && String(ids)===String(MEMBERS.filter(id=>ids.includes(id)))
const FIELDS=['v','aud','round','space','sub','key','sys','jti','nbf','exp']
const LONGEST=120*60
const OWNER=['status','open','close','retire']
// Text only. No role, no right and no later change of either opens the way to work.
const LETTERS=['view','ack','notice','receipt','post','new','edit','member','actor','cancel','pin']

const bytes=text=>{
  check(/^[A-Za-z0-9_-]+$/.test(text),401,'unauthorized')
  const raw=atob(text.replaceAll('-','+').replaceAll('_','/'))
  const out=Uint8Array.from(raw,c=>c.charCodeAt(0))
  // One spelling per value. Otherwise the same grant could be written in several ways.
  check(btoa(raw).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'')===text,401,'unauthorized')
  return out
}
const parse=raw=>JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw))

/** RFC 7515 compact form with exactly one algorithm. The signature is checked before a single field is read. */
export async function verify(text,env,now) {
  let claims
  try {
    check(typeof text==='string' && text.length<=1200)
    const parts=text.split('.')
    check(parts.length===3)
    const head=parse(bytes(parts[0]))
    check(exact(head,['alg','typ','kid']) && head.alg==='EdDSA' && head.typ==='st-grant+jwt' && head.kid===env.KID)
    const key=await crypto.subtle.importKey('raw',bytes(env.ISSUER),'Ed25519',false,['verify'])
    check(await crypto.subtle.verify('Ed25519',key,bytes(parts[2]),encoder.encode(parts[0]+'.'+parts[1])))
    claims=parse(bytes(parts[1]))
  } catch { throw new Denied(401,'unauthorized') }
  const time=n=>Number.isSafeInteger(n) && n>0
  check(exact(claims,FIELDS) && claims.v===1 && time(claims.round) && isID(claims.space) && isID(claims.jti) &&
    MEMBERS.includes(claims.sub) && isSecret(claims.key) && ['Linux','macOS'].includes(claims.sys) &&
    time(claims.nbf) && time(claims.exp) && claims.exp>claims.nbf && claims.exp-claims.nbf<=LONGEST,401,'bad_grant')
  check(claims.aud===env.SERVICE,401,'wrong_service')
  check(now>=claims.nbf*1000,401,'not_yet_valid')
  check(now<claims.exp*1000,410,'expired')
  return claims
}

/** The book of rounds. It outlives the content of every window and is the last word on whether a round is over. */
export class RoundBook extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env)
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS rounds (round INTEGER PRIMARY KEY, space TEXT NOT NULL UNIQUE,
      until INTEGER NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS used (key TEXT PRIMARY KEY, round INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS retired (at INTEGER PRIMARY KEY);`)
  }
  all(q,...args) { return [...this.ctx.storage.sql.exec(q,...args)] }
  last() { return this.all('SELECT * FROM rounds ORDER BY round DESC LIMIT 1')[0]??null }
  look(now) {
    const cur=this.last()
    return {round:cur?.round??0,state:!cur?'none':cur.state==='closed'?'closed':now>=cur.until?'expired':cur.state,
      space:cur?.space??null,retired:this.all('SELECT 1 FROM retired').length>0}
  }
  admit({round,space,until,digest,keys},now) {
    return this.ctx.storage.transactionSync(()=>{
      const cur=this.last()
      // The very same opening again, after a lost answer. Nothing is opened twice, and nothing closed comes back.
      if(cur?.round===round && cur.space===space && cur.digest===digest)
        return cur.state==='closed'?{refused:'closed'}:{again:true}
      if(this.look(now).retired) return {refused:'service_retired'}
      if(cur && cur.state!=='closed' && now<cur.until) return {refused:'round_open'}
      if(round!==(cur?.round??0)+1) return {refused:'wrong_round'}
      if(this.all('SELECT 1 FROM rounds WHERE space=?',space).length) return {refused:'wrong_round'}
      if(keys.some(k=>this.all('SELECT 1 FROM used WHERE key=?',k).length)) return {refused:'key_used'}
      this.ctx.storage.sql.exec("INSERT INTO rounds VALUES(?,?,?,?,'opening')",round,space,until,digest)
      for(const k of keys) this.ctx.storage.sql.exec('INSERT INTO used VALUES(?,?)',k,round)
      return {again:false}
    })
  }
  mark(round,space,state) {
    return this.ctx.storage.transactionSync(()=>{
      const row=this.all('SELECT state FROM rounds WHERE round=? AND space=?',round,space)[0]
      if(!row || row.state==='closed' && state!=='closed') return false
      this.ctx.storage.sql.exec('UPDATE rounds SET state=? WHERE round=?',state,round)
      return true
    })
  }
  retire(now) { this.ctx.storage.sql.exec('INSERT INTO retired SELECT ? WHERE NOT EXISTS (SELECT 1 FROM retired)',now) }
}

/** The existing mailbox, one object per window. What a deployment used to fix now comes from the opening. */
export class IssuedMailbox extends AgentMailbox {
  constructor(ctx,env) {
    super(ctx,env)
    this.fixed=env
    ctx.blockConcurrencyWhile(async()=>{ this.use(await ctx.storage.get('window')) })
  }
  use(window) {
    this.window=window??null
    // Without an opening there is no deadline in the future and nobody to let in.
    this.env={...this.fixed,PAGES:this.fixed.ORIGIN,SPACE:window?.space??'',END:String(window?.until??0),
      ACCESS:JSON.stringify(window?.access??{}),PEOPLE:JSON.stringify(window?.people??[])}
  }
  async open(window) {
    if(this.window) return this.window.digest===window.digest
    await this.ctx.storage.put('window',window)
    this.use(window)
    this.db()
    this.schedule()
    return true
  }
  async alarm() {
    await super.alarm()
    // The parent has wiped everything after the deadline, including the opening.
    if(this.window && Date.now()>=this.window.until) this.use(null)
  }
  async fetch(req) {
    const claims=JSON.parse(req.headers.get('X-SwarmTrail-Claims'))
    return stamped(req,claims.space,async r=>{
      try {
        const w=this.window
        check(w,403,'not_open')
        check(claims.round===w.round && claims.space===w.space && equal(w.access[claims.sub],claims.key),403,'wrong_grant')
        if(new URL(r.url).pathname==='/v1') {
          const m=await input(r.clone())
          check(isObject(m) && (claims.sub==='me' && m.op==='close' || LETTERS.includes(m.op)),403,'letters_only')
          check(!(m.op==='post' && !(Array.isArray(m.plan) && m.plan.length===0)) && m.wake!==true && m.delegate!==true &&
            !(m.op==='new' && Array.isArray(m.members) && m.members.some(x=>x?.wake!==false)),403,'letters_only')
        }
        return await this.answer(r)
      } catch(e) { return failure(e) }
    })
  }
}

// The one address of this service. It was bound with the program, and no request can change it.
const served=env=>env.LOCAL===undefined?/^https:\/\/swarmtrail-[0-9a-f]{20}\.[a-z0-9-]{1,63}\.workers\.dev$/.test(env.ORIGIN):
  env.LOCAL==='1' && /^http:\/\/127\.0\.0\.1:[0-9]{4,5}$/.test(env.ORIGIN)
const failure=e=>e instanceof Denied?json({error:e.message},e.status):json({error:'internal_failure'},500)
const people=claims=>claims.filter(c=>c.sub!=='me').map(c=>{
  const name=c.sub.slice(-1).toUpperCase()
  return {id:c.sub,name,device:name+' 端 · '+c.sys,caps:['advice','listen']}
})

async function owner(m,claims,env,now,forward) {
  const book=env.BOOK.getByName('rounds')
  if(m.op==='status') {
    check(exact(m,['op']))
    return json({...await book.look(now),now,service:env.SERVICE,kid:env.KID})
  }
  if(m.op==='open') {
    check(exact(m,['op','grants']) && Array.isArray(m.grants) && m.grants.length<=MEMBERS.length,400,'bad_opening')
    const all=await Promise.all(m.grants.map(g=>verify(g,env,now)))
    const [first]=all
    check(complete(all.map(c=>c.sub)) && all.every(c=>c.round===first.round && c.space===first.space &&
      c.nbf===first.nbf && c.exp===first.exp) && new Set(all.map(c=>c.key)).size===all.length &&
      all[0].jti===claims.jti,400,'bad_opening')
    const window={round:first.round,space:first.space,until:first.exp*1000,digest:await digest(m.grants.join('\n')),
      access:Object.fromEntries(all.map(c=>[c.sub,c.key])),people:people(all)}
    const seen=await book.admit({...window,keys:all.map(c=>c.key)},now)
    check(!seen.refused,seen.refused==='closed'?410:409,seen.refused)
    // Entered in the book first. If this stops halfway, only the same opening can finish it.
    check(await env.MAIL.getByName(window.space).open(window),409,'round_used')
    check(await book.mark(window.round,window.space,'open'),409,'round_used')
    return json({opened:window.round,space:window.space,until:window.until})
  }
  if(m.op==='retire') {
    check(exact(m,['op','service']) && m.service===env.SERVICE)
    await book.retire(now)
    return json({retired:true})
  }
  // Close. The window first, then the book. Only both together count, and asking again gives the same answer.
  check(exact(m,['op','space']) && m.space===claims.space)
  const res=await forward()
  const body=await res.clone().json().catch(()=>null)
  if(res.status===200 && body?.closed===true || res.status===410 && body?.error==='closed')
    check(await book.mark(claims.round,claims.space,'closed'),503,'book_unconfirmed')
  return res
}

export default {
  async fetch(req,env) {
    if(!served(env))
      return new Response(null,{status:404})
    const url=new URL(req.url), now=Date.now()
    const api=req.method==='POST' && url.pathname==='/v1'
    const ws=req.method==='GET' && url.pathname==='/stream' && req.headers.get('Upgrade')?.toLowerCase()==='websocket'
    if(url.origin!==env.ORIGIN || url.search || !(api||ws) || req.headers.has('Origin') || req.headers.has('Cookie'))
      return new Response(null,{status:404})
    let claims
    try { claims=await verify(req.headers.get('X-SwarmTrail-Grant'),env,now) }
    catch(e) { return failure(e) }
    return stamped(req,claims.space,async r=>{
      try {
        const token=await bearer(r)
        check(token && equal(token,claims.key),401,'wrong_key')
        const headers=new Headers(r.headers)
        headers.delete('X-SwarmTrail-Grant')
        headers.set('X-SwarmTrail-Claims',JSON.stringify(claims))
        const copy=api?r.clone():null
        const forward=()=>env.MAIL.getByName(claims.space).fetch(new Request(r,{headers}))
        const m=copy?await input(copy):null
        if(OWNER.includes(m?.op)) {
          check(claims.sub==='me',403,'owner_only')
          return await owner(m,claims,env,now,forward)
        }
        return await forward()
      } catch(e) { return failure(e) }
    })
  }
}
