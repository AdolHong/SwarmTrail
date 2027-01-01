'use strict'
const $=id=>document.getElementById(id)
const esc=v=>String(v??'').replace(/[&<>"']/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]))
let token=location.hash.slice(1)||sessionStorage.getItem('pair')
if(location.hash) { history.replaceState(null,'','/'); sessionStorage.setItem('pair',token) }
let data,reply=null,busy=false,turn=0,shown,said=''
async function api(m) {
  const r=await fetch('/action',{method:'POST',cache:'no-store',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(m)})
  if(!r.ok) throw Error()
  return r.json()
}
const note=m=>`<article class="note ${m.mine?'mine':''}"><div class="meta">${esc(m.who)} · ${esc(m.at)}${m.state?' · <b>'+esc(m.state)+'</b>':''}</div>
  ${m.reply?`<div class="meta">回复「${esc(m.quote.slice(0,60))}」</div>`:''}<p class="plain">${esc(m.body)}</p>
  ${m.mine?`<button class="link" data-do="receipt" data-key="${m.key}">查询</button>${m.open?`<button class="link" data-do="cancel" data-key="${m.key}">取消</button>`:''}`:
    data.barred?'':`<button class="link" data-do="reply" data-id="${m.id}">回复</button>`}</article>`
function draw() {
  $('who').textContent=data.me+' · '+data.standing+data.peers.map(p=>' ｜ '+p.name+' · '+p.standing).join('')
  $('notice').innerHTML=[...data.lines,...(said&&!data.lines.includes(said)?[said]:[])].map(x=>`<p>${esc(x)}</p>`).join('')
  const next=data.notes.map(note).join('')||'<p class="hint inset">还没有留言。</p>'
  if(next!==shown) {
    const box=$('notes'), low=box.scrollHeight-box.scrollTop-box.clientHeight<80
    box.innerHTML=shown=next
    if(low) box.scrollTop=box.scrollHeight
  }
  const quoted=reply&&data.notes.find(m=>m.id===reply)
  $('quote').hidden=!quoted
  $('quote').innerHTML=quoted?`回复「${esc(quoted.body.slice(0,60))}」 <button type="button" class="link" data-do="unquote">不回复</button>`:''
  $('send').disabled=busy||data.barred
  $('hint').textContent=[...$('body').value].length+' / '+data.longest+' 字'+(data.left&&!data.barred?'　'+data.left:'')
}
async function act(m) {
  if(busy) return
  busy=true; turn++; draw()
  try {
    const r=await api(m)
    data=r; said=r.error||r.said||''
    // Only a note that this machine has on record is taken out of the box.
    if(m.op==='say'&&(!r.error||r.kept)) { if($('body').value===m.body) $('body').value=''; reply=null }
  } catch { said='本机工作台没有答复，输入的内容还在。请先看下面的记录里有没有这一条，再决定是否重发。' }
  busy=false; draw()
}
const doubled=body=>data?.notes.some(m=>m.mine&&m.unsure&&m.body===body)
$('write').addEventListener('submit',e=>{
  e.preventDefault()
  const body=$('body').value
  if(busy||!body.trim()) return
  // The person decides, before anything leaves. Going back sends nothing and keeps the words.
  if(doubled(body)&&!confirm('同样内容的上一条结果不明，可能已经入库。再发会是一条新的，对方可能收到两条。仍要发送吗？')) return
  act({op:'say',body,reply})
})
$('body').addEventListener('input',()=>data&&draw())
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-do]')
  if(!b) return
  const d=b.dataset
  if(d.do==='reply') { reply=d.id; $('body').focus(); draw() }
  else if(d.do==='unquote') { reply=null; draw() }
  else act({op:d.do,key:d.key})
})
async function poll() {
  if(!busy&&!document.hidden) try { const at=turn, r=await api({op:'view'}); if(at===turn) { data=r; draw() } }   // Read before an action began, it is older than its result.
  catch { $('who').textContent='本机工作台已关闭，请在终端重新执行 pair desk。输入的内容还在。' }
  setTimeout(poll,2000)
}
poll()
