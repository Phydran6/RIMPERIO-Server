// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2027.01.01.14.20.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Inhalt des Handbuchs (Hilfe -> Handbuch).
//
// Die Dateien unter ./files sind eine Kopie der Dokumentation aus dem
// Repository (docs/ und einige README-Dateien). Maßstab bleibt docs/ - nach
// einer Aenderung dort: bash scripts/handbook.sh sync (die CI prueft das).
//
// Adressen im Handbuch: /help/docs/<slug>
//   README.md                -> uebersicht
//   docs/README.md           -> (leer, Startseite)
//   docs/backup/README.md    -> backup
//   docs/backup/jobs.md      -> backup/jobs
//   agent/logship/README.md  -> agent/logship
// ==============================================================================

import { plainText, slugify } from '../utils/markdown'

const REPO = 'https://github.com/Phydran6/RIMPERIO-Server'

const raw = import.meta.glob('./files/**/*.md', { query: '?raw', import: 'default', eager: true })

export function slugFor(path) {
  if (path === 'README.md') return 'uebersicht'
  let p = path.replace(/^docs\//, '')
  if (p === 'README.md') return ''
  p = p.replace(/\/README\.md$/, '').replace(/\.md$/, '')
  return p
}

// Bereiche in der linken Leiste - nach der ersten Pfadstufe
const GROUPS = [
  { key: 'start', title: 'Start', match: s => s === '' || s === 'uebersicht' },
  { key: 'install', title: 'Einrichten', match: s => /^(install|tenants|cluster|concept)(\/|$)/.test(s) },
  { key: 'operate', title: 'Betrieb & Updates', match: s => /^(operate|updates|security)(\/|$)/.test(s) },
  { key: 'rmm', title: 'Geräte & Fernwartung', match: s => /^(rmm|agent|dbserver)(\/|$)/.test(s) },
  { key: 'mdm', title: 'Mobilgeräte', match: s => /^mdm(\/|$)/.test(s) },
  { key: 'backup', title: 'Backup', match: s => /^backup(\/|$)/.test(s) },
  { key: 'integrations', title: 'Integrationen & API', match: s => /^(integrations|api)(\/|$)/.test(s) },
  { key: 'license', title: 'Lizenz & Abrechnung', match: s => /^(license|licensing)(\/|$)/.test(s) },
  { key: 'changes', title: 'Neuerungen', match: s => /^changelog(\/|$)/.test(s) },
  { key: 'tech', title: 'Technik', match: () => true },
]

// Reihenfolge innerhalb eines Bereichs: README (Ueberblick) zuerst, dann nach Titel
const ORDER = ['', 'uebersicht', 'install', 'install/requirements', 'install/iso', 'install/modules', 'tenants', 'cluster', 'operate', 'updates', 'security/release-signing', 'security/hostd', 'security/userns', 'security/terminal', 'security/openbao', 'rmm', 'agent', 'dbserver',
  'backup', 'backup/jobs', 'backup/restore', 'backup/hidrive', 'backup/cloud', 'integrations', 'api', 'license', 'licensing', 'changelog', 'changelog/releases']

function titleOf(text, slug) {
  const m = String(text).match(/^#\s+(.+)$/m)
  return m ? plainText(m[1]).trim() : (slug || 'Dokumentation')
}

export const pages = Object.entries(raw).map(([key, text]) => {
  const path = key.replace(/^\.\/files\//, '')
  const slug = slugFor(path)
  return { path, slug, text, title: titleOf(text, slug) }
})

const bySlug = new Map(pages.map(p => [p.slug, p]))
const byPath = new Map(pages.map(p => [p.path, p]))

export const getPage = slug => bySlug.get(slug ?? '')

export const groups = GROUPS.map(g => ({ ...g, pages: [] }))
for (const p of pages) groups.find(g => g.match(p.slug)).pages.push(p)
for (const g of groups) {
  g.pages.sort((a, b) => {
    const ia = ORDER.indexOf(a.slug); const ib = ORDER.indexOf(b.slug)
    if (ia !== -1 || ib !== -1) return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib)
    return a.title.localeCompare(b.title, 'de')
  })
}

function normalize(base, rel) {
  const parts = base.split('/').slice(0, -1)
  for (const seg of rel.split('/')) {
    if (seg === '..') parts.pop()
    else if (seg && seg !== '.') parts.push(seg)
  }
  return parts.join('/')
}

/** Link aus einer Datei aufloesen: Handbuch-Seite, sonst GitHub, sonst extern. */
export function linkResolver(fromPath) {
  return href => {
    if (!href) return null
    if (/^(https?:|mailto:)/i.test(href)) return { href, external: true }
    if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return null                 // javascript: & Co.
    if (href.startsWith('#')) return { href: `/help/docs/${slugFor(fromPath)}${href}`, external: false }
    const [file, hash] = href.split('#')
    let target = normalize(fromPath, decodeURIComponent(file))
    if (byPath.has(target + '/README.md')) target += '/README.md'
    const page = byPath.get(target)
    if (page) return { href: `/help/docs/${page.slug}${hash ? '#' + hash : ''}`, external: false }
    return { href: `${REPO}/${/\.[a-z0-9]+$/i.test(target) ? 'blob' : 'tree'}/main/${target}`, external: true }
  }
}

// Suchindex: je Abschnitt (Ueberschrift) ein Eintrag
let index = null
function buildIndex() {
  index = []
  for (const p of pages) {
    let cur = { page: p, heading: p.title, anchor: '', text: [] }
    const push = () => { if (cur.text.length || cur.anchor) index.push({ ...cur, body: cur.text.join(' ') }) }
    const ids = new Map()
    let inCode = false
    for (const line of p.text.split('\n')) {
      if (/^\s*(```|~~~)/.test(line)) inCode = !inCode
      const h = !inCode && line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/)
      if (h) {
        push()
        let id = slugify(h[2])
        const n = ids.get(id) || 0
        ids.set(id, n + 1)
        if (n) id = `${id}-${n}`
        cur = { page: p, heading: plainText(h[2]), anchor: h[1].length === 1 ? '' : id, text: [] }
      } else if (line.trim()) {
        cur.text.push(plainText(line.replace(/^[\s>*+-]+|\|/g, ' ')).replace(/\*\*|__/g, '').replace(/\s+/g, ' ').trim())
      }
    }
    push()
  }
}

/** Volltextsuche: alle Woerter muessen vorkommen; Treffer in Ueberschriften zuerst. */
export function search(query, limit = 40) {
  const words = String(query || '').toLowerCase().split(/\s+/).filter(w => w.length > 1)
  if (!words.length) return []
  if (!index) buildIndex()
  const hits = []
  for (const e of index) {
    const head = (e.page.title + ' ' + e.heading).toLowerCase()
    const body = e.body.toLowerCase()
    if (!words.every(w => head.includes(w) || body.includes(w))) continue
    const score = words.reduce((s, w) => s + (e.heading.toLowerCase().includes(w) ? 5 : 0) + (head.includes(w) ? 2 : 0), 0)
    const pos = Math.max(0, body.indexOf(words[0]))
    const start = Math.max(0, pos - 60)
    const snippet = (start ? '… ' : '') + e.body.slice(start, start + 180) + (e.body.length > start + 180 ? ' …' : '')
    hits.push({ score, page: e.page, heading: e.heading, anchor: e.anchor, snippet })
  }
  return hits.sort((a, b) => b.score - a.score).slice(0, limit)
}
