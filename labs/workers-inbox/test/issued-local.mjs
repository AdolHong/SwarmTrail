// Only the rehearsal parent owns stdin. EOF disposes the one temporary service.
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {createInterface} from 'node:readline'
const port=Number(process.argv[2])
if(!Number.isInteger(port)||port<1024||port>65535) throw Error()
const host='127.0.0.1'
let service
try {
  for await(const line of createInterface({input:process.stdin})) {
    if(service) throw Error()
    const {service:id,pub,kid}=JSON.parse(line)
    if(!/^[a-f0-9]{32}$/.test(id)||![pub,kid].every(x=>/^[\w-]{43}$/.test(x))) throw Error()
    const modules=['issued-worker','studio','studio-store','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
    service=new Miniflare(convertV4MiniflareOptions({host,port,cf:false,logRequests:false,workers:[{name:'service',
      compatibilityDate:'2026-08-01',modules,bindings:{LOCAL:'1',ORIGIN:'http://'+host+':'+port,SERVICE:id,ISSUER:pub,KID:kid},
      durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}))
    await service.ready
    console.log('ready')
  }
} finally { await service?.dispose() }
