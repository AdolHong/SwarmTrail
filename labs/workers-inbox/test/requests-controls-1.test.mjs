/** Failure controls. One rule is taken out of a copy of the gateway, and the same orders have to notice. See requests-case.mjs. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {SMALL,all,changed,orders} from './requests-case.mjs'
import {service} from './issued-service.mjs'

for(const [name,...pairs] of [
  ['a withdrawal leaves waiting requests',["this.run(\"UPDATE requests SET state='stopped',at=? WHERE right=? AND state='waiting'\",now,right.id)",'']],
  ['a second number takes over',["if(r.state==='waiting') {","if(r.state==='waiting' || r.state==='permitted') {"]]])
  test('without the rule: '+name,async t=>assert.ok((await all(await service(t,changed(...pairs)),orders(SMALL).filter((_,i)=>i%5===0).concat([['allow','request','allow','sign','disallow','one']]))).length>0))
