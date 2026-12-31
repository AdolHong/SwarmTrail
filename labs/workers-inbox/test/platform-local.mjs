// Runs exactly what was submitted to the loopback platform, one service at a time. EOF ends it. "again" stops it hard and starts
// it on the same storage.
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {createInterface} from 'node:readline'
const host='127.0.0.1', port=Number(process.argv[2]), dir=process.argv[3]
if(!Number.isInteger(port)||port<1024||port>65535||!dir) throw Error()
let service, options
try {
  for await(const line of createInterface({input:process.stdin})) {
    if(line==='again') {
      await service.dispose()
      service=new Miniflare(convertV4MiniflareOptions(options))
      await service.ready
      console.log('ready')
      continue
    }
    const v=JSON.parse(line), of=type=>v.bindings.filter(b=>b.type===type)
    await service?.dispose()
    service=null
    // An empty line of work takes the service away, as deleting it does.
    if(v.modules.length) {
      const first=v.modules.findIndex(m=>m.name===v.main_module)
      const modules=[...v.modules.splice(first,1),...v.modules].map(m=>({type:'ESModule',path:m.name,contents:Buffer.from(m.content_base64,'base64').toString()}))
      options={host,port,cf:false,logRequests:false,resourcePersistencePath:dir,workers:[{name:'service',
        compatibilityDate:v.compatibility_date,modules,bindings:Object.fromEntries(of('plain_text').map(b=>[b.name,b.text])),
        durableObjects:Object.fromEntries(of('durable_object_namespace').map(b=>[b.name,{className:b.class_name,useSQLite:v.exports[b.class_name].storage==='sqlite'}]))}]}
      service=new Miniflare(convertV4MiniflareOptions(options))
      await service.ready
    }
    console.log('ready')
  }
} finally { await service?.dispose() }
