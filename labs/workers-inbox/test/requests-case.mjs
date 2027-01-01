/** For the requests*.test.mjs files: letters that ask to be handed to an assistant, what the rules say has to come out, and a way
through any order of steps that compares both. The files are divided only so that they run at the same time. */
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {MODULES,service,uid} from './issued-service.mjs'

export const A='bot-a', B='bot-b'
export const ask=(s,p,who,body,status)=>s.ask(p.ends[who],body,status)
export const request=(s,p,{from=A,wants='session',key=uid(),body='虚构请求',ttl=3600,status=200,reply=null,auto=null}={})=>
  ask(s,p,from,{op:'request',key,conversation:p.conversation.id,in_reply_to:reply,body,ttl,auto,wants},status)
export const allow=(s,p,{by=B,sender=A,kind='session',op='allow',code=p.code}={},status)=>ask(s,p,by,{op,sender:p.ends[sender].id,kind,...(op==='allow'?{code}:{})},status)
export const disallow=(s,p,x={},status)=>allow(s,p,{...x,op:'disallow'},status)
export const permit=(s,p,id,claim=uid(),{by=B,status=200}={})=>ask(s,p,by,{op:'permit',id,claim},status)
export const look=async(s,p,key,who=A)=>(await ask(s,p,who,{op:'requests',keys:[key]})).requests[0]

/** The gateway with one line changed, in the mailbox or in the module that is named third. */
export function changed(...pairs) {
  const text={}
  for(const [a,b,name='mailbox'] of pairs) {
    text[name]??=readFileSync(new URL('../src/'+name+'.mjs',import.meta.url),'utf8')
    assert.equal(text[name].split(a).length,2,a); text[name]=text[name].replace(a,()=>b)
  }
  return MODULES.map(m=>{ const name=m.path.slice(4,-4); return text[name]?{...m,contents:text[name]}:m })
}

/** What has to come out, from the rules alone. One letter, one right at a time, two programs that ask with their own numbers. */
function model() {
  let right=0, rights=0, letter=null, signed=false
  return {
    allow() { right||=++rights; return right },
    disallow() {
      const was=right; right=0
      if(letter?.state==='waiting' && letter.right===was) letter.state='stopped'
    },
    request() { letter={state:right?'waiting':'refused',right:right||null,claim:null} },
    sign() { if(letter) signed=true },
    permit(claim) {
      if(!letter) return 'request_unavailable'
      if(letter.state==='waiting') { if(!signed) return 'not_signed'; Object.assign(letter,{state:'permitted',claim}) }
      return {...letter}
    },
    look:()=>letter && letter.state
  }
}
export const orders=all=>all.length?all.flatMap((x,i)=>orders(all.toSpliced(i,1)).map(r=>[x,...r])):[[]]

/** Goes through one order and returns the first thing that is not as the model says, or null. */
export async function follow(s,order) {
  const p=await s.aside(), m=model(), key=uid(), ids=[], claims={one:uid(),two:uid()}
  const say=()=>({wants:'session',op:'request',key,conversation:p.conversation.id,in_reply_to:null,body:'虚构请求',ttl:3600,auto:null})
  const kind={sender:p.ends[A].id,kind:'session'}
  let note=null, first=null
  for(const step of order) {
    // Both sides are asked what they read right after every step.
    const go=async(call,asked=note)=>{
      const out=await s.several([...(call?[call]:[]),...(asked?[A,B].map(w=>[p.ends[w],{op:'requests',keys:[key]}]):[])])
      const got=call?out.shift():null
      out.forEach((x,i)=>seen.push([[A,B][i],x.requests[0].to[0].state]))
      return got
    }, seen=[]
    if(step.startsWith('allow')) {
      const n=m.allow(), r=await go([p.ends[B],{op:'allow',...kind,code:p.code}])
      ids[n]??=r.id
      if(ids[n]!==r.id || ids.indexOf(r.id)!==n) return order+': right at '+step
    }
    else if(step==='disallow') { m.disallow(); await go([p.ends[B],{op:'disallow',...kind}]) }
    else if(step==='request') { m.request(); note=(await go([p.ends[A],say()],true)).note }
    else if(step==='sign') { m.sign(); await go(note && [p.ends[B],{op:'ack',notes:[{id:note.id,digest:note.digest}]}]) }
    else if(step==='restart') { await s.start(); await go() }
    else {
      const want=m.permit(claims[step]), got=await go([p.ends[B],{op:'permit',id:note?.id??uid(),claim:claims[step]},typeof want==='string'?(want==='not_signed'?409:404):200])
      if(typeof want==='string'?got.error!==want:got.state!==want.state || got.claim!==want.claim || got.right!==(ids[want.right]??null)) return order+': '+step+' '+JSON.stringify(got)
      if(typeof want!=='string' && want.state!=='waiting' && !(got.at>0)) return order+': no time at '+step
      if(want.state==='permitted') {
        first??=JSON.stringify(got)
        if(JSON.stringify(got)!==first) return order+': another answer'
      }
    }
    if(seen.length!==(note?2:0)) return order+': not asked after '+step
    for(const [who,state] of seen) if(state!==m.look()) return order+': '+who+' sees '+state+' after '+step
  }
  return null
}
export async function all(s,list) {
  const bad=[]
  for(let i=0;i<list.length;i+=24) bad.push(...(await Promise.all(list.slice(i,i+24).map(o=>follow(s,o).catch(e=>o+': '+e.message)))).filter(Boolean))
  return bad
}
export const SMALL=['allow','request','sign','disallow','one','two']

/** One half of all orders. The two halves are in files of their own, and each proves that together they are all of them. */
export async function half(t,n) {
  const s=await service(t), list=orders(SMALL), part=list.filter((_,i)=>i%2===n)
  assert.deepEqual([list.length,new Set(list.map(String)).size,part.length],[720,720,360])
  assert.deepEqual(await all(s,part),[])
}
