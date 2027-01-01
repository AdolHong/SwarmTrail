// The gateway of a rehearsal with the grants in it: issued-local.mjs on the copy of the mailbox from grants-wiring.mjs. Only the parent owns stdin.
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {createInterface} from 'node:readline'
import {modules} from './grants-wiring.mjs'
const port=Number(process.argv[2]), dir=process.argv[3], host='127.0.0.1'
if(!Number.isInteger(port)||port<1024||port>65535||!dir) throw Error()
let service, options
const start=async()=>{ service=new Miniflare(convertV4MiniflareOptions(options)); await service.ready; console.log('ready') }
try {
  for await(const line of createInterface({input:process.stdin})) {
    if(line==='again') { await service.dispose(); await start(); continue }
    if(service) throw Error()
    const {service:id,pub,kid}=JSON.parse(line)
    options={host,port,cf:false,logRequests:false,resourcePersistencePath:dir,workers:[{name:'service',compatibilityDate:'2026-08-01',modules:modules(),
      bindings:{LOCAL:'1',ORIGIN:'http://'+host+':'+port,SERVICE:id,ISSUER:pub,KID:kid},
      durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}
    await start()
  }
} finally { await service?.dispose() }
