<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Geraete -> Datenbankserver: PostgreSQL-Datenbanken auf
                   einer eigenen VM (server/dbserver/rimperio-db.sh) anlegen,
                   sichern, zurueckspielen, Zugang anzeigen, erlaubte Netze.
                   Aendernde Befehle laufen als Auftrag; die Seite fragt den Stand
                   ab und findet ihn auch nach dem Neuladen wieder (app/dbserver.py).
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Datenbankserver</h1>
        <p class="page-subtitle">PostgreSQL (mit pgvector) auf einer eigenen VM: jede Datenbank in einem eigenen Container, mit eigenem
          Namen und Port, nur per TLS und nur aus erlaubten Netzen erreichbar. Jede Nacht gesichert.
          <router-link to="/help/docs/dbserver">Handbuch</router-link></p>
      </div>
      <div class="rmm-actions">
        <button class="btn btn-secondary btn-sm" @click="adding = !adding"><AppIcon name="plus" :size="15" /> Server hinzufügen</button>
        <button class="btn btn-secondary btn-sm" :disabled="loading || running" @click="load"><AppIcon name="refresh" :size="15" /> Neu laden</button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section v-if="adding || (loaded && !servers.length)" class="card">
      <div class="card-header"><h2 class="card-title">Server hinzufügen</h2></div>
      <div class="card-body dbs-stack">
        <ol class="dbs-steps">
          <li>Eigene VM mit Ubuntu Server, darauf den <router-link to="/rmm">RIMPERIO-Agent</router-link> installieren.</li>
          <li>Auf der VM einrichten – die Domain ist die Endung für die Namen der Datenbanken:
            <pre class="dbs-code">{{ INSTALL }}</pre>
            <button class="btn btn-ghost btn-sm" @click="copy(INSTALL)">Befehl kopieren</button></li>
          <li>DNS: <span class="rmm-code">*.db.example.com</span> auf die VM zeigen lassen.</li>
          <li>Hier eintragen:
            <span class="dbs-inline">
              <select v-model="candidate" class="input" aria-label="Rechner">
                <option value="">Rechner wählen …</option>
                <option v-for="c in candidates" :key="c.agent_uid" :value="c.agent_uid" :disabled="!c.online">{{ c.hostname }}{{ c.online ? '' : ' (offline)' }}</option>
              </select>
              <button class="btn btn-primary btn-sm" :disabled="!candidate || busy" @click="addServer">{{ busy ? 'Prüfe …' : 'Prüfen und hinzufügen' }}</button>
            </span></li>
        </ol>
      </div>
    </section>

    <template v-if="servers.length">
      <nav class="rmm-tabs">
        <button v-for="s in servers" :key="s.agent_uid" :class="{ 'is-active': server?.agent_uid === s.agent_uid }" @click="pick(s)">
          {{ s.hostname }}<span v-if="!s.online" class="rmm-muted"> (offline)</span>
        </button>
      </nav>

      <section v-if="job" class="card">
        <div class="card-body">
          <strong>{{ job.title }}: {{ !job.done ? 'läuft …' : job.ok ? 'fertig' : 'fehlgeschlagen' }}</strong>
          <p v-if="job.message" class="rmm-note is-error">{{ job.message }}</p>
          <pre v-if="job.output.length" class="dbs-code">{{ job.output.join('\n') }}</pre>
          <p v-if="!job.done" class="rmm-muted">Die Seite kann geschlossen werden, der Auftrag läuft auf dem Server weiter.</p>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Datenbanken <span v-if="info" class="rmm-muted">*.{{ info.domain }} · {{ info.ip }} · {{ bytes(info.disk_free) }} frei</span></h2>
          <div class="rmm-actions">
            <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="forget">Server austragen</button>
            <button class="btn btn-primary btn-sm" :disabled="!info || busy || running" @click="openCreate">Datenbank anlegen</button>
          </div>
        </div>
        <div class="card-body dbs-scroll">
          <p v-if="loading" class="rmm-muted">Frage den Server …</p>
          <p v-else-if="running && !info" class="rmm-muted">Die Liste kommt, sobald der laufende Auftrag fertig ist.</p>
          <p v-else-if="info && !info.databases.length" class="rmm-muted">Noch keine Datenbank.</p>
          <p v-if="oldBackups.length && !loading" class="rmm-note is-warning">Letzte Sicherung älter als 36 Stunden: {{ oldBackups.join(', ') }}.
            Gesichert wird jede Nacht; angehaltene Datenbanken werden dabei übersprungen.</p>
          <table v-if="info?.databases.length && !loading" class="table">
            <thead><tr><th>Name</th><th>Adresse</th><th>Zustand</th><th>Größe</th><th>Erlaubte Netze</th><th>Letzte Sicherung</th><th></th></tr></thead>
            <tbody>
              <tr v-for="d in info.databases" :key="d.name">
                <td><strong>{{ d.name }}</strong><div v-if="d.description" class="rmm-muted dbs-small">{{ d.description }}</div></td>
                <td class="rmm-code">{{ d.host }}:{{ d.port }}</td>
                <td><span class="badge" :class="stateOf(d).cls">{{ stateOf(d).text }}</span>
                  <div v-if="certSoon(d)" class="dbs-small dbs-warn">Zertifikat bis {{ date(d.cert_until) }}</div></td>
                <td>{{ d.size == null ? '–' : bytes(d.size) }}</td>
                <td class="rmm-code dbs-small">{{ d.allow.split(',').join(', ') }}</td>
                <td><span :class="{ 'badge badge-warning': backupOld(d) }">{{ d.last_backup ? date(d.last_backup) : 'noch keine' }}</span></td>
                <td>
                  <div class="dbs-actions">
                    <button class="btn btn-secondary btn-sm" :disabled="busy || running" @click="showAccess(d)">Zugang</button>
                    <button class="btn btn-secondary btn-sm" :disabled="busy || running" @click="showBackups(d)">Sicherungen</button>
                    <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="open('allow', d, { allow: d.allow.split(',').join(', ') })">Netze</button>
                    <template v-if="d.state === 'running'">
                      <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'restart')">Neustart</button>
                      <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'stop')">Anhalten</button>
                    </template>
                    <button v-else class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'start')">Starten</button>
                    <button class="btn btn-ghost btn-sm dbs-danger" :disabled="busy || running" @click="open('delete', d)">Löschen</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <div v-if="dlg" class="modal-backdrop" @click.self="close">
      <div class="modal dbs-modal" role="dialog" aria-modal="true" :aria-label="dlg.title">
        <div class="card-header">
          <h2 class="card-title">{{ dlg.title }}</h2>
          <button class="btn-icon" aria-label="Schließen" @click="close"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body dbs-stack">
          <p v-if="dlg.error" class="rmm-note is-error" role="alert">{{ dlg.error }}</p>

          <form v-if="dlg.kind === 'create'" class="dbs-stack" @submit.prevent="submitCreate">
            <label class="dbs-field">Name
              <input v-model.trim="dlg.name" class="input" maxlength="30" required pattern="[a-z]([a-z0-9\-]*[a-z0-9])?" placeholder="wiki" autocomplete="off" />
              <span class="rmm-muted dbs-small">Kleinbuchstaben, Ziffern, Bindestrich. Adresse: {{ dlg.name || 'name' }}.{{ info.domain }}</span></label>
            <label class="dbs-field">Beschreibung <input v-model="dlg.description" class="input" maxlength="200" /></label>
            <label class="dbs-field">Erlaubte Netze
              <input v-model="dlg.allow" class="input" placeholder="192.0.2.10/32, 198.51.100.0/24" />
              <span class="rmm-muted dbs-small">Leer: alle privaten Netze. Enger ist besser – am besten nur der Rechner, der die Datenbank nutzt.</span></label>
            <label class="dbs-field">Port <input v-model.number="dlg.port" class="input" type="number" min="1024" max="65535" placeholder="nächster freier ab 5432" /></label>
            <div class="rmm-actions"><button class="btn btn-primary" :disabled="busy">Anlegen</button></div>
          </form>

          <form v-else-if="dlg.kind === 'allow'" class="dbs-stack" @submit.prevent="submit('allow', 'PUT', { allow: dlg.allow })">
            <label class="dbs-field">Netze, mit Komma getrennt <input v-model="dlg.allow" class="input" required /></label>
            <p class="rmm-muted dbs-small">Gilt sofort für neue Verbindungen. Bestehende bleiben offen, bis sie sich trennen.</p>
            <div class="rmm-actions"><button class="btn btn-primary" :disabled="busy">Speichern</button></div>
          </form>

          <template v-else-if="dlg.kind === 'access'">
            <p v-if="!dlg.data && !dlg.error" class="rmm-muted">Hole den Zugang …</p>
            <template v-if="dlg.data">
              <dl class="dbs-access">
                <template v-for="[label, value] in accessRows" :key="label">
                  <dt>{{ label }}</dt>
                  <dd><span class="rmm-code">{{ label === 'Passwort' && !dlg.reveal ? '••••••••••••' : value }}</span>
                    <button v-if="label === 'Passwort'" class="btn btn-ghost btn-sm" @click="dlg.reveal = !dlg.reveal">{{ dlg.reveal ? 'Verbergen' : 'Anzeigen' }}</button>
                    <button class="btn btn-ghost btn-sm" @click="copy(value)">Kopieren</button></dd>
                </template>
              </dl>
              <div class="rmm-actions">
                <button class="btn btn-secondary btn-sm" @click="copy(dlg.data.url)">Verbindungs-URL kopieren</button>
                <button class="btn btn-secondary btn-sm" @click="downloadCa">CA-Datei (root.crt)</button>
                <button class="btn btn-ghost btn-sm dbs-danger" :disabled="busy" @click="rotate">Neues Passwort</button>
              </div>
              <p class="rmm-muted dbs-small">Mit der CA-Datei prüft die Gegenseite, dass sie wirklich mit diesem Server spricht (<span class="rmm-code">sslmode=verify-full</span>).</p>
            </template>
            <p v-if="copied" class="rmm-muted dbs-small">Kopiert.</p>
          </template>

          <template v-else-if="dlg.kind === 'backups'">
            <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy" @click="submit('backups', 'POST')">Jetzt sichern</button></div>
            <p v-if="!dlg.list && !dlg.error" class="rmm-muted">Lese die Sicherungen …</p>
            <p v-else-if="dlg.list && !dlg.list.length" class="rmm-muted">Noch keine Sicherung.</p>
            <table v-else-if="dlg.list" class="table">
              <thead><tr><th>Stand</th><th>Größe</th><th></th></tr></thead>
              <tbody><tr v-for="b in dlg.list" :key="b.file">
                <td>{{ date(b.at) }}<div class="rmm-code dbs-small">{{ b.file }}</div></td><td>{{ bytes(b.size) }}</td>
                <td class="dbs-right"><button class="btn btn-ghost btn-sm" @click="open('restore', dlg.db, { file: b.file, at: b.at })">Zurückspielen</button></td>
              </tr></tbody>
            </table>
          </template>

          <form v-else class="dbs-stack" @submit.prevent="submit(dlg.kind, 'POST', { confirm: dlg.confirm, file: dlg.file })">
            <p v-if="dlg.kind === 'restore'">„{{ dlg.db.name }}“ auf den Stand vom <strong>{{ date(dlg.at) }}</strong> zurücksetzen. Alles danach
              ist in der Datenbank weg; der jetzige Stand wird vorher gesichert. Offene Verbindungen werden getrennt.</p>
            <p v-else>„{{ dlg.db.name }}“ löschen. Läuft die Datenbank, wird sie vorher noch einmal gesichert. Daten und Sicherungen bleiben auf dem
              Server liegen, bis sie dort jemand von Hand entfernt.</p>
            <label class="dbs-field">Zur Bestätigung den Namen eingeben <input v-model.trim="dlg.confirm" class="input" autocomplete="off" :placeholder="dlg.db.name" /></label>
            <div class="rmm-actions"><button class="btn btn-danger" :disabled="busy || dlg.confirm !== dlg.db.name">{{ dlg.kind === 'restore' ? 'Zurückspielen' : 'Löschen' }}</button></div>
          </form>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { copyText } from '../utils/httpProbe'
import AppIcon from '../components/AppIcon.vue'

const INSTALL = 'curl -fsSLO https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/server/dbserver/rimperio-db.sh\n'
  + 'sudo bash rimperio-db.sh install --domain db.example.com'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
// shallowRef: pick() vergleicht Objekte (server.value !== s) - ein Proxy waere nie gleich.
const servers = shallowRef([])
const candidates = ref([])
const candidate = ref('')
const server = shallowRef(null)
const info = ref(null)
const job = ref(null)
const dlg = ref(null)
const adding = ref(false)
const loaded = ref(false)
const loading = ref(false)
const busy = ref(false)
const copied = ref(false)
const error = ref('')
const notice = ref('')
let timer = null

const running = computed(() => !!job.value && !job.value.done)
const base = () => `/api/rmm/db-servers/${encodeURIComponent(server.value.agent_uid)}`
const date = v => new Date(v).toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
function bytes(n) {
  let i = 0
  while (n >= 1024 && i < 4) { n /= 1024; i++ }
  return `${n.toLocaleString('de-DE', { maximumFractionDigits: i ? 1 : 0 })} ${['B', 'KB', 'MB', 'GB', 'TB'][i]}`
}
const certSoon = d => d.cert_until && new Date(d.cert_until) - Date.now() < 14 * 86400e3
// Ohne Sicherung zaehlt das Alter der Datenbank - eine neue ist noch nicht ueberfaellig.
const backupOld = d => Date.now() - new Date(d.last_backup || d.created || 0) > 36 * 3600e3
const oldBackups = computed(() => (info.value?.databases || []).filter(backupOld).map(d => d.name))
function stateOf(d) {
  if (d.state === 'running') {
    if (d.health === 'healthy') return { text: 'läuft', cls: 'badge-success' }
    if (d.health === 'starting') return { text: 'startet', cls: 'badge-warning' }
    return { text: 'antwortet nicht', cls: 'badge-danger' }
  }
  return d.state === 'exited' ? { text: 'angehalten', cls: 'badge-neutral' } : { text: d.state, cls: 'badge-danger' }
}

async function load() {
  error.value = ''
  try {
    const r = await auth.api('/api/rmm/db-servers')
    servers.value = r.servers
    candidates.value = r.candidates
    loaded.value = true
    const want = server.value?.agent_uid || route.query.agent
    const s = r.servers.find(x => x.agent_uid === want) || r.servers[0]
    if (s) await pick(s)
    else { server.value = null; info.value = null }
  } catch (e) { error.value = e.message }
}
async function pick(s) {
  clearTimeout(timer)
  if (server.value?.agent_uid !== s.agent_uid) { info.value = null; job.value = null; notice.value = '' }
  server.value = s
  router.replace({ query: { ...route.query, agent: s.agent_uid } })
  try {
    const a = await auth.api(`${base()}/active`)
    if (server.value !== s) return
    if (a.job) follow(a.job)
    else await loadList()
  } catch (e) { error.value = e.message }
}
async function loadList() {
  const s = server.value
  loading.value = true
  try {
    const r = await auth.api(`${base()}/databases`)
    if (server.value === s) { info.value = r; error.value = '' }
  } catch (e) { if (server.value === s) error.value = e.message } finally { if (server.value === s) loading.value = false }
}

// Auftrag verfolgen; danach die Liste neu holen (der Agent arbeitet nacheinander).
function follow(j) {
  const s = server.value
  job.value = j
  clearTimeout(timer)
  timer = setTimeout(async function poll() {
    try {
      const r = await auth.api(`${base()}/jobs/${j.id}`)
      if (server.value !== s) return
      job.value = r
      if (r.done) { await loadList(); return }
    } catch { /* kurz nicht erreichbar - weiter fragen */ }
    if (server.value === s) timer = setTimeout(poll, 2000)
  }, 1500)
}

async function addServer() {
  busy.value = true
  error.value = ''
  try {
    const uid = candidate.value
    await auth.api('/api/rmm/db-servers', { method: 'POST', body: { agent_uid: uid } })
    adding.value = false
    candidate.value = ''
    server.value = { agent_uid: uid }
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function forget() {
  if (!confirm(`${server.value.hostname} aus dieser Liste nehmen? Auf dem Server ändert sich nichts, die Datenbanken laufen weiter.`)) return
  try {
    await auth.api(base(), { method: 'DELETE' })
    server.value = null
    await load()
  } catch (e) { error.value = e.message }
}

const TITLES = { create: 'Datenbank anlegen', allow: 'Erlaubte Netze', access: 'Zugang', backups: 'Sicherungen', restore: 'Zurückspielen', delete: 'Löschen' }
function open(kind, d, extra = {}) {
  copied.value = false
  dlg.value = { kind, db: d, title: d ? `${TITLES[kind]}: ${d.name}` : TITLES[kind], error: '', confirm: '', ...extra }
}
function close() { dlg.value = null }
function openCreate() { open('create', null, { name: '', description: '', allow: '', port: '' }) }

async function send(path, method, body) {
  busy.value = true
  const d = dlg.value
  try {
    follow(await auth.api(base() + path, { method, ...(body ? { body } : {}) }))
    dlg.value = null
  } catch (e) { if (d) d.error = e.message; else error.value = e.message } finally { busy.value = false }
}
const submit = (what, method, body) => send(`/databases/${dlg.value.db.name}/${what}`, method, body)
const submitCreate = () => send('/databases', 'POST', {
  name: dlg.value.name, description: dlg.value.description, allow: dlg.value.allow, port: dlg.value.port || null })
function power(d, action) {
  const verb = { stop: 'anhalten', restart: 'neu starten' }[action]
  if (verb && !confirm(`„${d.name}“ ${verb}? Verbindungen werden getrennt.`)) return
  send(`/databases/${d.name}/power`, 'POST', { action })
}
function rotate() {
  if (!confirm(`Neues Passwort für „${dlg.value.db.name}“? Das alte gilt sofort nicht mehr – die Anwendung braucht dann das neue.`)) return
  submit('rotate', 'POST')
}
async function fill(kind, d, path, key) {
  open(kind, d)
  const mine = dlg.value
  try { mine[key] = await auth.api(`${base()}/databases/${d.name}/${path}`) } catch (e) { mine.error = e.message }
}
const showAccess = d => fill('access', d, 'credentials', 'data')
const showBackups = d => fill('backups', d, 'backups', 'list')
const accessRows = computed(() => {
  const a = dlg.value.data
  return [['Host', a.host], ['Port', String(a.port)], ['Datenbank', a.database], ['Benutzer', a.user], ['Passwort', a.password]]
})
async function copy(text) { copied.value = await copyText(text) }
function downloadCa() {
  const url = URL.createObjectURL(new Blob([dlg.value.data.ca], { type: 'application/x-pem-file' }))
  Object.assign(document.createElement('a'), { href: url, download: 'root.crt' }).click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

onMounted(load)
onBeforeUnmount(() => { server.value = null; clearTimeout(timer) })
</script>

<style scoped>
.page > .card { margin-bottom: 1rem; }
.dbs-stack { display: flex; flex-direction: column; gap: .75rem; }
.dbs-steps { margin: 0; padding-left: 1.2rem; list-style: decimal; display: flex; flex-direction: column; gap: .6rem; }
.dbs-code { margin: .4rem 0; padding: .6rem .75rem; border-radius: .5rem; border: 1px solid var(--color-border); font: 12.5px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 16rem; overflow: auto; }
.dbs-inline { display: flex; gap: .5rem; flex-wrap: wrap; margin-top: .4rem; }
.dbs-inline .input { width: auto; min-width: 14rem; }
.dbs-scroll { overflow-x: auto; }
.dbs-actions { display: flex; gap: .3rem; flex-wrap: wrap; justify-content: flex-end; }
.dbs-right { text-align: right; }
.dbs-small { font-size: .78rem; }
.dbs-warn { color: var(--color-warning); }
.dbs-danger { color: var(--color-danger); }
.dbs-modal { width: min(640px, 96vw); max-width: 96vw; }
.dbs-field { display: flex; flex-direction: column; gap: .3rem; font-size: .88rem; }
.dbs-access { display: grid; grid-template-columns: auto 1fr; gap: .35rem 1rem; align-items: center; margin: 0; }
.dbs-access dt { color: var(--color-text-muted); }
.dbs-access dd { margin: 0; display: flex; gap: .4rem; align-items: center; flex-wrap: wrap; overflow-wrap: anywhere; }
</style>
