/** STAND-IN for the vendor's side only: it keeps the one installed service running on loopback, in real workerd.
 * The service code is the real src/issued-worker.mjs. In front of it sits a small counter that the tests can ask to
 * lose one request or one answer. Installing it says nothing about whether a real account accepts the same steps. */
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {appendFileSync,existsSync,readFileSync,rmSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const home=process.argv[2]
const {service,pub,kid,port}=JSON.parse(readFileSync(home+'/service.json','utf8'))
const ORIGIN='http://127.0.0.1:'+port
process.chdir(fileURLToPath(new URL('../',import.meta.url)))
const front=`export default {async fetch(req,env){
  let op=req.method==='POST'?'?':'stream'
  if(req.method==='POST') try { op=JSON.parse(await req.clone().text()).op } catch {}
  const fault=await (await env.NOTE.fetch('http://note/',{method:'POST',body:String(op)})).text()
  if(fault==='request') return new Response('lost',{status:502})
  const res=await env.SERVICE.fetch(req)
  if(fault!=='answer') return res
  await res.arrayBuffer()
  return new Response('lost',{status:502})
}}`
const note=async req=>{
  const op=await req.text()
  appendFileSync(home+'/requests',op+'\n')
  // One line per fault: the operation and what gets lost. Each is used once.
  const path=home+'/fault-'+op
  if(!/^[a-z]+$/.test(op) || !existsSync(path)) return new Response('')
  const kind=readFileSync(path,'utf8')
  rmSync(path)
  return new Response(kind)
}
const modules=['issued-worker','studio','studio-store','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
const mf=new Miniflare(convertV4MiniflareOptions({host:'127.0.0.1',port,resourcePersistencePath:home+'/state',cf:false,logRequests:false,workers:[
  {name:'front',compatibilityDate:'2026-08-01',modules:true,script:front,serviceBindings:{SERVICE:'service',NOTE:note}},
  {name:'service',compatibilityDate:'2026-08-01',modules,bindings:{ORIGIN,SERVICE:service,ISSUER:pub,KID:kid},
    durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}))
const stop=async()=>{await mf.dispose();process.exit(0)}
process.once('SIGTERM',stop)
process.once('SIGINT',stop)
await mf.ready
appendFileSync(home+'/starts','1\n')
