/** Standalone demo. No cloud calls, accounts, listening LAN interfaces or DNS required. */
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {readFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const home=process.argv[2]
const input=JSON.parse(readFileSync(home+'/sandbox.json','utf8'))
const env=input.shared
const url=new URL(env.PAGES)
if(url.hostname!=='127.0.0.1' || !url.port || !/^[0-9a-f]{32}$/.test(env.SPACE)) process.exit(1)
process.chdir(fileURLToPath(new URL('../',import.meta.url)))
const modules=(...names)=>names.map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
const service=new Miniflare(convertV4MiniflareOptions({
  host:'127.0.0.1',port:Number(url.port),resourcePersistencePath:home+'/state',cf:false,logRequests:false,
  workers:[
    {name:'web',compatibilityDate:'2026-08-01',modules:modules('studio-pages'),bindings:env,
      durableObjects:{MAIL:{className:'AgentMailbox',scriptName:'core',useSQLite:true}}},
    {name:'core',compatibilityDate:'2026-08-01',modules:modules('studio','studio-store','shared'),
      bindings:{...env,...input.core,LOCAL:'1'},durableObjects:{MAIL:{className:'AgentMailbox',useSQLite:true}}}
  ]}))
async function stop(){await service.dispose();process.exit(0)}
process.once('SIGTERM',stop)
process.once('SIGINT',stop)
await service.ready
console.log('ready')
setTimeout(stop,Math.max(Number(env.END)-Date.now(),1))
