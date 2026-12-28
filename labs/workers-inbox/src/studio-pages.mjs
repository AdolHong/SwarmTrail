export default {
  fetch(req,env) {
    const url=new URL(req.url)
    if(env.MAC_WEB==='1' && url.origin===env.PAGES && Date.now()<Number(env.END) &&
        ['/mcp','/mac-control','/.well-known/oauth-protected-resource','/.well-known/oauth-protected-resource/mcp',
         '/.well-known/oauth-authorization-server','/token','/authorize'].includes(url.pathname))
      return env.MAIL.getByName(env.SPACE).fetch(req)
    if(url.origin!==env.PAGES || url.search || req.headers.has('Origin') || req.headers.has('Cookie'))
      return new Response(null,{status:404})
    if(Date.now()>=Number(env.END)) return new Response(null,{status:410})
    if(url.pathname==='/healthz' && req.method==='GET')
      return Response.json({service:'SwarmTrail',stage:'studio',route:'pages'},{headers:{'Cache-Control':'no-store'}})
    const api=req.method==='POST' && url.pathname==='/v1'
    const ws=req.method==='GET' && url.pathname==='/stream' && req.headers.get('Upgrade')?.toLowerCase()==='websocket'
    if((api||ws) && /^Bearer [0-9a-zA-Z_-]{43}$/.test(req.headers.get('Authorization')||''))
      return env.MAIL.getByName(env.SPACE).fetch(req)
    return new Response(null,{status:api||ws?401:404})
  }
}
