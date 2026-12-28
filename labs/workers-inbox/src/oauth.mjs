import {CLIENT, REDIRECT, SCOPES, audit, check, digest, equal, hex, input, isSecret, json, random, respond} from './shared.mjs'
const form='application/x-www-form-urlencoded'
const defaults={scopes:SCOPES,client:CLIENT,redirect:REDIRECT,
  title:'SwarmTrail Cloud · 独立测试收件箱',
  message:'仅允许 ChatGPT 订阅 unknownpc 的测试提醒并按编号读取一封虚构信。无发信权或设备控制权。'}
const cookie='__Host-stlab-'

export function discovery(path, origin, profile=defaults) {
  origin+=profile.path||''
  if (['/.well-known/oauth-protected-resource','/.well-known/oauth-protected-resource/mcp'].includes(path))
    return json({resource:origin+'/mcp',authorization_servers:[origin],scopes_supported:profile.scopes,
      bearer_methods_supported:['header']})
  if (path==='/.well-known/oauth-authorization-server')
    return json({issuer:origin, authorization_endpoint:origin+'/authorize',token_endpoint:origin+'/token',
      response_types_supported:['code'],grant_types_supported:['authorization_code'],
      token_endpoint_auth_methods_supported:['none'], code_challenge_methods_supported:['S256'],
      authorization_response_iss_parameter_supported:true, scopes_supported:profile.scopes})
  return null
}
export const challenge = (origin,profile=defaults) => json({error:'unauthorized'},401,
  {'WWW-Authenticate':'Bearer resource_metadata="'+origin+'/.well-known/oauth-protected-resource'+(profile.path||'')+'/mcp", scope="'+profile.scopes.join(' ')+'"'})

function fields(params) {
  check(new Set(params.keys()).size===params.size)
  return Object.fromEntries(params)
}
function validate(p,origin,profile) {
  origin+=profile.path||''
  const scope=profile.scopes.join(' ')
  check(p.client_id===profile.client && p.redirect_uri===profile.redirect && p.resource===origin+'/mcp')
  check((p.iss ?? origin)===origin)
  check((p.scope ?? scope).split(/\s+/).sort().join(' ')===profile.scopes.slice().sort().join(' '))
}

// Browser cookie and operator approval are both required. Neither is a bearer token.
export async function authorize(req, origin, update, profile=defaults) {
  const scope=profile.scopes.join(' ')
  if (req.method==='GET') {
    const p=fields(new URL(req.url).searchParams)
    validate(p,origin,profile)
    check(p.response_type==='code' && p.code_challenge_method==='S256' && isSecret(p.code_challenge))
    check(p.state && p.state.length<=1024)
    const pair=hex(8), session=random(), hash=await digest(session)
    await update(s=>{
      check(Object.keys(s.pairs).length<12,429)
      s.pairs[pair]={hash,state:p.state,pkce:p.code_challenge,expires:Date.now()+300000}
      audit(s,'pair_requested')
    })
    const page='<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>SwarmTrail Cloud</title>'+
      '<meta name="viewport" content="width=device-width,initial-scale=1"><main>'+
      '<h1>'+profile.title+'</h1>'+
      '<p>'+profile.message+'</p>'+
      '<p>权限 '+scope+'，仅本次短期测试有效。</p>'+
      '<p>请在可信管理终端核准本页编号 <strong>'+pair+'</strong>（五分钟有效）。</p>'+
      '<form method="post" action="'+(profile.path||'')+'/authorize"><input type="hidden" name="pair" value="'+pair+'">'+
      '<button>已核准，允许连接</button></form></main></html>'
    return respond(page,200,{'Content-Type':'text/html; charset=utf-8','Referrer-Policy':'origin',
      'Set-Cookie':cookie+pair+'='+session+'; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=300'})
  }
  check(req.method==='POST' && req.headers.get('Origin')===origin,403)
  const {pair}=fields(new URLSearchParams(await input(req,form)))
  check(typeof pair==='string' && /^[0-9a-f]{16}$/.test(pair))
  const prefix=cookie+pair+'='
  const cookies=(req.headers.get('Cookie')||'').split(/;\s*/).filter(v=>v.startsWith(prefix))
  check(cookies.length===1)
  const hash=await digest(cookies[0].slice(prefix.length))
  const code=random(), key=await digest(code)
  const state=await update(s=>{
    const item=s.pairs[pair]
    check(item && item.approved && item.expires>Date.now() && equal(item.hash,hash),403)
    s.code={key,pkce:item.pkce,expires:Date.now()+60000}
    s.pairs={}
    audit(s,'consent')
    return item.state
  })
  return respond(null,303,{Location:profile.redirect+'?'+new URLSearchParams({code,state,iss:origin+(profile.path||'')}),
    'Set-Cookie':cookie+pair+'=; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=0'})
}

export async function token(req, origin, end, update,profile=defaults) {
  const scope=profile.scopes.join(' ')
  const p=fields(new URLSearchParams(await input(req,form)))
  validate(p,origin,profile)
  check(!req.headers.has('Authorization') && p.grant_type==='authorization_code' && isSecret(p.code))
  check(typeof p.code_verifier==='string' && /^[a-zA-Z0-9._~-]{43,128}$/.test(p.code_verifier))
  const access=random()
  const [hash,key,proof]=await Promise.all([digest(access),digest(p.code),digest(p.code_verifier)])
  const expires=await update(s=>{
    check(s.code && s.code.expires>Date.now() && equal(s.code.key,key) && equal(s.code.pkce,proof),400,'invalid_grant')
    delete s.code
    delete s.sub
    s.revision++
    s.grant={hash,epoch:hex(16),expires:Math.min(Date.now()+3600000,end)}
    audit(s,'token_issued')
    return s.grant.expires
  })
  return json({access_token:access,token_type:'Bearer',scope,expires_in:Math.max(0,Math.floor((expires-Date.now())/1000))})
}
