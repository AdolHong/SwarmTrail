// One dedicated service. It is installed once and keeps only the public half of the owner's signing key.
// A pairing is opened by grants signed on the owner's machine and holds until it is revoked. See LOCAL-ISSUER.md.
import {DurableObject} from 'cloudflare:workers'
import {Mailbox} from './mailbox.mjs'
import {Denied,bearer,check,digest,encoder,equal,exact,input,isID,isObject,isSecret,json,stamped} from './shared.mjs'

const FIELDS=['v','aud','pairing','endpoint','identity','key','sys','jti','until']
const OWNER=['standing','open']
const SKEW=10*60_000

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
  // The grant of an endpoint names no end. Whether it still counts is up to the mailbox, which knows who was revoked.
  // Only the owner's own short errand has one.
  const errand=claims?.identity==='owner'
  check(exact(claims,FIELDS) && claims.v===2 && isID(claims.pairing) && isID(claims.jti) && isSecret(claims.key) && ['Linux','macOS'].includes(claims.sys) &&
    (errand?claims.endpoint===null && Number.isSafeInteger(claims.until):
      isID(claims.endpoint) && claims.until===null && typeof claims.identity==='string' && /^bot-[a-z]$/.test(claims.identity)),401,'bad_grant')
  check(claims.aud===env.SERVICE,401,'wrong_service')
  check(!errand || now<claims.until*1000 && claims.until*1000<=now+SKEW,401,'clock_off')
  return claims
}

/** The book of pairings. It outlives the content of all of them: no pairing number and no key is ever accepted twice. */
export class RoundBook extends DurableObject {
  constructor(ctx,env) {
    super(ctx,env)
    ctx.storage.sql.exec(`CREATE TABLE IF NOT EXISTS pairings (n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE);
      CREATE TABLE IF NOT EXISTS used (key TEXT PRIMARY KEY, pairing TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS retired (at INTEGER PRIMARY KEY);`)
  }
  all(q,...args) { return [...this.ctx.storage.sql.exec(q,...args)] }
  look() { return {pairing:this.all('SELECT id FROM pairings ORDER BY n DESC LIMIT 1')[0]?.id??null,retired:this.all('SELECT 1 FROM retired').length>0} }
  admit(last,id,keys) {
    return this.ctx.storage.transactionSync(()=>{
      const cur=this.look(), known=keys.map(k=>this.all('SELECT pairing FROM used WHERE key=?',k)[0]?.pairing)
      if(cur.retired) return 'service_retired'
      // The very same opening again, after a lost answer. Its mailbox compares the rest.
      if(cur.pairing===id && known.every(x=>x===id)) return null
      if(cur.pairing!==last || this.all('SELECT 1 FROM pairings WHERE id=?',id).length) return 'pairing_used'
      if(known.some(Boolean)) return 'key_used'
      this.ctx.storage.sql.exec('INSERT INTO pairings(id) VALUES(?)',id)
      for(const k of keys) this.ctx.storage.sql.exec('INSERT INTO used VALUES(?,?)',k,id)
      return null
    })
  }
  retire(now) { this.ctx.storage.sql.exec('INSERT INTO retired SELECT ? WHERE NOT EXISTS (SELECT 1 FROM retired)',now) }
}

export class IssuedMailbox extends Mailbox {}

// The one address of this service. It was bound with the program, and no request can change it.
const served=env=>env.LOCAL===undefined?/^https:\/\/swarmtrail-[0-9a-f]{20}\.[a-z0-9-]{1,63}\.workers\.dev$/.test(env.ORIGIN):
  env.LOCAL==='1' && /^http:\/\/127\.0\.0\.1:[0-9]{4,5}$/.test(env.ORIGIN)
const failure=e=>e instanceof Denied?json({error:e.message},e.status):json({error:'internal_failure'},500)
const mailbox=(env,id)=>env.MAIL.getByName(id)

async function owner(m,claims,env,now) {
  const book=env.BOOK.getByName('book'), seen=await book.look()
  const last=seen.pairing?await mailbox(env,seen.pairing).standing():null
  // Whoever revoked the computer that signs has ended the signing too, even if the answer stopped halfway back then.
  if(last && !last.issuer) await book.retire(now)
  check(!seen.retired && last?.issuer!==false,410,'service_retired')
  if(m.op==='standing') {
    check(exact(m,['op']))
    return json({service:env.SERVICE,kid:env.KID,now,pairing:seen.pairing,state:!last?'none':!last.open?'opening':last.over?'over':'open'})
  }
  const c=m.conversation
  check(exact(m,['op','grants','issuer','code','conversation']) && Array.isArray(m.grants) && m.grants.length>1 && m.grants.length<=16 &&
    isID(m.issuer) && isSecret(m.code) && exact(c,['id','title']) && isID(c.id) && typeof c.title==='string' && c.title.length>0 && c.title.length<=80,400,'bad_opening')
  const all=await Promise.all(m.grants.map(g=>verify(g,env,now))), distinct=f=>new Set(all.map(f)).size===all.length
  check(all.every(x=>x.pairing===claims.pairing && x.endpoint) && distinct(x=>x.key) && distinct(x=>x.endpoint) && distinct(x=>x.identity) &&
    all.some(x=>x.endpoint===m.issuer),400,'bad_opening')
  check(!last || last.over || seen.pairing===claims.pairing,409,'pairing_open')
  check(!last?.over || seen.pairing!==claims.pairing,410,'pairing_over')
  const refused=await book.admit(seen.pairing,claims.pairing,all.map(x=>x.key))
  check(!refused,refused==='service_retired'?410:409,refused)
  // In the book first. If this stops halfway, only the same opening can finish it.
  check(await mailbox(env,claims.pairing).open({id:claims.pairing,digest:await digest(JSON.stringify([m.grants,m.issuer,m.code,c])),code:m.code,
    issuer:m.issuer,conversation:c,endpoints:all.map(x=>({id:x.endpoint,identity:x.identity,sys:x.sys,key:x.key}))}),409,'pairing_used')
  return json({opened:claims.pairing})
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
    return stamped(req,claims.pairing,async r=>{
      try {
        const token=await bearer(r)
        check(token && equal(token,claims.key),401,'wrong_key')
        if(claims.identity==='owner') {
          const m=api?await input(r):null
          check(isObject(m) && OWNER.includes(m.op),403,'owner_errands_only')
          return await owner(m,claims,env,now)
        }
        const headers=new Headers(r.headers)
        headers.delete('X-SwarmTrail-Grant')
        headers.set('X-SwarmTrail-Claims',JSON.stringify(claims))
        const res=await mailbox(env,claims.pairing).fetch(new Request(r,{headers}))
        // Only an answer that says a signing computer is out gets here with this mark. Both have to be on record.
        if(res.headers.get('X-SwarmTrail-Retire')) await env.BOOK.getByName('book').retire(now)
        return res
      } catch(e) { return failure(e) }
    })
  }
}
