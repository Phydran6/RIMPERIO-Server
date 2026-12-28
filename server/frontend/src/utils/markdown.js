// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.12.28.18.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Kleiner Markdown-Renderer fuer das Handbuch.
//
// Kann, was die Dokumentation unter docs/ benutzt: Ueberschriften (mit Anker
// wie bei GitHub), Absaetze, Listen (auch verschachtelt), Tabellen, Code-
// Bloecke, Zitate/Hinweise, Trennlinien, fett, kursiv, Code, Links.
//
// Sicher: Jeder Text wird zuerst maskiert, HTML aus den Dateien kommt nie
// ungefiltert durch. Links laufen ueber resolveLink() - nur http(s), mailto
// und Pfade innerhalb des Handbuchs werden zu klickbaren Links.
// ==============================================================================

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
export const escapeHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ESC[c])

// Anker wie GitHub: klein, ohne Satzzeichen, Leerzeichen -> Bindestrich
export function slugify(text) {
  return plainText(text).toLowerCase().trim()
    .replace(/[^\p{L}\p{N}\- ]/gu, '')
    .replace(/ /g, '-')
}

// Markdown-Zeichen aus einer Zeile entfernen (fuer Anker und Suche)
export function plainText(text) {
  return String(text ?? '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/\*([^*]+)\*/g, '$1')
}

const emphasis = s => s
  .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/__(.+?)__/g, '<strong>$1</strong>')
  .replace(/(^|[^*\w])\*(?!\s)([^*]+?)\*(?!\w)/g, '$1<em>$2</em>')
  .replace(/~~(.+?)~~/g, '<del>$1</del>')

function inline(text, ctx) {
  const codes = []
  let s = String(text).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000` })
  const links = []
  // Bilder fallen weg (das Handbuch zeigt nur Text), Links merken
  s = s.replace(/!\[([^\]]*)\]\(([^)\s]*)[^)]*\)/g, '')
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (_, label, href) => {
    links.push({ label, href }); return `\u0001${links.length - 1}\u0001`
  })
  s = s.replace(/<(https?:\/\/[^>\s]+)>/g, (_, href) => { links.push({ label: href, href }); return `\u0001${links.length - 1}\u0001` })
  s = emphasis(escapeHtml(s))
  s = s.replace(/\u0001(\d+)\u0001/g, (_, i) => {
    const { label, href } = links[Number(i)]
    const target = ctx.resolveLink ? ctx.resolveLink(href) : (/^https?:/i.test(href) ? { href, external: true } : null)
    // Code im Linktext steht hier noch als Platzhalter - den ersetzt der letzte Schritt.
    const inner = emphasis(escapeHtml(label))
    if (!target || !target.href) return inner
    const attrs = target.external ? ' target="_blank" rel="noopener noreferrer"' : ' data-internal="1"'
    return `<a href="${escapeHtml(target.href)}" class="link"${attrs}>${inner}</a>`
  })
  s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${escapeHtml(codes[Number(i)])}</code>`)
  return s
}

const RE_FENCE = /^\s*(```|~~~)\s*([\w+-]*)\s*$/
const RE_HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/
const RE_HR = /^\s*([-*_])(\s*\1){2,}\s*$/
const RE_LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/
const RE_TABLE_SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/

const indentOf = line => line.match(/^\s*/)[0].replace(/\t/g, '    ').length
// Folgezeile eines Listenpunkts, die nur seinen Text fortsetzt
const isText = (line, next) => line.trim() && ![RE_FENCE, RE_HEADING, RE_HR, RE_LIST, /^\s*>/].some(re => re.test(line)) &&
  !(line.includes('|') && RE_TABLE_SEP.test(next ?? ''))
const cells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'))

function blocks(lines, ctx) {
  const out = []
  let i = 0
  const para = []
  const flush = () => {
    if (!para.length) return
    // Erst zusammensetzen: Hervorhebungen und Links gehen auch ueber Zeilen.
    out.push(`<p>${inline(para.map(l => l.trim()).join(' '), ctx)}</p>`)
    para.length = 0
  }
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { flush(); i++; continue }

    const fence = line.match(RE_FENCE)
    if (fence) {
      flush()
      const body = []
      const inset = new RegExp(`^ {0,${indentOf(line)}}`)
      i++
      while (i < lines.length && !RE_FENCE.test(lines[i])) body.push(lines[i++].replace(inset, ''))
      i++
      out.push(`<pre class="md-code"><code>${escapeHtml(body.join('\n'))}</code></pre>`)
      continue
    }
    const h = line.match(RE_HEADING)
    if (h) {
      flush()
      const level = h[1].length
      let id = slugify(h[2])
      const n = ctx.ids.get(id) || 0
      ctx.ids.set(id, n + 1)
      if (n) id = `${id}-${n}`
      ctx.headings.push({ level, id, text: plainText(h[2]) })
      out.push(`<h${level} id="${escapeHtml(id)}" class="md-h${level}">${inline(h[2], ctx)}</h${level}>`)
      i++
      continue
    }
    if (RE_HR.test(line) && !para.length) { flush(); out.push('<hr>'); i++; continue }
    if (/^\s*>/.test(line)) {
      flush()
      const inner = []
      while (i < lines.length && /^\s*>/.test(lines[i])) inner.push(lines[i++].replace(/^\s*>\s?/, ''))
      out.push(`<blockquote class="md-note">${blocks(inner, ctx)}</blockquote>`)
      continue
    }
    if (line.includes('|') && i + 1 < lines.length && RE_TABLE_SEP.test(lines[i + 1])) {
      flush()
      const head = cells(line)
      const align = cells(lines[i + 1]).map(c => (c.startsWith(':') && c.endsWith(':') ? 'center' : c.endsWith(':') ? 'right' : ''))
      i += 2
      const rows = []
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]))
      const td = (tag, c, k) => `<${tag}${align[k] ? ` style="text-align:${align[k]}"` : ''}>${inline(c, ctx)}</${tag}>`
      out.push('<div class="md-table"><table class="table"><thead><tr>' + head.map((c, k) => td('th', c, k)).join('') +
        '</tr></thead><tbody>' + rows.map(r => '<tr>' + head.map((_, k) => td('td', r[k] ?? '', k)).join('') + '</tr>').join('') +
        '</tbody></table></div>')
      continue
    }
    const li = line.match(RE_LIST)
    if (li && !para.length) {
      flush()
      const base = indentOf(line)
      const ordered = /\d/.test(li[2])
      const items = []
      while (i < lines.length) {
        const l = lines[i]
        const m = l.match(RE_LIST)
        if (m && indentOf(l) === base) {
          items.push([m[3]])
          i++
          continue
        }
        if (!l.trim()) {
          // Leerzeile: Liste geht weiter, wenn danach eingerueckt oder ein weiterer Punkt kommt
          const next = lines[i + 1]
          if (next !== undefined && next.trim() && (indentOf(next) > base || (RE_LIST.test(next) && indentOf(next) === base))) {
            items[items.length - 1].push('')
            i++
            continue
          }
          break
        }
        if (indentOf(l) > base) { items[items.length - 1].push(l.slice(Math.min(indentOf(l), base + 2))); i++; continue }
        break
      }
      const tag = ordered ? 'ol' : 'ul'
      out.push(`<${tag}>` + items.map(it => {
        let [first, ...rest] = it
        while (rest.length && isText(rest[0], rest[1])) first += ' ' + rest.shift().trim()
        const nested = rest.some(r => r.trim()) ? blocks(rest, ctx) : ''
        return `<li>${inline(first, ctx)}${nested}</li>`
      }).join('') + `</${tag}>`)
      continue
    }
    para.push(line)
    i++
  }
  flush()
  return out.join('\n')
}

/**
 * Markdown -> HTML. Gibt auch die Ueberschriften zurueck (Inhaltsverzeichnis).
 * @param {string} text
 * @param {{resolveLink?: (href: string) => ({href: string, external: boolean} | null)}} opts
 */
export function renderMarkdown(text, opts = {}) {
  const ctx = { resolveLink: opts.resolveLink, ids: new Map(), headings: [] }
  const html = blocks(String(text ?? '').replace(/\r\n?/g, '\n').split('\n'), ctx)
  return { html, headings: ctx.headings }
}
