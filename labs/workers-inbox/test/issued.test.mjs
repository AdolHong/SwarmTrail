/** The service side of LOCAL-ISSUER.md in real workerd: what a grant must be, and what an opening may do. */
import {VERSION} from '../src/shared.mjs'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash,generateKeyPairSync,randomBytes,sign} from 'node:crypto'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'
import {mkdtemp,rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'

const ORIGIN='http://127.0.0.1:9080', IDS=['me','bot-a','bot-b','bot-c']
const uid=()=>randomBytes(16).toString('hex'), secret=()=>randomBytes(32).toString('base64url')
const sha=x=>createHash('sha256').update(x).digest('base64url'), b64=x=>Buffer.from(x).toString('base64url')
const sec=()=>Math.floor(Date.now()/1000)
function issuer() {
  const {privateKey,publicKey}=generateKeyPairSync('ed25519'), pub=publicKey.export({format:'jwk'}).x
  const kid=sha(Buffer.from(pub,'base64url'))
  const make=(claims,head={alg:'EdDSA',typ:'st-grant+jwt',kid})=>{
    const text=b64(JSON.stringify(head))+'.'+b64(typeof claims==='string'?claims:JSON.stringify(claims))
    return text+'.'+b64(sign(null,Buffer.from(text),privateKey))
  }
  return {pub,kid,make}
}
async function service(t) {
  const dir=await mkdtemp(join(tmpdir(),'swarm-issued-')), key=issuer(), aud=uid()
  let mf
  const modules=['issued-worker','studio','studio-store','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'}))
  const start=async()=>{
    await mf?.dispose()
    mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,workers:[{name:'service',
      compatibilityDate:'2026-08-01',modules,bindings:{LOCAL:"1",ORIGIN,SERVICE:aud,ISSUER:key.pub,KID:key.kid},
      durableObjects:{MAIL:{className:'IssuedMailbox',useSQLite:true},BOOK:{className:'RoundBook',useSQLite:true}}}]}))
    await mf.ready
  }
  await start()
  t.after(async()=>{await mf.dispose();await rm(dir,{recursive:true,force:true})})
  const window=(round,{nbf=sec()-1,exp=sec()+600,change={},signer=key}={})=>{
    const space=uid(), keys={}, claims={}, grants={}
    for(const sub of IDS) {
      keys[sub]=secret()
      claims[sub]={v:1,aud,round,space,sub,key:sha(keys[sub]),sys:'Linux',jti:uid(),nbf,exp,...change}
      grants[sub]=signer.make(claims[sub])
    }
    return {space,round,keys,claims,grants}
  }
  const ask=async(grant,token,body,status=200,{path='/v1',headers={},method='POST'}={})=>{
    const r=await mf.dispatchFetch(ORIGIN+path,{method,...(method==='POST'?{body:typeof body==='string'?body:JSON.stringify(body)}:{}),headers:{
      'Content-Type':'application/json','X-SwarmTrail-Version':VERSION,...(token?{Authorization:'Bearer '+token}:{}),...(grant?{'X-SwarmTrail-Grant':grant}:{}),...headers}})
    const text=await r.text()
    assert.equal(r.status,status,(body?.op??'')+' '+text.slice(0,200))
    return text?JSON.parse(text):{}
  }
  const as=(w,who,body,status)=>ask(w.grants[who],w.keys[who],body,status)
  const open=(w,status,grants=IDS.map(i=>w.grants[i]))=>as(w,'me',{op:'open',grants},status)
  return {ask,as,open,window,start,key,aud}
}
const view={op:'view',room:null,before:null}

test('every defect of a grant is refused, and before the signature holds nobody learns which',async t=>{
  const s=await service(t), w=s.window(1), good=w.grants['bot-b'], token=w.keys['bot-b']
  await s.open(w)
  assert.equal((await s.ask(good,token,view)).who,'bot-b')
  const claims=w.claims['bot-b'], [h,p,sig]=good.split('.'), other=issuer()
  const flip=x=>(x[5]==='A'?x.slice(0,5)+'B':x.slice(0,5)+'A')+x.slice(6)
  const head=x=>s.key.make(claims,x)
  const unsigned=[null,'','x','a.b.c',good+'.x',[h,p,flip(sig)].join('.'),[h,flip(p),sig].join('.'),[h,p,''].join('.'),
    [h,b64(JSON.stringify({...claims,sub:'me'})),sig].join('.'),other.make(claims),good+'=',good.replace('.',' .'),
    other.make(claims,{alg:'EdDSA',typ:'st-grant+jwt',kid:s.key.kid}),
    head({alg:'none',typ:'st-grant+jwt',kid:s.key.kid}),head({alg:'HS256',typ:'st-grant+jwt',kid:s.key.kid}),
    head({alg:'EdDSA',typ:'JWT',kid:s.key.kid}),head({alg:'EdDSA',typ:'st-grant+jwt'}),
    head({alg:'EdDSA',typ:'st-grant+jwt',kid:other.kid}),head({alg:'EdDSA',typ:'st-grant+jwt',kid:s.key.kid,crit:['x']}),
    s.key.make('not json'),good+'A'.repeat(1300)]
  for(const bad of unsigned) assert.deepEqual(await s.ask(bad,token,view,401),{error:'unauthorized'},String(bad).slice(0,40))
  const signed=(change,drop)=>{const c={...claims,...change};if(drop) delete c[drop];return s.key.make(c)}
  for(const field of Object.keys(claims)) assert.deepEqual(await s.ask(signed({},field),token,view,401),{error:'bad_grant'},field)
  for(const change of [{v:2},{v:'1'},{extra:1},{round:0},{round:'1'},{sub:'bot-d'},{sub:'atlas'},{space:'x'},{key:'x'},{sys:'x'},
    {exp:claims.nbf},{exp:claims.nbf+7201},{nbf:'1'},{exp:null}])
    assert.deepEqual(await s.ask(signed(change),token,view,401),{error:'bad_grant'},JSON.stringify(change))
  assert.deepEqual(await s.ask(signed({aud:uid()}),token,view,401),{error:'wrong_service'})
  assert.deepEqual(await s.ask(signed({nbf:sec()+60,exp:sec()+600}),token,view,401),{error:'not_yet_valid'})
  assert.deepEqual(await s.ask(signed({nbf:sec()-600,exp:sec()-1}),token,view,410),{error:'expired'})
  // Rightly signed, but not what was entered when the window opened.
  for(const change of [{round:2},{sub:'bot-c'},{sub:'me'}])
    assert.deepEqual(await s.ask(signed(change),token,view,403),{error:'wrong_grant'},JSON.stringify(change))
  assert.deepEqual(await s.ask(signed({space:uid()}),token,view,403),{error:'not_open'})
  const fresh=secret()
  assert.deepEqual(await s.ask(signed({key:sha(fresh)}),fresh,view,403),{error:'wrong_grant'})
  // A grant without its member key, or with somebody else's.
  for(const bad of [null,secret(),w.keys['bot-c'],'short']) assert.deepEqual(await s.ask(good,bad,view,401),{error:'wrong_key'})
})

test('no public way in besides the two known paths, and owner operations need the owner grant',async t=>{
  const s=await service(t), w=s.window(1)
  await s.open(w)
  const g=w.grants.me, k=w.keys.me
  for(const [path,extra] of [['/',{}],['/v1/',{}],['/admin',{}],['/v1?x=1',{}],['/healthz',{}],['/v1',{Origin:ORIGIN}],['/v1',{Cookie:'a=b'}]])
    await s.ask(g,k,view,404,{path,headers:extra})
  await s.ask(g,k,view,404,{method:'GET'})
  for(const m of [{op:'status'},{op:'open',grants:[]},{op:'close',space:w.space},{op:'retire',service:s.aud}])
    assert.deepEqual(await s.as(w,'bot-a',m,403),{error:'owner_only'})
  // What the front adds for the window cannot be supplied from outside.
  assert.equal((await s.ask(w.grants['bot-b'],w.keys['bot-b'],view,200,{headers:{'X-SwarmTrail-Claims':JSON.stringify(w.claims.me)}})).who,'bot-b')
})

test('work and delegation stay impossible, whatever the owner asks for',async t=>{
  const s=await service(t), w=s.window(1)
  await s.open(w)
  const make=(role,wake)=>({op:'new',key:uid(),title:'事',kind:'group',members:[{id:'bot-a',role,wake},{id:'bot-b',role:'listen',wake:false}]})
  assert.deepEqual(await s.as(w,'me',make('advice',true),403),{error:'letters_only'})
  const r=await s.as(w,'me',make('listen',false))
  const member=x=>({op:'member',key:uid(),...r,bot:'bot-a',role:'advice',wake:false,publish:true,...x})
  for(const x of [{wake:true},{delegate:true}]) assert.deepEqual(await s.as(w,'me',member(x),403),{error:'letters_only'})
  const post={op:'post',key:uid(),...r,body:'虚构',mode:'sequence',ttl:300,parent:null}
  for(const plan of [['bot-a'],'bot-a',null]) assert.deepEqual(await s.as(w,'me',{...post,plan},403),{error:'letters_only'})
  for(const op of ['claim','start','finish','delegate','delegation','quiesce','x']) assert.deepEqual(await s.as(w,'bot-a',{op,job:uid()},403),{error:'letters_only'})
  await s.as(w,'me',{...post,plan:[]})
  const seen=await s.as(w,'me',{...view,room:r.room})
  assert.deepEqual([seen.jobs,seen.pending,seen.messages.length],[[],[],1])
})

test('an opening is all or nothing, in order, and only once',async t=>{
  const s=await service(t), w=s.window(1), list=IDS.map(i=>w.grants[i])
  assert.deepEqual((({round,state,retired})=>({round,state,retired}))(await s.as(w,'me',{op:'status'})),{round:0,state:'none',retired:false})
  assert.deepEqual(await s.as(w,'bot-a',view,403),{error:'not_open'})
  const x=s.window(1), swap=(i,g)=>list.map((v,n)=>n===i?g:v)
  const mixed=(sub,change)=>s.key.make({...w.claims[sub],...change})
  for(const bad of [list.slice(1),[...list,list[3]],[list[1],list[0],list[2],list[3]],swap(3,list[2]),swap(2,x.grants['bot-b']),
    swap(2,mixed('bot-b',{round:2})),swap(2,mixed('bot-b',{exp:w.claims.me.exp+1})),swap(2,mixed('bot-b',{key:w.claims['bot-c'].key})),
    swap(0,mixed('me',{jti:uid()}))]) assert.equal((await s.open(w,400,bad)).error,'bad_opening')
  assert.equal((await s.open(w,401,swap(2,list[2]+'A'))).error,'unauthorized')
  const late=s.window(2)
  assert.equal((await s.open(late,409)).error,'wrong_round')
  const first=await s.open(w)
  assert.deepEqual(await s.open(w),first)
  assert.equal((await s.open(x,409)).error,'round_open')
  assert.equal((await s.open(s.window(2),409)).error,'round_open')
  assert.equal((await s.as(w,'me',{op:'status'})).state,'open')
})

test('a window opens with the ends that were invited, one or two, and an uninvited one stays out',async t=>{
  const s=await service(t), w=s.window(1), pick=(...ids)=>ids.map(i=>w.grants[i])
  for(const bad of [pick('me','bot-a'),pick('me','bot-b','bot-c'),pick('bot-a','bot-b','bot-c'),pick('me','bot-b','bot-a'),pick('me','bot-a','bot-b','bot-b')])
    assert.equal((await s.open(w,400,bad)).error,'bad_opening')
  const two=pick('me','bot-a','bot-b'), first=await s.open(w,200,two)
  assert.deepEqual(await s.open(w,200,two),first)
  // The third one cannot be added to an open window, although its grant is genuine.
  assert.equal((await s.open(w,409)).error,'round_open')
  assert.equal((await s.as(w,'bot-c',view,403)).error,'wrong_grant')
  assert.equal((await s.as(w,'bot-b',view)).who,'bot-b')
  assert.deepEqual((await s.as(w,'me',view)).people.map(p=>p.id),['bot-a','bot-b'])
  assert.equal((await s.as(w,'bot-a',{op:'new',key:uid(),title:'x',members:[{id:'bot-b',role:'advice',wake:true}]},403)).error,'letters_only')
  await s.as(w,'me',{op:'close',space:w.space})
  await s.open(s.window(2))
})

test('closing is confirmed twice, survives a restart, and nothing of the old round enters the new one',async t=>{
  const s=await service(t), one=s.window(1)
  await s.open(one)
  assert.deepEqual(await s.as(one,'me',{op:'close',space:one.space}),{closed:true})
  // The answer was lost: the same question is answered as closed, and the book agrees.
  assert.equal((await s.as(one,'me',{op:'close',space:one.space},410)).error,'closed')
  assert.equal((await s.as(one,'me',{op:'status'})).state,'closed')
  assert.equal((await s.open(one,410)).error,'closed')
  const reuse=s.window(2)
  for(const sub of IDS) { reuse.keys[sub]=one.keys[sub]; reuse.claims[sub].key=one.claims[sub].key; reuse.grants[sub]=s.key.make(reuse.claims[sub]) }
  assert.equal((await s.open(reuse,409)).error,'key_used')
  const two=s.window(2)
  await s.open(two)
  for(let pass=0;pass<2;pass++) {
    for(const who of IDS) {
      assert.equal((await s.as(one,who,view,410)).error,'closed')
      assert.equal((await s.ask(one.grants[who],two.keys[who],view,401)).error,'wrong_key')
      assert.equal((await s.ask(two.grants[who],one.keys[who],view,401)).error,'wrong_key')
      // Signed anew for round two, but with the key of round one.
      assert.equal((await s.ask(s.key.make({...two.claims[who],key:one.claims[who].key}),one.keys[who],view,403)).error,'wrong_grant')
      assert.equal((await s.as(two,who,view)).who,who)
    }
    await s.start()
  }
})

test('a round that ran out makes room for the next, and a retired service opens none',async t=>{
  const s=await service(t), one=s.window(1,{nbf:sec()-10,exp:sec()+2})
  await s.open(one)
  assert.equal((await s.open(s.window(2),409)).error,'round_open')
  await new Promise(r=>setTimeout(r,2500))
  for(const who of IDS) assert.equal((await s.as(one,who,view,410)).error,'expired')
  const two=s.window(2)
  await s.open(two)
  assert.deepEqual(await s.as(two,'me',{op:'retire',service:s.aud}),{retired:true})
  // The open window can still be used and closed. A repeated opening of the same window is not a new one.
  await s.open(two)
  await s.as(two,'me',{op:'close',space:two.space})
  await s.start()
  assert.equal((await s.open(s.window(3),409)).error,'service_retired')
})
