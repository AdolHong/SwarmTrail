export const CLIENT = 'swarmtrail-chatgpt'
export const REDIRECT = 'https://chatgpt.com/connector_platform_oauth_redirect'
export const SCOPES = ['desk.notify', 'desk.read']
export const EVENT = 'message.created'
export const SENDER = 'unknownpc'
export const MAX_INPUT = 16 * 1024
export const encoder = new TextEncoder()
export const b64 = bytes => btoa(String.fromCharCode(...bytes))
export const random = (n = 32) => b64url(crypto.getRandomValues(new Uint8Array(n)))
export const hex = n => [...crypto.getRandomValues(new Uint8Array(n))]
  .map(b => b.toString(16).padStart(2, '0')).join('')
export const b64url = bytes => b64(bytes).replaceAll('+','-').replaceAll('/','_').replace(/=+$/, '')
export async function digest(text) {
  return b64url(new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(text))))
}
export function equal(a,b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false
  const left = encoder.encode(a), right = encoder.encode(b)
  return left.length === right.length && crypto.subtle.timingSafeEqual(left, right)
}
export class Denied extends Error {
  constructor(status=400, reason='invalid_request') {
    super(reason)
    this.status = status
  }
}
export function check(ok, status, reason) {
  if (!ok) throw new Denied(status, reason)
}
export const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value)
export const exact = (obj, fields) => isObject(obj) && Object.keys(obj).length === fields.length &&
  fields.every(k => Object.hasOwn(obj, k))
export const isID = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)
export const isSecret = s => typeof s === 'string' && /^[a-zA-Z0-9_-]{43}$/.test(s)
export async function bearer(req) {
  const raw = /^Bearer ([a-zA-Z0-9_-]{43})$/i.exec(req.headers.get('Authorization') || '')
  return raw ? digest(raw[1]) : null
}
export function respond(body,status=200,headers={}) {
  return new Response(body, {status,headers:{
    'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
    'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    ...headers
  }})
}
export const json = (data,status,headers) => respond(JSON.stringify(data),status,
  {'Content-Type':'application/json; charset=utf-8',...headers})
export async function input(req, type='application/json') {
  check(!req.headers.has('Content-Encoding'),415)
  check(req.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() === type,415)
  check(Number(req.headers.get('Content-Length') || 0) <= MAX_INPUT,413)
  const bytes = await limited(req.body, MAX_INPUT)
  if (type !== 'application/json') return bytes
  try { return JSON.parse(bytes) } catch { throw new Denied() }
}
export async function limited(body, limit) {
  check(body)
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', {fatal:true})
  let text = ''
  try {
    for (;;) {
      const {value,done} = await reader.read()
      if (done) return text+decoder.decode()
      limit -= value.byteLength
      check(limit >= 0,413)
      text += decoder.decode(value,{stream:true})
    }
  } catch (err) {
    await reader.cancel().catch(()=>{})
    throw err instanceof Denied ? err : new Denied()
  }
}
// Names the window that refused, without revealing it. Clients settle nothing on a refusal
// that lacks this or carries another window's digest. An edge page can produce neither.
export async function stamped(res,space) {
  if(res.status<400) return res
  const out=new Response(res.body,res)
  out.headers.set('X-SwarmTrail-Window',await digest(space))
  return out
}
export function audit(s, kind, attrs={}) {
  s.log.push({at:Date.now(), kind, ...attrs})
  if (s.log.length > 64) s.log.shift()
}
