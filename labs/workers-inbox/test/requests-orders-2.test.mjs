/** See requests-case.mjs. */
import {test} from 'node:test'
import {half} from './requests-case.mjs'

test('every order of giving, asking, signing, withdrawing and two programs letting it go: second half',t=>half(t,1))
