import {SENDER,audit,bearer,check,Denied,equal,exact,hex,input,isID,isObject,json,respond} from './shared.mjs'
import {event,readTool,subscription,verify} from './events.mjs'
import {challenge} from './oauth.mjs'

const versions=['2025-11-25','2025-06-18','2025-03-26']
const principal=(s,hash)=>s.grant?.expires>Date.now() && equal(s.grant.hash,hash)
const failed=(id,code,message,data)=>json({jsonrpc:'2.0',id,error:{code,message,data}})
const result=(id,value)=>json({jsonrpc:'2.0',id,result:value})

export async function rpc(req,origin,snapshot,update,extension=null) {
  const hash=await bearer(req)
  const s=await snapshot()
  if ((!hash && (!req.headers.get('Content-Type') || !req.body || req.headers.get('Content-Length')==='0')) ||
      (req.headers.has('Authorization') && !principal(s,hash))) return challenge(origin,extension?.profile)
  if (req.method!=='POST') return respond(null,405,{Allow:'POST'})
  const msg=await input(req)
  check(isObject(msg) && msg.jsonrpc==='2.0' && typeof msg.method==='string')
  const {method,id,params:p={}}=msg
  check(isObject(p))
  if (id==null && method==='notifications/initialized') return respond(null,202)
  check(typeof id==='string' || Number.isSafeInteger(id))
  if (method==='initialize') return result(id,{
    protocolVersion:versions.includes(p.protocolVersion)?p.protocolVersion:versions[0],
    capabilities:{tools:{},events:{}},serverInfo:extension?.info||{name:'SwarmTrail Cloud',version:'0.1.0'}
  })
  if (method==='ping') return result(id,{})
  if (!principal(s,hash)) return challenge(origin,extension?.profile)
  if (method==='tools/list' || method==='events/list') {
    const tools=method==='tools/list'
    await update(box=>{check(principal(box,hash),401); audit(box,tools?'tools_list':'events_list')})
    return result(id,tools?{tools:[...extension?.tools||[],readTool]}:{events:[event]})
  }
  if (method==='tools/call') {
    if(extension && p.name!=='read_message')return extension.call(id,p,hash)
    if (p.name!=='read_message' || !exact(p.arguments,['message_id']) || !isID(p.arguments.message_id))
      return failed(id,-32602,'Expected one incoming message_id')
    const note=await update(box=>{
      check(principal(box,hash),401)
      const id=p.arguments.message_id
      if (box.note && box.note.id===id) {
        box.reads=(box.reads||0)+1
        audit(box,'note_read',{ref:box.ref})
        return {status:'found',sender:SENDER,message_id:id,body:box.note.body}
      }
      const letter=box.letters?.[id]
      if (letter) {
        letter.read=true
        box.reads=(box.reads||0)+1
        audit(box,'letter_read',{ref:id.slice(0,12)})
        return {status:'found',sender:letter.sender,message_id:id,body:letter.body}
      }
      audit(box,'read_refused')
      return null
    })
    const data=note || {status:'refused'}
    return result(id,{content:[{type:'text',text:JSON.stringify(data)}],structuredContent:data,isError:!note})
  }
  const add=method==='events/subscribe'
  if (!add && method!=='events/unsubscribe') return failed(id,-32601,'Method not found')
  let candidate
  try { candidate=await subscription(p,add,origin,s.grant.epoch) }
  catch {
    await update(box=>{ check(principal(box,hash),401);audit(box,'filter_or_callback_denied') })
    return failed(id,-32602,'Invalid filter or unapproved delivery target')
  }
  if (!add) {
    await update(box=>{
      check(principal(box,hash),401)
      box.revision++
      if (box.sub?.id===candidate.id) {
        delete box.sub
        audit(box,'event_unsubscribed')
      }
    })
    return result(id,{})
  }
  // A one-message trial cannot be silently rearmed by a later refresh. Unsubscribe
  // remains idempotent. A live registration can still renew its delivery key.
  if (extension?.oneShot && s.signalUsed && !s.sub) {
    await update(box=>{ check(principal(box,hash),401);audit(box,'subscription_spent') })
    return failed(id,-32602,'This single-message test has ended. A new test window is required.')
  }
  if(s.sub && s.sub.id===candidate.id && s.sub.key===candidate.key && s.sub.expires>Date.now()+60000 &&
      s.sub.verified>Date.now()-60000 && s.sub.expires<=Date.now()+candidate.ttl)
    return result(id,{id:s.sub.id,refreshBefore:new Date(s.sub.expires).toISOString(),cursor:null,truncated:false})
  if (s.sub && s.sub.id!==candidate.id) return failed(id,-32602,'Only one test listener is available')
  let status=0,reason='challenge_failed'
  try { status=await verify(candidate) }
  catch(err) { if (err.name==='TimeoutError') reason='timeout' }
  if (!(status>=200 && status<300)) {
    await update(box=>{ check(principal(box,hash),401);audit(box,'verification_failed',{status,reason}) })
    return failed(id,-32015,'CallbackEndpointError',{reason})
  }
  try {
    const expires=await update(box=>{
      check(principal(box,hash),401)
      // A concurrent unsubscribe, expiry or new authorization wins over the challenge.
      check(s.revision===box.revision,409)
      const expires=Math.min(box.grant.expires, Date.now()+candidate.ttl)
      const prev=box.sub
      const old=prev && prev.key!==candidate.key ? {oldKey:prev.key,oldUntil:Date.now()+60000} :
        prev?.oldUntil>Date.now() ? {oldKey:prev.oldKey,oldUntil:prev.oldUntil} : {}
      box.revision++
      box.sub={...candidate,...old,expires,verified:Date.now(),version:hex(10)}
      audit(box,'event_subscribed',{status})
      return expires
    })
    return result(id,{id:candidate.id, refreshBefore:new Date(expires).toISOString(),cursor:null,truncated:false})
  } catch (err) {
    if (err instanceof Denied && err.status===409) return failed(id,-32602,'Subscription changed during verification')
    throw err
  }
}
