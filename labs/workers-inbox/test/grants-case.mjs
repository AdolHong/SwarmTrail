/** The grants of the gateway beside the reference in ../../m3_rules/approvals: its cases, its model and how both are put side by side. */
import {execFileSync} from 'node:child_process'
import {readFileSync} from 'node:fs'
import {DatabaseSync} from 'node:sqlite'

const at=path=>new URL(path,import.meta.url)
export const RULES=at('../../m3_rules/approvals/').pathname
export const BOOK=JSON.parse(readFileSync(RULES+'cases.json','utf8'))
export const SOURCE=readFileSync(at('../src/grants.mjs'),'utf8')

/** The module, or a copy of it with one place changed. */
export async function load(...pairs) {
  let text=SOURCE.replace("'./shared.mjs'",pack(at('../src/shared.mjs').href))
  for(const [a,b] of pairs) { if(text.split(a).length!==2) throw Error('stands '+(text.split(a).length-1)+' times: '+a); text=text.replace(a,()=>b) }
  return import('data:text/javascript;base64,'+Buffer.from(text).toString('base64'))
}
const pack=JSON.stringify

/** The same calls as on the storage of the gateway, on SQLite in memory. */
export function memory({Grants}) {
  const db=new DatabaseSync(':memory:'), known=new Map()
  const q=s=>known.get(s)??known.set(s,db.prepare(s)).get(s)
  let depth=0
  const whole=f=>{
    const name='s'+depth++
    db.exec('SAVEPOINT '+name)
    try { const r=f(); db.exec('RELEASE '+name); return r }
    catch(e) { db.exec('ROLLBACK TO '+name); db.exec('RELEASE '+name); throw e }
    finally { depth-- }
  }
  const g=new Grants({all:(s,...a)=>q(s).all(...a).map(x=>({...x})),run:(s,...a)=>/^CREATE/.test(s.trim())?db.exec(s):q(s).run(...a),whole})
  g.create()
  return {g,db}
}

// The reference knows one right to wake. Here there are two, so everything is done once for each of them.
export const WAKES=['wake.session','wake.new']
const thing=(x,wake)=>{ const {fields,action,...rest}=x; return {...rest,action:action==='wake'?wake:action} }
/** An event of the reference as this module takes it. With `owner`, whoever approves there is the one owner here. */
export function translated(e,wake,owner=true) {
  const x={...e,by:owner && ['lin','mo'].includes(e.by)?'owner':e.by}
  if(e.do==='apply') x.want=thing(e.want,wake)
  if(e.do==='use') x.ask=thing(e.ask,wake)
  if(e.do==='limit') { const {allow,...rest}=thing(x,wake), {fields,...kept}=allow??{}; Object.assign(x,{action:rest.action,allow:allow && kept}) }
  return x
}
export const question=thing

export function state(g) {
  const of=(q,f)=>Object.fromEntries(g.all(q).map(x=>[x.id,f(x)]))
  return {requests:of('SELECT id,status FROM grant_requests ORDER BY seq',x=>x.status),uses:of('SELECT id,status FROM grant_uses ORDER BY seq',x=>x.status),
    earlier:Object.fromEntries(g.all("SELECT * FROM grant_requests WHERE status='pending' ORDER BY seq").map(r=>[r.id,g.earlier(r)]).filter(([,e])=>e.same.length+e.similar.length))}
}

/** model.py itself, over whole runs of events: after each event the word, the answers, the states, and at the end what was handed over. */
export function reference(runs,questions) {
  const program=`
import json,sys
sys.path.insert(0,sys.argv[1])
import model
runs,questions=json.load(sys.stdin)
out=[]
for events in runs:
    s,steps=model.start(),[]
    for e in events:
        s,result=model.step(s,e)
        steps.append([result,[[a["allowed"],a["reason"],a["request"]] for a in (model.answer(s,q) for q in questions)],
            {n:r["status"] for n,r in s["requests"].items()},{n:u["status"] for n,u in s["uses"].items()},model.warnings(s),
            {n:[r["used"],len(r["versions"])] for n,r in s["requests"].items()},
            {n:u["why"] for n,u in s["uses"].items()}])
    out.append([steps,model.evidence(s)["handed"]])
json.dump(out,sys.stdout)`
  return JSON.parse(execFileSync('python3',['-I','-B','-c',program,RULES],{input:pack([runs,questions]),maxBuffer:2**30}))
}
