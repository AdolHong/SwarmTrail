// The real desk page in a headless browser, for local_retry.py. One or two tabs show the banner, then wait for a word
// on stdin, so that the test can change something behind the page. Prints what was visible before and after the click.
import {pathToFileURL} from 'node:url'
import {createInterface} from 'node:readline'
const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const [url,step,tabs,times]=process.argv.slice(2),browser=await chromium.launch({args:['--no-sandbox']})
const words=createInterface({input:process.stdin})[Symbol.asyncIterator]()
const settled=page=>page.waitForFunction(()=>!document.getElementById('toast').hidden&&!document.body.hasAttribute('aria-busy'),null,{timeout:40000})
try{
  const context=await browser.newContext(),pages=[],alerts=[]
  for(let i=0;i<Number(tabs);i++){
    const page=await context.newPage()
    page.on('dialog',d=>{alerts.push(d.message());void d.dismiss()})
    page.on('pageerror',e=>alerts.push(e.message))
    await page.goto(url)
    await page.waitForSelector('#banner [data-do=receipt]')
    pages.push(page)
  }
  const look=async page=>({folded:await page.locator('#banner details').count(),
    seen:await page.locator('#banner').innerText(),
    text:await page.evaluate(()=>{document.querySelectorAll('#banner details').forEach(d=>d.open=true);return document.getElementById('banner').innerText}),
    injected:await page.locator('#banner img,#banner script,#banner b').count(),
    retry:await page.locator('#banner [data-do=retry]').count(),receipt:await page.locator('#banner [data-do=receipt]').count()})
  const before=await look(pages[0])
  if(process.env.DESK_SHOT) await pages[0].screenshot({path:process.env.DESK_SHOT})
  console.log(JSON.stringify(before))
  await words.next()
  const button='#banner [data-do='+step+']'
  const there=(await Promise.all(pages.map(p=>p.locator(button).count()))).every(Boolean)
  if(there){
    // Both clicks of a double click arrive in one go, as do those of the two tabs.
    await Promise.all(pages.map(p=>p.evaluate(([button,times])=>{
      const b=document.querySelector(button)
      for(let i=0;i<times;i++) b.click()
    },[button,Number(times)])))
    await Promise.all(pages.map(settled))
  }
  const toasts=await Promise.all(pages.map(p=>p.textContent('#toast')))
  await pages[0].waitForTimeout(700)
  console.log(JSON.stringify({clicked:there,toasts,after:await pages[0].isHidden('#banner')?'':await pages[0].innerText('#banner'),alerts,
    composer:await pages[0].textContent('#explain')}))
}catch(e){
  // Said aloud: leaving at once below would hide it.
  process.exitCode=1
  await new Promise(done=>process.stderr.write(String(e?.stack??e)+'\n',done))
}finally{await browser.close();process.exit()}
