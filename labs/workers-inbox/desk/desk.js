'use strict'
const $=id=>document.getElementById(id)
const icons={
  plus:'M12 5v14M5 12h14',x:'M6 6l12 12M18 6 6 18',check:'m5 12 4 4L19 6',
  search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0Zm-2 5 5 6',
  team:'M13 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM2.5 20v-1a6.5 5 0 0 1 13 0v1m1-15c4 0 4 6 0 6m1 3c3 1 4 3 4 6',
  dm:'M7 17H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4Zm1-6h8',
  list:'M4 6h16M4 12h16M4 18h16',right:'m9 5 7 7-7 7',arrow:'M4 12h16m-6-6 6 6-6 6',
  off:'M12 2v10m-5-7a9 9 0 1 0 10 0',send:'m3 4 18 8-18 8 3-8-3-8Zm3 8h15',
  pen:'m4 15-1 6 6-1L21 8l-5-5Zm10-10 5 5',pin:'M8 3h8l-1 7 4 4v1H5v-1l4-4Zm4 12v7',
  reply:'m10 5-7 7 7 7v-4c6 0 9 1 11 4 0-8-4-10-11-10z',
  archive:'M3 4h18v5H3zM5 9v11h14V9m-9 4h4',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2'
}
const svg=name=>`<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${icons[name]}"/></svg>`
document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',svg(el.dataset.icon)))
const esc=v=>String(v??'').replace(/[&<>"']/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]))
let token=location.hash.slice(1)||sessionStorage.getItem('desk')
if(location.hash){ history.replaceState(null,'','/'); sessionStorage.setItem('desk',token) }
const role={owner:'发起人',research:'查证',review:'复核',editor:'汇总',advice:'建议',listen:'旁听'}
const phase={queued:'已入队',waiting:'等上一步',done:'已回复',failed:'执行失败',expired:'已过期',
  skipped:'已跳过',cancelled:'已取消',unknown:'结果未知'}
const receiptPhase={waiting:'等待签收',all:'已全部签收',partial:'部分签收',cancelled:'已取消',expired:'已过期',
  none:'没有收件人',unknown:'收件人记录不全'}
const noteReason={cancelled:'发起人取消',owner:'发起人取消',expired:'等待过期',timeout:'等待过期',
  archived:'会话归档',removed:'成员移出',policy:'权限变化',reopened:'接收方关闭或重新启用了复核'}
const proof={stored:'已存网关',delivered:'已签收',claimed:'已领取',cleared:'已获准启动',reported:'执行端已上报',replied:'已收到回信',refused:'已收到拒绝说明',
  rejected:'结果已被网关拒收',unused:'设备重新核对时确认没有执行'}
// check_device has its own warning, which names the step to check.
const nextStep={await_device:'等待设备上线签收，不用重发。',await_start:'等待设备领取。签收不等于完成，不用重发。',
  await_clearance:'设备已领取，启动还没有确认。等它在启动前再核对一次授权，不用重发。',
  start_unrecorded:'设备已领取，但记录里没有它是否启动。等待回信，不用重发。到期仍无回信，先核对执行记录。',
  await_reply:'等待回信。获准启动不代表已经执行。实际启动时间随结果上报，设备记录的时间可能晚于动作。等待到期不代表执行失败，不用重发。',await_previous:'等待上一步完成。',
  review_failure:'先看接收端执行记录里的失败原因，再决定是否新开委托。',see_previous:'上一步没有有效结果，请看上一步。',
  read_reason:'请看回信里的原因。',read_refusal:'请看拒绝说明里的原因。这条委托没有得到结果，不用原样重发。',not_run:'没有设备获准开始。如仍需要，由本人新开委托。',
  not_used:'该支已获准但未执行。如仍需要，由本人新开委托。',
  check_device:'请按子任务编号核对接收端执行记录，未查明前不要重派。'}
// Same words as CAUTION in studio/cli.py.
const caution='结果被拒也不能证明没有执行，未查明前不要重派。'
const halting='若有未完成的委托，网关已停止放行，这不代表设备已经停下。执行情况请看详情。'+caution
const actorState={active:'正常',paused:'暂停',revoked:'已撤销'}
const errors={
  room_changed:'成员或会话已变更。请核对成员和角色，再重新发送。',bad_members:'请选择合适的成员。私聊只能选一位。',
  inactive:'有成员已暂停或撤销。请先检查成员。',not_allowed:'该身份没有访问权限。',capability:'该成员没有这项能力。请换一位成员，或换一个角色。',
  archived:'会话已归档，恢复后才能发送。',bad_post:'正文或点名名单不合适，请检查后重试。',
  publish_denied:'请检查主动留言权限。旁听成员只能收消息。',private_reference:'部分成员看不到这条引用。请取消引用，单独整理可分享的信息。',fixed_dm:'私聊成员固定，请另建群聊。',
  room_unavailable:'会话不可用，请重新选择。',name_in_use:'这个名字已经有人用了。',actor_changed:'Bot 状态已经变化，请重新打开设置。',
  incomplete_receipt:'网关作了答，但回执缺少必需的内容，不能算已保存。请勿重复发送。',
  wake_denied:'没有给这位成员委托权限。请核对本次点名。',already_final:'任务已有最终状态，请查看原消息。',
  need_reviewers:'请依次点名一位查证员、两位复核员和一位汇总员。',need_editor:'请先点名至少两位成员，最后再选择一位汇总员。',window_full:'试用窗口已满，请结束后重开。',
  room_limit:'本次会话数已达上限。',key_conflict:'没有发出。这个编号只代表首次保存的那份内容。要按新内容发，请重新填写并发送。',
  closed_unverified:'本机已有网关的回执，已结案。这次无法核实最新状态。请勿重发。',
  draft_only:'这个编号只有一份命令行草稿，没有发出。请在终端用原命令提交，或重新填写并发送。',was_refused:'没有发出。网关拒绝过这个编号，不能再提交，只能查询。仍要发送时，请重新填写并发送。',
  unproven:'没有发出。本机的原记录不完整或前后对不上，只能查询。仍要发送时，请重新填写并发送。',no_record:'没有发出。本机没有这个编号的原记录，只能查询。请刷新后重新填写并发送。',
  no_local_record:'本机没有这个编号的操作，没有发出。请核对编号。',bad_room:'会话编号不完整，请重新选择会话。',
  need_key:'编号不完整，请刷新后再试。',closing:'窗口即将到期，没有保存。请新开窗口后再发。',target_changed:'目标已变化，没有发出。请重新选择会话并核对后发送。',busy:'有较多任务正在执行，这次没有收下。请等一部分完成，再在横幅里核对并再交一次。',
  forbidden:'本机入口已失效，请从终端重新打开工作台。',network:'连接暂时中断。提交结果待核对，请勿直接重复发送。',
  wake_not_allowed:'旁听成员不能接收委托。请先换成其他角色。',fixed_dm:'私聊的成员固定，群聊最多八位。请另建会话。',bad_pin:'这条消息不能置顶。请核对后再试，进行中的委托要等结束。',
  invalid_request:'请求无法处理，请检查输入。',expired:'本次试用已经到期。',closed:'本次试用已经结束。',
  page_stale:'页面显示的内容已过期，没有发出。请核对刷新后的内容再决定。',not_shown:'没有发出。请刷新页面，核对显示的原对象和内容后再决定。',
  maybe_sent:'没有重发。这条可能已经交出过，网关这次查无也不能排除。请只按原号查询，勿重发。',still_sending:'这个编号正在提交，没有再次发出。请稍后只查回执。',target_unverified:'核对不了原对象，没有发出。请稍后刷新，或只查回执。',
  stop_incomplete:'部分设备尚未确认停用，请用终端执行 ./trail stop 重试。'}
const samples=[
  ['按得分选择下一项复验','请查三项虚构实验。哪项得分最高？请核对排名，并给出下一步建议。'],
  ['换个角度，按耗时比较','只看耗时，哪项实验最快？请检查它和次优实验的差距。'],
  ['讨论一次复验的取舍','虚构检索项目中，新方案得分更高却更慢。只够再做一次对照实验，怎样决定是否保留？']]
// A claim is not a start. The gateway says which one is on record.
const execution=j=>!j.claimed?'':' · '+short(j.claimed)+' 领取'+({none:j.state==='running'?' · 启动未确认':' · 未启动',unused:' · 获准启动，设备没有执行',began:j.began?' · 动作已发生，设备记录于 '+short(j.began)+'（设备时间，动作不晚于此刻）'+(j.refused?' · '+short(j.refused)+' 结果被拒':''):'',
  cleared:j.cleared?' · '+short(j.cleared)+' 获准启动，实际启动未上报':''}[j.start]??' · 启动未记录')
// Same words and same rule as STOPS and halt() in studio/owner.py. The gateway stopping new work is not a stopped device.
const stops={idle:'没有执行，网关从未准许',unused:'没有执行，设备确认许可没有用上',acted:'动作已发生，结果未采用；没有证据证明已全部停止',
  waiting:'网关已停止放行，设备未确认，可能还有一次在途动作',lapsed:'网关已停止放行，设备未确认，结果未知',
  unsure:'网关已停止放行，设备不能确定是否执行',begun:'网关已停止放行，动作已发生，不能确定是否已停止',
  review:'网关已停止放行，不能确定复核进程是否已退出',review_unused:'网关已停止放行，没有执行，不能确定复核进程是否已退出',
  review_acted:'网关已停止放行，动作已发生，不能确定复核进程是否已退出',unclear:'网关已停止放行，记录不足，不能确定是否已停止'}
const delegated=m=>m?.data&&typeof m.data==='object'&&!Array.isArray(m.data)?m.data.mode==='delegate':null
const notRun=['idle','unused']
function door(j){
  const d=j.door,number=v=>Number.isSafeInteger(v)&&v>=0
  return d&&typeof d==='object'&&['reads','requests','other','at','saved'].every(k=>number(d[k]))&&Array.isArray(d.open)&&d.open.every(number)&&
    (d.doubt===null||number(d.doubt))&&['live','saved','none'].includes(d.basis)?d:null
}
function halt(j,review){
  if(!['cancelled','expired','unknown'].includes(j.state)) return null
  if(j.claimed===undefined||j.start===undefined) return 'unclear'
  if(j.claimed===null&&j.start===null||j.start==='none') return 'idle'
  if(!['unused','began','cleared'].includes(j.start)) return 'unclear'
  if(review===null&&j.role==='review') return j.start==='began'?'begun':'unclear'
  if(review) return {unused:'review_unused',began:'review_acted'}[j.start]??'review'
  if(j.start==='unused') return 'unused'
  if(j.start==='began') return j.refused?'acted':'begun'
  if(j.refused||j.state==='unknown'&&j.reason!=='timeout') return 'unsure'
  return j.state==='unknown'?'lapsed':'waiting'
}
// The device's word is shown apart from how the work ended. A zero in it is a count, never "没有执行".
function word(j,review){
  if(!['cancelled','expired','unknown'].includes(j.state)||!j.claimed||!['unused','began','cleared'].includes(j.start)) return null
  return review||review===null&&j.role==='review'?null:door(j)
}
function fact(j,review){
  const kind=halt(j,review)
  if(!kind||notRun.includes(kind)||!word(j,review)) return kind&&stops[kind]
  const acted=['acted','begun'].includes(kind)?'动作已发生，结果未采用':''
  if(j.state==='unknown') return '已到期，结果未知'+(acted?'。'+acted:'')
  return acted||(kind==='unsure'?'网关已停止放行，没有可采用的结果':'网关已停止放行')
}
function evidenceOf(j,review){
  const d=word(j,review)
  if(!d) return null
  const parts=[`读取 ${d.reads} 次`,`模型请求 ${d.requests} 次`,...(d.other?[`其他动作 ${d.other} 次`]:[])]
  return ['已确认停止'+(j.state==='unknown'?'，在到期之后才交回，不能说明到期后没有动作':''),
    '设备报告：'+(d.basis==='none'?'此前做过什么没有记录':d.reads+d.requests+d.other?'停止前'+parts.join('，'):'停止前没有读取，也没有模型请求'),
    ...(d.open.length?[`第 ${d.open.join('、')} 步的模型请求没有答复记录，可能仍在途或已受理，收不回`]:[]),
    ...(d.doubt!==null?[`第 ${d.doubt} 步是否真的执行不能确定，已计入`]:[])].join('。')
}
const ending=(j,review)=>{
  const how=fact(j,review),said=evidenceOf(j,review)
  return [...(how?['停止情况 '+how]:[]),...(said?['停止证据 '+said]:[])]
}
const reviewed=j=>delegated(findMsg(j.root))
const unsettled=(j,review)=>j.state==='cancelled'&&!notRun.includes(halt(j,review))&&!word(j,review)
const short=t=>new Date(t).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
const byId=id=>data?.people.find(p=>p.id===id)
// The gateway judges whether a reply is an answer, as it does for receipts.
// A refusal is final, but it is neither an answer nor a conclusion.
const refused=j=>j.progress?.last==='refused'
// Pages of one refresh are read one after another, so a request can be newer than the answers beside it.
// Count an answer only when it is here. Its own change event brings it with the next refresh.
const syncing=j=>!!j.reply&&!findMsg(j.reply)
const outcome=j=>syncing(j)?'同步中':refused(j)?'已拒绝':j.state==='done'&&j.progress?.answered===false?'已答复，没有结论':
  j.state==='running'?({none:'已领取，启动未确认',unused:'已领取，启动未确认',cleared:'已获准启动'}[j.start]??'已领取，启动未记录'):phase[j.state]
function tally(jobs){
  const left=jobs.filter(j=>unsettled(j,reviewed(j))).length
  const names=jobs.map(outcome),others=[...new Set(names)].filter(n=>n!==phase.done)
  return [names.filter(n=>n===phase.done).length+' / '+jobs.length+' '+phase.done,
    ...others.map(n=>names.filter(x=>x===n).length+' '+n),
    ...(left?[left+' 项未确认停止']:[])].join(' · ')
}
// The same branches that carry the check_device warning.
const doubtful=j=>j.progress?!syncing(j)&&j.progress.next==='check_device':
  j.state==='unknown'||j.state==='cancelled'&&!!(j.claimed||j.started)&&!['none','unused'].includes(j.start)
function progress(j){
  const p=j.progress
  // A window opened before this version sends no progress. Keep the warning either way.
  if(!p) return doubtful(j)?nextStep.check_device:''
  return `最后证据 ${esc(new Date(p.at).toLocaleString('zh-CN'))} ${proof[p.last]}${p.confirmed?'':'，之后未确认'}`+
    (syncing(j)?'<br>回信已存网关，正在取回。':p.next?`<br>下一步 ${nextStep[p.next]}`:'')
}
const name=id=>id==='me'?'我':byId(id)?.name||id
const badge=id=>`<span aria-hidden="true" class="badge ${esc(id)}">${esc(Array.from(name(id))[0])}</span>`
const bindTo=r=>({room:r.id,rev:r.rev})
const visibleMembers=r=>Object.keys(r.members)
const allowed=r=>visibleMembers(r).filter(x=>r.members[x].wake&&byId(x)?.status==='active')
const findMsg=id=>data?.messages.find(m=>m.id===id)
const describe=err=>errors[err.message]||'连接未确认。请刷新记录或核对当前窗口。'
let data,room,active=null,serial=0,draft,dialogSubmit,busy=false,hub='connecting',ended=false,reloading=false,deferred=false
// paging: older records are being read. viewing: the message whose detail is open, shown: its last markup.
let paging=false,viewing=null,shown
const drafts=new Map()
// Keep an ambiguous write visible even when Mac received the receipt but the browser lost it.
const unconfirmed=new Map()
// Numbers that the gateway clearly did not have and that must not go out again. They stay listed, but hold nothing up.
const absent=new Set()
let banner
function pending(){
  return [...new Map([...(data?.uncertain||[]),...unconfirmed.values()].map(x=>[x.key,x])).values()]
}
let timer,refreshTimer
function toast(text){
  $('toast').textContent=text
  $('toast').hidden=false
  clearTimeout(timer)
  timer=setTimeout(()=>$('toast').hidden=true,Math.max(4200,text.length*130))
}
async function api(body){
  let r
  try {
    r=await fetch('/action',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
      body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(body.op==='stop'?85000:body.op==='minutes'?60000:28000)})
  } catch { throw new Error('network') }
  if([401,403,410].includes(r.status)) {
    finish(r.status===410?'closed':'forbidden')
    throw new Error('closed')
  }
  let response
  try {response=await r.json()}catch{throw new Error('network')}
  if(!r.ok){
    if(r.status===410 || ['closed','expired','forbidden','revoked'].includes(response.error)) finish(response.error)
    throw Object.assign(new Error(response.error),{status:r.status})
  }
  return response
}
function finish(reason='closed'){
  if(ended) return
  ended=true
  serial++
  token=data=room=active=draft=dialogSubmit=viewing=shown=null
  clearTimeout(timer)
  clearTimeout(refreshTimer)
  for(const id of ['fields','dialog-title','messages','detail','rooms','banner','toast','heading']){
    $(id).innerHTML=''
    $(id).textContent=''
  }
  $('body').value=''
  sessionStorage.removeItem('desk')
  drafts.clear()
  unconfirmed.clear()
  absent.clear()
  if($('dialog').open) $('dialog').close()
  $('shell').innerHTML=`<main class="ended"><img src="/mark.svg" width="40" height="40" alt=""><h1>${esc(errors[reason]||errors.closed)}</h1><p>再次打开 SwarmTrail 可以开始新的试用。</p></main>`
}
function connection(){
  if(ended) return
  $('indicator').dataset.state=hub
  $('mode').textContent=hub==='ready'?(data?.local?'本机试用':'Cloudflare 已连接'):hub==='offline'?'断线重连中':'正在连接'
  // Only on this machine is a fact of its own. Anything not marked so may have been sent.
  const list=pending(),saved=list.filter(x=>x.state==='saved').length,refusedOnce=list.filter(x=>x.state==='busy').length,unclear=list.length-saved-refusedOnce
  // What was found missing and can never go out again steps back behind the rest.
  const first=list.find(x=>!absent.has(x.key))||list[0]
  $('banner').hidden=hub!=='offline'&&!list.length
  const html=list.length?`<p>${[unclear&&`${unclear} 条操作已发出，结果不明`,saved&&`${saved} 条只存在本机，没有发出`,
    refusedOnce&&`${refusedOnce} 条因任务太多被网关拒绝过一次，没有入库`].filter(Boolean).join('；')}。${first===list[0]?'最早一条':'下面这条'}${{saved:'没有发出',busy:'没有入库，还可以再交一次'}[first.state]||'结果不明'}</p>
    ${original(first)}`:'<p>实时连接已中断，恢复后自动更新。<button data-do="refresh">重新取回记录</button></p>'
  // Hub events come often. An unfolded text and the focus stay unless the words themselves changed.
  if(html===banner) return
  $('banner').innerHTML=banner=html
}
// The machine describes the exact operation it would send. Whatever it could not check has no digest, and then no retry.
function original(x){
  const s=x.shown,row=([k,v])=>`<dt>${esc(k)}</dt><dd>${folded(v)}</dd>`
  const can=!!s?.digest
  return `<dl>${s?s.lines.map(row).join(''):''}</dl>
    <p>${can?'点击后先查询；只有网关明确查无、依据齐全、内容和会话及权限都没变时，才按原号提交一次。':
      (s?.why==='maybe_sent'?'这条可能已经交出过，不能按原号再交，请勿重发。':s?.why==='target_changed'?'原来的会话、成员或权限已经变化，不能按原号提交。':
        s?.why==='unproven'?'本机的原记录不完整或前后对不上，不能按原号提交。':s?.why==='was_refused'?'网关拒绝过这条，不能按原号提交。':'取不到或核对不了原对象，不能按原号提交。')+'这里只能查询。'}</p>
    <button data-do="receipt" data-id="${esc(x.key)}">只查回执</button>
    ${can?`<button data-do="retry" data-id="${esc(x.key)}" data-shown="${esc(s.digest)}">按原号重试</button>`:''}`
}
const folded=v=>{
  const all=Array.from(String(v))
  return all.length>120||String(v).split('\n').length>4?`<details><summary>${esc(all.slice(0,60).join('').replaceAll('\n',' '))}… 展开全文（${all.length} 字）</summary><div class="plain">${esc(v)}</div></details>`:
    `<span class="plain">${esc(v)}</span>`
}
function drawRooms(){
  const query=$('filter').value.trim().toLowerCase()
  const list=data.rooms.filter(r=>[r.title,...visibleMembers(r).map(name)].join(' ').toLowerCase().includes(query))
  $('rooms').innerHTML=[['我的会话',false],['已归档',true]].map(([title,flag])=>{
    const rows=list.filter(r=>r.archived===flag)
    if(!rows.length) return ''
    return `<section><h3>${title}<span>${rows.length}</span></h3>`+rows.map(r=>{
      const pending=data.pending.filter(j=>j.room===r.id).length
      return `<button class="room" data-do="select" data-id="${r.id}" aria-current="${r.id===active}">
      ${svg(r.archived?'archive':r.kind==='dm'?'dm':'team')}<span><strong>${esc(r.title)}</strong>
      <span class="meta">${esc(visibleMembers(r).map(name).join(' · ')||'待添加成员')}</span></span>
      ${pending?`<b class="count" title="进行中的步骤">${pending}</b>`:''}</button>`
    }).join('')+'</section>'
  }).join('')||'<p class="hint inset">没有匹配的会话</p>'
  $('live').textContent=data.people.filter(p=>p.online).length+' / '+data.people.length+' 在线'
}
function evidence(m){
  const d=m.data
  if(!d || !Array.isArray(d.records) || !['facts','checked','summary'].includes(d.type)) return ''
  return `<details data-msg="${m.id}"><summary>核对 ${d.records.length} 条记录 · ${esc(d.source)}</summary>
    <table><thead><tr><th>实验</th><th>得分</th><th>耗时 (ms)</th><th>损失</th></tr></thead><tbody>`+
    d.records.filter(x=>x&&typeof x==='object').map(x=>`<tr class="${x.id===d.winner?'best':''}"><td>${esc(x.id)}</td>
    <td>${esc(x.score)}</td><td>${esc(x.ms)}</td><td>${esc(x.loss)}</td></tr>`).join('')+
    '</tbody></table>虚构数据。高亮代表当次标准下的首选。</details>'
}
// A window that only carries letters shows nothing of the rest. The gateway refuses it there in any case.
const letters=()=>data?.letters===true
const missed=id=>data.stopped.filter(d=>d.msg===id)
// The gateway judges each message against its original recipients. Never infer that here.
const receiptOf=m=>m.receipt||{state:'unknown',acked:data.delivery.filter(d=>d.msg===m.id&&d.acked).length,total:null,reasons:[]}
const signed=r=>letters()?(r.total>1?r.acked+'/'+r.total+' 已送达':''):r.total?r.acked+'/'+r.total+' 已签收':r.acked?r.acked+' 人已签收':''
const noteStatus=r=>[receiptPhase[r.state],...r.reasons.filter(x=>x!==r.state).map(x=>noteReason[x]||x)].join(' · ')
function message(m){
  const jobs=data.jobs.filter(j=>j.root===m.id)
  const pending=jobs.some(j=>['queued','running','waiting'].includes(j.state))
  const receipt=receiptOf(m)
  const answered=letters()&&data.messages.some(x=>x.parent===m.id&&x.who!==m.who)
  const status=jobs.length?tally(jobs):
    m.kind==='note'?(letters()?'留言':m.who==='me'?'只留言':'主动留言')+' · '+noteStatus(receipt)+(answered?' · 已回复':''):''
  const ref=m.parent&&findMsg(m.parent)
  const adoptable=m.kind==='answer'&&!['missing','refused','conflict'].includes(m.data?.type)
  const pinned=room.pinned===m.id
  const flags={missing:'缺少依据',refused:'已拒绝',conflict:'有冲突',advice:'建议',checked:'已重算',summary:'结论'}
  return `<article class="message" id="msg-${m.id}">${badge(m.who)}
  <div class="text"><div class="by"><span class="name">${esc(name(m.who))}</span>
  <span class="meta">${esc(role[m.role])}${flags[m.data?.type]?' · '+esc(flags[m.data.type]):''}</span>
  <time title="${esc(new Date(m.created).toLocaleString('zh-CN'))}">${short(m.created)}</time></div>
  ${ref?`<button class="navref" data-do="jump" data-id="${ref.id}">回复 ${esc(name(ref.who))} · ${esc(ref.body.slice(0,54))}</button>`:''}
  <p class="prose">${esc(m.body)}</p>${evidence(m)}
  <div class="controls">
    ${!room.archived?`<button data-do="quote" data-id="${m.id}">${svg('reply')}${letters()?'回复':'追问'}</button>`:''}
    ${adoptable&&!room.archived?`<button class="${pinned?'selected':''}" data-do="pin" data-id="${m.id}">${svg('pin')}${pinned?'取消采纳':'采纳'}</button>`:''}
    ${pending?`<button class="cancel" data-do="cancel" data-id="${m.id}">取消委托</button>`:''}
    ${m.who==='me'&&m.kind==='note'&&m.state==='queued'?`<button class="cancel" data-do="cancel" data-id="${m.id}">取消留言</button>`:''}
    <button data-do="trace" data-id="${m.id}">详情</button>
    <span class="meta">${esc([status,signed(receipt)].filter(Boolean).join(' · '))}</span>
  </div></div></article>`
}
function drawMessages(fresh){
  const stream=$('stream')
  const bottom=fresh||stream.scrollHeight-stream.clientHeight-stream.scrollTop<90
  const opened=Array.from(document.querySelectorAll('#messages details[open]')).map(e=>e.dataset.msg)
  // Records can come in above or drop off the top. Hold on to the first message in view.
  const held=bottom?null:[...document.querySelectorAll('#messages .message')]
    .find(e=>e.getBoundingClientRect().bottom>stream.getBoundingClientRect().top)
  const place=held?.getBoundingClientRect().top
  const content=data.messages.length?data.messages.map(message).join(''):welcome()
  $('messages').innerHTML=(data.next?'<button class="link" data-do="older">查看更早记录</button>':'')+content
  for(const d of document.querySelectorAll('#messages details')) if(opened.includes(d.dataset.msg)) d.open=true
  const now=held&&$(held.id)
  if(bottom) stream.scrollTop=stream.scrollHeight
  else if(now) stream.scrollTop+=now.getBoundingClientRect().top-place
}
function welcome(){
  if(room.archived) return '<div class="empty"><h2>会话已归档</h2><p>恢复会话后可以继续讨论。</p></div>'
  if(letters()) return '<div class="empty"><h2>从一条留言开始</h2><p>对方不在线时先存着，上线后送达。想请对方做什么，直接写在留言里。</p></div>'
  const members=allowed(room)
  const research=members.some(id=>room.members[id].role==='research')
  const editor=members.some(id=>room.members[id].role==='editor')
  const line=research&&editor&&members.some(id=>room.members[id].role==='review')?'先查记录，再复核，最后给你一条有出处的建议。':
    members.length?'选择收件人和协作方式。成员离线时，网关会暂存有效委托。':'本会话只收留言。可在成员设置中开放委托。'
  const picks=research?[0,1]:members.some(id=>room.members[id].role==='advice')?[2]:[]
  return `<div class="empty"><h2>${research?'这次想验证什么？':'从一条消息开始'}</h2>
    <p>${line}</p>${picks.map(i=>`<button class="sample" data-do="example" data-id="${i}">${samples[i][0]}${svg('arrow')}</button>`).join('')}</div>`
}
function person(id,caption,action='member'){
  const p=byId(id)
  if(!p) return ''
  const state=p.status==='active'?(p.online?'在线':'离线'):actorState[p.status]
  return `<button type="button" class="person" data-do="${action}" data-id="${id}">
    ${badge(id)}<span><strong>${esc(p.name)}</strong><span class="meta">${esc(caption)}</span></span>
    <span class="dot ${p.online?'live':''}" title="${state}" aria-label="${state}"></span>${svg('right')}</button>`
}
function detail(){
  const latest=data.messages.filter(m=>m.kind==='request').at(-1)
  const steps=data.jobs.filter(j=>j.root===latest?.id)
  const list=visibleMembers(room)
  const activeJobs=data.pending.filter(j=>j.room===active).length
  $('detail').innerHTML=`<section><div class="row"><h3>成员与角色</h3>
    ${room.kind==='group'&&!room.archived?'<button class="link" data-do="add">添加成员</button>':''}</div>
    <div class="people">${list.map(id=>person(id,role[room.members[id].role]+' · '+(data.local?'本机':byId(id).device)+
      (room.members[id].publish?' · 可主动留言':'')+(room.members[id].delegate?' · 可委托复核':'')+(room.members[id].wake||letters()?'':' · 不唤醒'))).join('')}</div>
    <p class="hint">${room.kind==='dm'?'私聊内容只对你和这位成员可见。':'全体成员能看到入群后的消息。'+(letters()?'':'只有被点名的成员会执行委托。')}</p></section>`+
   (latest?`<section><div class="row"><h3>最近的委托</h3><button class="link" data-do="jump" data-id="${latest.id}">定位</button></div>
    <p class="hint">${esc(latest.body.slice(0,95))}</p>
    <ol class="track">${steps.map(j=>`<li class="${j.state}"><i>${outcome(j)===phase.done?svg('check'):''}</i><div class="row">
      ${j.reply&&!syncing(j)?`<button class="jump" data-do="jump" data-id="${j.reply}">${esc(name(j.bot))} · ${role[j.role]}</button>`:
        `<strong>${esc(name(j.bot))} · ${role[j.role]}</strong>`}
      <span>${outcome(j)}</span></div>
      ${ending(j,reviewed(j)).map(x=>`<div class="meta">${x}</div>`).join('')}<div class="meta">${(j.state==='queued'&&!byId(j.bot)?.online?'设备离线。':'')+progress(j)}</div></li>`).join('')}</ol>
    ${activeJobs?`<p class="hint">还有 ${activeJobs} 步未结束。</p>`:''}</section>`:
    letters()?'':'<section><h3>如何点名</h3><p class="hint">选好协作方式，按希望的顺序点击成员。再次点击可移除。选择只留言，消息就不会唤醒模型。</p></section>')+
   (data.messages.length?' <section><button class="link" data-do="minutes">保存会话纪要</button><p class="hint">仅下载这件事的结论、依据和全部对话。</p></section>':'')+
   `<section class="mobile-options"><button class="flat" data-do="rename">修改名称</button>
     <button class="flat" data-do="bots">管理 Bot</button></section>`
}
function canAudit(ids) {
  return ids.length===4&&['research','review','review','editor'].every((role,i)=>room.members[ids[i]]?.role===role)
}
function composer(){
  const targets=allowed(room)
  const note=draft.mode==='note'
  $('strategy').hidden=letters()
  $('bottom').hidden=room.archived
  $('strategy').disabled=busy
  $('strategy').value=draft.mode
  $('body').placeholder=letters()?'写下留言…':note?'写下留言，@名字也不会启动 AI…':'写下要交给已点名成员的问题…'
  $('choice').innerHTML=note?'':targets.map(id=>{
    const i=draft.plan.indexOf(id)
    return `<button type="button" data-do="choose" data-id="${id}" aria-pressed="${i!==-1}">${i!==-1?`<b>${i+1}</b>`:''}${esc(name(id))} · ${role[room.members[id].role]}</button>`
  }).join('')
  const badAudit=draft.mode==='audit'&&!canAudit(draft.plan)
  const invalid=badAudit||draft.mode==='panel'&&(draft.plan.length<3||room.members[draft.plan.at(-1)]?.role!=='editor')
  const stale=draft.rev!==room.rev
  const blocked=pending().some(x=>x.op==='post'&&x.room===active&&x.state!=='busy'&&!absent.has(x.key))
  $('quote').hidden=!draft.reply
  $('quote').innerHTML=draft.reply?`<span>引用 ${esc(draft.reply.body.slice(0,78))}</span><button type="button" class="icon" data-do="unquote" aria-label="取消引用">${svg('x')}</button>`:''
  $('explain').textContent=blocked?'请先按原编号核对上一条消息。':stale?'成员或设置已变更，请先核对。':
    letters()?'发给本会话的全部成员。':note?'只投递消息，不唤醒模型。':!targets.length?'请先在成员设置中开放委托。':
    badAudit?errors.need_reviewers:invalid?'至少两位成员，最后再选一位汇总员。':
    draft.mode==='audit'?name(draft.plan[0])+' → '+draft.plan.slice(1,3).map(name).join('、')+' 同时复核 → '+name(draft.plan[3]):
    !draft.plan.length?'请点名成员。':draft.mode==='parallel'?'分别接收问题，独立作答。':
    draft.plan.map(name).join(' → ')+' · 10 分钟内有效'
  $('send').innerHTML=stale?'核对名单':svg('send')+(note?'发留言':'发起委托')
  $('send').disabled=busy||blocked||(!stale&&(!draft.body.trim()||(!note&&(!draft.plan.length||invalid))))
  if(draft.reply && document.activeElement===$('body')) $('stream').scrollTop=$('stream').scrollHeight
}
function render(fresh=false){
  if(ended) return
  const focused=document.activeElement,box=focused?.closest?.('#rooms,#messages,#detail')
  connection()
  drawRooms()
  if(!room){
    $('heading').textContent='我的会话'
    $('archive').hidden=$('rename').hidden=true
    $('messages').innerHTML='<div class="empty"><h2>先开一件事</h2><button class="primary" data-do="new">新建会话</button></div>'
    $('bottom').hidden=true
    return
  }
  $('archive').hidden=$('rename').hidden=false
  $('heading').textContent=room.title
  $('sub').textContent=(room.archived?'已归档 · ':'')+(room.kind==='dm'?'私聊':'群聊')+' · '+visibleMembers(room).length+(letters()?' 位成员':' 位 AI')
  $('archive').textContent=room.archived?'恢复':'归档'
  $('pin').hidden=!data.highlight
  if(data.highlight) $('pin').innerHTML=svg('pin')+`<span>已采纳 · ${esc(data.highlight.body)}</span><button class="link" data-do="trace" data-id="${data.highlight.id}">查看</button>`
  if(!drafts.has(active)) drafts.set(active,{body:'',mode:'note',plan:[],rev:room.rev,reply:null})
  draft=drafts.get(active)
  if(!draft.body&&!draft.reply&&draft.rev!==room.rev){
    draft.plan=draft.plan.filter(k=>allowed(room).includes(k))
    draft.rev=room.rev
  }
  if(fresh) $('body').value=draft.body
  $('ttl').textContent='仅限虚构资料 · '+short(data.until)+' 到期'+(data.window_check?' · 窗口比对码 '+data.window_check:'')
  detail()
  drawMessages(fresh)
  const place=$('stream').scrollTop
  composer()
  if(!fresh) $('stream').scrollTop=place
  if(box&&!focused.isConnected){
    const {do:act,id}=focused.dataset
    box.querySelector(act?`[data-do="${act}"]`+(id?`[data-id="${id}"]`:''):`[data-msg="${focused.parentElement?.dataset.msg}"]>summary`)?.focus({preventScroll:true})
  }
  follow()
}
async function refresh(id=active,older=false){
  if(ended) return
  const n=++serial
  const state=await api({op:'view',room:id,before:older?data.next:null})
  if(n!==serial){deferred=true;return}
  if(ended) return
  state.stopped??=[]
  const fresh=state.room!==active
  const stream=$('stream')
  const offset=stream.scrollHeight-stream.scrollTop
  if(older){
    for(const k of ['messages','delivery','stopped','jobs']) state[k]=state[k].concat(data[k])
  } else if(!fresh && (data?.messages.length>60||$('dialog').open&&findMsg(viewing))) {
    // Reread the older pages on screen. A late reply also changes the request it belongs to.
    // New records must not push the message of an open detail off the only page either.
    const oldest=(data.messages.length>60?data.messages[0]:findMsg(viewing)).seq
    while(state.next && state.messages[0].seq>oldest){
      const page=await api({op:'view',room:state.room,before:state.next})
      if(n!==serial){deferred=true;return}
      if(ended) return
      page.stopped??=[]
      for(const k of ['messages','delivery','stopped','jobs']) state[k]=page[k].concat(state[k])
      state.next=page.next
    }
  }
  active=state.room
  data=state
  if(letters()) {
    for(const p of data.people) p.caps=p.caps.filter(c=>c==='advice'||c==='listen')
    Object.assign(role,{advice:'收发',listen:'只收'})
    Object.assign(receiptPhase,{waiting:'等待送达',all:'已送达',partial:'部分送达'})
  }
  // The machine that sent it knows best whether it ever left.
  for(const x of data.uncertain||[]) unconfirmed.delete(x.key)
  room=state.rooms.find(r=>r.id===active)
  render(fresh)
  if(older) stream.scrollTop=stream.scrollHeight-offset
}
async function schedule(){
  if(ended) return
  if(busy||reloading||paging){deferred=true;return}
  reloading=true
  try{ await refresh() } catch(e){ if(!ended) toast(describe(e)) }
  finally{
    reloading=false
    if(deferred&&!busy&&!paging){deferred=false; void schedule()}
  }
}
async function watch(){
  let pause=1000
  while(!ended){
    try{
      const res=await fetch('/changes',{headers:{Authorization:'Bearer '+token},cache:'no-store'})
      if(ended) return
      if([401,403,410].includes(res.status)) return finish('forbidden')
      if(!res.ok) throw new Error('network')
      const stream=res.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer='',seq=-1
      for(;;){
        const {value,done}=await stream.read()
        if(done||ended) break
        buffer+=value
        const items=buffer.split('\n');buffer=items.pop()
        for(const line of items){
          const msg=JSON.parse(line)
          if(msg.revision===seq) continue
          seq=msg.revision
          hub=msg.state
          if(hub==='closed') return finish()
          connection()
          if(hub==='ready'){
            pause=1000
            if(!refreshTimer) refreshTimer=setTimeout(()=>{refreshTimer=null;void schedule()},160)
          }
        }
      }
    }catch{}
    if(!ended) {
      hub='offline';connection()
      await new Promise(resolve=>setTimeout(resolve,pause))
      pause=Math.min(20000,pause*2)
    }
  }
}
function dismiss(){
  $('shell').classList.remove('nav','side')
  $('scrim').hidden=true
}
function dialog(title,fields,action,callback,danger=false){
  dismiss()
  viewing=null
  $('dialog-title').textContent=title
  $('fields').innerHTML=fields
  $('apply').hidden=!action
  $('apply').textContent=action||''
  $('apply').classList.toggle('danger',danger)
  $('error').hidden=true
  dialogSubmit=callback
  if(!$('dialog').open) $('dialog').showModal()
  $('fields').querySelector('input:not([type=checkbox])')?.focus()
}
function input(title,val='',id='item',limit=48){
  return `<label>${esc(title)}<input id="${id}" value="${esc(val)}" required maxlength="${limit}" autocomplete="off"></label>`
}
function roleSelect(p,id,selected){
  return `<select id="${id}" aria-label="${esc(p.name)} 的角色">`+p.caps.map(v=>`<option value="${v}" ${selected===v?'selected':''}>${role[v]}</option>`).join('')+'</select>'
}
const wakeBox=checked=>`<label ${letters()?'hidden':''}><input id="wake" type="checkbox" ${checked?'checked':''}>允许被点名执行委托</label>`
function createRoom(){
  const people=data.people.filter(p=>p.status==='active')
  const choices=people.map((p,i)=>`<div class="row form-person"><label><input type="checkbox" name="who" value="${p.id}" ${i<3?'checked':''}>${esc(p.name)}</label>
    ${roleSelect(p,'cap-'+p.id,p.caps[0])}</div>`).join('')
  dialog('新建会话',input('要一起解决什么？')+`<label>会话类型<select id="kind"><option value="group">群聊</option>
    <option value="dm">私聊 · 固定一位成员</option></select></label>
    <p class="hint">成员能看到本会话的消息。${letters()?'':'旁听只收留言，其余角色可以被点名。'}</p>
    <div class="presets" ${letters()?'hidden':''}><button type="button" class="link" data-do="preset" data-id="check">查证与复核</button>
    <button type="button" class="link" data-do="preset" data-id="audit">查证后双人复核</button>
    <button type="button" class="link" data-do="preset" data-id="discuss">两人讨论后汇总</button></div>${choices}`,'创建会话',()=>{
    const members=Array.from(document.querySelectorAll('#fields input[name=who]:checked'),el=>{
      const cap=$('cap-'+el.value).value
      return {id:el.value,role:cap,wake:!letters()&&cap!=='listen'}
    })
    const title=$('item').value.trim()
    if(!title||!members.length||($('kind').value==='dm'&&members.length!==1)) throw new Error('bad_members')
    return {op:'new',title,kind:$('kind').value,members}
  })
}
function preset(id){
  const config=id==='audit'?{atlas:'research',iris:'review',pico:'review',quill:'editor'}:
    id==='check'?{atlas:'research',iris:'review',quill:'editor'}:{iris:'advice',pico:'advice',quill:'editor'}
  $('kind').value='group'
  for(const el of document.querySelectorAll('#fields input[name=who]')){
    el.checked=Object.hasOwn(config,el.value)
    if(el.checked) $('cap-'+el.value).value=config[el.value]
  }
}
function member(id){
  if(room.archived) return toast('归档会话已锁定。')
  const bot=byId(id)
  const current=room.members[id]
  const fixed=bindTo(room)
  const warning=!letters()&&data.pending.some(j=>j.room===room.id)?'<p class="hint warn">变更名单或权限会取消本会话未完成的委托。</p>':''
  dialog((current?'设置 ':'添加 ')+bot.name,`<p class="hint">${esc(data.local?'本机试用':bot.device)} · @${id} · ${actorState[bot.status]}</p>
    <label>在本会话中的角色${roleSelect(bot,'cap',current?.role||bot.caps[0])}</label>
    ${wakeBox(current?.wake??false)}
    <label><input id="publish" type="checkbox" ${current?.publish?'checked':''}>允许主动发来留言</label>
    ${letters()?'':'<p class="hint">主动留言只进入本会话，不会唤醒其他成员。</p>'}
    <label ${letters()?'hidden':''}><input id="delegate" type="checkbox" ${current?.delegate?'checked':''}>允许点名对方做一次只读复核</label>
    <p class="hint" ${letters()?'hidden':''}>只在两人会话中有效。对方还要有复核角色和执行权，并在自己的设备上启用。</p>
    <p class="hint">${current?'只影响当前会话。':'新成员只能看到加入后的消息。默认只收留言。'}</p>${warning}`+
    (current&&room.kind==='group'?`<button class="destructive" type="button" data-do="remove" data-id="${id}">移出群聊</button>`:''),
    '保存',()=>({op:'member',...fixed,bot:id,role:$('cap').value,wake:$('wake').checked&&$('cap').value!=='listen',
      publish:$('publish').checked&&$('cap').value!=='listen',
      ...($('delegate').checked&&$('cap').value!=='listen'?{delegate:true}:{})}))
  $('delegate').disabled=$('publish').disabled=$('wake').disabled=$('cap').value==='listen'
}
function editBot(id){
  const p=byId(id)
  const disabled=p.status==='revoked'
  dialog('管理 '+p.name,input('显示名',p.name,'botName',24)+`<p class="hint">@${p.id} · ${esc(data.local?'本机模拟':p.device)} · ${p.caps.map(r=>role[r]).join(' / ')}</p>`+
    (disabled?'<p>该身份在本次试用中已撤销。</p>':`<label>本次试用中的状态<select id="actor-state">
      <option value="active">正常</option><option value="paused" ${p.status==='paused'?'selected':''}>暂停</option></select></label>
      <p class="hint">暂停会阻止该身份收发${letters()?'。':'，并关闭所在会话未完成的委托。恢复后需要重新发起已取消的委托。'}</p>
      <button class="destructive" type="button" data-do="disable" data-id="${id}">撤销本次身份</button>`),
    disabled?null:'保存',()=>({op:'actor',bot:id,previous:p.status,name:$('botName').value.trim(),status:$('actor-state').value}))
}
function inspect(id){
  const m=findMsg(id)||data.highlight
  if(!m||m.id!==id) return
  const deliveries=data.delivery.filter(x=>x.msg===id)
  const jobs=data.jobs.filter(j=>j.root===m.root && (!m.parent||m.kind==='request'||j.reply===m.id))
  return `<p class="prose">${esc(m.body)}</p>${evidence(m)}
    <dl><dt>消息编号</dt><dd>${m.id}</dd>${letters()?'':`<dt>原委托</dt><dd>${m.root}</dd>`}
    ${m.parent?`<dt>直接引用</dt><dd>${m.parent}</dd>`:''}
    <dt>网关已存</dt><dd>${esc(new Date(m.created).toLocaleString('zh-CN'))}</dd></dl>
    ${m.kind==='note'||m.receipt&&m.kind==='request'?`<p class="hint">${esc([noteStatus(receiptOf(m)),signed(receiptOf(m))].filter(Boolean).join(' · '))}</p>`:''}
    ${m.kind==='note'&&!jobs.length&&!letters()?'<p class="hint">仅留言 · 0 个任务</p>':''}
    ${deliveries.map(x=>`<p class="hint">${esc(name(x.bot))} · ${x.acked?short(x.acked)+(letters()?' 已送达':' 已签收'):letters()?'等待送达':'待签收'}</p>`).join('')}
    ${missed(id).map(x=>`<p class="hint">${esc(name(x.bot))} · 未送达 · ${esc(noteReason[x.reason]||x.reason)}</p>`).join('')}
    ${jobs.map(j=>`<p class="hint">${esc(name(j.bot))} · ${role[j.role]}${j.state==='running'&&execution(j)||' · '+outcome(j)+execution(j)}</p>
      ${ending(j,reviewed(j)).map(x=>`<p class="hint">${x}</p>`).join('')}<p class="hint">${progress(j)}</p>
      <dl><dt>子任务</dt><dd>${j.id}</dd>${j.reply?`<dt>${refused(j)?'拒绝说明':'回信'}</dt><dd>${j.reply}</dd>`:''}</dl>`).join('')}
    ${jobs.some(doubtful)?`<p class="hint">稍后按原委托再次查询，也可在终端执行 ./trail trace ${m.root}</p>`:''}
    ${m.history?.length?`<h3>时间线</h3><ol class="history">${m.history.map(x=>`<li class="hint">${esc(x)}</li>`).join('')}</ol>`:''}
    <p class="hint">${letters()?'已送达说明留言已存到对方电脑。':'签收说明消息已存到收件端。只有回复才会带回结果。'}</p>`
}
function trace(id){
  const html=inspect(id)
  if(!html) return
  dialog('消息详情',html)
  viewing=id
  shown=html
}
// An open detail reads the same records as the list. Other dialogs hold input and are never redrawn.
function follow(){
  if(!viewing||!$('dialog').open) return
  const html=inspect(viewing)
  if(!html){
    $('dialog').close()
    $('fields').innerHTML=''
    viewing=shown=null
    return
  }
  if(html===shown) return
  const box=$('dialog'),place=box.scrollTop,old=$('fields').querySelector('details')
  const open=old?.open,focused=!!old&&old.contains(document.activeElement)
  $('fields').innerHTML=shown=html
  const now=$('fields').querySelector('details')
  if(now&&open) now.open=true
  if(focused) now?.querySelector('summary').focus({preventScroll:true})
  box.scrollTop=place
}
$('dialog').onclose=()=>{
  if($('dialog').open) return
  // The button that opened the detail may have been redrawn meanwhile.
  const at=document.activeElement
  if(viewing&&(at===document.body||$('dialog').contains(at)))
    document.querySelector(`#messages [data-do="trace"][data-id="${viewing}"]`)?.focus({preventScroll:true})
  viewing=null
}
function suggest(index){
  const list=allowed(room)
  const order=index===2?['advice','editor']:['research','review','editor']
  const plan=order.flatMap(role=>list.filter(id=>room.members[id].role===role))
  draft.body=samples[index][1]
  draft.mode=canAudit(plan)?'audit':index===2&&plan.length>=3&&room.members[plan.at(-1)].role==='editor'?'panel':'sequence'
  draft.plan=plan
  $('body').value=draft.body
  $('body').focus()
  composer()
}
function jump(id){
  const el=$('msg-'+id)
  if(!el) return toast('请先加载更早的记录。')
  dismiss()
  el.scrollIntoView({block:'center'})
  el.classList.remove('target')
  requestAnimationFrame(()=>el.classList.add('target'))
}
async function send(body){
  if(busy) return
  const checking=body.op==='receipt'
  let operation=checking||body.op==='retry'?pending().find(x=>x.key===body.key)||body:body
  let confirmed=false
  busy=true
  serial++
  $('apply').disabled=true
  $('body').readOnly=true
  $('strategy').disabled=true
  $('send').disabled=true
  document.body.setAttribute('aria-busy','true')
  try{
    // Numbers come from the machine alone. One that it did not make is never taken for a new one.
    // Another click after a refusal is another operation with its own number.
    if(!body.key) operation=body={...body,key:(await api({op:'number'})).key}
    if(ended) return
    const result=await api(body)
    if(ended) return
    if(checking&&result.status!=='stored'&&!operation.shown?.digest){
      absent.add(body.key)
      connection()
      if(operation.shown?.why==='target_changed') return toast('网关没有收到，未重发。原来的会话、成员或权限已经变化，不能按原号提交。仍要发送，请重新填写。')
    }
    if(checking&&result.status!=='stored') return toast(result.local==='stored'?errors.closed_unverified:result.local==='unsure'?'网关目前没有这条记录，先前的提交可能还在途中，结果未知。未重发。':
      ['busy','refused'].includes(result.local)?'网关拒绝过这条，没有收下。未重发。':'这条操作只存在本机，没有发出，网关没有收到。未重发。')
    const ack=checking?result.answer:result
    if(ack.closed){finish();return}
    confirmed=true
    unconfirmed.delete(body.key)
    const previous=drafts.get(operation.room)
    if(operation.op==='post'&&previous&&previous.body.trim()===operation.body) {
      Object.assign(previous,{body:'',reply:null,mode:'note',plan:[]})
      if(operation.room===active) $('body').value=''
    }
    try {await refresh(operation.op==='new'?ack.room:active)}
    finally {if($('dialog').open) $('dialog').close()}
    if(ended) return
    if(body.op==='post') {
      $('stream').scrollTop=$('stream').scrollHeight
      $('body').focus()
    }
    if(body.op==='new') $('body').focus()
    if(body.op==='retry'&&ack.duplicate) return toast('网关已有原记录，没有再次提交')
    toast(({new:'会话已建立',post:'网关已保存',pin:body.id?'已采纳结论':'已取消采纳',cancel:findMsg(body.id)?.kind==='request'?'网关已停止放行，这不代表设备已经停下。执行情况请看详情。'+caution:'未送达的部分不再投递',
      receipt:'已查到原回执，未重发',retry:'已按原号重试',edit:body.archived?'会话已归档。'+(letters()?'':halting):'会话已更新',member:'成员已更新。'+(letters()?'':halting),
      actor:body.status==='active'?'Bot 已更新':'Bot 已更新。'+(letters()?'':halting)})[body.op]||'已保存')
  }catch(exc){
    if(!ended){
      if(confirmed){
        toast('网关已保存。暂时未取到最新记录，恢复连接后会更新。')
      }else if(checking){
        // This machine holds the receipt. Only the page had not heard of it.
        if(exc.message==='closed_unverified') {unconfirmed.delete(body.key);connection()}
        toast(exc.message==='key_conflict'?'网关的记录与本机保存的不同，请保留原记录并核对。未重发。':['closed_unverified','incomplete_receipt'].includes(exc.message)?errors[exc.message]:'没有得到网关的确认，有没有收到无法得知。未重发。')
      }else if(body.key&&(exc.message==='network'||exc.status>=500||exc.status===408||exc.status===429&&!['busy','window_full','room_limit'].includes(exc.message))){
        unconfirmed.set(body.key,operation)
        if($('dialog').open) $('dialog').close()
        connection()
        toast('回执尚未确认。请按原号核对，不用重写。')
      }else if(exc.message==='busy'&&body.op==='post'){
        // It stays in the banner and may go out once more from there, so the dialog must not start a second one.
        if($('dialog').open) $('dialog').close()
        toast(errors.busy)
      }else if($('dialog').open){
        $('error').textContent=describe(exc)
        $('error').hidden=false
      } else {
        unconfirmed.delete(body.key)
        toast(describe(exc))
      }
      deferred=true
    }
  }finally{
    busy=false
    $('apply').disabled=false
    document.body.removeAttribute('aria-busy')
    if(!ended) $('body').readOnly=false
    if(!ended&&room) composer()
    if(deferred&&!ended){deferred=false;void schedule()}
  }
}
$('modal').onsubmit=ev=>{
  ev.preventDefault()
  if(dialogSubmit&&!busy) {
    try{void send(dialogSubmit())}catch(e){$('error').textContent=describe(e);$('error').hidden=false}
  }
}
$('compose').onsubmit=ev=>{
  ev.preventDefault()
  if(busy||!room||room.archived) return
  if(draft.rev!==room.rev) {
    draft.rev=room.rev
    draft.plan=[]
    draft.reply=null
    composer()
    return toast(letters()?'成员有变化，请核对后再发送。':'请按最新名单重新点名，再发送。')
  }
  if(!draft.body.trim()||$('send').disabled) return
  const body=draft.body.trim(),note=draft.mode==='note'
  const cmd={op:'post',...bindTo(room),body,mode:note?'sequence':draft.mode,
    plan:note?[]:draft.plan,ttl:600,parent:draft.reply?.id||null}
  const recipients=note?visibleMembers(room):draft.plan
  const people=recipients.map(id=>name(id)+(room.members[id]?(byId(id)?.online?'':'（离线）'):'')).join('、')
  dialog(note?'确认发送留言？':'确认发起委托？',
    `<p class="hint">${esc(note?'将发给当前会话成员：'+people+(letters()?'。':'。只投递消息，不唤醒模型。'):'将委托给：'+people+'。')}</p>`+
    `<p class="prose">${esc(body)}</p>`,'确认发送',()=>cmd)
}
$('body').oninput=()=>{if(draft){draft.body=$('body').value;composer()}}
$('body').onkeydown=e=>{
  if(!e.isComposing&&e.key==='Enter'&&(e.ctrlKey||e.metaKey)){
    e.preventDefault()
    $('compose').requestSubmit()
  }
}
$('strategy').onchange=()=>{
  if(!draft||busy) return
  draft.mode=$('strategy').value
  if(draft.mode==='audit'){
    const plan=['research','review','editor'].flatMap(role=>allowed(room).filter(k=>room.members[k].role===role))
    draft.plan=canAudit(plan)?plan:[]
  }
  if(!draft.plan.length&&room.kind==='dm') draft.plan=allowed(room)
  composer()
}
$('filter').oninput=()=>{if(data) drawRooms()}
document.addEventListener('keydown',e=>{if(e.key==='Escape') dismiss()})
$('fields').onchange=e=>{
  const el=e.target
  if(el.id==='cap'){
    // The room-scoped rights exist only in the dialog for one member.
    const rights=['wake','publish','delegate'].map($).filter(Boolean)
    for(const x of rights){
      x.disabled=el.value==='listen'
      if(x.disabled) x.checked=false
    }
  }
  if($('kind')?.value==='dm'){
    const boxes=[...document.querySelectorAll('#fields input[name=who]')]
    const chosen=el.name==='who'?el:boxes.find(b=>b.checked)
    if(chosen) for(const b of boxes) if(b!==chosen) b.checked=false
    if(chosen&&chosen.value!=='atlas'){
      const cap=$('cap-'+chosen.value)
      if(cap.value==='review'||cap.value==='editor') cap.value='advice'
    }
  }
}
document.addEventListener('click',async e=>{
  const btn=e.target.closest('button[data-do]')
  if(!btn||busy||ended) return
  const {do:act,id}=btn.dataset
  if(['nav','side'].includes(act)){
    $('shell').classList.add(act)
    $('scrim').hidden=false
    return
  }
  if(act==='dismiss') return dismiss()
  if(act==='close') return $('dialog').close()
  if(act==='refresh') return schedule()
  if(act==='stop'){
    let left=null
    try { left=(await api({op:'doubts'})).jobs } catch {}
    if(ended) return
    return dialog('结束本次试用？',
      '<p class="hint">关闭网关窗口，清空本次云端消息，并停止'+(letters()?'本机程序':'两端的试用模型')+'。仅关闭网页可以稍后继续。</p>'+
      (!Array.isArray(left)?'<p class="hint">没有核对到是否还有设备未确认停止，不能当作没有。</p>':
        left.length?`<p>有 ${left.length} 项设备没有确认停止。关闭后网关不再保留记录，也不会再收到确认。需要时先抄下清单。</p>
        <ul class="history">${left.map(x=>`<li class="hint">${esc(name(x.bot))} · 委托 ${esc(x.root)} · 子任务 ${esc(x.id)} · ${esc(x.text)}</li>`).join('')}</ul>`:''),
      '结束并清空',()=>({op:'stop',confirm:true}),true)
  }
  if(!data) return
  const bind=room?bindTo(room):{}
  try {
    switch(act){
      case 'select':
        dismiss()
        busy=true
        try { await refresh(id) } finally {
          busy=false
          if(room) composer()
          if(deferred){deferred=false;void schedule()}
        }
        break
      case 'new':
        if(pending().some(x=>x.op==='new')) return toast('上次创建的回执尚未确认，请先按原号核对。')
        createRoom();break
      case 'preset':preset(id);break
      case 'older':
        if(paging) break
        paging=true
        try{await refresh(active,true)} finally {
          paging=false
          if(deferred&&!busy&&!reloading){deferred=false;void schedule()}
        }
        break
      case 'minutes':{
        const id=active
        btn.disabled=true
        try{
          const record=await api({op:'minutes',room:id})
          if(ended) break
          const link=document.createElement('a')
          link.href=URL.createObjectURL(new Blob([record.minutes],{type:'text/markdown;charset=utf-8'}))
          link.download='SwarmTrail-'+id.slice(0,10)+'.md'
          link.click()
          setTimeout(()=>URL.revokeObjectURL(link.href),5000)
          toast('已请求下载本会话的 Markdown 纪要。')
        } finally {btn.disabled=false}
        break
      }
      case 'receipt':await send({op:act,key:id});break
      // The digest names what this page shows. The machine sends nothing else.
      case 'retry':await send({op:act,key:id,shown:btn.dataset.shown});break
      case 'example':suggest(Number(id));break
      case 'unquote':draft.reply=null;composer();break
      case 'quote':
        draft.reply=findMsg(id)
        if(draft.mode==='note'){
          draft.mode='sequence'
          const last=data.jobs.filter(j=>j.root===draft.reply?.root).map(j=>j.bot)
          const report=draft.reply?.data?.type==='facts'&&draft.reply?.kind==='note'
          draft.plan=report?['review','editor'].flatMap(role=>allowed(room).filter(k=>room.members[k].role===role)):
            (last.length?last:[draft.reply?.who]).filter(k=>allowed(room).includes(k))
          const mode=findMsg(draft.reply.root)?.data?.mode
          if(mode==='audit'&&canAudit(draft.plan)||mode==='parallel'||mode==='panel'&&draft.plan.length>=3) draft.mode=mode
        }
        composer()
        $('body').focus()
        break
      case 'choose':
        if(draft.plan.includes(id)) draft.plan=draft.plan.filter(x=>x!==id)
        else if(draft.plan.length<4) draft.plan.push(id)
        else return toast('每次最多点名四位成员。')
        composer()
        document.querySelector('#choice button[data-id="'+id+'"]')?.focus()
        break
      case 'pin':await send({op:'pin',...bind,id:room.pinned===id?null:id});break
      case 'cancel':
        if(findMsg(id)?.kind==='note')
          dialog('取消这条留言？','<p class="hint">尚未送达的收件人不会再收到这条留言。已经送达的内容无法追回。</p>',
            '确认取消',()=>({op:'cancel',...bind,id}),true)
        else
          dialog('取消这条委托？','<p class="hint">网关会停止放行后续步骤。已获准的动作仍可能发生一次，它的结果不会再接收。这不代表设备已经停下，执行情况之后看详情。'+caution+'</p>',
            '确认取消',()=>({op:'cancel',...bind,id}),true)
        break
      case 'trace':trace(id);break
      case 'jump':jump(id);break
      case 'bots':
        dialog('管理 Bot','<p class="hint">每位 Bot 都有独立身份。同一位 Bot 可以在不同会话承担不同工作。</p>'+
          data.people.map(p=>person(p.id,(data.local?'本机':p.device)+' · '+actorState[p.status],'bot')).join(''))
        break
      case 'bot':editBot(id);break
      case 'disable':{
        const p=byId(id)
        dialog('撤销 '+p.name+' 的身份？','<p class="hint">以网关确认撤销为准。确认后，此 Bot 会从全部会话移除，本次窗口内无法恢复。已收到的内容无法收回。已获准的动作仍可能发生一次，撤销不能证明设备已经停止。</p>',
          '确认撤销',()=>({op:'actor',bot:id,name:p.name,previous:p.status,status:'revoked'}),true)
        break
      }
      case 'member':member(id);break
      case 'add':{
        const people=data.people.filter(p=>p.status==='active'&&!Object.hasOwn(room.members,p.id))
        dialog('添加成员',people.length?people.map(p=>person(p.id,p.caps.map(c=>role[c]).join(' / '))).join(''):
          '<p class="hint">所有可用成员都已加入。可以从“管理 Bot”恢复暂停的成员。</p>')
        break
      }
      case 'remove':
        dialog('移出 '+name(id)+'？','<p class="hint">'+(letters()?'':'网关会停止放行本会话未完成的委托。已获准的动作仍可能发生一次。')+'重新加入后，这位成员只能读取重新加入后的内容。</p>',
          '移出群聊',()=>({op:'member',...bind,bot:id,role:null,wake:false}),true)
        break
      case 'rename':
        dialog('修改会话名称',input('会话名称',room.title),'保存',
          ()=>({op:'edit',...bind,title:$('item').value.trim(),archived:room.archived}))
        break
      case 'archive':{
        const cmd={op:'edit',...bind,title:room.title,archived:!room.archived}
        if(room.archived) await send(cmd)
        else dialog('归档这件事？','<p class="hint">'+(letters()?'':'网关会停止放行本会话未完成的委托。已获准的动作仍可能发生一次。')+'记录会保留至本次试用结束，恢复后仍可继续讨论。</p>','归档',()=>cmd)
        break
      }
    }
  }catch(err){if(!ended)toast(describe(err))}
})
if(!token) finish('forbidden')
else {
  void watch()
  void schedule()
}
