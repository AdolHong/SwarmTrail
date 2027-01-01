/** See requests-case.mjs. */
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {all,half,orders} from './requests-case.mjs'
import {service} from './issued-service.mjs'

test('every order of giving, asking, signing, withdrawing and two programs letting it go: first half',t=>half(t,0))

test('withdrawn and given again, in every order',async t=>{
  const s=await service(t)
  // Withdrawn and given again: the old letter stays as it was, whatever the order.
  assert.deepEqual(await all(s,orders(['disallow','allow again','sign','one']).map(o=>['allow','request',...o])),[])
})
