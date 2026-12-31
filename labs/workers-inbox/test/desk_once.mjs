// The real desk page in a headless browser, for local_once.py. One or two tabs do the same steps, given as JSON.
// After each step prints what a person sees. `wait` stops until a word comes on stdin.
import {pathToFileURL} from 'node:url'
import {createInterface} from 'node:readline'
const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const [url,tabs,steps]=process.argv.slice(2),browser=await chromium.launch({args:['--no-sandbox']})
const words=createInterface({input:process.stdin})[Symbol.asyncIterator]()
try{
  const context=await browser.newContext(),pages=[],alerts=[]
  for(let i=0;i<Number(tabs);i++){
    const page=await context.newPage()
    page.on('dialog',d=>{alerts.push(d.message());void d.dismiss()})
    page.on('pageerror',e=>alerts.push(e.message))
    await page.goto(url)
    await page.waitForFunction(()=>document.querySelector('article.message'))
    pages.push(page)
  }
  for(const [act,what,n=1] of JSON.parse(steps)){
    if(act==='wait') await words.next()
    // All clicks of a double click arrive in one go, as do those of the two tabs.
    if(act==='click') await Promise.all(pages.map(p=>p.evaluate(([what,n])=>{
      document.getElementById('toast').hidden=true
      const b=document.querySelector(what)
      for(let i=0;i<n;i++) b.click()
    },[what,n])))
    if(act==='fill') for(const p of pages) await p.fill('#body',what)
    if(act==='pick') for(const p of pages) await p.selectOption('#strategy',what)
    if(act==='told') await Promise.all(pages.map(p=>p.waitForFunction(()=>!document.getElementById('toast').hidden&&!document.body.hasAttribute('aria-busy'),null,{timeout:40000})))
    if(act==='gone') await pages[0].waitForFunction(()=>!document.querySelector('#banner [data-do=receipt]'),null,{timeout:20000})
    if(act!=='look') continue
    const p=pages[0]
    console.log(JSON.stringify({...await p.evaluate(()=>{
      const $=x=>document.getElementById(x),seen=$('banner').hidden?'':$('banner').innerText
      document.querySelectorAll('#banner details').forEach(d=>d.open=true)
      return {seen,banner:$('banner').hidden?'':$('banner').innerText,injected:document.querySelectorAll('#banner img,#banner script').length,
        copies:document.querySelectorAll('#banner [data-do=copy]').length,body:$('body').value,mode:$('strategy').value,
        named:document.querySelectorAll('#choice [aria-pressed=true]').length,send:!$('send').disabled,explain:$('explain').textContent,
        dialog:$('dialog').open?$('dialog').innerText:'',toast:$('toast').hidden?'':$('toast').textContent}}),alerts}))
  }
}catch(e){
  // Said aloud: leaving at once below would hide it.
  process.exitCode=1
  await new Promise(done=>process.stderr.write(String(e?.stack??e)+'\n',done))
}finally{await browser.close();process.exit()}
