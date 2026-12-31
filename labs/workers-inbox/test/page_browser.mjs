// The browser half of local_page.py. A line that starts with "> " asks the other half to do something outside the page.
import assert from 'node:assert/strict'
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'

const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const answers=createInterface({input:process.stdin})[Symbol.asyncIterator]()
const outside=async(...m)=>{ console.log('> '+JSON.stringify(m)); return JSON.parse((await answers.next()).value) }
const browser=await chromium.launch(), page=await browser.newPage({viewport:{width:1000,height:760}})
const errors=[], asked=[], far=[]
let yes=false, says=0
page.on('pageerror',e=>errors.push(String(e)))
page.on('console',m=>m.type()==='error'&&errors.push(m.text()))
page.on('dialog',d=>{ asked.push(d.message()); return yes?d.accept():d.dismiss() })
page.on('request',r=>{ if(!r.url().startsWith('http://127.0.0.1:')) far.push(r.url()); if(r.postDataJSON()?.op==='say') says++ })
const $=s=>page.locator(s), who=()=>$('#who').textContent(), box=()=>$('#body').inputValue()
const until=async(f,what,ms=12000)=>{ const end=Date.now()+ms; for(;;) { const x=await f(); if(x) return x; if(Date.now()>end) throw Error('等不到：'+what+'｜'+await who()+'｜'+await $('#notice').textContent()); await page.waitForTimeout(50) } }
const mine=text=>$('.note.mine').filter({hasText:text}), theirs=text=>$('.note:not(.mine)').filter({hasText:text})
const part=async(name,f)=>{ await f(); console.log('通过  '+name) }
const HERE=/^Linux（bot-b） · 在线，20.* 看到 ｜ Mac（bot-a） · 在线，20.* 看到$/
try {
  await page.goto(process.argv[2])
  await part('两台都在线，各带看到的时间',()=>until(async()=>HERE.test(await who()),'在线'))
  await part('连点两次只发一条，发出后清空输入框',async()=>{
    await $('#body').fill('从网页写的')
    await $('#send').dblclick()
    await until(async()=>/对方已签收/.test(await mine('从网页写的').textContent().catch(()=>'')),'签收')
    assert.deepEqual([says,await mine('从网页写的').count(),await box(),await outside('got','从网页写的')],[1,1,'',1])
  })
  await part('收到的回复只显示一次，标明回的是哪条，标记当文字显示',async()=>{
    await outside('say','<img src=x onerror=alert(1)>答复','从网页写的')
    await until(()=>theirs('答复').count(),'答复')
    assert.match(await theirs('答复').textContent(),/回复「从网页写的」/)
    assert.deepEqual([await theirs('答复').count(),await $('#notes img').count()],[1,0])
  })
  await part('在网页上回复',async()=>{
    await theirs('答复').getByText('回复',{exact:true}).click()
    assert.match(await $('#quote').textContent(),/回复「<img/)
    await $('#body').fill('再答'); await $('#send').click()
    await until(()=>mine('再答').count(),'再答')
    assert.match(await mine('再答').textContent(),/回复「<img/)
    assert.equal(await $('#quote').isHidden(),true)
  })
  await part('收信程序被杀掉：不再写在线，框里的字还在，重新上线后恢复',async()=>{
    await $('#body').fill('写到一半')
    await outside('receiver','crash')
    await until(async()=>/^Linux（bot-b） · 没有上线/.test(await who()),'没有上线')
    assert.equal(await box(),'写到一半')
    await outside('receiver','start')
    await until(async()=>HERE.test(await who()),'重新在线')
    assert.equal(await box(),'写到一半')
  })
  await part('太久没有看到：写待确认，不写成事实',async()=>{
    await outside('age')
    await until(async()=>/^Linux（bot-b） · 待确认，20.* 看到时在线 ｜ Mac（bot-a） · 待确认，20.* 看到时在线$/.test(await who()),'待确认')
    assert.match(await $('#hint').textContent(),/待确认/)
  })
  await part('网关没有答复：写结果不明，原文在记录里，另发要本人确认',async()=>{
    await outside('gateway','silent')
    const before=says
    await $('#body').fill('不知去向'); await $('#send').click()
    await until(async()=>/结果不明/.test(await mine('不知去向').textContent().catch(()=>'')),'结果不明',20000)
    assert.match(await $('#notice').textContent(),/可能已经入库/)
    await $('#body').fill('不知去向'); await $('#send').click()
    assert.match(asked.at(-1),/对方可能收到两条/)
    assert.deepEqual([says-before,await box(),await outside('kept','不知去向')],[1,'不知去向',1])
    await outside('gateway','back')
    // The question that was asked before may still reach it. The record then says so, and nothing is sent again.
    await mine('不知去向').getByText('查询',{exact:true}).click()
    await until(async()=>!/^正在/.test(await $('#notice').textContent()),'查询')
    yes=true
    await until(async()=>!(await $('#send').isDisabled()),'可以发')
    await $('#body').fill('不知去向'); await $('#send').click()
    await until(async()=>await outside('kept','不知去向')===2,'本人确认后另一条')
    assert.equal(says-before,2)
  })
  await part('被撤销：马上写已撤销，不再写在线，框里的字还在，不能再发',async()=>{
    await until(async()=>/^Linux（bot-b） · 在线/.test(await who()),'在线',70000)
    await $('#body').fill('没来得及发的')
    const seen=[]
    await outside('revoke')
    const begun=Date.now()
    await until(async()=>{ const x=await who(); if(/已撤销/.test(x+await $('#notice').textContent())) seen.push(x); return seen.length },'已撤销')
    console.log('      撤销确认后 '+((Date.now()-begun)/1000).toFixed(1)+' 秒，网页写出已撤销')
    for(const end=Date.now()+12000;Date.now()<end;await page.waitForTimeout(100)) seen.push(await who())
    assert.ok(seen.every(x=>/^Linux（bot-b） · 已撤销 ｜/.test(x)),[...new Set(seen)].join('\n'))
    assert.deepEqual([await box(),await $('#send').isDisabled()],['没来得及发的',true])
    await page.reload()
    await until(async()=>/^Linux（bot-b） · 已撤销/.test(await who()),'重新打开后')
    assert.equal(await mine('从网页写的').count(),1)
  })
  if(process.env.SHOT) await page.screenshot({path:process.env.SHOT})
  assert.deepEqual([errors,far],[[],[]])
  console.log('网页 8 项全部通过，没有脚本错误，没有外部请求。')
} finally { await browser.close(); process.stdin.destroy() }
