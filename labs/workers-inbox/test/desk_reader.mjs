/** Reads the shipped desk in a real headless Chromium for local_stop.py. One line in names a room and a request, one line out has the texts.
 * DESK_PLAYWRIGHT names an installed playwright/index.mjs. */
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'
const {chromium}=await import(pathToFileURL(process.env.DESK_PLAYWRIGHT))
const browser=await chromium.launch({args:['--no-sandbox']})
const page=await browser.newPage({viewport:{width:1280,height:900}}),errors=[]
page.on('pageerror',e=>errors.push(e.message))
for await(const line of createInterface({input:process.stdin})){
  const {url,room,root}=JSON.parse(line)
  // A new address each time, so that nothing is left over from the reading before.
  await page.goto('about:blank')
  await page.goto(url)
  await page.waitForSelector(`[data-do=select][data-id="${room}"]`)
  await page.click(`[data-do=select][data-id="${room}"]`)
  if(root) await page.waitForSelector(`#msg-${root}`)
  if(!root){
    // Only the question before the window is closed. Nothing is confirmed here.
    await page.click('[data-do=stop]')
    await page.waitForSelector('#dialog[open]')
    console.log(JSON.stringify({dialog:await page.innerText('#dialog'),errors}))
    continue
  }
  const list=await page.innerText(`#msg-${root} .controls .meta`),side=await page.innerText('#detail')
  await page.click(`#msg-${root} [data-do=trace]`)
  await page.waitForSelector('#fields dl')
  console.log(JSON.stringify({list,side,dialog:await page.innerText('#fields'),errors}))
}
await browser.close()
