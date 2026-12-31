// ==============================================================================
// Datei:        server/frontend/tests/live.test.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
// Beschreibung: Tests für utils/live.js (Live zusehen)
// ==============================================================================
import test from 'node:test'
import assert from 'node:assert/strict'
import { MAX_LINES, follow, liveFacts, liveSize, mergeLines } from '../src/utils/live.js'

test('Größen', () => {
  assert.deepEqual([0, 999, 1500, 84e6, 250e6, 2.5e12].map(liveSize), ['0 B', '999 B', '1,5 KB', '84,0 MB', '250 MB', '2500 GB'])
  assert.equal(liveFacts({ open: true, done: 3, total: 80, bytes: 1.2e9, rate: 4.5e6 }), '3 von 80 · 1,2 GB · 4,5 MB/s')
  assert.equal(liveFacts({ open: false, bytes: null, rate: 5 }), '')
})

test('Zeilen kommen dazu oder ersetzen alles', () => {
  const old = [{ text: 'a' }]
  assert.deepEqual(mergeLines(old, { reset: false, lines: [{ text: 'b' }] }).map(l => l.text), ['a', 'b'])
  assert.equal(mergeLines(old, { reset: false, lines: [] }), old)
  assert.deepEqual(mergeLines(old, { reset: true, lines: [] }), [])
  assert.equal(mergeLines(Array(MAX_LINES).fill({}), { reset: false, lines: [{}, {}] }).length, MAX_LINES)
})

test('Vom wartenden zum laufenden Vorgang', () => {
  const runs = [{ id: 'run:1', open: true, about: ['mdm:7'] }, { id: 'run:2', open: true, about: ['mdm:8'] }]
  assert.equal(follow(runs, 'run:2', ['mdm:8']), 'run:2')
  assert.equal(follow(runs, 'phone:5', ['mdm:8']), 'run:2')
  assert.equal(follow(runs, 'phone:5', ['mdm:9']), '')
  assert.equal(follow(runs, ''), '')
})
