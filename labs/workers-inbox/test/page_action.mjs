// The browser half of local_action.py. Compares what the page shows when an action is answered with what is true by then.
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'

const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const answers=createInterface({input:process.stdin})[Symbol.asyncIterator]()
const outside=async(...m)=>{ console.log('> '+JSON.stringify(m)); return JSON.parse((await answers.next()).value) }
const browser=await chromium.launch(), page=await browser.newPage()
page.on('dialog',d=>d.accept())
const $=s=>page.locator(s), note=text=>$('.note.mine').filter({hasText:text})
const until=async(f,what,ms=12000)=>{ const end=Date.now()+ms; while(!await f()) { if(Date.now()>end) throw Error('等不到：'+what+'｜'+await $('#notice').textContent()); await page.waitForTimeout(20) } }
const idle=()=>page.evaluate(()=>!busy)
const send=async text=>{ await $('#body').fill(text); await $('#send').click(); await until(async()=>await note(text).count()&&await idle(),text) }
const buttons=text=>note(text).locator('button').allTextContents()
let wrong=0
/** Clicks, waits only for the answer to that click, and looks. */
async function at_once(name,text,button,check) {
  const answered=page.waitForResponse(r=>['receipt','cancel'].includes(r.request().postDataJSON()?.op))
  await note(text).getByText(button,{exact:true}).click()
  await answered
  while(!await idle()) await page.waitForTimeout(5)
  const begun=Date.now(), first=await check()
  if(!first) return console.log('  通过  '+name)
  wrong++
  let took='', left
  for(;Date.now()-begun<12000;await page.waitForTimeout(20)) if(!(left=await check())) { took=((Date.now()-begun)/1000).toFixed(1)+' 秒后才改正'; break }
  took||='12 秒后仍有：'+left
  console.log('  不符  '+name+'：'+first+'。'+took)
}
const said=(...pairs)=>pairs.filter(([ok])=>!ok).map(([,what])=>what).join('；')
try {
  await page.goto(process.argv[2])
  await until(async()=>/ · 在线，/.test((await $('#who').textContent()).split('｜')[0]),'在线')
  await outside('receiver','freeze')
  await send('会签收的')
  await outside('signed','会签收的')
  await at_once('查询已签收的一条','会签收的','查询',async()=>{ const t=await note('会签收的').textContent(); return said([/对方已签收/.test(t),'仍写「'+t.match(/· ([^·]*?)\s*会签收的/)?.[1]+'」'],[!(await buttons('会签收的')).includes('取消'),'仍可取消']) })
  await outside('away')
  await send('要取消的')
  await at_once('取消成功','要取消的','取消',async()=>{ const t=await note('要取消的').textContent(); return said([/已取消/.test(t),'仍写「'+t.match(/· ([^·]*?)\s*要取消的/)?.[1]+'」'],[!(await buttons('要取消的')).includes('取消'),'仍可取消']) })
  await send('未决的')
  await $('#body').fill('草稿')
  await outside('revoke')
  await at_once('撤销后查询未决的一条','未决的','查询',async()=>{
    const me=(await $('#who').textContent()).split('｜')[0]
    return said([/已撤销/.test(me)&&!/在线/.test(me),'仍写「'+me.trim()+'」'],[await $('#send').isDisabled(),'仍可发送'],[!(await buttons('未决的')).includes('取消'),'仍可取消'],[await $('#body').inputValue()==='草稿','草稿没有了'])
  })
  await outside('receiver','thaw')
} finally { await browser.close(); process.stdin.destroy() }
if(wrong) { console.log('  '+wrong+' 项不符'); process.exitCode=1 }
