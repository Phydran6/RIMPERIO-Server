// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.12.28.18.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Tests des Markdown-Renderers, auch über alle Kapitel des Handbuchs.
//               Ohne Pakete: npm test (node --test) in server/frontend.
// ==============================================================================
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { renderMarkdown } from '../src/utils/markdown.js'

const FILES = fileURLToPath(new URL('../src/handbook/files/', import.meta.url))
const html = text => renderMarkdown(text, { resolveLink: href => ({ href, external: false }) }).html

test('Link mit Code im Text', () => {
  assert.match(html('Leg [`a.py`](a.py) und `b` dazu.'), /<a [^>]*href="a\.py"[^>]*><code>a\.py<\/code><\/a> und <code>b<\/code>/)
  assert.match(html('`x` in [**fett** und `y<z`](#q)'), /<code>x<\/code> in <a [^>]*><strong>fett<\/strong> und <code>y&lt;z<\/code><\/a>/)
})

test('Hervorhebung und Link über einen Zeilenumbruch', () => {
  assert.equal(html('*eins\nzwei* und **drei\nvier**'), '<p><em>eins zwei</em> und <strong>drei vier</strong></p>')
  assert.match(html('siehe [die\nAnleitung](x.md)'), /<a [^>]*>die Anleitung<\/a>/)
})

test('Listenpunkt über mehrere Zeilen bleibt ein Absatz', () => {
  assert.equal(html('- eins\n  weiter\n- zwei'), '<ul><li>eins weiter</li><li>zwei</li></ul>')
  assert.equal(html('1. **eins\n   weiter**\n   - innen\n     mehr'),
    '<ol><li><strong>eins weiter</strong><ul><li>innen mehr</li></ul></li></ol>')
})

test('Code-Block, Tabelle und Absatz im Listenpunkt bleiben eigene Blöcke', () => {
  assert.equal(html('1. Text:\n   ```bash\n   ls\n   ```\n\n   Danach.'),
    '<ol><li>Text:<pre class="md-code"><code>ls</code></pre>\n<p>Danach.</p></li></ol>')
  assert.match(html('- Text\n  | a | b |\n  |---|---|\n  | 1 | 2 |'), /^<ul><li>Text<div class="md-table">/)
})

test('HTML aus den Dateien kommt nie durch', () => {
  assert.doesNotMatch(html('[`<img src=x>`](a) <b>x</b>\n- <i>\n  <script>'), /<(img|b|i|script)[ >]/)
})

test('alle Kapitel: keine leeren Code-Felder, keine rohen Sternchen', () => {
  const bad = []
  for (const name of readdirSync(FILES, { recursive: true }).filter(n => n.endsWith('.md'))) {
    const out = html(readFileSync(join(FILES, name), 'utf8'))
    if (/<code><\/code>/.test(out)) bad.push(`${name}: leeres Code-Feld`)
    const text = out.replace(/<pre[\s\S]*?<\/pre>|<code>[\s\S]*?<\/code>/g, '')
    for (const m of text.matchAll(/.{0,40}\*\*.{0,40}/g)) bad.push(`${name}: ${m[0]}`)
  }
  assert.deepEqual(bad, [])
})
