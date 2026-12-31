/** The shipped desk page in a real headless Chromium: an open detail, scroll positions, focus and typing.
 *
 * A loopback stand-in answers /action and /changes with fictional records, so no gateway, device or model runs.
 * Playwright is not a dependency of this lab. Name an installed copy, or nothing is checked and the run fails:
 *   DESK_PLAYWRIGHT=/path/to/node_modules/playwright/index.mjs node --test test/local_desk.mjs
 */
import {test,before,after} from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import {readFile} from 'node:fs/promises'
import {pathToFileURL} from 'node:url'

const from=process.env.DESK_PLAYWRIGHT
if(!from){
  console.error('缺少 DESK_PLAYWRIGHT（已安装的 playwright/index.mjs 路径），没有运行任何检查。')
  process.exit(1)
}
const {chromium}=await import(pathToFileURL(from))
const ROOM='a'.repeat(32),hex=n=>n.toString(16).padStart(32,'0')
const files={'/':['index.html','text/html; charset=utf-8'],'/desk.css':['desk.css','text/css'],
  '/desk.js':['desk.js','text/javascript'],'/mark.svg':['mark.svg','image/svg+xml']}
const message=(seq,kind='note',extra={})=>({id:hex(seq),seq,room:ROOM,who:'me',role:'owner',kind,body:'虚构 '+seq,data:null,
  parent:null,root:hex(seq),created:1000+seq,receipt:{state:'waiting',acked:0,total:1,reasons:[]},...extra})
const facts={type:'facts',source:'虚构记录',winner:'x1',records:[{id:'x1',score:1,ms:2,loss:3},{id:'x2',score:0,ms:3,loss:4}]}
const history=Array.from({length:40},(_,i)=>'2026-12-29 10:00:'+String(i).padStart(2,'0')+' +0800  网关时间  虚构事件')

let browser,server,url
before(async()=>{
  browser=await chromium.launch({args:['--no-sandbox']})
  server=http.createServer(async(q,s)=>{
    if(q.url==='/action'){
      let text=''
      for await(const part of q) text+=part
      const m=JSON.parse(text)
      state.ops.push(m.op)
      const answer=JSON.stringify(view(m.before))
      if(state.hold){state.hold=false;await new Promise(done=>{state.release=done})}
      return s.writeHead(200,{'Content-Type':'application/json'}).end(answer)
    }
    if(q.url==='/changes'){
      s.writeHead(200,{'Content-Type':'application/x-ndjson'})
      state.tell=()=>s.write(JSON.stringify({revision:++state.revision,state:'ready'})+'\n')
      return state.tell()
    }
    const file=files[q.url]
    if(!file) return s.writeHead(404).end()
    s.writeHead(200,{'Content-Type':file[1]}).end(await readFile(new URL('../desk/'+file[0],import.meta.url)))
  })
  await new Promise(done=>server.listen(0,'127.0.0.1',done))
  url='http://127.0.0.1:'+server.address().port+'/#t'
})
after(async()=>{await browser?.close();server?.closeAllConnections();server?.close()})

let state
function view(limit){
  const {count,arrived}=state
  const all=[message(1,'request',{data:facts,history:[...history,...arrived>1?['2026-12-29 10:01:00 +0800  网关时间  第二份回信']:[]]}),
    ...Array.from({length:count-1},(_,i)=>message(i+2)),
    ...['atlas','iris'].slice(0,arrived).map((who,i)=>message(count+1+i,'answer',{who,role:'review',parent:hex(1),root:hex(1)}))]
  const left=all.filter(m=>m.seq<(limit??1e9)),messages=left.slice(-60)
  const jobs=messages.some(m=>m.seq===1)?['atlas','iris'].map((bot,i)=>({id:hex(901+i),root:hex(1),position:0,bot,role:'review',state:'done',
    until:9e12,claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(state.count+1+i),reason:null,
    progress:{last:'replied',at:60_000,confirmed:true,answered:true,next:null}})):[]
  return {who:'me',room:ROOM,messages,jobs,delivery:[],stopped:[],next:left.length>60?messages[0].seq:null,until:9e12,pending:[],
    uncertain:[],local:true,rooms:[{id:ROOM,title:'分支',kind:'group',rev:1,archived:false,pinned:null,
      members:{atlas:{role:'review',wake:true},iris:{role:'review',wake:true}}}],
    people:['atlas','iris'].map(id=>({id,name:id,device:'sandbox',status:'active',caps:['review'],online:true}))}
}
async function open(count){
  state={count,arrived:1,revision:0,ops:[],hold:false}
  const page=await browser.newPage({viewport:{width:1280,height:700}}),errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto(url)
  await page.waitForSelector('article.message')
  return {page,errors,
    line:()=>page.textContent('#msg-'+hex(1)+' .controls .meta'),
    async change(){
      const reads=state.ops.length
      state.tell()
      await page.waitForFunction(()=>true)
      for(let i=0;state.ops.length===reads&&i<100;i++) await page.waitForTimeout(20)
      await page.waitForTimeout(300)
    }}
}
const trace='#msg-'+hex(1)+' [data-do=trace]'
const top=(page,id)=>page.$eval('#msg-'+hex(id),e=>Math.round(e.getBoundingClientRect().top))

test('the open detail and the list move from 1/2 to 2/2 together and the reader keeps the place',async()=>{
  const {page,errors,line,change}=await open(61)
  await page.click('[data-do=older]')
  await page.click(trace)
  await page.click('#fields summary')
  await page.evaluate(()=>{document.getElementById('dialog').scrollTop=150})
  assert.match(await line(),/1 \/ 2 已回复 · 1 同步中/)
  assert.match(await page.textContent('#fields'),/回信已存网关，正在取回/)
  const place=await top(page,1)
  state.arrived=2
  await change()
  assert.match(await line(),/2 \/ 2 已回复/)
  assert.doesNotMatch(await page.textContent('#fields'),/同步中|正在取回/)
  assert.match(await page.textContent('#fields'),/第二份回信/)
  assert.deepEqual(await page.evaluate(()=>[document.getElementById('dialog').open,document.getElementById('dialog').scrollTop,
    document.querySelector('#fields details').open,document.activeElement.matches('#fields summary')]),[true,150,true,true])
  assert.equal(await top(page,1),place)
  // The evidence opened in the dialog stays closed in the list. Closing returns to the button that opened it.
  assert.equal(await page.$eval('#msg-'+hex(1)+' details',e=>e.open),false)
  await page.keyboard.press('Escape')
  await page.waitForFunction(s=>document.activeElement===document.querySelector(s),trace,{timeout:3000})
  assert.deepEqual([[...new Set(state.ops)],errors],[['view'],[]])
  await page.close()
})

test('the only page: new records push nothing out from under an open detail',async()=>{
  const {page,errors,line,change}=await open(59)
  await page.click(trace)
  const place=await top(page,1)
  state.arrived=2
  await change()
  assert.match(await line(),/2 \/ 2 已回复/)
  assert.doesNotMatch(await page.textContent('#fields'),/同步中/)
  assert.deepEqual([await top(page,1),errors],[place,[]])
  await page.close()
})

test('a click on older records does not lose the change that was being read',async()=>{
  const {page,errors,line,change}=await open(61)
  state.hold=true
  await change()                                    // Reads the state with one answer and stays on its way.
  state.arrived=2
  await page.click('[data-do=older]')
  await page.waitForSelector('#msg-'+hex(1))
  await page.click(trace)
  state.release()
  await page.waitForTimeout(400)
  assert.match(await line(),/2 \/ 2 已回复/)
  assert.doesNotMatch(await page.textContent('#fields'),/同步中/)
  assert.deepEqual(errors,[])
  await page.close()
})

test('typing goes on through an update, in the message box and in a dialog',async()=>{
  const {page,errors,change}=await open(61)
  await page.click('[data-do=older]')
  await page.click('#msg-'+hex(30)+' [data-do=quote]')
  await page.keyboard.type('写到一半')
  await page.evaluate(()=>{document.getElementById('body').setSelectionRange(2,2);document.getElementById('stream').scrollTop=900})
  const place=await top(page,20)
  state.arrived=2
  await change()
  await page.waitForSelector('#msg-'+hex(63),{state:'attached'})
  assert.deepEqual(await page.evaluate(()=>{const b=document.getElementById('body');return [document.activeElement===b,b.value,b.selectionStart]}),
    [true,'写到一半',2])
  assert.equal(await top(page,20),place)
  await page.click('[data-do=rename]:visible')
  await page.fill('#item','新名字')
  await change()
  assert.deepEqual(await page.evaluate(()=>[document.activeElement.id,document.activeElement.value]),['item','新名字'])
  assert.deepEqual(errors,[])
  await page.close()
})

test('a focused button in the list keeps the focus when the list is redrawn',async()=>{
  const {page,errors,change}=await open(61)
  await page.click('[data-do=older]')
  await page.focus(trace)
  state.arrived=2
  await change()
  assert.equal(await page.evaluate(s=>document.activeElement===document.querySelector(s),trace),true)
  assert.deepEqual(errors,[])
  await page.close()
})
