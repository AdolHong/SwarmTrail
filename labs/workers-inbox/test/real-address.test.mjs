/** The service answers at the one address that was bound with it, and nowhere else. Loopback workerd, no real address. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

const GOOD='https://swarmtrail-'+'0a'.repeat(10)+'.someone.workers.dev'
async function status(t,bindings,url) {
  const modules=['issued-worker','mailbox','grants','limits','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,logRequests:false,workers:[{name:'service',compatibilityDate:'2026-08-01',modules,
    bindings:{SERVICE:'0'.repeat(32),ISSUER:'a'.repeat(43),KID:'b'.repeat(43),...bindings},
    durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}))
  try { const r=await mf.dispatchFetch(url+'/v1',{method:'POST',body:'{}'}); await r.text(); return r.status } finally { await mf.dispose() }
}
test('only the bound address is served, and without a grant even that says nothing',async t=>{
  assert.equal(await status(t,{ORIGIN:GOOD},GOOD),401)
  for(const [bindings,url] of [[{ORIGIN:GOOD},GOOD.replace('someone','other')],[{ORIGIN:GOOD},GOOD.replace('https','http')],
    [{ORIGIN:GOOD,LOCAL:'1'},GOOD],[{ORIGIN:GOOD,LOCAL:''},GOOD],[{ORIGIN:GOOD.replace('workers','pages')},GOOD.replace('workers','pages')],
    [{ORIGIN:'https://example.com'},'https://example.com'],[{ORIGIN:'http://127.0.0.1:9080'},'http://127.0.0.1:9080']])
    assert.equal(await status(t,bindings,url),404,JSON.stringify([bindings,url]))
})
