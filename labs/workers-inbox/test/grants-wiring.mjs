/** How the grants go into the mailbox, tried out on a copy of it in the tests. ../GRANTS.md says the same in words. Until the protocol of
 * the Connector is settled the mailbox itself stays as it is, and a rehearsal runs on this copy. */
import {readFileSync} from 'node:fs'

const LAB=new URL('..',import.meta.url)
export function wired() {
  let text=readFileSync(new URL('src/mailbox.mjs',LAB),'utf8')
  const put=(a,b)=>{ if(text.split(a).length!==2) throw Error('the mailbox has changed: '+a); text=text.replace(a,()=>b) }
  put("sameVersion,stamped} from './shared.mjs'","sameVersion,stamped} from './shared.mjs'\nimport {Grants,OPERATIONS} from './grants.mjs'")
  // One storage, one transaction: what the grants write belongs to the step of the letter.
  put("  all(q,...args) { return [","  get grants() { return this.held??=new Grants({all:(q,...a)=>this.all(q,...a),run:(q,...a)=>this.run(q,...a),whole:f=>this.whole(f)}) }\n  all(q,...args) { return [")
  put("tries (endpoint TEXT NOT NULL, at INTEGER NOT NULL);`)","tries (endpoint TEXT NOT NULL, at INTEGER NOT NULL);`)\n    this.grants.create()")
  put("e.key,+(e.id===p.issuer))\n","e.key,+(e.id===p.issuer))\n      this.grants.open(p.id,p.endpoints.map(e=>e.id),[p.conversation.id],Date.now())\n")
  // A letter: in the step that stores it.
  put("      const to=this.endpoints().filter(e=>e.id!==me.id && !e.revoked)\n      check(to.length,409,'no_recipient')",
    `      const near=this.endpoints().filter(e=>e.id!==me.id && !e.revoked), space=this.one('SELECT id FROM pairing').id
      check(near.length,409,'no_recipient')
      const to=near.filter(e=>this.grants.answer({space,subject:me.id,object:e.id,action:'contact',resource:m.conversation}).allowed)
      check(to.length,403,'no_grant')`)
  put("for(const e of to) this.run(\"INSERT INTO deliveries VALUES(?,?,'waiting',NULL,NULL)\",seq,e.id)",
    `for(const e of to) {
        this.run("INSERT INTO deliveries VALUES(?,?,'waiting',NULL,NULL)",seq,e.id)
        this.grants.take({do:'use',at:now,by:me.id,use:m.key+':'+e.id+':note',ask:{space,subject:me.id,object:e.id,action:'contact',resource:m.conversation},until:now+m.ttl*1000})
      }`)
  // Signed, or taken back: in the step that says so.
  put("      this.settle(seq,at)\n    }\n    return [",
    `      const n=this.one('SELECT op,endpoint FROM notes WHERE seq=?',seq), use=n.op+':'+endpoint+':note'
      if(state==='acked') this.grants.take({do:'deliver',at,by:endpoint,use})
      if(state==='cancelled') this.grants.take({do:'cancel',at,by:n.endpoint,use})
      this.settle(seq,at)
    }
    return [`)
  put("      const changed=this.end([...to,...from],'stopped',now)","      const changed=this.end([...to,...from],'stopped',now)\n      this.grants.take({do:'remove',at:now,by:'owner',who:e.id})")
  put("this.run('UPDATE pairing SET digest=NULL,code=NULL,purged=1')","this.run('UPDATE pairing SET digest=NULL,code=NULL,purged=1')\n        this.grants.clear()")
  put("    const seqs='(SELECT seq FROM notes '+which+' LIMIT '+CHUNK+')'\n",
    "    const seqs='(SELECT seq FROM notes '+which+' LIMIT '+CHUNK+')'\n    this.grants.forget(this.all(`SELECT n.op||':'||d.endpoint||':note' AS id FROM deliveries d JOIN notes n ON n.seq=d.seq WHERE d.seq IN `+seqs,...args).map(x=>x.id))\n")
  put("'revoke','recode'].includes(m.op),400,'bad_operation')\n        const result=await this[m.op](me,m,now)",
    "'revoke','recode',...OPERATIONS].includes(m.op),400,'bad_operation')\n        const result=OPERATIONS.includes(m.op)?this.grants.operate(p.id,me.id,m,now):await this[m.op](me,m,now)")
  return text
}
export const modules=()=>[...['issued-worker','grants','shared'].map(n=>({type:'ESModule',path:'src/'+n+'.mjs'})),{type:'ESModule',path:'src/mailbox.mjs',contents:wired()}]
