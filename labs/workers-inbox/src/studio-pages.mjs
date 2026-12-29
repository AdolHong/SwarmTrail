export default {
  fetch(req,env) {
    const url=new URL(req.url)
    // Separate resource, credentials and SQLite object. Never forward an Ubuntu request to the Mac.
    if(env.RESEARCH_SPACE && url.origin===env.PAGES && Date.now()<Number(env.RESEARCH_END)) {
      const p=url.pathname
      if(['/ubuntu/mcp','/ubuntu/authorize','/ubuntu/token','/ubuntu/control','/ubuntu/signal','/ubuntu/letter',
          '/ubuntu/v1','/ubuntu/stream','/.well-known/oauth-protected-resource/ubuntu/mcp',
          '/.well-known/oauth-authorization-server/ubuntu','/ubuntu/.well-known/oauth-authorization-server',
          '/ubuntu/.well-known/oauth-protected-resource','/ubuntu/.well-known/oauth-protected-resource/mcp'].includes(p))
        return env.MAIL.getByName(env.RESEARCH_SPACE).fetch(req)
    }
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
