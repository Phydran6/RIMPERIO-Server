// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Changelog:   docs/changelog/frontend.md
// Version:     2026.12.17.20.00.00
// Beschreibung: RIMPERIO - Hilfen fuer die Hypervisor-Ueberwachung (Proxmox VE,
//               VMware, Hyper-V): Zustaende, Farben, Groessen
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
  maintenance: ['', 'Wartungsmodus'],
  standby: ['', 'Standby'],
  disconnected: ['', 'getrennt'],
  unknown: ['', 'unbekannt'],
}

export const HEARTBEAT = {
  ok: ['badge-success', 'antwortet'],
  degraded: ['badge-warning', 'stockt'],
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

export const PLATFORM_BADGE = { proxmox: 'badge-primary', hyperv: 'badge-neutral', vmware: 'badge-success' }

export const STORAGE_STATE = {
  ok: ['badge-success', 'bereit'],
  offline: ['badge-danger', 'offline'],
  maintenance: ['badge-neutral', 'Wartungsmodus'],
  unknown: ['badge-warning', 'nicht erreichbar'],
}

// vSphere: overallStatus
export const STATUS_COLOR = {
  green: ['badge-success', 'in Ordnung'],
  yellow: ['badge-warning', 'Warnung'],
  red: ['badge-danger', 'Fehler'],
  gray: ['badge-neutral', 'unbekannt'],
}

export const DRS_MODE = { fullyAutomated: 'vollautomatisch', partiallyAutomated: 'teilautomatisch', manual: 'manuell' }

export const ENTITY = {
  HostSystem: 'Host', VirtualMachine: 'VM', Datastore: 'Datastore', ClusterComputeResource: 'Cluster',
  Datacenter: 'Rechenzentrum', Folder: 'Ordner', ResourcePool: 'Ressourcenpool', Network: 'Netz',
  DistributedVirtualPortgroup: 'Portgruppe', VmwareDistributedVirtualSwitch: 'verteilter Switch',
}

export const TOOLS = {
  guestToolsCurrent: 'aktuell', guestToolsNeedUpgrade: 'Update verfügbar', guestToolsNotInstalled: 'nicht installiert',
  guestToolsUnmanaged: 'vom Gast verwaltet (open-vm-tools)', guestToolsTooOld: 'zu alt', guestToolsTooNew: 'neuer als der Host',
  guestToolsBlacklisted: 'gesperrt (bekannter Fehler)', guestToolsSupportedOld: 'alt, noch unterstützt',
  guestToolsSupportedNew: 'neu, unterstützt', toolsNotInstalled: 'nicht installiert', toolsOk: 'in Ordnung', toolsOld: 'alt',
  toolsNotRunning: 'laufen nicht',
}

export const APPLIANCE = {
  system: 'Gesamtzustand', storage: 'Speicherplatz', mem: 'Arbeitsspeicher', swap: 'Auslagerung', load: 'Last',
  'database-storage': 'Datenbank-Speicher', applmgmt: 'Dienste', 'software-packages': 'Updates',
}
export const APPLIANCE_COLOR = { green: 'badge-success', yellow: 'badge-warning', orange: 'badge-danger', red: 'badge-danger' }

// Hinweis zu den VMware Tools in der Gästeliste - nur wenn etwas nicht stimmt
export function toolsHint(g) {
  if (!g.tools || g.state !== 'running') return null
  const st = g.tools.status || ''
  if (['guestToolsNotInstalled', 'toolsNotInstalled'].includes(st)) return ['badge-neutral', 'ohne Tools']
  if (!g.tools.running) return ['badge-warning', 'Tools aus']
  if (['guestToolsTooOld', 'guestToolsBlacklisted'].includes(st)) return ['badge-warning', 'Tools ' + TOOLS[st]]
  if (st === 'guestToolsNeedUpgrade') return ['badge-neutral', 'Tools-Update']
  return null
}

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
