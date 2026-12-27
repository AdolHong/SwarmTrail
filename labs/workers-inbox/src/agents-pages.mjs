export default {
  async fetch(req,env) {
    const url=new URL(req.url)
    if (url.origin===env.PAGES && !url.search && req.method==='GET' && Date.now()<Number(env.END)) {
      if (url.pathname==='/healthz') return Response.json(
        {service:'SwarmTrail',stage:'agents',route:'pages'},{headers:{'Cache-Control':'no-store'}})
      if (url.pathname==='/agents') return env.MAIL.getByName(env.WINDOW).fetch(req)
    }
    return new Response(null,{status:404})
  }
}
