/** Failure controls. One rule is taken out of a copy of the gateway, and the same orders have to notice. See requests-case.mjs. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {SMALL,all,changed,orders} from './requests-case.mjs'
import {service} from './issued-service.mjs'

for(const [name,...pairs] of [
  ['let go without a signature',["check(this.one(\"SELECT 1 FROM deliveries WHERE seq=? AND endpoint=? AND state='acked'\",n.seq,me.id),409,'not_signed')",'']],
  ['a missing right is not looked at',["may:to.filter(id=>right[id])","may:to"]],
  ['given twice makes two rights',["if(!this.right(m.sender,me.id,m.kind)) {","this.run('UPDATE rights SET ended=? WHERE ended IS NULL',now); {"]]])
  test('without the rule: '+name,async t=>assert.ok((await all(await service(t,changed(...pairs)),orders(SMALL).filter((_,i)=>i%5===0).concat([['allow','request','allow','sign','disallow','one']]))).length>0))
