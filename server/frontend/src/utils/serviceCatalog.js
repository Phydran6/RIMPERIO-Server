// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.11.30.23.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Dienste-Status: Endpunkte und Pruefschritte je Dienst
//
// Was der Server misst, kommt von GET /api/health/services (app/status.py).
// Was hier steht, ist Dokumentation: welche Endpunkte zu einem Dienst gehoeren,
// welche Seiten in der Oberflaeche, und wie man ihn selbst prueft - im Browser
// (Knopf "Ausfuehren") oder mit curl/Shell auf dem Server oder einem Rechner.
//
// Platzhalter in Pfaden und Befehlen:
//   {origin}   Adresse dieses Servers, z.B. https://rimperio.example.com
//   {host}     nur der Hostname, z.B. rimperio.example.com
//   {dir}      Installationsordner auf dem Server (/opt/rimperio)
//
// Anmeldung (auth):
//   none   ohne Anmeldung (Monitoring, Lebenszeichen)
//   user   angemeldeter Benutzer
//   admin  Administrator
//   agent  Schluessel eines Agents - nicht im Browser ausfuehrbar
// ==============================================================================

export const AUTH_LABEL = {
  none: 'öffentlich',
  user: 'Anmeldung',
  admin: 'Admin',
  agent: 'Agent-Schlüssel',
}

// Vorbereitung fuer alle curl-Befehle mit Anmeldung.
export const TOKEN_STEPS = [
  {
    title: 'Zugangstoken holen (einmal je Shell)',
    shell: `ORIGIN={origin}
TOKEN=$(curl -s -X POST "$ORIGIN/api/auth/login" \\
  -F username=admin -F 'password=DEIN-PASSWORT' | jq -r .access_token)
echo "$TOKEN" | cut -c1-20`,
    expect: 'Ein Token beginnt mit „eyJ“. Ist MFA aktiv, kommt stattdessen mfa_required – dann zweiter Schritt über POST /api/auth/login/mfa (siehe API-Referenz → Auth).',
  },
  {
    title: 'Token prüfen',
    request: { method: 'GET', path: '/api/auth/me', auth: 'user' },
    expect: 'HTTP 200 mit eigenem Benutzernamen und Rolle.',
  },
]

// Endpunkte fuer externe Monitore (Uptime Kuma, Zabbix, Nagios, ...).
export const MONITORING_ENDPOINTS = [
  {
    method: 'GET', path: '/api/health', auth: 'none',
    label: 'Lebenszeichen',
    note: 'Immer 200, solange der Webserver antwortet. Der wahre Zustand steht im Rumpf: status = healthy | degraded, problems = [...]. Gut für Keyword-Monitore (Suchwort „healthy“).',
  },
  {
    method: 'GET', path: '/api/health/ready', auth: 'none',
    label: 'Bereitschaft (200/503)',
    note: '200 nur, wenn RIMPERIO wirklich sammelt (Datenbank da, Platte nicht voll, keine Funkstille), sonst 503. Für Monitore, die nur den Statuscode auswerten.',
  },
]

export const SERVICE_INFO = {
  api: {
    description: 'Die FastAPI-Anwendung im Container „backend“. Alle Anfragen unter /api landen hier – Oberfläche, App, Agents.',
    endpoints: [
      { method: 'GET', path: '/api/health', auth: 'none', label: 'Lebenszeichen' },
      { method: 'GET', path: '/api/health/ready', auth: 'none', label: 'Bereitschaft (200/503)' },
      { method: 'GET', path: '/api/health/detailed', auth: 'user', label: 'Kennzahlen' },
      { method: 'GET', path: '/api/health/services', auth: 'user', label: 'Dienste-Status (diese Seite)' },
      { method: 'GET', path: '/api/about', auth: 'user', label: 'Version & Herkunft' },
    ],
    pages: [
      { label: 'Systemzustand', to: '/health' },
      { label: 'API-Referenz', to: '/help/api', admin: true },
    ],
    steps: [
      {
        title: 'Lebenszeichen abfragen',
        request: { method: 'GET', path: '/api/health', auth: 'none' },
        expect: 'HTTP 200, "status": "healthy" und die Version. Bei "degraded" nennt "problems" den Grund.',
      },
      {
        title: 'Bereitschaft wie ein externer Monitor prüfen',
        request: { method: 'GET', path: '/api/health/ready', auth: 'none' },
        expect: 'HTTP 200. Ein 503 heißt: der Server antwortet, sammelt aber nicht (Datenbank, Platte, Funkstille).',
      },
      {
        title: 'Backend-Container ansehen (auf dem Server)',
        shell: 'cd {dir}\ndocker compose ps backend\ndocker compose logs --tail 50 backend',
        expect: 'State „running“ bzw. „Up … (healthy)“. Im Protokoll keine Tracebacks.',
      },
    ],
  },

  database: {
    description: 'PostgreSQL – mitgeliefert im Container „postgres“ oder extern (DB_HOST in der .env). Ohne Datenbank wird nichts gespeichert und niemand kann sich anmelden.',
    endpoints: [
      { method: 'GET', path: '/api/database/status', auth: 'admin', label: 'Datenbank-Auskunft' },
      { method: 'GET', path: '/api/health/detailed', auth: 'user', label: 'database_connected' },
    ],
    pages: [
      { label: 'Einstellungen → Datenbank', to: '/settings/database', admin: true },
      { label: 'Systemzustand', to: '/health' },
    ],
    steps: [
      {
        title: 'Verbindung aus Sicht der API',
        request: { method: 'GET', path: '/api/database/status', auth: 'admin' },
        expect: '"reachable": true, Antwortzeit (latency_ms) im niedrigen zweistelligen Bereich.',
      },
      {
        title: 'Datenbank direkt fragen (auf dem Server)',
        shell: 'cd {dir}\ndocker compose exec postgres pg_isready -U rimperio -d rimperio',
        expect: '„accepting connections“. Bei externer Datenbank: pg_isready -h <DB_HOST> -p <DB_PORT> vom Server aus.',
      },
    ],
  },

  ingest: {
    description: 'Der Weg der Logs in die Datenbank: Syslog-Empfänger, RIMPERIO-Agent und HTTPS-Lieferungen. Der Wachhund prüft jede Minute, ob noch etwas ankommt, ob die Platte voll ist oder ein Gerät flutet.',
    endpoints: [
      { method: 'POST', path: '/api/agents/ingest', auth: 'agent', label: 'Logs per HTTPS (Log-Agent, Sammler)' },
      { method: 'POST', path: '/api/rmm/agent/logs', auth: 'agent', label: 'Logs vom RIMPERIO-Agent' },
      { method: 'GET', path: '/api/logs?page_size=10', auth: 'user', label: 'Neueste Logs' },
      { method: 'GET', path: '/api/logs/stats', auth: 'user', label: 'Log-Statistik' },
    ],
    pages: [
      { label: 'Logs', to: '/logs' },
      { label: 'Log-Quellen', to: '/agents' },
      { label: 'Log-Handling', to: '/logs/handling' },
    ],
    steps: [
      {
        title: 'Zeitpunkt des letzten Logs',
        request: { method: 'GET', path: '/api/health', auth: 'none' },
        expect: '"last_log_at" liegt wenige Minuten zurück, "problems" ist leer.',
      },
      {
        title: 'Testlog per HTTPS einliefern (mit Agent-Schlüssel)',
        shell: `curl -s -X POST "{origin}/api/agents/ingest" \\
  -H "Authorization: Bearer AGENT-SCHLUESSEL" -H "Content-Type: application/json" \\
  -d '{"hostname":"rimperio-test","events":[{"message":"RIMPERIO-Test HTTPS","level":"info","source":"test"}]}'`,
        expect: '{"accepted": 1, ...}. Den Schlüssel gibt es unter Geräte → Zugangsschlüssel.',
      },
      {
        title: 'Testlog wiederfinden',
        request: { method: 'GET', path: '/api/logs?search=RIMPERIO-Test&page_size=5', auth: 'user' },
        expect: 'Die eben geschickte Zeile steht in "items".',
      },
    ],
  },

  workers: {
    description: 'Hintergrundaufgaben im Backend: Wachhund, Checks, Patch-Läufe, Archivierung, Backups, Alarme. Hängen sie, sieht die Oberfläche normal aus, aber nichts passiert mehr von selbst.',
    endpoints: [
      { method: 'GET', path: '/api/health/ready', auth: 'none', label: 'checked_at des Wachhunds' },
      { method: 'GET', path: '/api/diagnostics/last', auth: 'admin', label: 'Letzter Systemcheck' },
      { method: 'POST', path: '/api/diagnostics/run', auth: 'admin', label: 'Systemcheck starten' },
    ],
    pages: [
      { label: 'Systemzustand → Systemcheck', to: '/health' },
      { label: 'Systemtagebuch', to: '/journal', admin: true },
    ],
    steps: [
      {
        title: 'Letzte Runde des Wachhunds',
        request: { method: 'GET', path: '/api/health/ready', auth: 'none' },
        expect: '"checked_at" ist höchstens zwei, drei Minuten alt.',
      },
      {
        title: 'Vollständigen Systemcheck ausführen',
        request: { method: 'POST', path: '/api/diagnostics/run', auth: 'admin' },
        expect: '"overall": "ok" oder eine Liste mit Befunden samt Hinweis, was zu tun ist. Dauert einige Sekunden.',
      },
      {
        title: 'Protokoll nach Fehlern durchsuchen (auf dem Server)',
        shell: 'cd {dir}\ndocker compose logs --since 30m backend | grep -iE "error|exception|traceback"',
        expect: 'Keine Ausgabe – oder der Grund für das Hängen.',
      },
    ],
  },

  host: {
    description: 'Die Maschine, auf der RIMPERIO läuft: Platte, Arbeitsspeicher, CPU. Ab 95 % Platte nimmt RIMPERIO keine Logs mehr an (DISK_INGEST_STOP).',
    endpoints: [
      { method: 'GET', path: '/api/health/detailed', auth: 'user', label: 'CPU, RAM, Platte' },
    ],
    pages: [
      { label: 'Systemzustand', to: '/health' },
      { label: 'Speicher', to: '/storage', admin: true },
      { label: 'Aufbewahrung', to: '/settings/retention' },
    ],
    steps: [
      {
        title: 'Auslastung aus Sicht der API',
        request: { method: 'GET', path: '/api/health/detailed', auth: 'user' },
        expect: 'disk_percent unter 80, memory_percent unter 85.',
      },
      {
        title: 'Auf dem Server nachsehen',
        shell: 'df -h /\nfree -m\ndocker system df',
        expect: 'Genug freier Platz; „docker system df“ zeigt, ob alte Images Platz fressen (docker image prune).',
      },
    ],
  },

  caddy: {
    description: 'Caddy nimmt alle Anfragen von außen an (Port 80/443), kümmert sich um TLS-Zertifikate und verteilt: /api → Backend, alles andere → Weboberfläche.',
    endpoints: [
      { method: 'GET', path: '/api/caddy/config', auth: 'admin', label: 'Aktive Konfiguration' },
    ],
    pages: [
      { label: 'Einstellungen → HTTPS', to: '/settings/network', admin: true },
      { label: 'Einstellungen → DNS', to: '/settings/dns', admin: true },
    ],
    steps: [
      {
        title: 'Von außen erreichbar? (beliebiger Rechner)',
        shell: 'curl -sSI {origin}/ | head -n 5',
        expect: 'HTTP/1.1 200 oder HTTP/2 200. Bei Zertifikatsfehlern: Einstellungen → HTTPS.',
      },
      {
        title: 'Zertifikat ansehen',
        shell: 'echo | openssl s_client -connect {host}:443 -servername {host} 2>/dev/null \\\n  | openssl x509 -noout -subject -issuer -dates',
        expect: 'Passender Name, gültiges „notAfter“-Datum.',
      },
      {
        title: 'Konfiguration aus Sicht der API',
        request: { method: 'GET', path: '/api/caddy/config', auth: 'admin' },
        expect: 'Die geladene Caddyfile.',
      },
    ],
  },

  frontend: {
    description: 'Die Weboberfläche (Vue) im Container „frontend“, ausgeliefert von nginx hinter Caddy.',
    endpoints: [
      { method: 'GET', path: '/', auth: 'none', label: 'Startseite' },
      { method: 'GET', path: '/login', auth: 'none', label: 'Anmeldung' },
    ],
    pages: [],
    steps: [
      {
        title: 'Startseite abrufen',
        shell: 'curl -s -o /dev/null -w "%{http_code} in %{time_total}s\\n" {origin}/',
        expect: '200 in deutlich unter einer Sekunde.',
      },
      {
        title: 'Container ansehen (auf dem Server)',
        shell: 'cd {dir}\ndocker compose ps frontend\ndocker compose logs --tail 30 frontend',
        expect: 'State „running“.',
      },
    ],
  },

  syslog: {
    description: 'Empfängt Syslog von Switches, Firewalls, NAS und Linux-Hosts auf Port 514 (UDP und TCP) und schreibt direkt in die Datenbank.',
    endpoints: [
      { method: 'UDP', path: '{host}:514', auth: 'none', label: 'Syslog UDP' },
      { method: 'TCP', path: '{host}:514', auth: 'none', label: 'Syslog TCP' },
      { method: 'GET', path: '/api/logs?device_type=syslog&page_size=10', auth: 'user', label: 'Neueste Syslog-Zeilen' },
    ],
    pages: [
      { label: 'Logs', to: '/logs' },
      { label: 'Log-Quellen', to: '/agents' },
    ],
    steps: [
      {
        title: 'Testmeldung schicken (Linux-Rechner im Netz)',
        shell: '# UDP\nlogger -n {host} -P 514 -d "RIMPERIO-Test Syslog UDP"\n# TCP\nlogger -n {host} -P 514 -T "RIMPERIO-Test Syslog TCP"',
        expect: 'Kein Fehler. Ohne logger: echo "<14>RIMPERIO-Test Syslog" | nc -u -w1 {host} 514',
      },
      {
        title: 'Testmeldung wiederfinden',
        request: { method: 'GET', path: '/api/logs?search=RIMPERIO-Test&page_size=5', auth: 'user' },
        expect: 'Die Zeile erscheint nach wenigen Sekunden.',
      },
      {
        title: 'Port am Server offen?',
        shell: 'cd {dir}\ndocker compose ps syslog\nss -lunpt | grep ":514"',
        expect: 'Container läuft, 514/udp und 514/tcp sind belegt. Firewall des Servers muss 514 durchlassen.',
      },
    ],
  },

  guacd: {
    description: 'Apache Guacamole (guacd) übersetzt RDP und die Live-Sitzung (VNC) für den Browser. Nur das Backend spricht mit ihm, kein Port nach außen.',
    endpoints: [
      { method: 'TCP', path: 'guacd:4822', auth: 'none', label: 'nur im Docker-Netz' },
    ],
    pages: [
      { label: 'Geräte → Rechner (Fernzugriff)', to: '/rmm' },
    ],
    steps: [
      {
        title: 'Container ansehen (auf dem Server)',
        shell: 'cd {dir}\ndocker compose ps guacd\ndocker compose logs --tail 30 guacd',
        expect: 'State „running“, im Protokoll „Listening on host … port 4822“.',
      },
      {
        title: 'Verbindung vom Backend aus',
        shell: 'cd {dir}\ndocker compose exec backend python -c "import socket; socket.create_connection((\'guacd\', 4822), 3); print(\'ok\')"',
        expect: 'ok',
      },
    ],
  },

  agents: {
    description: 'RIMPERIO-Agents auf Windows, Linux, Proxmox und NAS melden sich regelmäßig per HTTPS (Check-in) und holen Aufträge ab. Log-Quellen sind alle Geräte, die Logs liefern.',
    endpoints: [
      { method: 'POST', path: '/api/rmm/agent/checkin', auth: 'agent', label: 'Check-in des Agents' },
      { method: 'POST', path: '/api/rmm/agent/enroll', auth: 'agent', label: 'Anmelden mit Einladung' },
      { method: 'GET', path: '/api/rmm/agents', auth: 'user', label: 'Agents (RMM)' },
      { method: 'GET', path: '/api/agents', auth: 'user', label: 'Log-Quellen' },
    ],
    pages: [
      { label: 'Geräte → Rechner', to: '/rmm' },
      { label: 'Zugangsschlüssel', to: '/agent-tokens', admin: true },
    ],
    steps: [
      {
        title: 'Liste der Agents',
        request: { method: 'GET', path: '/api/rmm/agents', auth: 'user' },
        expect: 'Jeder Eintrag mit "online": true meldet sich; "last_seen" zeigt den letzten Check-in.',
      },
      {
        title: 'Erreicht der Rechner den Server? (auf dem Rechner)',
        shell: '# Linux\ncurl -sS {origin}/api/health\n# Windows (PowerShell)\nInvoke-RestMethod {origin}/api/health',
        expect: '"status": "healthy". Ein Zertifikatsfehler hier erklärt, warum der Agent sich nicht meldet.',
      },
      {
        title: 'Zustand des Agents (auf dem Rechner)',
        shell: '# Linux\nsudo /opt/RMM/rimperio/bin/rimperio-agent status\nsystemctl status rimperio-agent\n# Windows (PowerShell als Admin)\n& "$env:ProgramFiles\\RIMPERIO Agent\\rimperio-agent.exe" status',
        expect: 'Verbunden, letzter Check-in vor wenigen Sekunden.',
      },
    ],
  },
}

/** Platzhalter ersetzen. */
export function fill(text, ctx) {
  return String(text || '')
    .replaceAll('{origin}', ctx.origin)
    .replaceAll('{host}', ctx.host)
    .replaceAll('{dir}', ctx.dir)
}

/** curl-Befehl zu einem Request-Schritt. */
export function curlFor(request, ctx) {
  const method = (request.method || 'GET').toUpperCase()
  const parts = ['curl -s']
  if (method !== 'GET') parts.push(`-X ${method}`)
  parts.push(`"${ctx.origin}${fill(request.path, ctx)}"`)
  if (request.auth === 'user' || request.auth === 'admin') parts.push('-H "Authorization: Bearer $TOKEN"')
  if (request.auth === 'agent') parts.push('-H "Authorization: Bearer AGENT-SCHLUESSEL"')
  if (request.body !== undefined) {
    parts.push('-H "Content-Type: application/json"')
    parts.push(`-d '${JSON.stringify(request.body)}'`)
  }
  return parts.join(' ') + ' | jq'
}
