// ==============================================================================
// Datei:        server/frontend/src/utils/live.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
// Beschreibung: Live zusehen: Zustand, Größen und Protokollzeilen (/api/live) - ohne Vue, damit es sich testen lässt
// ==============================================================================

export const LIVE_STATE = {
  waiting: ['badge-warning', 'wartet'], running: ['badge-primary', 'läuft'], done: ['badge-success', 'fertig'],
  error: ['badge-danger', 'Fehler'], canceled: ['badge-neutral', 'abgebrochen'],
}

// Mehr Zeilen hält die Seite nicht vor, sonst wird der Browser zäh.
export const MAX_LINES = 5000

export function liveSize(bytes) {
  if (bytes == null) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let x = Number(bytes)
  while (x >= 1000 && i < units.length - 1) { x /= 1000; i++ }
  return `${x.toFixed(i >= 1 && x < 100 ? 1 : 0).replace('.', ',')} ${units[i]}`
}

/** „App 3 von 80 · 1,2 GB · 4,5 MB/s“ - nur, was bekannt ist. */
export function liveFacts(run) {
  const facts = []
  if (run.total) facts.push(`${run.done ?? 0} von ${run.total}`)
  if (run.bytes) facts.push(liveSize(run.bytes))
  if (run.open && run.rate) facts.push(`${liveSize(run.rate)}/s`)
  return facts.join(' · ')
}

/** Eine Antwort von /api/live/{id} in die schon geladenen Zeilen einarbeiten. */
export function mergeLines(lines, answer) {
  const all = answer.reset ? answer.lines : answer.lines.length ? [...lines, ...answer.lines] : lines
  return all.length > MAX_LINES ? all.slice(-MAX_LINES) : all
}

/**
 * Welchen Vorgang zeigen? Den gewählten, solange es ihn gibt. Aus „wartet auf das Handy“ wird ein
 * neuer Vorgang, sobald das Handy loslegt: Dann geht es mit dem laufenden zum selben Gerät weiter.
 */
export function follow(runs, id, about = []) {
  if (!id || runs.some(r => r.id === id)) return id
  return runs.find(r => r.open && r.about.some(a => about.includes(a)))?.id || ''
}
