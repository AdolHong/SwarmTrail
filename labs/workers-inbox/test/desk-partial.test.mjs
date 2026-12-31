/** The shipped desk.js against a stub page. Checks generated markup only, not a real browser. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import vm from 'node:vm'
import {webcrypto} from 'node:crypto'

const script=await readFile(new URL('../desk/desk.js',import.meta.url),'utf8')
const ROOM='a'.repeat(32),hex=n=>n.toString(16).padStart(32,'0')

async function desk(view) {
  const nodes={},events={}
  const element=()=>({innerHTML:'',textContent:'',value:'',hidden:false,open:false,dataset:{},
    scrollHeight:0,clientHeight:0,scrollTop:0,classList:{add(){},remove(){},toggle(){}},
    querySelector:()=>null,insertAdjacentHTML(){},setAttribute(){},removeAttribute(){},focus(){},showModal(){this.open=true},close(){this.open=false}})
  const $=id=>nodes[id]??=element()
  const context=vm.createContext({console,AbortSignal,TextDecoderStream,setTimeout:()=>0,clearTimeout(){},
    requestAnimationFrame(){},crypto:webcrypto,history:{replaceState(){}},location:{hash:'#t'},
    sessionStorage:{getItem:()=>null,setItem(){},removeItem(){}},
    document:{getElementById:$,querySelectorAll:()=>[],querySelector:()=>null,body:element(),activeElement:null,
      addEventListener:(name,fn)=>{events[name]=fn}},
    fetch:async(path,o)=>path==='/changes'?new Promise(()=>{}):
      Promise.resolve(view(JSON.parse(o.body))).then(value=>({
        ok:!(value.status>0),status:value.status>0?value.status:200,json:async()=>structuredClone(value)}))})
  vm.runInContext(script,context)
  const idle=()=>new Promise(r=>setTimeout(r,20))
  await idle()
  const click=async(act,id)=>{
    await events.click({target:{closest:()=>({dataset:{do:act,id},disabled:false})}})
    await idle()
  }
  return {$,click,inspect:code=>vm.runInContext(code,context),refresh:()=>click('refresh')}
}
const page=(messages,jobs,next=null)=>({who:'me',room:ROOM,messages,jobs,delivery:[],stopped:[],next,until:9e12,pending:[],
  uncertain:[],local:true,
  rooms:[{id:ROOM,title:'分支',kind:'group',rev:1,archived:false,pinned:null,
    members:{atlas:{role:'research',wake:true},iris:{role:'review',wake:true}}}],
  people:['atlas','iris'].map(id=>({id,name:id,device:'sandbox',status:'active',caps:['research','review'],online:true}))})
const message=(seq,kind='note',extra={})=>({id:hex(seq),seq,room:ROOM,who:'me',role:'owner',kind,body:'虚构 '+seq,data:null,
  parent:null,root:hex(seq),created:1000+seq,receipt:{state:'waiting',acked:0,total:1,reasons:[]},...extra})
const job=(n,bot,state,progress,extra={})=>({id:hex(n),root:hex(1),position:0,bot,role:'review',state,until:9e12,
  claimed:null,start:null,lease:null,finished:null,reply:null,reason:null,...extra,
  progress:{last:'stored',at:60_000,confirmed:false,answered:false,next:null,...progress}})
const article=(html,seq)=>html.split('id="msg-'+hex(seq)+'"')[1].split('</article>')[0]

test('the original request names each branch, its last evidence and next step',async()=>{
  const jobs=[job(901,'atlas','unknown',{last:'claimed',next:'check_device'},{claimed:60_000,start:'unrecorded',finished:180_000}),
    job(902,'iris','done',{last:'replied',confirmed:true,answered:true},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(2)})]
  const x=await desk(()=>page([message(1,'request'),message(2,'answer',{who:'iris',parent:hex(1),root:hex(1)})],jobs))
  assert.match(article(x.$('messages').innerHTML,1),/1 \/ 2 已回复 · 1 结果未知/)
  // A lease running out is not a measured run time.
  assert.doesNotMatch(x.$('detail').innerHTML,/120\.0 秒/)
  await x.click('trace',hex(1))
  const [,atlas,iris]=x.$('fields').innerHTML.split(/(?=<p class="hint">(?:atlas|iris) · 复核)/)
  assert.match(atlas,/最后证据.*已领取，之后未确认/)
  assert.match(atlas,/未查明前不要重派/)
  assert.match(iris,/最后证据.*已收到回信/)
  assert.doesNotMatch(iris,/未确认|下一步/)
})

test('a claim without a confirmed start is its own state, before and after it ends',async()=>{
  let state='running',extra={last:'claimed',next:'await_clearance'}
  const x=await desk(()=>page([message(1,'request')],[
    job(901,'atlas',state,extra,{claimed:60_000,start:'none'}),
    job(902,'iris','running',{last:'cleared',next:'await_reply'},{claimed:60_000,cleared:60_000,start:'cleared'})]))
  assert.match(article(x.$('messages').innerHTML,1),/1 已领取，启动未确认 · 1 已获准启动/)
  assert.match(x.$('detail').innerHTML,/启动还没有确认/)
  assert.doesNotMatch(x.$('detail').innerHTML,/处理中|\d 秒/)
  state='cancelled';extra={last:'claimed',confirmed:true,next:'not_run'}
  await x.refresh()
  await x.click('trace',hex(1))
  assert.match(x.$('fields').innerHTML,/已取消.*领取 · 未启动/)
  assert.match(x.$('fields').innerHTML,/没有设备获准开始/)
  assert.doesNotMatch(x.$('fields').innerHTML,/不要重派/)
})

test('a refused branch reads as refused everywhere, never as an answer or a conclusion',async()=>{
  const x=await desk(()=>page([message(1,'request'),message(2,'answer',{who:'atlas',root:hex(1),parent:hex(1),data:{type:'refused'}})],[
    job(901,'atlas','done',{last:'refused',confirmed:true,answered:false,next:'read_refusal'},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(2)})]))
  await x.click('trace',hex(1))
  assert.match(article(x.$('messages').innerHTML,1),/0 \/ 1 已回复 · 1 已拒绝/)
  assert.match(x.$('fields').innerHTML,/已收到拒绝说明.*<dt>拒绝说明<\/dt>/s)
  for(const html of [x.$('detail').innerHTML,x.$('fields').innerHTML]) assert.doesNotMatch(html,/已答复|没有结论|已收到回信|<dt>回信/)
  assert.doesNotMatch(article(x.$('messages').innerHTML,2),/采纳/)
})

test('an answer without a result and a delivered branch do not count as answered',async()=>{
  const x=await desk(()=>page([message(1,'request'),message(2,'answer',{who:'atlas',parent:hex(1),root:hex(1)})],[
    job(901,'atlas','done',{last:'replied',confirmed:true,answered:false,next:'read_reason'},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(2)}),
    job(902,'iris','queued',{last:'delivered',next:'await_start'})]))
  assert.match(article(x.$('messages').innerHTML,1),/0 \/ 2 已回复 · 1 已答复，没有结论 · 1 已入队/)
  assert.match(x.$('detail').innerHTML,/签收不等于完成/)
})

test('a late reply updates an original request that sits on an older loaded page, and appears once',async()=>{
  let done=false
  const all=()=>{
    const list=[message(1,'request'),...Array.from({length:62},(_,i)=>message(i+2))]
    if(done) list.push(message(64,'answer',{who:'atlas',parent:hex(1),root:hex(1)}))
    return list
  }
  const x=await desk(({before})=>{
    const list=all().filter(m=>m.seq<(before??1e9)),shown=list.slice(-60)
    return page(shown,shown.some(m=>m.seq===1)?[done?
      job(901,'atlas','done',{last:'replied',confirmed:true,answered:true},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(64)}):
      job(901,'atlas','running',{last:'cleared',next:'await_reply'},{claimed:1,cleared:1,start:'cleared'})]:[],list.length>60?shown[0].seq:null)
  })
  await x.click('older')
  assert.match(article(x.$('messages').innerHTML,1),/0 \/ 1 已回复 · 1 已获准启动/)
  done=true
  await x.refresh()
  const html=x.$('messages').innerHTML
  assert.match(article(html,1),/1 \/ 1 已回复/)
  assert.doesNotMatch(article(html,1),/获准启动|取消委托/)
  assert.equal(html.split('id="msg-'+hex(64)+'"').length,2)
  assert.equal(html.split('<article').length-1,64)
})

test('a finished branch counts only once its answer is on this page',async()=>{
  // The newest page is read before the answers exist, the older page with the request after both are stored.
  // The next reads bring the answers one at a time. Nothing depends on timing.
  let later=[],arrived=0
  const branch=(n,bot,seq,answered=true)=>job(n,bot,'done',{last:'replied',confirmed:true,answered,next:answered?null:'read_reason'},
    {claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(seq)})
  const x=await desk(({before})=>{
    const list=[message(1,'request'),...Array.from({length:62},(_,i)=>message(i+2)),...later.slice(0,arrived)]
      .filter(m=>m.seq<(before??1e9)),shown=list.slice(-60)
    return page(shown,shown.some(m=>m.seq===1)&&later.length?[branch(901,'atlas',64),branch(902,'iris',65)]:[],list.length>60?shown[0].seq:null)
  })
  await x.click('older')
  later=[message(64,'answer',{who:'atlas',parent:hex(1),root:hex(1)}),message(65,'answer',{who:'iris',parent:hex(1),root:hex(1)})]
  const seen=[]
  let parts
  for(arrived of [0,1,2]){
    await x.refresh()
    const html=x.$('messages').innerHTML
    seen.push([article(html,1).match(/<span class="meta">(\d[^<]*)<\/span>\s*<\/div><\/div>$/)?.[1],later.filter(m=>html.includes('id="msg-'+m.id)).length])
    if(arrived===1) {
      await x.click('trace',hex(1))
      parts=[x.$('detail').innerHTML,x.$('fields').innerHTML]
    }
  }
  assert.deepEqual(seen,[['0 / 2 已回复 · 2 同步中 · 0/1 已签收',0],['1 / 2 已回复 · 1 同步中 · 0/1 已签收',1],['2 / 2 已回复 · 0/1 已签收',2]])
  for(const part of parts) {
    assert.match(part,/iris · 复核[^]*同步中[^]*回信已存网关，正在取回/)
    assert.equal(part.split('同步中').length,2)
  }
  assert.doesNotMatch(parts[0],new RegExp('data-do="jump" data-id="'+hex(65)))
})

test('allowed but not executed, and an action whose result was turned away, are told apart',async()=>{
  const x=await desk(()=>page([message(1,'request')],[
    job(901,'atlas','expired',{last:'unused',confirmed:true,next:'not_used'},{claimed:60_000,cleared:60_000,start:'unused'}),
    job(902,'iris','unknown',{last:'rejected',next:'check_device'},{claimed:60_000,cleared:60_000,began:61_000,start:'began',refused:62_000,acted:'yes'})]))
  await x.click('trace',hex(1))
  const [,atlas,iris]=x.$('fields').innerHTML.split(/(?=<p class="hint">(?:atlas|iris) · 复核)/)
  assert.match(atlas,/该支已获准但未执行/)
  assert.doesNotMatch(atlas,/没有设备获准/)
  assert.match(iris,/动作已发生，设备记录于.*动作不晚于此刻.*结果被拒[^]*最后证据.*结果已被网关拒收/)
  assert.doesNotMatch(iris,/已获准启动|没有执行/)
})

test('the banner separates what never left this machine from what may have arrived',async()=>{
  const entry=(n,state)=>({key:hex(n),op:'post',room:ROOM,at:1,state})
  let uncertain=[entry(1,'saved')]
  const x=await desk(()=>({...page([],[]),uncertain}))
  assert.match(x.$('banner').innerHTML,/1 条只存在本机，没有发出/)
  assert.doesNotMatch(x.$('banner').innerHTML,/结果不明/)
  uncertain=[entry(1,'saved'),entry(2,'unsure')]
  await x.refresh()
  assert.match(x.$('banner').innerHTML,/1 条操作已发出，结果不明；1 条只存在本机，没有发出。编号只提交一次，之后只能查询。<[^]*对方可能已经收到，另发可能收到两条[^]*其余 1 条[^]*这条没有发出/)
})

test('the banner shows the original as text and offers only the lookup and a copy of its words',async()=>{
  const text='<img src=x onerror=1>&"'+'长'.repeat(200)+'末尾'
  const shown=[['会话','<b>分支</b>（群聊）'],['对象','Iris（iris）'],['意图','提问'],['内容',text],['首次保存','2026-01-01']]
  const post={key:hex(1),op:'post',room:ROOM,at:1,state:'unsure',body:text,plan:['iris'],mode:'sequence',shown}
  const asked=[],x=await desk(m=>{asked.push(m);return m.op==='receipt'?{status:'unknown',local:'unsure'}:{...page([],[]),uncertain:[{...post,op:'new',key:hex(2),at:0},post]}})
  const html=()=>x.$('banner').innerHTML
  for(const word of ['&lt;b&gt;分支&lt;/b&gt;（群聊）','Iris（iris）','提问','&lt;img src=x onerror=1&gt;&amp;&quot;','末尾</div></details>','首次保存']) assert.ok(html().includes(word),word)
  assert.doesNotMatch(html(),/<img|<b>/)
  assert.deepEqual(html().match(/data-do="\w+"/g),['data-do="receipt"','data-do="copy"','data-do="receipt"'])
  // Looking it up changes nothing. The copy fills the composer, names nobody and sends nothing.
  await x.click('receipt',hex(1))
  await x.click('copy',hex(1))
  assert.equal(x.$('body').value,text)
  assert.equal(x.$('strategy').value,'sequence')
  assert.equal(x.$('send').disabled,true)
  assert.match(x.$('toast').textContent,/对方可能已经收到，另发可能收到两条.*没有发送/)
  assert.deepEqual(asked.filter(m=>m.op!=='view').map(m=>m.op),['receipt'])
})

// 62 records with the request on the older page. Both branches end, their answers arrive one at a time.
const both=[job(901,'atlas','done',{last:'replied',confirmed:true,answered:true},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(63)}),
  job(902,'iris','done',{last:'replied',confirmed:true,answered:true},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(64)})]
const late=(count,arrived)=>[message(1,'request'),...Array.from({length:count-1},(_,i)=>message(i+2)),
  ...[message(63,'answer',{who:'atlas',parent:hex(1),root:hex(1)}),message(64,'answer',{who:'iris',parent:hex(1),root:hex(1)})].slice(0,arrived)]
const cut=(list,before)=>{
  const older=list.filter(m=>m.seq<(before??1e9)),shown=older.slice(-60)
  return page(shown,shown.some(m=>m.seq===1)?both:[],older.length>60?shown[0].seq:null)
}
const counts=x=>[article(x.$('messages').innerHTML,1),x.$('fields').innerHTML].map(h=>h.split('同步中').length-1)

test('an open detail follows the list when the late answer arrives, and only reads',async()=>{
  let arrived=1
  const ops=[]
  const x=await desk(m=>{ops.push(m.op);return cut(late(62,arrived),m.before)})
  await x.click('older')
  await x.click('trace',hex(1))
  assert.deepEqual(counts(x),[1,1])
  arrived=2
  await x.refresh()
  assert.deepEqual(counts(x),[0,0])
  assert.match(article(x.$('messages').innerHTML,1),/2 \/ 2 已回复/)
  assert.match(x.$('fields').innerHTML,new RegExp('<dt>消息编号</dt><dd>'+hex(1)))
  assert.equal(x.$('dialog').open,true)
  assert.deepEqual([...new Set(ops)],['view'])
})

test('an older state that arrives late changes neither the list nor the open detail, and is read again',async()=>{
  let arrived=1,hold,release,reads=0
  const x=await desk(({before})=>{
    reads++
    const answer=cut(late(62,arrived),before)       // Judged when asked, delivered when released.
    if(!hold) return answer
    hold=false
    return new Promise(done=>{release=()=>done(answer)})
  })
  await x.click('older')
  hold=true
  void x.refresh()                                  // This read saw one answer and is still on its way.
  await new Promise(r=>setTimeout(r,40))
  arrived=2
  await x.click('select',ROOM)                      // A second read overtakes it.
  await x.click('trace',hex(1))
  const before=counts(x),asked=reads
  release()
  await new Promise(r=>setTimeout(r,40))
  assert.deepEqual([before[0]===before[1],counts(x)],[true,[0,0]])
  assert.ok(reads>asked,'the overtaken read was not repeated')
})

test('new records do not push the message of an open detail off the only page',async()=>{
  let count=60,arrived=0
  const x=await desk(({before})=>{
    const list=late(count,arrived)
    return cut(list,before)
  })
  await x.click('trace',hex(1))
  assert.deepEqual(counts(x),[1,2])
  count=62;arrived=2
  await x.refresh()
  assert.deepEqual(counts(x),[0,0])
})

test('a refresh leaves a dialog with input alone',async()=>{
  let arrived=0
  const x=await desk(({before})=>cut(late(40,arrived),before))
  await x.click('trace',hex(1))
  await x.click('rename')
  x.$('fields').innerHTML+='<!-- typed -->'
  arrived=2
  await x.refresh()
  assert.match(x.$('fields').innerHTML,/会话名称.*<!-- typed -->$/s)
})

test('the detail lists the timeline as inert text in the given order',async()=>{
  const x=await desk(()=>page([message(1,'note',{history:['2026-12-29 10:00:00 +0800  网关时间  网关已保存','未记录  <b>推送</b>']})],[]))
  await x.click('trace',hex(1))
  assert.match(x.$('fields').innerHTML,/时间线<\/h3>.*\+0800  网关时间  网关已保存<\/li>.*未记录  &lt;b&gt;推送/)
})

test('receipts and answers of one group request are counted separately',async()=>{
  const receipt={state:'partial',acked:2,total:3,reasons:['removed']}
  const x=await desk(()=>page([message(1,'request',{receipt}),message(2,'answer',{who:'atlas',parent:hex(1),root:hex(1)})],[
    job(901,'atlas','done',{last:'replied',confirmed:true,answered:true},{claimed:1,cleared:1,began:1,start:'began',finished:2,reply:hex(2)}),
    job(902,'iris','cancelled',{confirmed:true,next:'not_run'})]))
  assert.match(article(x.$('messages').innerHTML,1),/1 \/ 2 已回复 · 1 已取消 · 2\/3 已签收/)
  await x.click('trace',hex(1))
  assert.match(x.$('fields').innerHTML,/部分签收 · 成员移出 · 2\/3 已签收/)
})

for(const status of [401,403,410]) test('losing access clears hidden detail and invalidates a late page '+status,async()=>{
  let arrived=1,hold=false,release,invalid=false
  const x=await desk(({before})=>{
    if(invalid) return {status,error:'forbidden'}
    const list=late(62,arrived)
    if(arrived===3) list.push(message(65,'answer',{who:'quill',parent:hex(1),root:hex(1)}))
    const response=cut(list,before)
    if(response.jobs.length) response.jobs=[...both,{...both[1],bot:'quill',id:hex(903),reply:hex(65)}]
    if(!hold) return response
    hold=false
    return new Promise(resolve=>{release=()=>resolve(response)})
  })
  await x.click('older')
  await x.click('trace',hex(1))
  assert.deepEqual(counts(x),[1,2])
  assert.match(article(x.$('messages').innerHTML,1),/1 \/ 3 已回复 · 2 同步中/)
  hold=true
  const slow=x.refresh()
  arrived=3
  await x.click('select',ROOM)
  assert.deepEqual(counts(x),[0,0])
  release()
  await slow
  assert.match(article(x.$('messages').innerHTML,1),/3 \/ 3 已回复/)
  const html=x.$('fields').innerHTML
  assert.match(html,/虚构 1/)
  for(const n of [63,64,65]) assert.ok(html.includes(hex(n)))
  hold=true
  const lateRead=x.inspect('refresh()')
  invalid=true
  await x.click('select',ROOM)
  const cleaned=()=>{
    assert.equal(x.$('dialog').open,false)
    for(const k of ['fields','messages','detail','rooms','banner']) assert.equal(x.$(k).innerHTML,'')
    assert.equal(x.inspect('ended && ![token,data,room,active,draft,dialogSubmit,viewing,shown,drafts.size,unconfirmed.size].some(Boolean)'),true)
  }
  cleaned()
  release()
  await lateRead
  cleaned()
})

test('an uncertain branch names the query for its request once, a settled one does not',async()=>{
  let state='unknown',next='check_device',start='cleared'
  const x=await desk(()=>page([message(1,'request')],['atlas','iris'].map((bot,i)=>
    job(901+i,bot,state,{last:'cleared',next},{claimed:1,cleared:1,start}))))
  await x.click('trace',hex(1))
  const count=()=>x.$('fields').innerHTML.split('./trail trace '+hex(1)).length-1
  assert.equal(count(),1)
  state='cancelled';next='not_used';start='unused'
  await x.refresh()
  await x.click('trace',hex(1))
  assert.equal(count(),0)
})

test('a window for letters speaks of letters, replies and delivery only',async()=>{
  const banned=/委托|任务|领取|完成|验收|模型|唤醒|点名|复核|接力|执行/
  const people=['bot-a','bot-b'].map(id=>({id,name:id.slice(-1).toUpperCase(),device:'x',status:'active',caps:['advice','review','listen'],online:true}))
  const members={'bot-a':{role:'advice',wake:false,publish:true},'bot-b':{role:'advice',wake:false,publish:true}}
  const receipt={state:'all',acked:1,total:1,reasons:[]}
  const full={...page([message(1,'note',{who:'bot-a',role:'advice',receipt}),message(2,'note',{who:'bot-b',role:'advice',parent:hex(1),receipt}),
    message(3,'note',{who:'bot-a',role:'advice',receipt:{state:'waiting',acked:0,total:1,reasons:[]}})],[]),letters:true,people,
    delivery:[{msg:hex(1),bot:'bot-b',acked:70_000},{msg:hex(3),bot:'bot-b',acked:null}]}
  full.rooms=[{...full.rooms[0],kind:'group',members}]
  for(const messages of [full.messages,[]]) {
    const x=await desk(m=>m.op==='doubts'?{jobs:[]}:{...full,messages})
    const seen=[]
    const look=()=>{ for(const id of ['messages','detail','explain','sub','choice','fields','send','quote','ttl','rooms']) seen.push(x.$(id).innerHTML,x.$(id).textContent); seen.push(x.$('body').placeholder) }
    look()
    assert.equal(x.$('strategy').hidden,true)
    if(messages.length) {
      assert.match(article(x.$('messages').innerHTML,1),/已送达 · 已回复/)
      assert.match(article(x.$('messages').innerHTML,2),/回复 A · 虚构 1/)
      assert.match(article(x.$('messages').innerHTML,3),/等待送达/)
      assert.doesNotMatch(article(x.$('messages').innerHTML,3),/已回复/)
      await x.click('trace',hex(1));look()
    }
    // Controls of the other features stay in the form, hidden and unticked. They are not something a person sees.
    for(const [act,id] of [['new'],['member','bot-b'],['bots'],['bot','bot-b'],['remove','bot-b'],['archive'],['stop'],['disable','bot-b']]) { await x.click(act,id);look() }
    const visible=seen.join('\n').replace(/<(label|p|div)[^>]* hidden>[\s\S]*?<\/\1>/g,'')
    assert.equal(visible.match(banned)?.[0],undefined,visible.match(new RegExp('.{0,40}('+banned.source+').{0,20}'))?.[0])
  }
})

test('a letter whose number could not even be fetched was neither sent nor saved, and its words stay',async()=>{
  const sent=[]
  const x=await desk(m=>{
    if(m.op==='number') return {error:'network',status:503}
    if(m.op==='post') sent.push(m)
    return page([],[])
  })
  x.$('body').value='写到一半的话'
  x.$('body').oninput()
  x.$('compose').onsubmit({preventDefault(){}})
  await x.inspect('dialogSubmit&&send(dialogSubmit())')
  await new Promise(r=>setTimeout(r,20))
  assert.match(x.$('error').textContent,/没有发出，也没有保存/)
  assert.equal(x.$('body').value,'写到一半的话')
  assert.equal(sent.length,0)
})
