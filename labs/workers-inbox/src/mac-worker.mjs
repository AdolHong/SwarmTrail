/** Temporary, single-owner ChatGPT access to a Mac-only synthetic conversation.
 * Web clients never receive the device / owner credentials or choose the room, bot or plan.
 */
import {AgentMailbox as Base} from './studio.mjs'
import {REDIRECT,audit,bearer,check,Denied,digest,equal,exact,hex,input,isID,isObject,isSecret,json,respond} from './shared.mjs'
import {authorize,challenge,discovery,token} from './oauth.mjs'

const profile={
  client:'swarmtrail-chatgpt',redirect:REDIRECT,scopes:['mac.read','mac.send'],
  title:'SwarmTrail Mac · 连接测试',
  message:'允许 ChatGPT 向本次 Mac 测试会话发送虚构编号和实验指标，并读取 Mac 的测试来信和回执。不能访问其他会话、个人文件或执行命令。授权最长一小时，可在 Mac 撤销。'
}
const methods=['2025-11-25','2025-06-18','2025-03-26']
const results=(id,result)=>json({jsonrpc:'2.0',id,result})
const failure=(id,code,message)=>json({jsonrpc:'2.0',id,error:{code,message}})
const output=(id,value,isError=false)=>results(id,{content:[{type:'text',text:JSON.stringify(value)}],structuredContent:value,isError})
const scheme=scopes=>[{type:'oauth2',scopes}]
const read=scheme(['mac.read']),send=scheme(['mac.send','mac.read'])
const questions={score:'查虚构实验的最高得分。',ms:'查虚构实验中耗时最短的记录。',loss:'查虚构实验的最低损失。',hello:'Hello Mac'}
const tools=[
  {name:'send_to_mac',title:'向 Mac 发送测试消息',
    description:'Send one fictional greeting or lab question to this private Mac through SwarmTrail. Supply a new WEB- plus six digits for each question. Reuse the same tag and metric for a retry. Returns a request_id, and the Mac reply when ready.',
    inputSchema:{type:'object',properties:{
      tag:{type:'string',description:'Synthetic code like WEB-123456',pattern:'^WEB-[0-9]{6}$'},
      metric:{type:'string',enum:Object.keys(questions),description:'hello for a greeting, score for highest score, ms for fastest, loss for lowest loss.'}
    },required:['tag','metric'],additionalProperties:false},
    annotations:{readOnlyHint:false,destructiveHint:false,openWorldHint:false,idempotentHint:true},
    securitySchemes:send,_meta:{securitySchemes:send}},
  {name:'read_mac_message',title:'读取 Mac 测试来信或回执',
    description:'Read an existing message sent by the Mac. With request_id read the reply to that request. Without arguments read only the latest independent greeting from the Mac. No new work is started.',
    inputSchema:{type:'object',properties:{request_id:{type:'string',pattern:'^[a-f0-9]{32}$',description:'The request_id returned by send_to_mac. Omit to read the Mac greeting.'}},additionalProperties:false},
    annotations:{readOnlyHint:true,destructiveHint:false,openWorldHint:false,idempotentHint:true},
    securitySchemes:read,_meta:{securitySchemes:read}}
]
// Fixed text. It names the device and nothing about the work or any other grant.
const wait='Read this request_id again later. Do not send it again, even under a new tag.'
const steps={
  await_device:d=>`Stored by the gateway. ${d} has not received it. ${wait}`,
  await_start:d=>`${d} received it but has not started. Delivery is not an answer. ${wait}`,
  await_clearance:d=>`${d} claimed the work. A start is not confirmed. ${wait}`,
  start_unrecorded:d=>`${d} claimed the work. Whether it started was not recorded. No answer yet, which is not a failure. ${wait}`,
  await_reply:d=>`${d} was allowed to start. The actual start is only reported with the result. No answer yet, which is not a failure. ${wait}`,
  check_device:d=>`The outcome is unknown. The action may already have run on ${d}. `+
    `Ask the user to look up this request_id in the execution record on ${d}. Do not send it again, even under a new tag, until that is settled.`,
  review_failure:d=>`${d} reported a failure. Ask the user to review the execution record on ${d} before deciding on a new request.`,
  not_run:()=>'This request ended before any device was allowed to start it. Only the user can decide on a new request.',
  not_used:d=>`${d} was allowed to start this request but did not carry it out. That is proven. Only the user can decide on a new request.`,
  read_refusal:d=>`${d} refused this request. That is final, but it is not an answer and carries no conclusion. Give the user the stated reason and do not send it again.`,
  read_reason:d=>`${d} answered without a result. Give the user the reason in the reply and do not present it as a success.`
}
const iso=t=>new Date(t).toISOString()
export function evidence({progress:{last,at,confirmed,next},refused,acted,began},device){
  return {last_evidence:{step:last,at:iso(at)},confirmed,
    // A late result was turned away. That says nothing against the action, and the device writes its time down afterwards.
    ...(refused?{result_refused:{at:iso(refused),action:acted==='yes'?'happened':'unknown',
      ...(began?{action_recorded_at:iso(began),
        note:`Recorded by ${device} on its own clock after the action took effect. The action itself was not later than this. When it happened is not known.`}:{})}}:{}),
    ...(next?{next_step:steps[next](device)}:{})}
}
function fresh(){return {pairs:{},log:[],revision:0,requests:{}}}
function valid(s,hash){return s.grant?.expires>Date.now() && equal(hash,s.grant.hash)}
function required(s,hash){check(valid(s,hash),401,'unauthorized')}

export class AgentMailbox extends Base {
  get actor(){return 'iris'}
  get device(){return 'Mac'}
  get prompts(){return questions}
  prune(){/* Optional device-specific state. */}
  eventStatus(){return {}}
  change(fn){
    const db=this.db()
    return this.ctx.storage.transactionSync(()=>{
      db.authenticate('me')
      const now=Date.now()
      check(now<Number(this.env.END),410,'expired')
      const row=db.one("SELECT value FROM flags WHERE id='mac_web'")
      const s=row?JSON.parse(row.value):fresh()
      for(const [id,x] of Object.entries(s.pairs)) if(x.expires<=now) delete s.pairs[id]
      if(s.code?.expires<=now) delete s.code
      const previous=s.grant?.epoch
      if(s.grant?.expires<=now) delete s.grant
      this.prune(s,now)
      const result=fn(s,db,now)
      // A new login supersedes the prior grant, including its undelivered work.
      if(previous && previous!==s.grant?.epoch){
        this.prune(s,now,true)
        // Both web entry points share this grant. Cancel in the same transaction
        // as revoke/replacement, including work acknowledged but not yet claimed.
        for(const item of [...Object.values(s.requests),...Object.values(s.delegations||{})]){
          if(item.epoch===previous) db.closeWork(item.request_id??item.id,'policy',now)
        }
      }
      db.sql.exec("INSERT OR REPLACE INTO flags VALUES('mac_web',?)",JSON.stringify(s))
      return result
    })
  }
  notify(targets=null){
    super.notify(targets)
    this.wakeWaiters()
  }
  wakeWaiters(){
    for(const waiter of this.waiters||[]) waiter()
  }
  waitFor(root,hash){
    // Wait for the completion event on this same object, with an upper bound and no polling.
    this.waiters??=new Set()
    if(this.waiters.size>=5) return
    return new Promise(resolve=>{
      let timeout
      const finish=()=>{
        this.waiters.delete(onChange)
        clearTimeout(timeout)
        resolve()
      }
      const onChange=()=>{
        try {
          const finished=this.change((s,db)=>!valid(s,hash)||!['waiting','queued','running'].includes(
            db.one('SELECT state FROM jobs WHERE root=?',root)?.state))
          if(finished) finish()
        }catch{finish()}
      }
      this.waiters.add(onChange)
      timeout=setTimeout(finish,8000)
      onChange()
    })
  }
  async control(req) {
    const hash=await bearer(req)
    check(!req.headers.has('Cookie')&&!req.headers.has('Origin')&&isSecret(hash)&&
      equal(hash,JSON.parse(this.env.ACCESS).me),403,'denied')
    const m=await input(req)
    if(exact(m,['op'])&&m.op==='open'){
      const create={op:'new',key:hex(16),title:'ChatGPT 与 '+this.device+' · 虚构消息',kind:'dm',
        members:[{id:this.actor,role:'research',wake:true}]}
      const createHash=await digest(JSON.stringify(create))
      return json(this.change((s,db,now)=>{
        if(!s.room){
          s.room=db.handle('me',create,createHash,now,[]).room
          const r=db.room(s.room)
          const old=JSON.stringify(r.members[this.actor])
          r.members[this.actor].publish=this.actor==='iris'
          db.record('rights',now,{room:r.id,bot:this.actor,old,to:JSON.stringify(r.members[this.actor]),by:'me'})
          db.save(r,now)
          audit(s,this.actor==='iris'?'mac_room_ready':'research_room_ready')
        }
        const r=db.room(s.room)
        return {room:r.id,rev:r.rev}
      }))
    }
    return json(this.change((s,db,now)=>{
      if(exact(m,['op'])&&m.op==='status') {
        return {ready:!!s.room,online:this.online().includes(this.actor),end:Number(this.env.END),
          grantUntil:s.grant?.expires||null,requests:Object.keys(s.requests).length,work:db.work(),events:s.log,...this.eventStatus(s)}
      }
      if(exact(m,['op','pair'])&&m.op==='approve'){
        check(typeof m.pair==='string'&&/^[0-9a-f]{16}$/.test(m.pair)&&s.room&&s.pairs[m.pair]?.expires>now,403,'invalid_pair')
        s.pairs[m.pair].approved=true
        audit(s,'pair_approved')
        return {approved:true}
      }
      check(exact(m,['op']) && m.op==='revoke')
      s.pairs={}
      delete s.code
      delete s.grant
      audit(s,'web_revoked')
      return {revoked:true}
    }))
  }
  room(s,db) {
    check(isID(s.room),403,'unavailable')
    const r=db.room(s.room)
    check(!r.archived && r.kind==='dm' && r.members[this.actor]?.role==='research' &&
      Object.keys(r.members).length===1 && db.person(this.actor).status==='active',403,'unavailable')
    return r
  }
  reply(s,db,hash,root){
    required(s,hash)
    const r=this.room(s,db)
    const item=Object.values(s.requests).find(x=>x.id===root&&x.epoch===s.grant.epoch)
    if(!item) return {status:'not_found'}
    const [job]=db.branches('j.room=? AND j.root=? AND j.bot=?',r.id,root,this.actor)
    check(job,404)
    const receipt=db.one("SELECT acked FROM delivery WHERE msg=? AND bot=?",root,this.actor)
    const res={request_id:root,status:job.state,[this.actor==='iris'?'mac_received':'device_received']:!!receipt?.acked,tag:item.tag,metric:item.metric}
    if(item.query){
      const {day,rank,parent_request_id}=item.query
      Object.assign(res,{day,rank,parent_request_id})
    }
    Object.assign(res,evidence(job,this.device))
    if(job.state==='done'){
      const m=db.one("SELECT id,body,data FROM messages WHERE id=? AND root=? AND room=? AND who=? AND kind='answer'",job.reply,root,r.id,this.actor)
      check(m,404)
      Object.assign(res,{sender:this.device,message_id:m.id,body:m.body})
      if(this.actor==='atlas'){
        const data=JSON.parse(m.data)
        if(data.type==='facts')Object.assign(res,{source:data.source,winner:data.winner})
        if(item.query){
          check(['ranking','missing','conflict','refused'].includes(data.type),409,'invalid_result')
          res.result_type=data.type
          if(data.type==='ranking'){
            check(data.rank===item.query.rank && data.metric===item.metric,409,'invalid_result')
            const {source,sample_date,selected_id,value}=data
            check(/^fixture-[0-9a-f]{12}$/.test(source) && /^LAB-[0-9]{3}$/.test(selected_id) &&
              Number.isFinite(value) && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(sample_date),409,'invalid_result')
            if(item.query.day==='same_batch'){
              check(source===item.parentSource && sample_date===item.parentDate,409,'source_changed')
            }
            Object.assign(res,{source,sample_date,selected_id,value})
          }
        }
      }
    }
    return res
  }
  async call(id,p,hash,query=null){
    const args=p.arguments??{}
    if(p.name==='read_mac_message'){
      if(!exact(args,[])&&!(exact(args,['request_id']) && isID(args.request_id)))
        return failure(id,-32602,'Use a request_id or omit it to get the latest greeting')
      const res=this.change((s,db)=>{
        required(s,hash)
        const room=this.room(s,db)
        if(args.request_id){
          const reply=this.reply(s,db,hash,args.request_id)
          audit(s,'reply_read',{status:reply.status,ref:reply.request_id?.slice(0,12)})
          return reply
        }
        const note=db.one("SELECT id,body FROM messages WHERE room=? AND who='iris' AND kind='note' ORDER BY seq DESC LIMIT 1",room.id)
        // Never expose an arbitrary device note, even if a local tool shares this room.
        if(note && !/^Mac 主动来信 · 虚构代号 MAC-[0-9A-F]{8}。$/.test(note.body))return {status:'empty'}
        audit(s,'mac_note_read',{ref:note?.id.slice(0,12)})
        return note?{status:'found',sender:'Mac',message_id:note.id,body:note.body}:{status:'empty'}
      })
      return output(id,res)
    }
    if(p.name!=='send_to_mac') return failure(id,-32601,'Unknown tool')
    if(!exact(args,['tag','metric'])||typeof args.tag!=='string'||!/^WEB-[0-9]{6}$/.test(args.tag)||
       typeof args.metric!=='string'||!Object.hasOwn(this.prompts,args.metric))
      return failure(id,-32602,'Only a synthetic WEB-123456 tag and one metric are accepted')
    const {tag,metric}=args
    const fingerprint=await digest(JSON.stringify([tag,metric,query]))
    const ack=this.change((s,db,now)=>{
      required(s,hash)
      const room=this.room(s,db)
      const saved=s.requests[tag]
      if(saved) {
        check(saved.metric===metric&&saved.epoch===s.grant.epoch&&
          JSON.stringify(saved.query??null)===JSON.stringify(query),409,'tag_in_use')
        return {id:saved.id,duplicate:true}
      }
      let parent=null,prior
      if(query?.parent_request_id){
        prior=this.reply(s,db,hash,query.parent_request_id)
        check(prior.status==='done' && prior.result_type==='ranking',409,'parent_unavailable')
        parent=prior.message_id
      }
      check(Object.keys(s.requests).length<24,429,'trial_limit')
      const ttl=Math.min(300,Math.floor((s.grant.expires-now)/1000))
      check(ttl>=5,409,'grant_ending')
      const post={op:'post',key:hex(16),room:room.id,rev:room.rev,body:tag+' '+(query?.body??this.prompts[metric]),
        plan:[this.actor],mode:'sequence',ttl,parent}
      const {id:root}=db.handle('me',post,fingerprint,now,[])
      s.requests[tag]={id:root,tag,metric,epoch:s.grant.epoch,query,
        parentSource:prior?.source,parentDate:prior?.sample_date}
      audit(s,'from_web',{ref:root.slice(0,12),metric})
      return {id:root,duplicate:false}
    })
    this.schedule()
    if(!ack.duplicate) this.notify()
    if(this.online().includes(this.actor)) await this.waitFor(ack.id,hash)
    const reply=this.change((s,db)=>{
      const data=this.reply(s,db,hash,ack.id)
      audit(s,'to_web',{ref:ack.id.slice(0,12),status:data.status,duplicate:ack.duplicate})
      return data
    })
    return output(id,{...reply,duplicate:ack.duplicate})
  }
  async rpc(req){
    const origin=this.env.PAGES
    const hash=await bearer(req)
    if(req.method!=='POST'||!req.body||!req.headers.has('Content-Type')||req.headers.get('Content-Length')==='0')
      return challenge(origin,profile)
    const m=await input(req)
    check(isObject(m)&&m.jsonrpc==='2.0'&&typeof m.method==='string')
    const {id,method,params={}}=m
    check(isObject(params))
    if(id==null && method==='notifications/initialized')return respond(null,202)
    check(Number.isSafeInteger(id)||typeof id==='string')
    if(method==='initialize')return results(id,{protocolVersion:methods.includes(params.protocolVersion)?params.protocolVersion:methods[0],
      capabilities:{tools:{}},serverInfo:{name:'SwarmTrail Mac',version:'0.3.0'}})
    if(method==='ping')return results(id,{})
    if(!isSecret(hash)||!this.change(s=>valid(s,hash)))return challenge(origin,profile)
    if(method==='tools/list'){
      this.change(s=>{required(s,hash);audit(s,'tools_list')})
      return results(id,{tools})
    }
    if(method==='resources/list')return results(id,{resources:[]})
    if(method==='prompts/list')return results(id,{prompts:[]})
    if(method!=='tools/call')return failure(id,-32601,'Method not found')
    try{return await this.call(id,params,hash)}
    catch(e){
      if(e instanceof Denied&&e.status!==401) return output(id,{status:'refused',reason:e.message},true)
      throw e
    }
  }
  async answer(req){
    const {origin,pathname:path,search}=new URL(req.url)
    if(path==='/v1'||path==='/stream')return super.answer(req)
    try{
      check(this.env.MAC_WEB==='1'&&origin===this.env.PAGES&&origin.startsWith('https://')&&
        (!search||(path==='/authorize'&&req.method==='GET')),404)
      check(Date.now()<Number(this.env.END),410,'expired')
      const from=req.headers.get('Origin')
      check(!from||from===origin||from==='https://chatgpt.com',403)
      if(req.method==='GET'){
        const d=discovery(path,origin,profile)
        if(d)return d
      }
      const db=this.db()
      if(this.ctx.storage.transactionSync(()=>db.expire(Date.now()))) this.notify()
      this.schedule()
      const update=fn=>this.change(fn)
      if(path==='/mac-control'&&req.method==='POST') {
        const res=await this.control(req)
        this.wakeWaiters()
        return res
      }
      if(path==='/authorize')return await authorize(req,origin,update,profile)
      if(path==='/token'&&req.method==='POST') {
        const res=await token(req,origin,Number(this.env.END),update,profile)
        this.wakeWaiters()
        return res
      }
      if(path==='/mcp')return await this.rpc(req)
      return respond(null,404)
    }catch(e){
      if(e instanceof Denied){
        if(e.status===401&&path==='/mcp')return challenge(origin,profile)
        if(path==='/token'||path==='/authorize') {
          try{this.change(s=>audit(s,path==='/token'?'token_denied':'authorization_denied',{status:e.status}))}catch{}
        }
        return json({error:e.message},e.status)
      }
      return json({error:'internal_failure'},500)
    }
  }
}
export {default} from './studio.mjs'
