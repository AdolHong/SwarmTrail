/** Offline only. The operator supplies stopped, self-contained SQLite files
 * in a trusted private directory. Never open a live emulator or issue grants. */
import {DatabaseSync} from 'node:sqlite'
import {lstatSync,readFileSync,writeFileSync,linkSync,mkdtempSync,rmSync} from 'node:fs'
import {dirname,join} from 'node:path'
import {pathToFileURL} from 'node:url'
import {inspectWindow} from '../src/studio-store.mjs'

function requireSafe(ok) {
  if(!ok) throw new Error('unsafe_snapshot')
}
const stat=file=>lstatSync(file,{throwIfNoEntry:false})
function standalone(file) {
  for(const suffix of ['-wal','-shm','-journal']) requireSafe(!stat(file+suffix))
}

function inspect(file,reader) {
  standalone(file)
  const info=stat(file)
  requireSafe(info?.isFile() && info.nlink===1)
  const bytes=readFileSync(file)
  // Reject WAL mode even if the sidecars have gone. A read-only SQLite
  // connection could otherwise create shared memory during preflight.
  requireSafe(bytes[18]===1 && bytes[19]===1)
  const db=new DatabaseSync(file,{readOnly:true})
  try {
    const flags=inspectWindow({exec:q=>db.prepare(q).all()},reader)
    const rows=db.prepare('PRAGMA integrity_check').all()
    requireSafe(rows.length===1 && rows[0].integrity_check==='ok')
    requireSafe(!flags.has('closed') && !flags.has('draining'))
    return {bytes,end:Number(flags.get('window_end')),info}
  } finally { db.close() }
}

export function windowState([action,reader,source,current,target,...extra]) {
  requireSafe(!extra.length && source && (action==='check' && current===undefined ||
    action==='restore' && current && target))
  const copy=inspect(source,reader)
  if(action==='check') return requireSafe(Date.now()<copy.end)
  // A good but older copy cannot establish whether access has since changed.
  const latest=inspect(current,reader)
  requireSafe(copy.info.dev!==latest.info.dev || copy.info.ino!==latest.info.ino)
  requireSafe(copy.bytes.equals(latest.bytes) && !stat(target))
  standalone(target)
  requireSafe(Date.now()<copy.end)
  const staging=mkdtempSync(join(dirname(target),'.restore-'))
  try {
    const file=join(staging,'copy')
    writeFileSync(file,copy.bytes,{mode:0o600,flag:'wx',flush:true})
    requireSafe(readFileSync(file).equals(copy.bytes) && Date.now()<copy.end)
    linkSync(file,target) // Publish complete data only, without replacing anything.
  } finally { rmSync(staging,{recursive:true,force:true}) }
}

if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  try {
    windowState(process.argv.slice(2))
    console.log('M2 · 离线核验通过，未启动服务。')
  } catch {
    console.error('未通过离线核验。业务状态或结构无法识别时请保留原件和伴随日志，用原写入版本核对，勿重建或重发。请核对版本、期限、最新副本和空目标。')
    process.exitCode=1
  }
}
