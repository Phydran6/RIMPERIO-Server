// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.12.28.06.40.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - gemeinsame Helfer der Seiten unter "Mobilgeraete"
// ==============================================================================

import { tenantHeaders } from '../stores/auth'

export const COMPLIANCE = {
  ok: ['badge-success', 'in Ordnung'], grace: ['badge-warning', 'Frist läuft'],
  violation: ['badge-danger', 'Verstoß'], unknown: ['badge-neutral', 'unbekannt'],
}
export const SYSTEM = { apple: 'iPhone und iPad', android: 'Android', any: 'alle' }
export const PLATFORM = { ios: 'iPhone', ipados: 'iPad', android: 'Android' }
export const DEVICE_STATUS = {
  enrolled: 'badge-success', pending: 'badge-primary', wiping: 'badge-warning', wiped: 'badge-neutral', unenrolled: 'badge-neutral',
}
// Stand einer Richtlinie oder App auf einem Gerät
export const STATE = {
  installed: ['badge-success', 'installiert'], pending: ['badge-primary', 'unterwegs'], partial: ['badge-warning', 'teilweise'],
  failed: ['badge-danger', 'fehlgeschlagen'], skipped: ['badge-neutral', 'passt nicht'], removing: ['badge-primary', 'wird entfernt'],
  installing: ['badge-primary', 'wird installiert'], prompting: ['badge-warning', 'wartet auf die Person'],
  missing: ['badge-warning', 'fehlt'], unmanaged: ['badge-neutral', 'privat'],
}
export const COMMAND = {
  queued: ['badge-neutral', 'wartet'], sent: ['badge-primary', 'zugestellt'], notnow: ['badge-warning', 'Gerät gesperrt – später'],
  approval: ['badge-warning', 'wartet auf Freigabe'], done: ['badge-success', 'erledigt'], error: ['badge-danger', 'Fehler'],
  canceled: ['badge-neutral', 'abgebrochen'],
}
export const INTENT = { required: 'Pflicht', available: 'freiwillig', remove: 'entfernen' }

// Wie weit ist ein eingeladenes Gerät? (progress.level einer Einladung)
export const PROGRESS = { none: 'badge-neutral', info: 'badge-primary', ok: 'badge-success', error: 'badge-danger' }

export const badge = (map, key) => map[key] || ['badge-neutral', key || '–']

/** Kurzfassung der Zuweisungen: "Alle Geräte, ohne Lager". */
export function assignText(list) {
  if (!list?.length) return 'nicht zugewiesen'
  const yes = list.filter(a => a.mode !== 'exclude').map(a => a.name + (a.intent && a.intent !== 'required' ? ` (${INTENT[a.intent]})` : ''))
  const no = list.filter(a => a.mode === 'exclude').map(a => a.name)
  return (yes.join(', ') || 'niemand') + (no.length ? ` – ohne ${no.join(', ')}` : '')
}

/** Datei als Base64 (ohne den Kopf "data:…"). */
export function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '')
    reader.onerror = () => reject(new Error('Die Datei ist nicht lesbar.'))
    reader.readAsDataURL(file)
  })
}

/** Datei vom Server holen (mit Anmeldung) und speichern. */
export async function download(auth, url, fallback, options = {}) {
  const res = await fetch(url, { ...options, headers: { ...tenantHeaders(), Authorization: `Bearer ${auth.token}`, ...options.headers } })
  if (!res.ok) {
    let text = `HTTP ${res.status}`
    try { text = (await res.json()).detail || text } catch { /* keine Erklärung */ }
    throw new Error(text)
  }
  const name = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || fallback
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await res.blob())
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(link.href), 5000)
  return name
}

/** Datei roh hochladen: der Rumpf ist die Datei selbst. onProgress bekommt Prozent. */
export function sendFile(auth, url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    for (const [k, v] of Object.entries(tenantHeaders())) xhr.setRequestHeader(k, v)
    xhr.setRequestHeader('Authorization', `Bearer ${auth.token}`)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = e => { if (onProgress && e.lengthComputable) onProgress(Math.round(e.loaded / e.total * 100)) }
    xhr.onerror = () => reject(new Error('Die Übertragung ist abgebrochen.'))
    xhr.onload = () => {
      let data = null
      try { data = JSON.parse(xhr.responseText) } catch { /* keine JSON-Antwort */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data)
      else reject(new Error((typeof data?.detail === 'string' && data.detail) || (xhr.status === 413 ? 'Die Datei ist zu groß.' : `HTTP ${xhr.status}`)))
    }
    xhr.send(file)
  })
}

/** Kennung eines Bausteins - andere Bausteine derselben Richtlinie verweisen darauf. */
export const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), b => b.toString(16).padStart(2, '0')).join('')

/** Sicherungen: alles einschalten, was geht. `kinds` nennt der Server (/api/mdm/backups). */
export const everything = kinds => ({ app_backup: true, backup_files: true, backup_media: true, backup_all_files: true, backup_data: kinds.map(k => k.key) })
/** Was davon noch aus ist, in Worten. */
export const backupGaps = (s, kinds) => [!s.app_backup && 'Apps', !s.backup_files && 'Dateien der Apps', !s.backup_media && !s.backup_all_files && 'Bilder und Videos', !s.backup_all_files && 'alle übrigen Dateien',
  ...kinds.filter(k => !(s.backup_data || []).includes(k.key)).map(k => k.label)].filter(Boolean)
/** Dazu fehlt am Handy noch das Ja der Person. `d` ist eine Zeile aus /api/mdm/backups. */
export const backupConsent = d => [...d.data.filter(k => k.state === 'grant').map(k => k.label), d.media.active && d.media.state === 'grant' && (d.media.all ? 'Bilder und Dateien' : 'Bilder und Videos')].filter(Boolean)

export const kb = n => (n > 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.round((n || 0) / 1e3)} KB`)

/** Leere Behälter und Felder weglassen - zum Vergleichen "geändert?". */
export function prune(value) {
  if (Array.isArray(value)) return value.map(prune)
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, prune(v)])
      .filter(([, v]) => !(v === undefined || v === null || v === '' || (typeof v === 'object' && !Object.keys(v).length))))
  }
  return value
}

export const deviceName = d => d.display_name || d.name || d.model || d.serial || `Gerät ${d.id}`

/** Datum ohne Uhrzeit. */
export const day = iso => (iso ? new Date(iso).toLocaleDateString('de-DE') : '–')
