// The browser half of local_peer.py: the pages of both computers, open all the time. Every finding is collected, so that one run
// shows all that is wrong. A line that starts with "> " asks the other half to do something outside the page.
import assert from 'node:assert/strict'
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'

const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const answers=createInterface({input:process.stdin})[Symbol.asyncIterator]()
const outside=async(...m)=>{ console.log('> '+JSON.stringify(m)); return JSON.parse((await answers.next()).value) }
const browser=await chromium.launch(), errors=[], wrong=[]
const open=async url=>{
  const page=await browser.newPage({viewport:{width:1000,height:760}})
  page.on('pageerror',e=>errors.push(String(e)))
  await page.goto(url)
  const $=s=>page.locator(s), until=async(f,what,ms=15000)=>{ for(const end=Date.now()+ms;;) { if(await f()) return true; if(Date.now()>end) { wrong.push('等不到：'+what); return false } await page.waitForTimeout(50) } }
  return {page,$,until,who:()=>$('#who').textContent(),notice:()=>$('#notice').textContent(),box:()=>$('#body').inputValue(),
    shut:()=>$('#send').isDisabled(),replies:()=>$('[data-do=reply]').count(),history:()=>$('.note').count()}
}
const same=(name,got,want)=>{ try { assert.deepEqual(got,want); console.log('通过  '+name) } catch { wrong.push(name+'：实际 '+JSON.stringify(got)+'，应为 '+JSON.stringify(want)); console.log('不对  '+wrong.at(-1)) } }
const OUT=/对方已被撤销：Linux（bot-b）/, ME=/这台电脑已被撤销/
try {
  const a=await open(process.argv[2]), b=await open(process.env.OTHER)
  await a.until(async()=>await a.history()>=4,'历史')
  // Writes the words in the page and presses the button, then asks for the same in the terminal. Whether each was taken.
  const both=async(x,name)=>{
    const before=await outside('count',name)
    await x.$('#body').fill('网页'); await x.$('#send').click()
    await x.until(async()=>await x.box()===''&&!await x.shut(),'发出')
    const mid=await outside('count',name)
    return [mid[0]-before[0],mid[1]-before[1],await outside('command',name,'终端')]
  }
  same('双方都有效：都能发，回复入口都在',[await a.shut(),await a.replies(),await b.shut(),await b.replies()>0,await both(a,'a'),await both(b,'b')],[false,3,false,true,[1,1,''],[1,1,'']])
  // What the terminal says: how many may still be written, that the other one is out, that this one is.
  const status=async x=>{ const text=await outside('host',x,'status'); return [/今天还能写  \d+ \/ 200 条/.test(text),OUT.test(text),ME.test(text)] }
  same('双方都有效：两台的终端都照常显示还能写几条',[await status('a'),await status('b')],[[true,false,false],[true,false,false]])
  await outside('host','b','stop')
  await a.until(async()=>/Linux（bot-b） · 离线/.test(await a.who()),'离线')
  same('对方离线：不当成撤销，仍能发和回复',[await a.shut(),await a.replies()>0,await both(a,'a'),OUT.test(await a.notice())],[false,true,[1,1,''],false])
  await outside('host','b','start')
  await outside('host','a','stop')
  await outside('age','a')
  await a.until(async()=>/没有上线 ｜ Linux（bot-b） · 待确认/.test(await a.who()),'待确认')
  same('本机没上线、看到的已过期：不当成撤销，仍能发和回复',[await a.shut(),await a.replies()>0,await both(a,'a'),OUT.test(await a.notice())],[false,true,[1,1,''],false])
  await outside('host','a','start')
  await a.until(async()=>{ const [,mine,theirs]=await outside('count','a'); return await a.history()===mine+theirs },'全部历史')
  // The page of the Mac hears nothing more by itself, as in the two seconds between two looks.
  let deaf=true
  await a.page.route('**/action',r=>deaf&&r.request().postDataJSON().op==='view'?r.abort():r.continue())
  await a.$('#body').fill('草稿')
  await b.$('#body').fill('它的草稿')
  const before=await outside('count','a'), kept=before[1]+before[2]
  await outside('revoke')
  same('撤销的那一刻，网页还是原来的样子',[await a.shut(),await a.replies()>0],[false,true])
  await a.$('#send').click()
  await a.until(async()=>/撤销/.test(await a.notice()),'撤销的说明')
  same('打开着的网页立即点发送：没有提交，没有新记录，草稿还在',[await outside('count','a'),await a.box()],[before,'草稿'])
  same('写明是对方被撤销，不说成自己',[OUT.test(await a.notice()),ME.test(await a.notice())],[true,false])
  deaf=false
  await a.page.waitForTimeout(2500)
  const inside=async()=>[await a.shut(),await a.replies(),await a.box(),await a.history(),OUT.test(await a.notice())]
  same('发送和全部回复都不可操作，历史和草稿还在',await inside(),[true,0,'草稿',kept,true])
  // The next step as the page and both commands put it, and nothing that asks to send the same again.
  const next=text=>[/下一步  重新配对，不用重装/.test(text),/再发/.test(text)]
  same('撤销方：网页和终端写同一个下一步，新信和回复都不说可以再发',[next(await a.notice()),next(await outside('host','a','status')),next(await outside('refused','a','')),next(await outside('refused','a','回复'))],[[true,false],[true,false],[true,false],[true,false]])
  await outside('host','a','stop'); await outside('host','a','start')
  await a.page.reload(); await a.until(async()=>await a.history()===kept,'重新打开')
  same('重新上线、重新打开网页以后也一样',[await a.shut(),await a.replies(),await a.history(),OUT.test(await a.notice())],[true,0,kept,true])
  same('重新上线后的终端：不显示还能写几条，写明对方已被撤销，网页也没有额度',[await status('a'),/还能写/.test(await a.$('#hint').textContent())],[[false,true,false],false])
  await outside('age','a'); await a.page.waitForTimeout(2500)
  same('撤销是看到很久以前的事，也还是撤销',[await a.shut(),await a.replies(),OUT.test(await a.notice())],[true,0,true])
  same('终端的结论相同，没有提交',[await outside('command','a','终端'),await outside('count','a')],['no_recipient',before])
  await b.until(async()=>ME.test(await b.notice()),'自己被撤销')
  same('被撤销的那台：说的是自己，也不能发和回复，草稿和历史还在',[await b.shut(),await b.replies(),OUT.test(await b.notice()),await b.box(),await b.history()>0,await outside('command','b','终端')],[true,0,false,'它的草稿',true,'revoked'])
  same('被撤销的那台的终端：不显示还能写几条，说的是自己',[await status('b'),/还能写/.test(await b.$('#hint').textContent())],[[false,false,true],false])
  same('被撤销的那台：网页和终端写同一个下一步，新信和回复都不说可以再发',[next(await b.notice()),next(await outside('host','b','status')),next(await outside('refused','b','')),next(await outside('refused','b','回复'))],[[true,false],[true,false],[true,false],[true,false]])
  same('两台的历史在终端也还能看',[/来信1/.test(await outside('history','a')),/去信/.test(await outside('history','b'))],[true,true])
  same('没有脚本错误',errors,[])
  assert.deepEqual(wrong,[],'\n'+wrong.join('\n'))
  console.log('两端对照全部通过。')
} finally { await browser.close(); process.stdin.destroy() }
