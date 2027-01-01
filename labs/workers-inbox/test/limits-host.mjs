/** The steps of the mailbox around src/limits.mjs, and no more than that: what LIMITS.md asks of it, in the same order. Letters are
    made up. `run(kind)` gives the same desk on node's SQLite in memory or in real workerd on a Durable Object that keeps its data. */
const DESK=`
import * as L from './limits.mjs'
export class Desk {
  constructor(db) {
    this.db=db
    for(const q of ['CREATE TABLE IF NOT EXISTS notes (seq INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT NOT NULL UNIQUE, endpoint TEXT NOT NULL, mark TEXT NOT NULL, stored INTEGER NOT NULL, said TEXT)',
      'CREATE TABLE IF NOT EXISTS requests (seq INTEGER NOT NULL, endpoint TEXT NOT NULL, wants TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(seq,endpoint))',
      'CREATE TABLE IF NOT EXISTS rights (sender TEXT NOT NULL, receiver TEXT NOT NULL)']) db.run(q)
    L.prepare(db)
  }
  seq(key) { return this.db.one('SELECT seq FROM notes WHERE op=?',key)?.seq??0 }
  store(m,now,fail) {
    return this.db.whole(()=>{
      const mark=JSON.stringify([m.to,m.body,m.wants,m.reply,m.forward,m.hands,m.auto]), before=this.db.one('SELECT * FROM notes WHERE op=?',m.key)
      if(before) return before.endpoint===m.from && before.mark===mark?{...JSON.parse(before.said),again:true}:{ok:false,reason:'key_conflict',next:null}
      const said=L.judge(this.db,{from:m.from,to:m.to,wants:m.wants,hands:m.hands,reply:m.reply===null?null:this.seq(m.reply),forward:m.forward===null?null:this.seq(m.forward),
        auto:m.auto===null?null:{after:this.seq(m.auto)||null},may:m.to.filter(r=>this.db.one('SELECT 1 FROM rights WHERE sender=? AND receiver=?',m.from,r))},now)
      if(!said.ok) return said
      const seq=this.db.one('INSERT INTO notes(op,endpoint,mark,stored,said) VALUES(?,?,?,?,?) RETURNING seq',m.key,m.from,mark,now,JSON.stringify(said)).seq
      for(const w of said.wakes) this.db.run('INSERT INTO requests VALUES(?,?,?,?)',seq,w.receiver,m.wants,w.ok?'waiting':'refused')
      if(fail) throw Error('stopped here')
      L.enter(this.db,seq,said,now)
      return said
    })
  }
  rule(by,rule,now) {
    return this.db.whole(()=>{
      const said=L.restrict(this.db,by,rule,now)
      if(said.ok && said.stop) for(const kind of said.stop.kinds) this.db.run("UPDATE requests SET state='stopped' WHERE state='waiting' AND wants=? AND (? IS NULL OR endpoint=?) AND (? IS NULL OR seq IN (SELECT seq FROM notes WHERE endpoint=?))",
        kind,said.stop.receiver,said.stop.receiver,said.stop.sender,said.stop.sender)
      return said
    })
  }
  act({op,now,...m}) {
    if(op==='sql') return this.db.all(m.q)
    this.db.whole(()=>L.steady(this.db,now))
    if(op==='send') return this.store(m,now,m.fail)
    if(op==='rule') return this.rule(m.by,m.rule,now)
    if(op==='history') return L.history(this.db,m.by)
    if(op==='right') return this.db.run('INSERT INTO rights VALUES(?,?)',m.sender,m.receiver)
    if(op==='drop') return this.db.whole(()=>{ const q='(SELECT seq FROM notes WHERE stored<?)'; L.forget(this.db,q,m.before); this.db.run('DELETE FROM requests WHERE seq IN '+q,m.before); this.db.run('DELETE FROM notes WHERE stored<?',m.before) })
  }
}`
const WORKER=`import {DurableObject} from 'cloudflare:workers'
import {Desk} from './desk.mjs'
export class Box extends DurableObject {
  constructor(ctx,env) { super(ctx,env); this.desk=new Desk(this) }
  all(q,...a) { return [...this.ctx.storage.sql.exec(q,...a)] }
  one(q,...a) { return this.all(q,...a)[0]??null }
  run(q,...a) { this.ctx.storage.sql.exec(q,...a) }
  whole(f) { return this.ctx.storage.transactionSync(f) }
  // As in the mailbox: the digest of the letter is made first, and others get in between.
  async fetch(r) {
    const m=await r.json()
    await crypto.subtle.digest('SHA-256',new Uint8Array(8))
    try { return Response.json(await this.desk.act(m)??null) } catch(e) { return Response.json({error:e.message},{status:500}) }
  }
}
export default {fetch:(r,env)=>env.BOX.getByName('one').fetch(r)}`

import {readFileSync} from 'node:fs'
import {mkdtemp,rm,writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {DatabaseSync} from 'node:sqlite'
import {pathToFileURL} from 'node:url'
import {Miniflare,convertV4MiniflareOptions} from 'miniflare'

export const SOURCE=readFileSync(new URL('../src/limits.mjs',import.meta.url),'utf8')
/** One rule broken. It must be there exactly once, or the control would test nothing. */
export const broken=(text,from,to)=>{ if(text.split(from).length!==2) throw Error('not there once: '+from); return text.replace(from,()=>to) }

export async function run(t,{real=false,limits=SOURCE,desk=DESK}={}) {
  const dir=await mkdtemp(join(tmpdir(),'sl-'))
  let now=1_800_000_000_000, n=0, ask, stop, start
  if(real) {
    let mf
    stop=()=>mf?.dispose()
    start=async()=>{
      await stop()
      mf=new Miniflare(convertV4MiniflareOptions({resourcePersistencePath:dir,cf:false,logRequests:false,workers:[{name:'limits',compatibilityDate:'2026-08-01',
        modules:[['worker',WORKER],['desk',desk],['limits',limits]].map(([x,contents])=>({type:'ESModule',path:x+'.mjs',contents})),durableObjects:{BOX:{className:'Box',useSQLite:true}}}]}))
      await mf.ready
    }
    ask=async m=>{ const r=await mf.dispatchFetch('http://x/',{method:'POST',body:JSON.stringify(m)}), x=await r.json(); if(r.status!==200) throw Error(x.error); return x }
  } else {
    await writeFile(join(dir,'limits.mjs'),limits); await writeFile(join(dir,'desk.mjs'),desk)
    const {Desk}=await import(pathToFileURL(join(dir,'desk.mjs')).href)
    let sql, box
    stop=()=>{ sql?.close(); sql=null }
    start=()=>{
      stop()
      sql=new DatabaseSync(join(dir,'db'))
      sql.exec('PRAGMA synchronous=OFF')
      const db={all:(q,...a)=>sql.prepare(q).all(...a).map(x=>({...x})),one:(q,...a)=>db.all(q,...a)[0]??null,run:(q,...a)=>{ sql.prepare(q).run(...a) },
        whole:f=>{ sql.exec('BEGIN'); try { const x=f(); sql.exec('COMMIT'); return x } catch(e) { sql.exec('ROLLBACK'); throw e } }}
      box=new Desk(db)
    }
    ask=async m=>box.act(structuredClone(m))
  }
  await start()
  t.after(async()=>{ await stop(); await rm(dir,{recursive:true,force:true}) })
  const d={
    restart:start, now:()=>now, go:ms=>{ now+=ms },
    send:(from,to,x={})=>ask({op:'send',now,key:'k'+ ++n,from,to:[to].flat(),body:'虚构留言',wants:'note',reply:null,forward:null,hands:0,auto:null,...x}),
    rule:(by,rule)=>ask({op:'rule',now,by,rule}), history:by=>ask({op:'history',now,by}), sql:q=>ask({op:'sql',q}),
    drop:before=>ask({op:'drop',now,before}),
    allow:async(...pairs)=>{ for(const [sender,receiver] of pairs) await ask({op:'right',now,sender,receiver}) },
    count:async t=>(await ask({op:'sql',q:'SELECT count(*) AS n FROM '+t}))[0].n}
  return d
}
export {DESK}
