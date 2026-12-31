/** The shipped pair.js against a stub page: what a click sends, how often, and what happens to the words. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import vm from 'node:vm'

const script=await readFile(new URL('../desk/pair.js',import.meta.url),'utf8')
const note=(x={})=>({mine:true,id:'a'.repeat(32),key:'b'.repeat(32),who:'Mac',at:'',state:'',body:'旧的',reply:null,quote:null,open:false,unsure:false,...x})
const view=(notes=[])=>({me:'Mac（bot-a）',standing:'在线，某时 看到',ended:false,lines:[],longest:4000,left:'24 小时内还能写 200 条，某时 看到',peers:[],notes})
const idle=()=>new Promise(r=>setTimeout(r,20))
async function page(answer,yes=true) {
  const nodes={}, on={}, sent=[], asked=[]
  const $=id=>nodes[id]??={id,value:'',innerHTML:'',textContent:'',hidden:false,disabled:false,scrollHeight:0,scrollTop:0,clientHeight:0,focus(){},
    addEventListener:(name,f)=>{on[id+'.'+name]=f}}
  let again
  const context=vm.createContext({console,setTimeout:f=>{again=f;return 0},location:{hash:'#t'},history:{replaceState(){}},sessionStorage:{getItem:()=>null,setItem(){}},
    confirm:text=>{asked.push(text);return yes},document:{hidden:false,getElementById:$,addEventListener:(name,f)=>{on[name]=f}},
    fetch:async(_,o)=>{ const m=JSON.parse(o.body); sent.push(m); await null; const r=answer(m); if(r instanceof Error) throw r; return {ok:true,json:async()=>structuredClone(r)} }})
  vm.runInContext(script,context)
  await idle()
  return {$,asked,poll:()=>again(),says:()=>sent.filter(m=>m.op==='say'),sent,
    write(text) { $('body').value=text }, submit:()=>on['write.submit']({preventDefault(){}}),
    click:async d=>{ on.click({target:{closest:()=>({dataset:d})}}); await idle() }}
}
test('two quick clicks send one note, and the words leave the box only when this machine has them',async()=>{
  const x=await page(m=>m.op==='say'?view([note({body:m.body})]):view())
  x.write('你好'); x.submit(); x.submit(); await idle()
  assert.equal(x.says().length,1)
  assert.equal(x.$('body').value,'')
  for(const answer of [{...view(),error:'连接中断',kept:false},Error('no desk')]) {
    const y=await page(m=>m.op==='say'?answer:view())
    y.write('还在'); y.submit(); await idle()
    assert.equal(y.$('body').value,'还在')
    assert.equal(y.says().length,1)
  }
})
test('the words of an unknown outcome go out again only after a warning, and going back sends nothing',async()=>{
  const open=view([note({body:'不明',unsure:true,state:'结果不明，可能已经入库'})])
  const back=await page(()=>open,false)
  back.write('不明'); back.submit(); await idle()
  assert.match(back.asked[0],/对方可能收到两条/)
  assert.deepEqual([back.says().length,back.$('body').value],[0,'不明'])
  const on=await page(()=>open)
  on.write('不明'); on.submit(); await idle()
  assert.equal(on.says().length,1)
  // Other words, or the same ones after a known outcome, need no warning.
  on.write('别的'); on.submit(); await idle()
  assert.equal(on.asked.length,1)
})
test('looking up and cancelling never send a note, and markup stays text',async()=>{
  const x=await page(()=>view([note({body:'<img src=x onerror=alert(1)>',open:true})]))
  await x.click({do:'receipt',key:'b'.repeat(32)}); await x.click({do:'cancel',key:'b'.repeat(32)})
  assert.deepEqual(x.sent.map(m=>m.op),['view','receipt','cancel'])
  assert.doesNotMatch(x.$('notes').innerHTML,/<img/)
})
test('an action is drawn as it answers, and a look that began before it cannot bring the old state back',async()=>{
  const key='b'.repeat(32), open=view([note({state:'等待',open:true})]), out={...view([note({state:'等待'})]),standing:'已撤销',ended:true,left:''}
  let late, after=open
  const x=await page(m=>m.op==='view'?(late??after):(after=out))
  x.write('草稿')
  assert.match(x.$('notes').innerHTML,/data-do="cancel"/)
  late=open
  const old=x.poll()          // Asked first, answered last.
  await x.click({do:'receipt',key}); await old
  assert.match(x.$('who').textContent,/已撤销/)
  assert.doesNotMatch(x.$('notes').innerHTML,/data-do="cancel"/)
  assert.deepEqual([x.$('send').disabled,x.$('body').value],[true,'草稿'])
})
