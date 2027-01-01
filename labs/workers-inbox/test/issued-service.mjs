/** The dedicated service in real workerd, with a clock and a few levers that only the tests have. */
import {VERSION} from '../src/shared.mjs'
import assert from 'node:assert/strict'
import {createHash,generateKeyPairSync,randomBytes,sign} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'

export const ORIGIN='http://127.0.0.1:9080', DAY=86400_000
export const uid=()=>randomBytes(16).toString('hex'), secret=()=>randomBytes(32).toString('base64url')
export const sha=x=>createHash('sha256').update(x).digest('base64url'), b64=x=>Buffer.from(x).toString('base64url')
export const MODULES=['issued-worker','mailbox','grants','limits','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
const LEVERS=`import service,{IssuedMailbox as Real,RoundBook} from './issued-worker.mjs'
const real=Date.now.bind(Date); let ahead=0, hold=false, written=0
Date.now=()=>real()+ahead
export {RoundBook}
export class IssuedMailbox extends Real {
  clear() { return hold?undefined:super.clear() }
  tick() { return this.alarm() }
  // Every statement of the mailbox, its limits and its grants goes through these two.
  all(q,...a) { const c=this.ctx.storage.sql.exec(q,...a), x=[...c]; written+=c.rowsWritten; return x }
  run(q,...a) { this.all(q,...a) }
  rows(q) { return this.all(q) }
  due() { return this.ctx.storage.getAlarm() }
}
export default {async fetch(req,env) {
  const url=new URL(req.url)
  if(url.pathname!=='/_test') return service.fetch(req,env)
  const m=await req.json()
  // Whole requests, one after the other, each through the front door. Only the way from the tests to here is shared.
  if(m.several) {
    const out=[]
    for(const x of m.several) { const r=await service.fetch(new Request(x.url,x.init),env); out.push({status:r.status,text:await r.text()}) }
    return Response.json(out)
  }
  const box=m.pairing && env.MAIL.getByName(m.pairing)
  if(m.ahead!==undefined) ahead=m.ahead
  if(m.hold!==undefined) hold=m.hold
  if(m.written) { const n=written; written=0; return Response.json(n) }
  if(m.tick) await box.tick()
  if(m.open) return Response.json(await box.open(m.open))
  return Response.json(m.book?await env.BOOK.getByName('book').all(m.sql):m.sql?await box.rows(m.sql):m.due?await box.due():null)
}}`

export function issuer() {
  const {privateKey,publicKey}=generateKeyPairSync('ed25519'), pub=publicKey.export({format:'jwk'}).x
  const kid=sha(Buffer.from(pub,'base64url'))
  const make=(claims,head={alg:'EdDSA',typ:'st-grant+jwt',kid})=>{
    const text=b64(JSON.stringify(head))+'.'+b64(typeof claims==='string'?claims:JSON.stringify(claims))
    return text+'.'+b64(sign(null,Buffer.from(text),privateKey))
  }
  return {pub,kid,make}
}

export async function service(t,modules=MODULES) {
  const dir=await mkdtemp(join(tmpdir(),'si-')), key=issuer(), aud=uid(), open=[]
  let mf, ahead=0
  const start=async()=>{
    await mf?.dispose()
    mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,workers:[{name:'service',compatibilityDate:'2026-08-01',
      modules:[{type:'ESModule',path:'src/_levers.mjs',contents:LEVERS},...modules],bindings:{LOCAL:'1',ORIGIN,SERVICE:aud,ISSUER:key.pub,KID:key.kid},
      durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}))
    await mf.ready
    if(ahead) await lever({ahead})
  }
  const lever=async m=>{ if(m.ahead!==undefined) ahead=m.ahead; return (await mf.dispatchFetch(ORIGIN+'/_test',{method:'POST',body:JSON.stringify(m)})).json() }
  await start()
  t.after(async()=>{for(const ws of open) try { ws.close() } catch {};await mf.dispose();await rm(dir,{recursive:true,force:true})})
  const now=()=>Date.now()+ahead
  const pairing=(names=['bot-a','bot-b'],signer=key)=>{
    const p={id:uid(),code:uid(),conversation:{id:uid(),title:'两台'},ends:{}}
    const claim=(x={})=>({v:2,aud,pairing:p.id,endpoint:uid(),identity:'bot-a',key:'',sys:'Linux',jti:uid(),until:null,...x})
    for(const identity of names) {
      const k=secret(), claims=claim({identity,key:sha(k)})
      p.ends[identity]={k,claims,grant:signer.make(claims),id:claims.endpoint}
    }
    p.owner=(x={})=>{ const k=secret(); return {k,grant:signer.make(claim({identity:'owner',endpoint:null,key:sha(k),until:Math.floor(now()/1000)+300,...x}))} }
    p.opening=(x={})=>({op:'open',grants:names.map(n=>p.ends[n].grant),issuer:p.ends['bot-a'].id,code:sha('swarmtrail-revoke\n'+p.id+'\n'+p.code),conversation:p.conversation,...x})
    return p
  }
  const sent=(who,body,{headers={},method='POST'}={})=>({method,...(method==='POST'?{body:JSON.stringify(body)}:{}),headers:{'Content-Type':'application/json','X-SwarmTrail-Version':VERSION,
    ...(who?.k?{Authorization:'Bearer '+who.k}:{}),...(who?.grant?{'X-SwarmTrail-Grant':who.grant}:{}),...headers}})
  const ask=async(who,body,status=200,{path='/v1',...how}={})=>{
    const r=await mf.dispatchFetch(ORIGIN+path,sent(who,body,how))
    const text=await r.text()
    assert.equal(r.status,status,(body?.op??'')+' '+text.slice(0,200))
    return text?JSON.parse(text):{}
  }
  /** [who, body, status] each, strictly in this order, in one trip. */
  const several=async calls=>(await lever({several:calls.map(([who,body])=>({url:ORIGIN+'/v1',init:sent(who,body)}))})).map(({status,text},i)=>{
    assert.equal(status,calls[i][2]??200,calls[i][1].op+' '+text.slice(0,200))
    return JSON.parse(text)
  })
  const paired=async names=>{ const p=pairing(names); await ask(p.owner(),p.opening()); return p }
  /** A mailbox of its own, past the book that allows one at a time. Only so can many be looked at together. */
  const aside=async names=>{
    const p=pairing(names), m=p.opening()
    assert.ok(await lever({pairing:p.id,open:{id:p.id,digest:sha(p.id),code:m.code,issuer:m.issuer,conversation:p.conversation,
      endpoints:Object.entries(p.ends).map(([identity,e])=>({id:e.id,identity,sys:'Linux',key:sha(e.k)}))}}))
    return p
  }
  const say=(p,who,body='虚构留言',{status=200,...x}={})=>ask(p.ends[who],{op:'say',key:uid(),conversation:p.conversation.id,in_reply_to:null,body,ttl:30*86400,auto:null,...x},status)
  const line=async(p,who,status=101)=>{
    const {k,grant}=p.ends[who]
    const r=await mf.dispatchFetch(ORIGIN+'/stream',{headers:{Upgrade:'websocket',Authorization:'Bearer '+k,'X-SwarmTrail-Grant':grant,'X-SwarmTrail-Version':VERSION}})
    assert.equal(r.status,status)
    if(status!==101) return r.json()
    const ws=r.webSocket, seen=[]; let wake=()=>{}, closed=null
    ws.accept(); open.push(ws)
    ws.addEventListener('message',e=>{ seen.push(e.data==='pulse'?e.data:JSON.parse(e.data)); wake() })
    ws.addEventListener('close',e=>{ closed=e.code; wake() })
    const until=async f=>{ for(const end=Date.now()+5000;;) { const x=f(); if(x) return x; if(Date.now()>end) throw Error('nothing came: '+JSON.stringify(seen).slice(0,300)); await new Promise(r=>{wake=r;setTimeout(r,200)}) } }
    return {ws,seen,closed:()=>until(()=>closed),
      notes:n=>until(()=>{ const all=seen.filter(x=>x.event==='notes').flatMap(x=>x.notes); return all.length>=n && all }),
      event:name=>until(()=>seen.findLast(x=>x.event===name))}
  }
  const ack=(p,who,...notes)=>ask(p.ends[who],{op:'ack',notes:notes.map(({id,digest})=>({id,digest}))})
  const status=async(p,who,...keys)=>(await ask(p.ends[who],{op:'status',keys})).notes
  return {dir,ask,several,pairing,paired,aside,say,line,ack,status,start,lever,key,aud,now,go:ms=>lever({ahead:ahead+ms})}
}
