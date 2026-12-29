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
        <h1 class="page-title">{{ t('dbServers.title') }}</h1>
        <p class="page-subtitle">{{ t('dbServers.intro') }}
          <router-link to="/help/docs/dbserver">{{ t('dbServers.handbook') }}</router-link></p>
      </div>
      <div class="rmm-actions">
        <button class="btn btn-secondary btn-sm" @click="adding = !adding"><AppIcon name="plus" :size="15" /> {{ t('dbServers.addServer') }}</button>
        <button class="btn btn-secondary btn-sm" :disabled="loading || running" @click="load"><AppIcon name="refresh" :size="15" /> {{ t('dbServers.reload') }}</button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section v-if="adding || (loaded && !servers.length)" class="card">
      <div class="card-header"><h2 class="card-title">{{ t('dbServers.addServer') }}</h2></div>
      <div class="card-body dbs-stack">
        <ol class="dbs-steps">
          <li>{{ t('dbServers.step1') }} <router-link to="/rmm">{{ t('dbServers.toComputers') }}</router-link></li>
          <li>{{ t('dbServers.step2') }}
            <pre class="dbs-code">{{ install }}</pre>
            <button class="btn btn-ghost btn-sm" @click="copy(install)">{{ t('dbServers.copyCommand') }}</button></li>
          <li>{{ t('dbServers.step3') }}</li>
          <li>{{ t('dbServers.step4') }}
            <span class="dbs-inline">
              <select v-model="candidate" class="input" :aria-label="t('dbServers.computer')">
                <option value="">{{ t('dbServers.chooseComputer') }}</option>
                <option v-for="c in candidates" :key="c.agent_uid" :value="c.agent_uid" :disabled="!c.online">{{ c.hostname }}{{ c.online ? '' : ' (offline)' }}</option>
              </select>
              <button class="btn btn-primary btn-sm" :disabled="!candidate || busy" @click="addServer">{{ busy ? t('dbServers.checking') : t('dbServers.addChecked') }}</button>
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
          <strong>{{ job.title }}: {{ !job.done ? t('dbServers.running') : job.ok ? t('dbServers.finished') : t('dbServers.failed') }}</strong>
          <p v-if="job.message" class="rmm-note is-error">{{ job.message }}</p>
          <pre v-if="job.output.length" class="dbs-code">{{ job.output.join('\n') }}</pre>
          <p v-if="!job.done" class="rmm-muted">{{ t('dbServers.keepsRunning') }}</p>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">{{ t('dbServers.databases') }} <span v-if="info" class="rmm-muted">*.{{ info.domain }} · {{ info.ip }} · {{ t('dbServers.free', { size: bytes(info.disk_free) }) }}</span></h2>
          <div class="rmm-actions">
            <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="forget">{{ t('dbServers.forget') }}</button>
            <button class="btn btn-primary btn-sm" :disabled="!info || busy || running" @click="openCreate">{{ t('dbServers.create') }}</button>
          </div>
        </div>
        <div class="card-body dbs-scroll">
          <p v-if="loading" class="rmm-muted">{{ t('dbServers.asking') }}</p>
          <p v-else-if="running && !info" class="rmm-muted">{{ t('dbServers.listLater') }}</p>
          <p v-else-if="info && !info.databases.length" class="rmm-muted">{{ t('dbServers.none') }}</p>
          <p v-if="oldBackups.length && !loading" class="rmm-note is-warning">{{ t('dbServers.oldBackup', { names: oldBackups.join(', ') }) }}</p>
          <table v-if="info?.databases.length && !loading" class="table">
            <thead><tr><th>{{ t('dbServers.name') }}</th><th>{{ t('dbServers.address') }}</th><th>{{ t('dbServers.state') }}</th><th>{{ t('dbServers.size') }}</th><th>{{ t('dbServers.networks') }}</th><th>{{ t('dbServers.lastBackup') }}</th><th></th></tr></thead>
            <tbody>
              <tr v-for="d in info.databases" :key="d.name">
                <td><strong>{{ d.name }}</strong><div v-if="d.description" class="rmm-muted dbs-small">{{ d.description }}</div></td>
                <td class="rmm-code">{{ d.host }}:{{ d.port }}</td>
                <td><span class="badge" :class="stateOf(d).cls">{{ stateOf(d).text }}</span>
                  <div v-if="certSoon(d)" class="dbs-small dbs-warn">{{ t('dbServers.certUntil', { date: date(d.cert_until) }) }}</div></td>
                <td>{{ d.size == null ? '–' : bytes(d.size) }}</td>
                <td class="rmm-code dbs-small">{{ d.allow.split(',').join(', ') }}</td>
                <td><span :class="{ 'badge badge-warning': backupOld(d) }">{{ d.last_backup ? date(d.last_backup) : t('dbServers.never') }}</span></td>
                <td>
                  <div class="dbs-actions">
                    <button class="btn btn-secondary btn-sm" :disabled="busy || running" @click="showAccess(d)">{{ t('dbServers.access') }}</button>
                    <button class="btn btn-secondary btn-sm" :disabled="busy || running" @click="showBackups(d)">{{ t('dbServers.backups') }}</button>
                    <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="open('allow', d, { allow: d.allow.split(',').join(', ') })">{{ t('dbServers.netsButton') }}</button>
                    <template v-if="d.state === 'running'">
                      <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'restart')">{{ t('dbServers.restart') }}</button>
                      <button class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'stop')">{{ t('dbServers.stop') }}</button>
                    </template>
                    <button v-else class="btn btn-ghost btn-sm" :disabled="busy || running" @click="power(d, 'start')">{{ t('dbServers.start') }}</button>
                    <button class="btn btn-ghost btn-sm dbs-danger" :disabled="busy || running" @click="open('delete', d)">{{ t('dbServers.delete') }}</button>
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
          <button class="btn-icon" :aria-label="t('dbServers.close')" @click="close"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body dbs-stack">
          <p v-if="dlg.error" class="rmm-note is-error" role="alert">{{ dlg.error }}</p>

          <form v-if="dlg.kind === 'create'" class="dbs-stack" @submit.prevent="submitCreate">
            <label class="dbs-field">{{ t('dbServers.name') }}
              <input v-model.trim="dlg.name" class="input" maxlength="30" required pattern="[a-z]([a-z0-9\-]*[a-z0-9])?" placeholder="wiki" autocomplete="off" />
              <span class="rmm-muted dbs-small">{{ t('dbServers.nameHint', { address: `${dlg.name || 'name'}.${info.domain}` }) }}</span></label>
            <label class="dbs-field">{{ t('dbServers.description') }} <input v-model="dlg.description" class="input" maxlength="200" /></label>
            <label class="dbs-field">{{ t('dbServers.networks') }}
              <input v-model="dlg.allow" class="input" placeholder="192.0.2.10/32, 198.51.100.0/24" />
              <span class="rmm-muted dbs-small">{{ t('dbServers.netsHint') }}</span></label>
            <label class="dbs-field">Port <input v-model.number="dlg.port" class="input" type="number" min="1024" max="65535" :placeholder="t('dbServers.nextPort')" /></label>
            <div class="rmm-actions"><button class="btn btn-primary" :disabled="busy">{{ t('dbServers.createButton') }}</button></div>
          </form>

          <form v-else-if="dlg.kind === 'allow'" class="dbs-stack" @submit.prevent="submit('allow', 'PUT', { allow: dlg.allow })">
            <label class="dbs-field">{{ t('dbServers.netsList') }} <input v-model="dlg.allow" class="input" required /></label>
            <p class="rmm-muted dbs-small">{{ t('dbServers.netsApply') }}</p>
            <div class="rmm-actions"><button class="btn btn-primary" :disabled="busy">{{ t('dbServers.save') }}</button></div>
          </form>

          <template v-else-if="dlg.kind === 'access'">
            <p v-if="!dlg.data && !dlg.error" class="rmm-muted">{{ t('dbServers.fetching') }}</p>
            <template v-if="dlg.data">
              <dl class="dbs-access">
                <template v-for="[label, value, secret] in accessRows" :key="label">
                  <dt>{{ label }}</dt>
                  <dd><span class="rmm-code">{{ secret && !dlg.reveal ? '••••••••••••' : value }}</span>
                    <button v-if="secret" class="btn btn-ghost btn-sm" @click="dlg.reveal = !dlg.reveal">{{ dlg.reveal ? t('dbServers.hide') : t('dbServers.reveal') }}</button>
                    <button class="btn btn-ghost btn-sm" @click="copy(value)">{{ t('dbServers.copy') }}</button></dd>
                </template>
              </dl>
              <div class="rmm-actions">
                <button class="btn btn-secondary btn-sm" @click="copy(dlg.data.url)">{{ t('dbServers.copyUrl') }}</button>
                <button class="btn btn-secondary btn-sm" @click="downloadCa">{{ t('dbServers.caFile') }}</button>
                <button class="btn btn-ghost btn-sm dbs-danger" :disabled="busy" @click="rotate">{{ t('dbServers.rotate') }}</button>
              </div>
              <p class="rmm-muted dbs-small">{{ t('dbServers.caHint') }}</p>
            </template>
            <p v-if="copied" class="rmm-muted dbs-small">{{ t('dbServers.copied') }}</p>
          </template>

          <template v-else-if="dlg.kind === 'backups'">
            <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy" @click="submit('backups', 'POST')">{{ t('dbServers.backupNow') }}</button></div>
            <p v-if="!dlg.list && !dlg.error" class="rmm-muted">{{ t('dbServers.readingBackups') }}</p>
            <p v-else-if="dlg.list && !dlg.list.length" class="rmm-muted">{{ t('dbServers.noBackups') }}</p>
            <table v-else-if="dlg.list" class="table">
              <thead><tr><th>{{ t('dbServers.asOf') }}</th><th>{{ t('dbServers.size') }}</th><th></th></tr></thead>
              <tbody><tr v-for="b in dlg.list" :key="b.file">
                <td>{{ date(b.at) }}<div class="rmm-code dbs-small">{{ b.file }}</div></td><td>{{ bytes(b.size) }}</td>
                <td class="dbs-right"><button class="btn btn-ghost btn-sm" @click="open('restore', dlg.db, { file: b.file, at: b.at })">{{ t('dbServers.restore') }}</button></td>
              </tr></tbody>
            </table>
          </template>

          <form v-else class="dbs-stack" @submit.prevent="submit(dlg.kind, 'POST', { confirm: dlg.confirm, file: dlg.file })">
            <p v-if="dlg.kind === 'restore'">{{ t('dbServers.restoreText', { name: dlg.db.name, date: date(dlg.at) }) }}</p>
            <p v-else>{{ t('dbServers.deleteText', { name: dlg.db.name }) }}</p>
            <label class="dbs-field">{{ t('dbServers.confirmName') }} <input v-model.trim="dlg.confirm" class="input" autocomplete="off" :placeholder="dlg.db.name" /></label>
            <div class="rmm-actions"><button class="btn btn-danger" :disabled="busy || dlg.confirm !== dlg.db.name">{{ t('dbServers.' + dlg.kind) }}</button></div>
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
import { useI18n } from '../i18n'
import { useInstallCommands } from '../utils/installCommands'
import AppIcon from '../components/AppIcon.vue'
import { serverDate } from '../utils/time'

const { t, locale } = useI18n()
const auth = useAuthStore()
const prefix = useInstallCommands(auth)
const install = computed(() => prefix.dbserver + ' \\\n  && sudo bash rimperio-db.sh install --domain db.example.com')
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
const date = v => serverDate(v).toLocaleString(locale.value === 'en' ? 'en-GB' : 'de-DE', { dateStyle: 'short', timeStyle: 'short' })
function bytes(n) {
  let i = 0
  while (n >= 1024 && i < 4) { n /= 1024; i++ }
  return `${n.toLocaleString(locale.value === 'en' ? 'en-GB' : 'de-DE', { maximumFractionDigits: i ? 1 : 0 })} ${['B', 'KB', 'MB', 'GB', 'TB'][i]}`
}
const certSoon = d => d.cert_until && serverDate(d.cert_until) - Date.now() < 14 * 86400e3
// Ohne Sicherung zaehlt das Alter der Datenbank - eine neue ist noch nicht ueberfaellig.
const backupOld = d => Date.now() - serverDate(d.last_backup || d.created || 0) > 36 * 3600e3
const oldBackups = computed(() => (info.value?.databases || []).filter(backupOld).map(d => d.name))
function stateOf(d) {
  if (d.state === 'running') {
    if (d.health === 'healthy') return { text: t('dbServers.healthy'), cls: 'badge-success' }
    if (d.health === 'starting') return { text: t('dbServers.starting'), cls: 'badge-warning' }
    return { text: t('dbServers.unhealthy'), cls: 'badge-danger' }
  }
  return d.state === 'exited' ? { text: t('dbServers.stopped'), cls: 'badge-neutral' } : { text: d.state, cls: 'badge-danger' }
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
  if (!confirm(t('dbServers.forgetAsk', { name: server.value.hostname }))) return
  try {
    await auth.api(base(), { method: 'DELETE' })
    server.value = null
    await load()
  } catch (e) { error.value = e.message }
}

const TITLES = { create: 'create', allow: 'networks', access: 'access', backups: 'backups', restore: 'restore', delete: 'delete' }
function open(kind, d, extra = {}) {
  copied.value = false
  dlg.value = { kind, db: d, title: t('dbServers.' + TITLES[kind]) + (d ? `: ${d.name}` : ''), error: '', confirm: '', ...extra }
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
  if (action !== 'start' && !confirm(t(`dbServers.${action}Ask`, { name: d.name }))) return
  send(`/databases/${d.name}/power`, 'POST', { action })
}
function rotate() {
  if (!confirm(t('dbServers.rotateAsk', { name: dlg.value.db.name }))) return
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
  return [['Host', a.host], ['Port', String(a.port)], [t('dbServers.database'), a.database], [t('dbServers.user'), a.user], [t('dbServers.password'), a.password, true]]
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
