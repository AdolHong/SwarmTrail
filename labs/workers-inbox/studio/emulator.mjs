/** Standalone demo. No cloud calls, accounts, listening LAN interfaces or DNS required. */
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {createHash} from 'node:crypto'
import {readFileSync,readdirSync,existsSync,watch,writeFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const home=process.argv[2]
const request=home+'/freeze-request',seal=home+'/frozen'
if(existsSync(request)||existsSync(seal)) process.exit(1)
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
// Only this process can attest that the provider finished disposing its
// writers. Bind every byte (including WAL and shared memory) to that stop.
let stopping=false
async function stop(nonce) {
  if(stopping) return
  stopping=true
  await service.dispose()
  if(typeof nonce==='string' && /^[a-f0-9]{32}$/.test(nonce)) {
    const hashes={}
    function record(name) {
      hashes[name]=createHash('sha256').update(readFileSync(home+'/'+name)).digest('hex')
    }
    function walk(dir) {
      for(const entry of readdirSync(home+'/'+dir,{withFileTypes:true})) {
        const name=dir+'/'+entry.name
        if(entry.isDirectory()) walk(name)
        else if(entry.isFile()) record(name)
        else process.exit(1)
      }
    }
    walk('state')
    record('config')
    record('sandbox.json')
    writeFileSync(seal,JSON.stringify({nonce,hashes}),{flag:'wx',mode:0o600,flush:true})
  }
  process.exit(0)
}
process.once('SIGTERM',stop)
process.once('SIGINT',stop)
await service.ready
watch(home,(_,name)=>{
  if(name==='freeze-request' && existsSync(request)) stop(JSON.parse(readFileSync(request,'utf8')))
})
console.log('ready')
setTimeout(stop,Math.max(Number(env.END)-Date.now(),1))
