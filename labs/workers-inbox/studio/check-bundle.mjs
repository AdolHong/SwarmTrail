// Only called with disposable private copies. SQLite may update shared memory
// on a read-only open. No migrations, startup, checkpoint or journal removal.
import {DatabaseSync} from 'node:sqlite'
import {readFileSync} from 'node:fs'
import {inspectWindow} from '../src/studio-store.mjs'

try {
  const {files,space,end,nonce}=JSON.parse(readFileSync(0,'utf8'))
  if(files.length!==3) throw Error()
  for(const [index,file] of files.entries()) {
    const db=new DatabaseSync(file,{readOnly:true})
    try {
      const exec=q=>db.prepare(q).all()
      const rows=exec('PRAGMA integrity_check')
      if(rows.length!==1 || rows[0].integrity_check!=='ok') throw Error()
      if(index===0) {
        const flags=inspectWindow({exec})
        if(flags.get('space')!==space || flags.get('window_end')!==end ||
           flags.get('draining')!==nonce || flags.has('closed') || Date.now()>=end ||
           exec("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").length) throw Error()
      } else {
        const tables=exec("SELECT name FROM sqlite_master WHERE type='table'")
        if(tables.length!==1 || tables[0].name!=='_cf_ALARM') throw Error()
      }
    } finally { db.close() }
  }
} catch { process.exitCode=1 }
