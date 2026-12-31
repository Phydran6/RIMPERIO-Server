// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.12.31.12.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Das linke Menue. Eine Stelle fuer alle Menuepunkte.
//
// Vorher war RIMPERIO ein Log-Server mit angebauter Fernwartung, und das Menue
// sah auch so aus: "Geraete" gab es zweimal (Log-Geraete und RMM-Rechner),
// Einstellungen lagen teils links, teils als Reiterleiste in der Seite, teils
// als Unter-Reiter darin, und manche Seite (Zugangsschluessel) war gar nicht
// erreichbar.
//
// Jetzt: ein RMM. Das Menue folgt der Arbeit, die man damit macht:
//
//   Uebersicht         Wie steht es um alles?
//   Geraete            Was verwalte ich?            Rechner, SNMP-Geraete, Netzwerksuche,
//                                                   Proxmox VE (anbinden, Knoten patchen),
//                                                   NAS (Synology per HTTPS), FRITZ!Box (ueber
//                                                   einen Agent als Sonde) & Raspberry Pi
//   Mobilgeraete       Telefone und Tablets (MDM)  Enterprise: Geraete, Apps, Richtlinien, Regeln, Updates
//                                                   Family: Geraete, Kindersicherung, Sicherungen
//   Logs               Was protokollieren sie?      Ansicht, Quellen, Aufbewahrung
//   Ueberwachung       Was ist kaputt?              Alarme, Checks
//   Patchmanagement    Was muss aktualisiert werden?
//   Backup             Was wird wohin gesichert?    Auftraege, Orte, Verlauf, RIMPERIO selbst
//   Integrationen      Was ist angebunden?          Anmeldung (Microsoft 365, AD/LDAP),
//                                                   E-Mail (Postfix, SMTP, M365), KI-Anbieter,
//                                                   Zugangsdaten (Vaultwarden)
//   Automatisierung    Was laeuft von selbst?       Skripte, Webhooks
//   Benutzer           Wer darf rein?               Benutzer
//   Mein Konto         Meine eigene Anmeldung
//   Lizenz & Abrechnung  Lizenz der Instanz, gezaehlte Geraete, Preise je Geraet
//   RIMPERIO-Server    Die Maschine, auf der das laeuft
//   Einstellungen      Wie ist RIMPERIO eingestellt?
//   Hilfe              Handbuch (docs/ zum Nachlesen, mit Suche), FAQ, API
//
// Jeder Menuepunkt ist genau EINE Seite. Es gibt keine Reiterleisten mehr, die
// zu anderen Menuepunkten fuehren - Reiter innerhalb eines Werkzeugs (etwa
// "Freigaben" im Patch-Center) bleiben, die gehoeren zum Werkzeug.
//
// Felder eines Eintrags:
//   to      Ziel-Adresse
//   name    Name der Route (fuer "aktiv")
//   tab     bei name 'Settings': welcher Abschnitt der Einstellungsseite
//   match   weitere Routen, bei denen der Eintrag aktiv ist (Detailseiten)
//   admin   nur fuer Administratoren
//   modules nur, wenn eines dieser Module laeuft (rmm, mdm, logs) - am Bereich
//           fuer alle Eintraege, am Eintrag abweichend davon (app/modules.py)
//   when    nur, wenn opts[when] gesetzt ist (siehe sectionsFor)
//   group   Untermenue innerhalb des Bereichs (i18n nav.<group>); Eintraege
//           mit gleicher Gruppe stehen zusammen unter einer aufklappbaren Zeile
//   homeGroup  wie group, aber nur im Family-Betrieb (opts.home)
//   label   Schluessel in i18n (nav.<label>)
// ==============================================================================

export const NAV_SECTIONS = [
  {
    key: 'overview',
    flat: true,            // ohne Ueberschrift - steht ganz oben
    items: [
      { key: 'dashboard', to: '/', name: 'Dashboard', icon: 'dashboard', label: 'overview' },
      { key: 'live', to: '/live', name: 'Live', icon: 'play', label: 'live', admin: true },
      { key: 'ai-chat', to: '/chat', name: 'AiChat', icon: 'ai', label: 'aiChat' },
    ],
  },
  {
    // Alles, was RIMPERIO verwaltet - auch die Proxmox-Hosts selbst: anbinden,
    // Gaeste zuordnen, Knoten patchen, Konsole.
    key: 'devices',
    title: 'secDevices',
    modules: ['rmm'],
    icon: 'devices',
    items: [
      { key: 'computers', to: '/rmm', name: 'RmmAgents', match: ['RmmAgentDetail', 'RemoteSession'], icon: 'devices', label: 'computers' },
      { key: 'snmp', to: '/rmm/snmp', name: 'RmmSnmp', match: ['RmmSnmpDevice'], icon: 'router', label: 'snmp' },
      { key: 'proxmox', group: 'grpProxmox', to: '/devices/proxmox', name: 'RmmProxmox', icon: 'backup', label: 'proxmox' },
      { key: 'pve-patching', group: 'grpProxmox', to: '/devices/proxmox/patching', name: 'PveUpdates', icon: 'download', label: 'pveUpdates' },
      { key: 'nas', group: 'grpNas', to: '/devices/nas', name: 'NasDevices', match: ['NasDetail'], icon: 'archive', label: 'nas' },
      { key: 'fritzbox', group: 'grpNas', to: '/devices/fritzbox', name: 'FritzBoxes', match: ['FritzBoxDetail'], icon: 'router', label: 'fritzbox' },
      { key: 'linechecks', group: 'grpNas', to: '/devices/linechecks', name: 'LineChecks', match: ['LineCheckDetail'], icon: 'network', label: 'linechecks' },
      { key: 'special', group: 'grpNas', to: '/devices/special', name: 'SpecialSystems', icon: 'devices', label: 'special' },
      { key: 'docker-stacks', to: '/devices/docker', name: 'DockerStacks', icon: 'container', label: 'dockerStacks', admin: true },
      { key: 'db-servers', to: '/devices/db-servers', name: 'DbServers', icon: 'database', label: 'dbServers', admin: true },
      { key: 'discovery', to: '/discovery', name: 'Discovery', icon: 'network', label: 'discovery', admin: true },
      { key: 'agent-tokens', to: '/agent-tokens', name: 'AgentTokens', icon: 'key', label: 'agentTokens', admin: true, modules: ['rmm', 'logs'] },
    ],
  },
  {
    // Telefone und Tablets (MDM). Family (zu Hause) hat zwei Bereiche: die
    // Geraete der Familie samt Sicherungen und die Kindersicherung. Was eine
    // Familie selten braucht, liegt dort unter "Erweitert" (homeGroup);
    // Enterprise (Firma) zeigt alles nebeneinander und keine Kindersicherung.
    key: 'mdm',
    title: 'secMdmEnterprise',
    modules: ['mdm'],
    homeTitle: 'secMdmFamily',
    icon: 'mobile',
    items: [
      { key: 'mdm-overview', to: '/mdm', name: 'MdmOverview', icon: 'dashboard', label: 'overview' },
      { key: 'mdm-devices', to: '/mdm/devices', name: 'MdmDevices', match: ['MdmDevice'], icon: 'mobile', label: 'mdmDevices' },
      { key: 'family', to: '/family', name: 'Family', match: ['FamilyChild'], icon: 'users', label: 'family', when: 'family' },
      { key: 'mdm-backups', to: '/mdm/backups', name: 'MdmBackups', icon: 'restore', label: 'mdmBackups', admin: true, when: 'home' },
      { key: 'mdm-enroll', to: '/mdm/enroll', name: 'MdmEnroll', icon: 'plus', label: 'mdmEnroll', admin: true },
      { key: 'mdm-apps', to: '/mdm/apps', name: 'MdmApps', icon: 'stacks', label: 'mdmApps' },
      { key: 'mdm-policies', homeGroup: 'grpMdmMore', to: '/mdm/policies', name: 'MdmPolicies', match: ['MdmPolicy'], icon: 'shield', label: 'mdmPolicies' },
      { key: 'mdm-groups', homeGroup: 'grpMdmMore', to: '/mdm/groups', name: 'MdmGroups', icon: 'users', label: 'mdmGroups' },
      { key: 'mdm-compliance', homeGroup: 'grpMdmMore', to: '/mdm/compliance', name: 'MdmCompliance', icon: 'check', label: 'mdmCompliance' },
      { key: 'mdm-updates', homeGroup: 'grpMdmMore', to: '/mdm/updates', name: 'MdmUpdates', icon: 'download', label: 'mdmUpdates' },
      { key: 'mdm-approvals', homeGroup: 'grpMdmMore', to: '/mdm/approvals', name: 'MdmApprovals', icon: 'lock', label: 'mdmApprovals', admin: true },
      { key: 'mdm-setup', to: '/mdm/setup', name: 'MdmSetup', icon: 'settings', label: 'mdmSetup', admin: true },
    ],
  },
  {
    // Logs sind ein eigenes, großes Thema: Quellen, Ansicht, Aufbewahrung.
    key: 'logs',
    title: 'secLogs',
    modules: ['logs'],
    icon: 'logs',
    items: [
      { key: 'logs', to: '/logs', name: 'Logs', icon: 'logs', label: 'logs' },
      { key: 'log-handling', to: '/logs/handling', name: 'LogHandling', icon: 'filter', label: 'logHandling' },
      { key: 'log-sources', to: '/agents', name: 'Agents', match: ['DeviceLogs'], icon: 'agents', label: 'logSources' },
      { key: 'retention', to: '/settings/retention', name: 'Settings', tab: 'retention', icon: 'clock', label: 'retention' },
      { key: 'archiving', to: '/settings/archiving', name: 'Settings', tab: 'archiving', icon: 'archive', label: 'archiving', admin: true },
    ],
  },
  {
    key: 'monitoring',
    title: 'secMonitoring',
    modules: ['rmm'],
    icon: 'bell',
    items: [
      { key: 'alarms', to: '/rmm/alerts', name: 'RmmAlerts', icon: 'warning', label: 'alarms', modules: ['rmm', 'mdm'] },
      { key: 'hypervisors', to: '/rmm/hypervisors', name: 'Hypervisors', match: ['HypervisorDetail'], icon: 'stacks', label: 'hypervisors' },
      { key: 'raid', to: '/rmm/raid', name: 'RmmRaid', icon: 'database', label: 'raid' },
      { key: 'hardware', to: '/rmm/hardware', name: 'RmmHardware', icon: 'devices', label: 'hardware' },
      { key: 'vulns', to: '/rmm/vulns', name: 'RmmVulns', icon: 'shield', label: 'vulns' },
      { key: 'checks', to: '/rmm/checks', name: 'RmmChecks', icon: 'check', label: 'checks' },
    ],
  },
  {
    key: 'patching',
    title: 'secPatching',
    modules: ['rmm'],
    icon: 'download',
    items: [
      { key: 'patch-center', to: '/rmm/patches', name: 'RmmPatches', icon: 'download', label: 'patchCenter' },
      { key: 'db-updates', to: '/rmm/db-updates', name: 'RmmDbUpdates', icon: 'database', label: 'dbUpdates' },
      { key: 'policies', to: '/rmm/policies', name: 'RmmPolicies', icon: 'clock', label: 'policies' },
      { key: 'sources', to: '/rmm/sources', name: 'RmmSources', icon: 'globe', label: 'sources' },
    ],
  },
  {
    // Backup ist ein eigener Bereich: WAS gesichert wird (Auftraege: RIMPERIO,
    // Ordner auf Rechnern/Raspberry Pis, NAS-Konfiguration, Hyper Backup,
    // Proxmox), WOHIN (Orte: Ordner am Server, SMB-Freigabe am NAS, SFTP, FTP)
    // und was dabei herauskam (Verlauf, Wiederherstellen).
    key: 'backups',
    title: 'secBackups',
    icon: 'backup',
    items: [
      { key: 'backup-jobs', to: '/backups/jobs', name: 'BackupJobs', icon: 'backup', label: 'backupJobs' },
      { key: 'backup-targets', to: '/backups/targets', name: 'BackupTargets', icon: 'archive', label: 'backupTargets' },
      { key: 'backup-runs', to: '/backups/runs', name: 'BackupRuns', icon: 'restore', label: 'backupRuns' },
      { key: 'backup', to: '/backup', name: 'Backup', icon: 'database', label: 'rimperioBackup', admin: true },
    ],
  },
  {
    // Integrationen = alles, was man an RIMPERIO anbindet: Anmeldung ueber
    // Microsoft 365 und Verzeichnisdienste, Mail-Versand (Postfix, SMTP,
    // Microsoft 365), KI-Anbieter. Darunter geht es in Untermenues weiter.
    // Proxmox ist ein Geraet und steht unter "Geraete".
    key: 'integrations',
    title: 'secIntegrations',
    icon: 'stacks',
    admin: true,
    items: [
      { key: 'sso', group: 'grpSignOn', to: '/sso', name: 'SsoSettings', icon: 'shield', label: 'sso', admin: true },
      { key: 'ldap', group: 'grpSignOn', to: '/settings/ldap', name: 'Settings', tab: 'ldap', icon: 'database', label: 'ldap', admin: true },
      { key: 'mail', group: 'grpMail', to: '/mail', name: 'Mail', icon: 'mail', label: 'mail', admin: true },
      { key: 'ai', group: 'grpServices', to: '/ai', name: 'AiSettings', icon: 'ai', label: 'ai', admin: true },
      { key: 'vault', group: 'grpSecrets', to: '/integrations/vault', name: 'VaultSettings', icon: 'key', label: 'vault', admin: true },
    ],
  },
  {
    key: 'automation',
    title: 'secAutomation',
    icon: 'terminal',
    items: [
      { key: 'scripts', to: '/rmm/scripts', name: 'RmmScripts', icon: 'terminal', label: 'scripts', modules: ['rmm'] },
      { key: 'webhooks', to: '/webhooks', name: 'Webhooks', icon: 'webhooks', label: 'webhooks', modules: ['logs'] },
    ],
  },
  {
    key: 'access',
    title: 'secAccess',
    icon: 'users',
    admin: true,
    items: [
      { key: 'users', to: '/users', name: 'Users', icon: 'users', label: 'users', admin: true },
      // Nur Betreiber und nur, wenn die Mandantenfaehigkeit da ist (oder um
      // sie einzuschalten): Benutzer → Mandanten.
      { key: 'tenants', to: '/tenants', name: 'Tenants', icon: 'stacks', label: 'tenants', admin: true, provider: true },
    ],
  },
  {
    key: 'account',
    title: 'secAccount',
    icon: 'lock',
    items: [
      { key: 'password', to: '/settings/password', name: 'Settings', tab: 'password', icon: 'key', label: 'password' },
      { key: 'security', to: '/settings/security', name: 'Settings', tab: 'security', icon: 'shield', label: 'security' },
      { key: 'app', to: '/app', name: 'AppQR', icon: 'mobile', label: 'app' },
    ],
  },
  {
    // Der Server bleibt lizenzfrei. Hier: Lizenz fuer den gewerblichen Einsatz
    // (je Geraet / Instanz / Mandant) und die Abrechnung je Geraet fuer
    // Systemhaeuser (app/licensing.py, app/billing.py).
    key: 'licensing',
    title: 'secLicensing',
    icon: 'key',
    admin: true,
    items: [
      { key: 'license', to: '/license', name: 'License', icon: 'shield', label: 'license', admin: true },
      { key: 'billing', to: '/billing', name: 'Billing', icon: 'archive', label: 'billing', admin: true },
    ],
  },
  {
    key: 'server',
    title: 'secServer',
    icon: 'health',
    items: [
      { key: 'health', to: '/health', name: 'Health', icon: 'health', label: 'health' },
      { key: 'status', to: '/status', name: 'ServiceStatus', icon: 'network', label: 'serviceStatus' },
      { key: 'updates', to: '/updates', name: 'Updates', icon: 'download', label: 'updates', admin: true },
      { key: 'containers', to: '/containers', name: 'Containers', icon: 'container', label: 'containers', admin: true },
      { key: 'stacks', to: '/stacks', name: 'Stacks', icon: 'stacks', label: 'stacks', admin: true },
      { key: 'storage', to: '/storage', name: 'Storage', icon: 'archive', label: 'storage', admin: true },
      { key: 'cluster', to: '/cluster', name: 'Cluster', icon: 'network', label: 'cluster', admin: true },
      { key: 'journal', to: '/journal', name: 'Journal', icon: 'logs', label: 'journal', admin: true },
      { key: 'terminal', to: '/terminal', name: 'Terminal', icon: 'terminal', label: 'console', admin: true },
      { key: 'maintenance', to: '/settings/maintenance', name: 'Settings', tab: 'maintenance', icon: 'power', label: 'maintenance', admin: true },
    ],
  },
  {
    key: 'settings',
    title: 'secSettings',
    icon: 'settings',
    items: [
      { key: 'general', to: '/settings/general', name: 'Settings', tab: 'general', icon: 'settings', label: 'general' },
      { key: 'modules', to: '/settings/modules', name: 'Settings', tab: 'modules', icon: 'stacks', label: 'modules', admin: true, provider: true },
      { key: 'https', to: '/settings/network', name: 'Settings', tab: 'network', icon: 'lock', label: 'https', admin: true },
      { key: 'dns', to: '/settings/dns', name: 'Settings', tab: 'dns', icon: 'globe', label: 'dns', admin: true },
      { key: 'alerts', to: '/alerts', name: 'Alerts', icon: 'bell', label: 'alerts', admin: true },
      { key: 'branding', to: '/settings/branding', name: 'Settings', tab: 'branding', icon: 'palette', label: 'branding' },
      { key: 'database', to: '/settings/database', name: 'Settings', tab: 'database', icon: 'database', label: 'database', admin: true },
    ],
  },
  {
    key: 'help',
    title: 'help',
    icon: 'help',
    items: [
      { key: 'handbook', to: '/help/docs', name: 'Handbook', icon: 'logs', label: 'handbook' },
      { key: 'about', to: '/about', name: 'About', icon: 'help', label: 'about' },
      { key: 'api-reference', to: '/help/api', name: 'ApiReference', icon: 'code', label: 'apiReference', admin: true },
    ],
  },
]

// Was ein Mandanten-Konto (Kunde) im Menue sieht. Alles andere betrifft den
// Server oder die ganze Instanz und bleibt beim Betreiber - der Server sperrt
// es ohnehin (app/tenancy.py, TENANT_PATHS).
export const TENANT_KEYS = new Set([
  'dashboard', 'computers', 'snmp', 'agent-tokens', 'proxmox', 'pve-patching',
  'logs', 'log-sources', 'alarms', 'hypervisors', 'raid', 'hardware', 'vulns', 'checks', 'patch-center', 'db-updates', 'policies',
  'sources', 'scripts', 'users', 'password', 'security', 'app', 'about', 'handbook',
  'mdm-overview', 'mdm-devices', 'mdm-enroll', 'mdm-policies', 'mdm-apps', 'mdm-groups', 'mdm-compliance', 'mdm-updates',
  'mdm-approvals', 'mdm-setup', 'mdm-backups', 'family',
  'nas', 'fritzbox', 'linechecks', 'special', 'backup-jobs', 'backup-targets', 'backup-runs',
])

// Routen, die ein Mandanten-Konto aufrufen darf (fuer den Router-Waechter):
// die Menuepunkte oben samt ihren Detailseiten.
export const TENANT_ROUTES = new Set(['Login', 'ChangePassword', 'NotFound'])
export const TENANT_SETTINGS_TABS = new Set(['password', 'security'])
for (const section of NAV_SECTIONS) {
  for (const item of section.items) {
    if (!TENANT_KEYS.has(item.key) || item.name === 'Settings') continue
    TENANT_ROUTES.add(item.name)
    for (const extra of item.match || []) TENANT_ROUTES.add(extra)
  }
}

/** Darf ein Mandanten-Konto diese Route sehen? */
export function tenantMayOpen(route) {
  if (route.name === 'Settings') return TENANT_SETTINGS_TABS.has(String(route.params?.tab || 'general'))
  return TENANT_ROUTES.has(route.name)
}

/** Laeuft das Modul dieses Eintrags? Ohne Angabe gehoert er zu keinem. */
function moduleOn(section, item, enabled) {
  const wanted = item.modules || section.modules
  return !wanted || !enabled || wanted.some(m => enabled.includes(m))
}

/** Darf diese Route aufgehen, oder gehoert sie zu einem ausgeschalteten Modul? */
export function moduleMayOpen(route, enabled) {
  // Aufbewahrung bleibt erreichbar: alte Logs lassen sich auch ohne LogM loeschen.
  if (route.name === 'Settings' && route.params?.tab === 'retention') return true
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) {
      if (isEntryActive(item, route)) return moduleOn(section, item, enabled)
    }
  }
  return true
}

/**
 * Menue fuer diesen Benutzer: ohne Admin-Punkte, leere Bereiche fallen weg.
 * opts.provider  = Konto ohne Mandant (Betreiber); false = Mandanten-Konto
 * opts.guest     = Gast: verwaltet keine Benutzer
 * opts.home      = Mobilgeraete im Family-Betrieb; sonst Enterprise
 * opts.family    = Kindersicherung zeigen
 * opts.modules   = eingeschaltete Module; ohne Angabe alle
 */
export function sectionsFor(isAdmin, opts = {}) {
  const provider = opts.provider !== false
  return NAV_SECTIONS
    .filter(section => isAdmin || !section.admin)
    .map(section => ({
      ...section,
      title: (opts.home && section.homeTitle) || section.title,
      items: section.items.map(item => (opts.home && item.homeGroup ? { ...item, group: item.homeGroup } : item)).filter(item => (isAdmin || !item.admin)
        && (provider || TENANT_KEYS.has(item.key))
        && (!item.provider || provider)
        && !(opts.guest && item.key === 'users')
        && (!item.when || opts[item.when])
        && moduleOn(section, item, opts.modules)),
    }))
    .filter(section => section.items.length)
}

/**
 * Zeilen eines Bereichs fuer das Menue: Eintraege ohne Gruppe direkt, Eintraege
 * mit Gruppe unter einer Untermenue-Zeile ({type:'group'}). Die Reihenfolge der
 * Gruppen folgt ihrem ersten Eintrag.
 */
export function rowsFor(section) {
  const rows = []
  const groups = new Map()
  // Ein Untermenue mit nur einem Eintrag ist nur ein Klick mehr - dann steht
  // der Eintrag direkt im Bereich.
  const sizes = {}
  for (const item of section.items) if (item.group) sizes[item.group] = (sizes[item.group] || 0) + 1
  for (const item of section.items) {
    if (!item.group || sizes[item.group] < 2) {
      rows.push({ type: 'item', item, key: item.key })
      continue
    }
    if (!groups.has(item.group)) {
      const group = { type: 'group', group: item.group, key: `${section.key}:${item.group}`, items: [] }
      groups.set(item.group, group)
      rows.push(group)
    }
    groups.get(item.group).items.push(item)
  }
  return rows
}

/** Ist dieser Eintrag fuer die aktuelle Route der aktive? */
export function isEntryActive(entry, route) {
  if (entry.tab) {
    // Ohne Abschnitt in der Adresse gilt "general" - /settings ist nie ohne Markierung.
    const current = String(route.params?.tab || 'general')
    return route.name === 'Settings' && current === entry.tab
  }
  if (route.name === entry.name) return true
  return Array.isArray(entry.match) && entry.match.includes(route.name)
}

/** {section, item} fuer die aktuelle Route - fuer Titel, Pfad und Aufklappen. */
export function findActive(sections, route) {
  for (const section of sections) {
    const item = section.items.find(entry => isEntryActive(entry, route))
    if (item) return { section, item }
  }
  return { section: null, item: null }
}
