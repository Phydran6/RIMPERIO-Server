// ==============================================================================
// Datei:        server/frontend/tests/mdmBeta.test.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2027.01.01.22.40.00
// Beschreibung: Tests für utils/mdmBeta.js
// ==============================================================================
import test from 'node:test'
import assert from 'node:assert/strict'
import { isBeta } from '../src/utils/mdmBeta.js'

test('MDM RIMPERIO ist bis 2.0.0 eine Beta', () => {
  assert.deepEqual(['1.18.0', '1.19.0', '2.0.0', '10.0.0', '', null].map(isBeta), [true, true, false, false, false, false])
})
