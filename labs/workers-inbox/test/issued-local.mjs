// Only the rehearsal parent owns stdin. EOF disposes the one temporary service. "again" stops it hard and starts it on the same storage,
// "again 60000" with its clock that many milliseconds further on. Until then the program is served as it is, without a word added.
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {createInterface} from 'node:readline'
const port=Number(process.argv[2]), dir=process.argv[3]
if(!Number.isInteger(port)||port<1024||port>65535||!dir) throw Error()
const host='127.0.0.1'
let service, options, ahead=0
const start=async()=>{ service=new Miniflare(convertV4MiniflareOptions(options)); await service.ready; console.log('ready') }
try {
  for await(const line of createInterface({input:process.stdin})) {
    const again=/^again(?: (\d+))?$/.exec(line)
    if(again) {
      await service.dispose()
      if(again[1]) {
        ahead+=Number(again[1])
        const worker=options.workers[0]
        worker.modules=[{type:'ESModule',path:'src/_later.mjs',contents:`const real=Date.now.bind(Date); Date.now=()=>real()+${ahead}
export {default} from './issued-worker.mjs'
export * from './issued-worker.mjs'`},...worker.modules.filter(m=>!m.contents)]
      }
      await start(); continue
    }
    if(service) throw Error()
    const {service:id,pub,kid}=JSON.parse(line)
    if(!/^[a-f0-9]{32}$/.test(id)||![pub,kid].every(x=>/^[\w-]{43}$/.test(x))) throw Error()
    const modules=['issued-worker','mailbox','grants','limits','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
    options={host,port,cf:false,logRequests:false,resourcePersistencePath:dir,workers:[{name:'service',
      compatibilityDate:'2026-08-01',modules,bindings:{LOCAL:'1',ORIGIN:'http://'+host+':'+port,SERVICE:id,ISSUER:pub,KID:kid},
      durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}
    await start()
  }
} finally { await service?.dispose() }
