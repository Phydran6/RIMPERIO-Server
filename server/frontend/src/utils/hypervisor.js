// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Changelog:   docs/changelog/frontend.md
// Version:     2026.12.15.12.00.00
// Beschreibung: RIMPERIO - Hilfen fuer die Hypervisor-Ueberwachung (Proxmox VE,
//               Hyper-V): Zustaende, Farben, Groessen
// ==============================================================================

export const GUEST_STATE = {
  running: ['badge-success', 'läuft'],
  stopped: ['badge-neutral', 'aus'],
  saved: ['badge-neutral', 'gespeichert'],
  paused: ['badge-warning', 'angehalten'],
  starting: ['badge-primary', 'startet'],
  stopping: ['badge-primary', 'fährt herunter'],
  critical: ['badge-danger', 'Speicher weg'],
  unknown: ['badge-neutral', 'unbekannt'],
}

export const NODE_STATE = {
  online: ['is-online', 'online'],
  offline: ['is-offline', 'offline'],
  paused: ['', 'pausiert'],
  unknown: ['', 'unbekannt'],
}

export const HEARTBEAT = {
  ok: ['badge-success', 'antwortet'],
  lost: ['badge-danger', 'reagiert nicht'],
  error: ['badge-danger', 'Fehler im Gast'],
  none: ['badge-neutral', 'kein Kontakt'],
  paused: ['badge-neutral', 'pausiert'],
  disabled: ['badge-neutral', 'aus'],
  unknown: ['badge-neutral', 'unbekannt'],
}

export const HEALTH = {
  ok: ['badge-success', 'in Ordnung'],
  warning: ['badge-warning', 'Warnung'],
  critical: ['badge-danger', 'kritisch'],
  unknown: ['badge-neutral', 'unbekannt'],
}

export const PLATFORM_BADGE = { proxmox: 'badge-primary', hyperv: 'badge-neutral' }

export function fmtBytes(v) {
  if (v === null || v === undefined || isNaN(v)) return '–'
  const n = Number(v)
  const units = [['TB', 1024 ** 4], ['GB', 1024 ** 3], ['MB', 1024 ** 2], ['KB', 1024]]
  for (const [u, f] of units) if (Math.abs(n) >= f) return `${(n / f).toFixed(n / f >= 100 ? 0 : 1).replace('.', ',')} ${u}`
  return `${Math.round(n)} B`
}

export function fmtBps(v) {
  if (v === null || v === undefined) return '–'
  return `${fmtBytes(v)}/s`
}

export function pct(used, total) {
  const t = Number(total) || 0
  if (t <= 0) return null
  return Math.max(0, Math.min(100, (Number(used) || 0) * 100 / t))
}

// Balkenfarbe: ab 85 % Warnung, ab 95 % kritisch (wie die Standardschwellen)
export function barClass(p, warn = 85, crit = 95) {
  if (p === null || p === undefined) return ''
  if (p >= crit) return 'is-bad'
  if (p >= warn) return 'is-warn'
  return 'is-ok'
}

export function guestKey(g) {
  return `guest:${g.id}`
}

export function storageKey(s) {
  return `storage:${s.shared ? '' : (s.node || '')}/${s.name}`
}
