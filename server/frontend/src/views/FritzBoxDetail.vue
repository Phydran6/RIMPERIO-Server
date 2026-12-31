<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Eine FRITZ!Box im Detail: System, Internet, WLAN,
                   Geraete im Heimnetz (Wake-on-LAN), Neustart, FRITZ!OS-Update,
                   Sonde und Einstellungen; Reiter Protokolle (Ereignisse,
                   Anrufliste), Einstellungen (WLAN, Portfreigaben), Sicherung
                   (.export), Zugang (aendern, Vaultwarden-Eintrag zuordnen) und
                   Alle Funktionen (TR-064), Provider-Check (Leitung
                   gemessen gegen die Box); dazu die komplette
                   Weboberflaeche der Box im Browser.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <router-link to="/devices/fritzbox" class="rmm-muted">← FRITZ!Box</router-link>
        <h1 class="page-title">
          <span class="rmm-dot" :class="b && b.status === 'ok' ? 'is-online' : (b && ['down', 'critical'].includes(b.status) ? 'is-offline' : '')" />
          {{ b?.name || 'FRITZ!Box' }}
          <span v-if="b" class="badge" :class="STATUS[b.status]?.[0]">{{ STATUS[b.status]?.[1] || b.status }}</span>
        </h1>
        <p v-if="b" class="page-subtitle">{{ b.model || 'FRITZ!Box' }} · FRITZ!OS {{ b.firmware || '–' }} ·
          <span class="rmm-code">{{ b.host }}</span>
          <template v-if="b.via_agent"> · Sonde <router-link :to="`/rmm/agents/${b.via_agent.agent_uid}`">{{ b.via_agent.hostname }}</router-link></template>
          <template v-else> · direkt vom Server</template>
          · gelesen {{ fmtAgo(b.last_ok_at) }}</p>
      </div>
      <div v-if="b && auth.isAdmin" class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="busy || webBusy" title="Die komplette Oberfläche der Box – jede Einstellung, über die Sonde" @click="openWeb">
          {{ webBusy ? 'Melde an …' : 'Oberfläche der Box öffnen' }}</button>
        <button class="btn btn-secondary btn-sm" :disabled="busy" @click="refresh"><AppIcon name="refresh" :size="15" /> Neu lesen</button>
        <button class="btn btn-secondary btn-sm" :disabled="busy" @click="confirmAction('reboot')"><AppIcon name="power" :size="15" /> Neustart</button>
        <button class="btn btn-ghost btn-sm" @click="openEdit">Einstellungen</button>
      </div>
    </div>
    <LiveStrip :about="`fritz:${route.params.id}`" auto />

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <p v-if="webUrl" class="rmm-note">Der Browser hat das neue Fenster blockiert.
      <a :href="webUrl" target="_blank" rel="noopener noreferrer" @click="webUrl = ''">Oberfläche der Box hier öffnen</a> (gilt eine Minute).</p>
    <p v-if="b?.last_error" class="rmm-note is-error">{{ b.last_error }}
      <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" style="margin-left:.5rem" @click="openEdit(true)">Neu anmelden</button></p>

    <nav v-if="b" class="rmm-tabs">
      <button v-for="t in tabs" :key="t.key" :class="{ 'is-active': tab === t.key }" @click="setTab(t.key)">{{ t.label }}</button>
    </nav>

    <FritzLogs v-if="b && tab === 'logs'" :box="b" @refreshed="b = $event" />
    <FritzSettings v-if="b && tab === 'settings' && auth.isAdmin" :box="b" @open-web="openWeb" />
    <FritzBackup v-if="b && tab === 'backup'" :box="b" @open-web="openWeb" />
    <SystemAccess v-if="b && tab === 'access' && auth.isAdmin" kind="fritzbox" :id="b.id" @changed="load" />
    <FritzTr064 v-if="b && tab === 'functions' && auth.isAdmin" :box="b" @open-web="openWeb" />
    <LineCheckCard v-if="b && tab === 'line'" :fritz-id="b.id" />

    <template v-if="b && tab === 'overview'">
      <section v-if="b.problems.length" class="card">
        <div class="card-header"><h2 class="card-title">Probleme</h2></div>
        <div class="card-body"><ul class="fd-list">
          <li v-for="p in b.problems" :key="p.what"><span class="badge" :class="p.level === 'critical' ? 'badge-danger' : 'badge-warning'">{{ p.level === 'critical' ? 'kritisch' : 'Hinweis' }}</span> {{ p.text }}
            <button v-if="p.what === 'update' && auth.isAdmin" class="btn btn-secondary btn-sm" style="margin-left:.5rem" :disabled="busy" @click="confirmAction('update')">Update einspielen</button></li>
        </ul></div>
      </section>

      <div class="fd-grid">
        <section class="card">
          <div class="card-header"><h2 class="card-title">System</h2></div>
          <dl class="card-body fd-facts">
            <div><dt>Modell</dt><dd>{{ sys.model || '–' }}</dd></div>
            <div><dt>Seriennummer</dt><dd class="rmm-code">{{ sys.serial || '–' }}</dd></div>
            <div><dt>FRITZ!OS</dt><dd>{{ sys.firmware || '–' }}</dd></div>
            <div><dt>Laufzeit</dt><dd>{{ fmtUptime(sys.uptime) }}</dd></div>
            <div><dt>Update</dt><dd>
              <span v-if="upd.available" class="badge badge-warning">{{ upd.version || 'verfügbar' }}</span>
              <span v-else class="rmm-muted">{{ st.update ? 'aktuell' : '–' }}</span>
              <a v-if="upd.info_url" :href="upd.info_url" target="_blank" rel="noopener" class="rmm-muted"> Hinweise</a></dd></div>
            <div><dt>Sonde</dt><dd>
              <template v-if="b.via_agent"><span class="rmm-dot" :class="b.via_agent.ready ? 'is-online' : 'is-offline'" />
                {{ b.via_agent.hostname }}<div class="rmm-muted">{{ b.via_agent.ready ? 'verbunden' : 'nicht verbunden' }}<template v-if="b.relay?.last_ms != null"> · {{ b.relay.last_ms }} ms</template></div></template>
              <span v-else class="rmm-muted">keine – direkt vom Server</span></dd></div>
          </dl>
        </section>

        <section class="card">
          <div class="card-header"><h2 class="card-title">Internet</h2></div>
          <dl class="card-body fd-facts">
            <div><dt>Verbindung</dt><dd :class="wan.connection_status && wan.connection_status !== 'Connected' ? 'is-bad' : ''">{{ wan.connection_status === 'Connected' ? 'verbunden' : (wan.connection_status || '–') }}
              <div class="rmm-muted">{{ wan.uptime ? 'seit ' + fmtUptime(wan.uptime) : '' }}</div></dd></div>
            <div><dt>Anschluss</dt><dd>{{ wan.access_type || '–' }}<div class="rmm-muted">Leitung {{ wan.link_status || '–' }}</div></dd></div>
            <div><dt>Externe IP</dt><dd class="rmm-code">{{ wan.external_ip || '–' }}</dd></div>
            <div><dt>Leitung</dt><dd>{{ fmtRate(wan.max_down_bps, 'bit/s') }} ↓ · {{ fmtRate(wan.max_up_bps, 'bit/s') }} ↑
              <div><a href="#" class="rmm-muted" @click.prevent="setTab('line')">Provider-Check: gemessen gegen die Leitung</a></div></dd></div>
            <div><dt>Gesendet</dt><dd>{{ fmtBytes(wan.bytes_sent) }}</dd></div>
            <div><dt>Empfangen</dt><dd>{{ fmtBytes(wan.bytes_received) }}</dd></div>
          </dl>
        </section>

        <section class="card">
          <div class="card-header"><h2 class="card-title">WLAN</h2></div>
          <div class="card-body">
            <p v-if="!wlan.length" class="rmm-muted">Keine Funknetze gemeldet.</p>
            <ul v-else class="fd-list">
              <li v-for="w in wlan" :key="w.index">
                <span class="badge" :class="w.enabled ? 'badge-success' : 'badge-neutral'">{{ w.enabled ? 'an' : 'aus' }}</span>
                <strong>{{ w.ssid || '–' }}</strong>
                <span class="rmm-muted">{{ bandLabel(w) }}{{ w.channel ? ' · Kanal ' + w.channel : '' }}{{ w.clients != null ? ' · ' + w.clients + ' Geräte' : '' }}</span>
              </li>
            </ul>
          </div>
        </section>

        <section class="card">
          <div class="card-header"><h2 class="card-title">Ereignisprotokoll</h2></div>
          <div class="card-body text-sm space-y-2">
            <p v-if="!b.collect_logs" class="rmm-muted">Abgeschaltet (Einstellungen).</p>
            <template v-else>
              <p>Wird bei jeder Abfrage übernommen{{ st.logs ? ` – zuletzt ${st.logs.new} neue Einträge, ${st.logs.via === 'web' ? 'mit Ereignis-ID über die Weboberfläche' : 'ohne Ereignis-ID über TR-064'}` : '' }}.</p>
              <p v-if="st.errors?.logs" class="rmm-note is-error">{{ st.errors.logs }}</p>
              <div class="rmm-actions">
                <button class="btn btn-secondary btn-sm" @click="setTab('logs')">Protokoll ansehen</button>
                <router-link class="btn btn-ghost btn-sm" :to="`/devices/${encodeURIComponent(b.name)}`">In den Logs</router-link>
              </div>
            </template>
          </div>
        </section>
      </div>

      <section class="card">
        <div class="card-header">
          <h2 class="card-title">Geräte im Heimnetz <span class="rmm-muted">· {{ st.hosts_active ?? '–' }} aktiv von {{ hosts.length || st.hosts_total || '–' }}</span></h2>
          <label class="fd-check"><input v-model="onlyActive" type="checkbox" /> nur aktive</label>
        </div>
        <div class="rmm-table-wrap">
          <table class="table">
            <thead><tr><th>Name</th><th>IP</th><th>MAC</th><th>Verbindung</th><th></th></tr></thead>
            <tbody>
              <tr v-if="!shownHosts.length"><td colspan="5" class="rmm-muted">{{ st.errors?.hosts || 'Keine Geräte.' }}</td></tr>
              <tr v-for="h in shownHosts" :key="h.mac + h.ip">
                <td><span class="rmm-dot" :class="h.active ? 'is-online' : 'is-offline'" /> {{ h.name || '–' }}<span v-if="h.guest" class="badge badge-neutral" style="margin-left:.35rem">Gast</span></td>
                <td class="rmm-code">{{ h.ip || '–' }}</td>
                <td class="rmm-code">{{ h.mac || '–' }}</td>
                <td>{{ h.interface || '–' }}<span v-if="h.speed" class="rmm-muted"> · {{ h.speed }} Mbit/s</span></td>
                <td style="text-align:right">
                  <button v-if="auth.isAdmin && !h.active && h.mac" class="btn btn-ghost btn-sm" :disabled="busy" @click="wake(h)">Aufwecken</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- Bestaetigen ---------------------------------------------------------- -->
    <div v-if="ask" class="modal-backdrop" @click.self="ask = null">
      <div class="modal max-w-lg">
        <div class="card-header"><h2 class="card-title">{{ ask.action === 'reboot' ? 'FRITZ!Box neu starten' : 'FRITZ!OS-Update einspielen' }}</h2></div>
        <div class="card-body space-y-3 text-sm">
          <p>{{ ask.action === 'reboot' ? 'Internet, WLAN und Telefonie sind für ein bis zwei Minuten weg.' : 'Die Box lädt das Update, spielt es ein und startet neu – einige Minuten ohne Internet.' }}
            <template v-if="b?.via_agent"> Die Sonde {{ b.via_agent.hostname }} verliert dabei kurz die Verbindung zu RIMPERIO und meldet sich danach von selbst.</template></p>
          <label class="rmm-form">Zur Bestätigung <strong>{{ ask.word }}</strong> eingeben<input v-model="ask.typed" class="input" @keydown.enter="runAction" /></label>
          <p v-if="ask.error" class="rmm-note is-error">{{ ask.error }}</p>
          <div class="rmm-actions">
            <button class="btn btn-danger btn-sm" :disabled="busy || ask.typed !== ask.word" @click="runAction">{{ ask.action === 'reboot' ? 'Neu starten' : 'Update starten' }}</button>
            <button class="btn btn-ghost btn-sm" @click="ask = null">Abbrechen</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Einstellungen ------------------------------------------------------- -->
    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <div class="modal max-w-2xl">
        <div class="card-header">
          <h2 class="card-title">Einstellungen</h2>
          <button class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body text-sm">
          <div class="rmm-form">
            <label>Name<input v-model="edit.name" class="input" /></label>
            <label>Standort<input v-model="edit.site" class="input" /></label>
            <label class="is-wide">Sonde
              <select v-model="edit.via_agent_id" class="select">
                <option v-for="a in probes" :key="a.id" :value="a.id">{{ a.hostname }} · {{ a.site }}{{ a.ready ? '' : ' · nicht verbunden' }}</option>
                <option :value="null">Keine – direkt vom RIMPERIO-Server</option>
              </select></label>
            <label>Abfrage alle (Sekunden)<input v-model.number="edit.poll_interval_sec" type="number" min="60" class="input" /></label>
            <label class="pol-check"><input v-model="edit.collect_logs" type="checkbox" /> Ereignisprotokoll übernehmen</label>
            <label class="pol-check"><input v-model="edit.enabled" type="checkbox" /> Abfrage eingeschaltet</label>
            <template v-if="edit.relogin">
              <label>Benutzer der Box<input v-model="edit.username" class="input" autocomplete="off" :placeholder="b?.secret?.username || ''" /></label>
              <label>Neues Kennwort<input v-model="edit.password" type="password" class="input" autocomplete="off" /></label>
            </template>
            <p v-if="edit.error" class="is-wide rmm-note is-error">{{ edit.error }}</p>
            <div class="is-wide rmm-actions">
              <button class="btn btn-primary btn-sm" :disabled="busy" @click="save">{{ busy ? 'Speichere …' : 'Speichern' }}</button>
              <button v-if="!edit.relogin" class="btn btn-secondary btn-sm" @click="edit.relogin = true">Anmeldung ändern</button>
              <button class="btn btn-danger btn-sm" :disabled="busy" @click="remove">FRITZ!Box entfernen</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LiveStrip from '../components/LiveStrip.vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import FritzBackup from '../components/fritz/FritzBackup.vue'
import FritzLogs from '../components/fritz/FritzLogs.vue'
import FritzSettings from '../components/fritz/FritzSettings.vue'
import FritzTr064 from '../components/fritz/FritzTr064.vue'
import LineCheckCard from '../components/LineCheckCard.vue'
import SystemAccess from '../components/SystemAccess.vue'
import { fmtAgo, fmtRate, fmtUptime } from '../utils/rmm'
import { every } from '../utils/poll'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const b = ref(null)
const probes = ref([])
const error = ref('')
const notice = ref('')
const busy = ref(false)
const ask = ref(null)
const edit = ref(null)
const onlyActive = ref(true)
const webBusy = ref(false)
const webUrl = ref('')
let timer = null

const tabs = computed(() => [
  { key: 'overview', label: 'Übersicht' },
  { key: 'logs', label: 'Protokolle' },
  { key: 'line', label: 'Provider-Check' },
  ...(auth.isAdmin ? [{ key: 'settings', label: 'Einstellungen' }] : []),
  { key: 'backup', label: 'Sicherung' },
  ...(auth.isAdmin ? [{ key: 'access', label: 'Zugang' }] : []),
  ...(auth.isAdmin ? [{ key: 'functions', label: 'Alle Funktionen' }] : []),
])
const tab = ref(tabs.value.some(t => t.key === route.query.tab) ? String(route.query.tab) : 'overview')
function setTab(key) {
  tab.value = key
  router.replace({ query: { ...route.query, tab: key === 'overview' ? undefined : key } })
}

// Komplette Weboberflaeche der Box (app/fritzweb.py): Fenster gleich beim Klick
// oeffnen - nach dem await wuerde der Browser es als Popup blockieren.
async function openWeb() {
  error.value = ''; webUrl.value = ''
  const w = window.open('', '_blank')
  // Die Box-Seiten laufen auf eigener Adresse (eigener Port) und sollen dieses
  // Fenster nicht umlenken koennen.
  if (w) { try { w.opener = null } catch { /* egal */ } }
  webBusy.value = true
  try {
    const r = await auth.api(`/api/fritzbox/${route.params.id}/web`, { method: 'POST' })
    if (w && !w.closed) { w.location.href = r.url } else { webUrl.value = r.url }
  } catch (e) {
    if (w) w.close()
    error.value = e.message
  } finally { webBusy.value = false }
}

const STATUS = {
  ok: ['badge-success', 'in Ordnung'], warning: ['badge-warning', 'Hinweis'], critical: ['badge-danger', 'kritisch'],
  down: ['badge-danger', 'nicht erreichbar'], unknown: ['badge-neutral', 'ungeprüft'],
}
const st = computed(() => b.value?.state || {})
const sys = computed(() => st.value.system || {})
const wan = computed(() => st.value.wan || {})
const upd = computed(() => st.value.update || {})
const wlan = computed(() => st.value.wlan || [])
const hosts = computed(() => st.value.hosts || [])
const shownHosts = computed(() => (onlyActive.value ? hosts.value.filter(h => h.active) : hosts.value))

function bandLabel(w) {
  const band = { 2400: '2,4 GHz', 5000: '5 GHz', 6000: '6 GHz', 60000: '60 GHz' }[w.band] || w.band
  return band || `Netz ${w.index}`
}
function fmtBytes(v) {
  if (v == null) return '–'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let n = Number(v); let i = 0
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`
}

async function load() {
  try { b.value = await auth.api(`/api/fritzbox/${route.params.id}`); error.value = '' } catch (e) { error.value = e.message }
}
async function refresh() {
  busy.value = true; notice.value = ''
  try { b.value = await auth.api(`/api/fritzbox/${route.params.id}/refresh`, { method: 'POST' }); notice.value = 'Neu gelesen.' } catch (e) { error.value = e.message } finally { busy.value = false }
}
function confirmAction(action) {
  ask.value = { action, word: action === 'reboot' ? 'NEUSTART' : 'UPDATE', typed: '', error: '' }
}
async function runAction() {
  const a = ask.value
  if (!a || a.typed !== a.word) return
  busy.value = true
  try {
    const r = await auth.api(`/api/fritzbox/${route.params.id}/action`, { method: 'POST', body: { action: a.action, confirm: a.typed } })
    notice.value = r.message
    ask.value = null
  } catch (e) { a.error = e.message } finally { busy.value = false }
}
async function wake(h) {
  busy.value = true; notice.value = ''
  try {
    const r = await auth.api(`/api/fritzbox/${route.params.id}/action`, { method: 'POST', body: { action: 'wake', mac: h.mac } })
    notice.value = r.message
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function openEdit(relogin = false) {
  const x = b.value
  edit.value = { name: x.name, site: x.site, via_agent_id: x.via_agent_id, poll_interval_sec: x.poll_interval_sec,
    collect_logs: x.collect_logs, enabled: x.enabled, relogin: relogin === true, username: '', password: '', error: '' }
  try { probes.value = await auth.api('/api/fritzbox/probes') } catch (e) { edit.value.error = e.message }
}
async function save() {
  const e = edit.value
  e.error = ''
  busy.value = true
  try {
    b.value = await auth.api(`/api/fritzbox/${route.params.id}`, { method: 'PUT', body: {
      name: e.name, site: e.site, enabled: e.enabled, collect_logs: e.collect_logs,
      poll_interval_sec: e.poll_interval_sec || 300, via_agent_id: e.via_agent_id } })
    if (e.relogin && (e.password || e.username)) {
      b.value = await auth.api('/api/fritzbox/connect', { method: 'POST', body: {
        fritz_id: b.value.id, host: b.value.host, name: b.value.name, site: b.value.site,
        username: e.username.trim() || b.value.secret?.username || '', password: e.password,
        via_agent_id: b.value.via_agent_id, collect_logs: b.value.collect_logs,
        web_port: b.value.web_port, tr064_port: b.value.tr064_port } })
    }
    edit.value = null
    notice.value = 'Gespeichert.'
  } catch (err) { e.error = err.message } finally { busy.value = false }
}
async function remove() {
  if (!window.confirm(`FRITZ!Box „${b.value.name}“ entfernen? Ihre bisherigen Logs bleiben erhalten.`)) return
  busy.value = true
  try { await auth.api(`/api/fritzbox/${route.params.id}`, { method: 'DELETE' }); router.push('/devices/fritzbox') } catch (e) { edit.value.error = e.message } finally { busy.value = false }
}

onMounted(() => { load(); timer = every(load, 30000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.pol-check, .fd-check { flex-direction: row !important; align-items: center; gap: .5rem !important; display: flex; font-size: .85rem; }
.fd-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr)); margin-bottom: .75rem; }
.fd-facts { display: grid; grid-template-columns: 1fr 1fr; gap: .6rem 1rem; margin: 0; font-size: .875rem; }
.fd-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.fd-facts dd { margin: 0; overflow-wrap: anywhere; }
.fd-facts .is-bad { color: var(--color-danger); }
.fd-list { margin: 0; padding-left: 0; list-style: none; display: flex; flex-direction: column; gap: .4rem; font-size: .875rem; }
.fd-list li { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
</style>
