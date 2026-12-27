// Pages has no OAuth client, no callback keys and no egress to another HTTP server.
// The binding points to exactly the same SQLite object as the Worker gateway.
export default {
  async fetch(req,env) {
    const {origin,pathname,search}=new URL(req.url)
    if (origin!==env.PAGES || search || !(Date.now()<Number(env.END))) return new Response(null,{status:404})
    if(pathname==='/healthz' && req.method==='GET') return Response.json(
      {service:'SwarmTrail',stage:'pages'}, {headers:{'Cache-Control':'no-store'}})
    if(pathname==='/desk/peer' && req.method==='POST')
      return env.INBOX.getByName('blank-inbox').fetch(req)
    return new Response(null,{status:404})
  }
}
