// One step on the real desk page in a headless browser, for local_intent.py. Prints what a person then sees.
import {pathToFileURL} from 'node:url'
const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const [url,step]=process.argv.slice(2),browser=await chromium.launch({args:['--no-sandbox']})
try{
  const page=await browser.newPage(),toast=()=>page.textContent('#toast')
  await page.goto(url)
  await page.waitForSelector('article.message')
  if(step==='send'){
    await page.fill('#body','虚构页面留言')
    await page.click('#send')
    await page.click('#apply')
    await page.waitForSelector('#banner [data-do=receipt]',{timeout:40000})
  }else{
    await page.click('#banner [data-do='+step+']')
    await page.waitForFunction(()=>!document.getElementById('toast').hidden&&!document.body.hasAttribute('aria-busy'),null,{timeout:40000})
    if(step==='retry') await page.waitForFunction(()=>!document.querySelector('#banner [data-do=retry]'),null,{timeout:20000})
  }
  console.log(JSON.stringify({toast:await toast(),banner:await page.isHidden('#banner')?'':await page.textContent('#banner')}))
}finally{await browser.close()}
