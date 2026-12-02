<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.01.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Geraete -> FRITZ!Box: Uebersicht und Einrichten.
                   Die Box wird ueber einen RIMPERIO-Agent (Windows/Linux) im
                   selben Netz angesprochen - der Agent ist die Sonde.

     Einrichten in zwei Schritten:
       1. Sonde waehlen (Agent im Netz der Box) und suchen lassen: fritz.box,
          Gateway seines Netzes, 192.168.178.1 - oder Adresse von Hand.
       2. Anmelden mit einem Benutzer der Box (Recht "FRITZ!Box Einstellungen").
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">FRITZ!Box</h1>
        <p class="page-subtitle">
          FRITZ!Boxen über einen RIMPERIO-Agent im selben Netz als Sonde – ein Windows- oder Linux-Rechner dort genügt.
          Der Agent fragt die Box im eigenen Netz ab und schickt die Antwort über seine ohnehin offene HTTPS-Verbindung
          (kein offener Port, kein MyFRITZ!). Zustand, Internetverbindung, WLAN, Geräte im Heimnetz, FRITZ!OS-Update,
          Neustart, Wake-on-LAN – und das Ereignisprotokoll landet in den <router-link to="/logs">Logs</router-link>.
        </p>
      </div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="openWizard()"><AppIcon name="plus" :size="16" /> FRITZ!Box verbinden</button>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div v-if="!items.length && !loading" class="card">
      <div class="card-body fb-empty">
        <AppIcon name="router" :size="28" />
        <p><strong>Noch keine FRITZ!Box verbunden.</strong></p>
        <p class="rmm-muted">Voraussetzung: ein Rechner mit RIMPERIO-Agent (ab Version 0.5.0) im Netz der Box.</p>
        <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="openWizard()">FRITZ!Box verbinden</button>
      </div>
    </div>

    <div class="fb-grid">
      <router-link v-for="b in items" :key="b.id" :to="`/devices/fritzbox/${b.id}`" class="card fb-card" :style="b.enabled ? '' : 'opacity:.6'">
        <header class="fb-head">
          <span class="rmm-dot" :class="dotClass(b.status)" />
          <strong>{{ b.name }}</strong>
          <span class="badge" :class="STATUS[b.status]?.[0] || 'badge-neutral'">{{ STATUS[b.status]?.[1] || b.status }}</span>
        </header>
        <dl class="fb-facts">
          <div><dt>Modell</dt><dd>{{ b.model || '–' }}<div class="rmm-muted">FRITZ!OS {{ b.firmware || '–' }}</div></dd></div>
          <div><dt>Sonde</dt><dd>
            <template v-if="b.via_agent"><span class="rmm-dot" :class="b.via_agent.ready ? 'is-online' : 'is-offline'" />
              {{ b.via_agent.hostname }}<div class="rmm-muted">{{ b.via_agent.site }} · <span class="rmm-code">{{ b.host }}</span></div></template>
            <span v-else class="rmm-muted">direkt vom Server · <span class="rmm-code">{{ b.host }}</span></span></dd></div>
          <div><dt>Internet</dt><dd>
            <span v-if="b.internet.status" :class="b.internet.status === 'Connected' ? '' : 'is-bad'">{{ b.internet.status === 'Connected' ? 'verbunden' : b.internet.status }}</span>
            <span v-else class="rmm-muted">–</span>
            <div class="rmm-muted">{{ b.internet.access_type || '' }}<template v-if="b.internet.max_down_bps"> · {{ fmtRate(b.internet.max_down_bps, 'bit/s') }} ↓</template></div></dd></div>
          <div><dt>Heimnetz</dt><dd>{{ b.hosts_active != null ? b.hosts_active + ' Geräte aktiv' : '–' }}
            <div class="rmm-muted">gelesen {{ fmtAgo(b.last_ok_at) }}</div></dd></div>
        </dl>
        <div v-if="b.update.available"><span class="badge badge-warning">FRITZ!OS {{ b.update.version || 'Update' }} verfügbar</span></div>
        <ul v-if="b.problems.length" class="fb-problems">
          <li v-for="p in b.problems.slice(0, 3)" :key="p.what" :class="p.level === 'critical' ? 'is-bad' : 'is-warn'">{{ p.text }}</li>
        </ul>
      </router-link>
    </div>

    <!-- Assistent ----------------------------------------------------------- -->
    <div v-if="wizard" class="modal-backdrop" @click.self="!busy && (wizard = null)">
      <div class="modal max-w-3xl">
        <div class="card-header">
          <h2 class="card-title">FRITZ!Box verbinden <span class="rmm-muted">· Schritt {{ wizard.step }} von 2</span></h2>
          <button class="btn-icon" aria-label="Schließen" @click="wizard = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <template v-if="wizard.step === 1">
            <div class="rmm-form">
              <label class="is-wide">Sonde – Rechner mit RIMPERIO-Agent im Netz der FRITZ!Box
                <select v-model="wizard.via_agent_id" class="select" @change="onProbe">
                  <option :value="null" disabled>– Agent wählen –</option>
                  <option v-for="a in probes" :key="a.id" :value="a.id" :disabled="!a.ready">
                    {{ a.hostname }} · {{ a.site }}{{ a.ip ? ' · ' + a.ip : '' }}{{ a.ready ? '' : (a.live ? ' · zu alt (ab 0.5.0)' : ' · nicht verbunden') }}
                  </option>
                  <option value="direct">Keine Sonde – direkt vom RIMPERIO-Server</option>
                </select>
                <span v-if="!probes.some(a => a.ready)" class="rmm-muted">Gerade ist kein Agent verbunden, der weiterleiten kann.</span>
              </label>
            </div>
            <div class="rmm-actions">
              <button class="btn btn-secondary btn-sm" :disabled="busy || !wizard.via_agent_id" @click="search()">{{ busy ? 'Suche …' : 'Im Netz der Sonde suchen' }}</button>
            </div>
            <p v-if="wizard.tried.length && !wizard.found.length && !wizard.error" class="rmm-muted">Gefragt: {{ wizard.tried.join(', ') }}</p>
            <div v-if="wizard.found.length" class="rmm-table-wrap">
              <table class="table">
                <thead><tr><th>Adresse</th><th>Box</th><th></th></tr></thead>
                <tbody>
                  <tr v-for="f in wizard.found" :key="f.host">
                    <td class="rmm-code">{{ f.host }}</td>
                    <td>{{ f.model || f.friendly_name }}<div class="rmm-muted">{{ f.version }}</div></td>
                    <td style="text-align:right"><button class="btn btn-primary btn-sm" @click="pick(f)">Übernehmen</button></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="rmm-form">
              <label>Adresse von Hand (vom Agent aus gesehen)<input v-model="wizard.host" class="input" placeholder="fritz.box oder 192.168.178.1" @keydown.enter="search(wizard.host)" /></label>
              <div class="rmm-actions" style="align-self:end">
                <button class="btn btn-primary btn-sm" :disabled="busy || !wizard.host || !wizard.via_agent_id" @click="search(wizard.host)">Prüfen und weiter</button>
              </div>
            </div>
            <p v-if="wizard.error" class="rmm-note is-error">{{ wizard.error }}</p>
          </template>

          <template v-if="wizard.step === 2">
            <div class="fb-found">
              <AppIcon name="router" :size="20" />
              <div><strong>{{ wizard.box?.model || 'FRITZ!Box' }}</strong> unter <span class="rmm-code">{{ wizard.host }}</span>
                <div class="rmm-muted">{{ wizard.box?.version ? 'FRITZ!OS ' + wizard.box.version + ' · ' : '' }}{{ probeLabel }}</div></div>
            </div>
            <div class="rmm-form">
              <label>Name (optional)<input v-model="wizard.name" class="input" placeholder="leer = Name der Box" /></label>
              <label>Standort<input v-model="wizard.site" class="input" /></label>
              <label>Benutzer der Box<input v-model="wizard.username" class="input" autocomplete="off" placeholder="leer bei Anmeldung nur mit Kennwort" /></label>
              <label>Kennwort<input v-model="wizard.password" type="password" class="input" autocomplete="off" @keydown.enter="connect" /></label>
              <label class="pol-check is-wide"><input v-model="wizard.collect_logs" type="checkbox" /> Ereignisprotokoll in die Logs übernehmen</label>
              <details class="is-wide">
                <summary class="rmm-muted" style="cursor:pointer">Erweitert</summary>
                <div class="rmm-form mt-2">
                  <label>Port Weboberfläche<input v-model.number="wizard.web_port" type="number" class="input" placeholder="80" /></label>
                  <label>Port TR-064<input v-model.number="wizard.tr064_port" type="number" class="input" placeholder="49000" /></label>
                </div>
              </details>
              <p class="is-wide rmm-muted">Tipp: in der Box unter <em>System → FRITZ!Box-Benutzer</em> einen eigenen Benutzer „rimperio“
                mit dem Recht <em>FRITZ!Box Einstellungen</em> anlegen. TR-064 muss an sein:
                <em>Heimnetz → Netzwerk → Netzwerkeinstellungen → Zugriff für Anwendungen zulassen</em> (ab Werk an).
                Das Kennwort liegt in <router-link to="/integrations/vault">Vaultwarden</router-link> oder lokal verschlüsselt.</p>
              <p v-if="wizard.error" class="is-wide rmm-note is-error">{{ wizard.error }}</p>
              <div class="is-wide rmm-actions">
                <button class="btn btn-primary btn-sm" :disabled="busy || !wizard.password" @click="connect">{{ busy ? 'Melde an …' : 'Anmelden und verbinden' }}</button>
                <button class="btn btn-ghost btn-sm" :disabled="busy" @click="wizard.step = 1">Zurück</button>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { fmtAgo, fmtRate } from '../utils/rmm'

const auth = useAuthStore()
const router = useRouter()
const items = ref([])
const probes = ref([])
const loading = ref(true)
const error = ref('')
const busy = ref(false)
const wizard = ref(null)

const STATUS = {
  ok: ['badge-success', 'in Ordnung'], warning: ['badge-warning', 'Hinweis'], critical: ['badge-danger', 'kritisch'],
  down: ['badge-danger', 'nicht erreichbar'], unknown: ['badge-neutral', 'ungeprüft'],
}
const dotClass = s => (s === 'ok' ? 'is-online' : (s === 'down' || s === 'critical' ? 'is-offline' : ''))

const probeLabel = computed(() => {
  const w = wizard.value
  if (!w || w.via_agent_id === 'direct') return 'direkt vom RIMPERIO-Server'
  const a = probes.value.find(x => x.id === w.via_agent_id)
  return a ? `über die Sonde ${a.hostname} (${a.site})` : ''
})

async function load() {
  try { items.value = await auth.api('/api/fritzbox'); error.value = '' } catch (e) { error.value = e.message } finally { loading.value = false }
}

async function openWizard() {
  wizard.value = { step: 1, via_agent_id: null, host: '', found: [], tried: [], box: null, name: '', site: 'Standard',
    username: '', password: '', collect_logs: true, web_port: null, tr064_port: null, error: '' }
  try { probes.value = await auth.api('/api/fritzbox/probes') } catch (e) { wizard.value.error = e.message }
  const first = probes.value.find(a => a.ready)
  if (first) { wizard.value.via_agent_id = first.id; onProbe(); search() }
}
function onProbe() {
  const w = wizard.value
  w.found = []; w.tried = []; w.error = ''
  const a = probes.value.find(x => x.id === w.via_agent_id)
  if (a && (!w.site || w.site === 'Standard')) w.site = a.site || 'Standard'
}
async function search(host = '') {
  const w = wizard.value
  w.error = ''
  busy.value = true
  try {
    const r = await auth.api('/api/fritzbox/search', { method: 'POST', body: {
      via_agent_id: w.via_agent_id === 'direct' ? null : w.via_agent_id, host: (host || '').trim() } })
    w.found = r.found || []
    w.tried = r.tried || []
    if (r.message) w.error = r.message
    if (host && w.found.length) pick(w.found[0])
  } catch (e) { w.error = e.message } finally { busy.value = false }
}
function pick(found) {
  const w = wizard.value
  w.box = found; w.host = found.host; w.error = ''; w.step = 2
}
async function connect() {
  const w = wizard.value
  w.error = ''
  busy.value = true
  try {
    const r = await auth.api('/api/fritzbox/connect', { method: 'POST', body: {
      host: w.host.trim(), name: w.name, username: w.username.trim(), password: w.password, site: w.site,
      via_agent_id: w.via_agent_id === 'direct' ? null : w.via_agent_id, collect_logs: w.collect_logs,
      web_port: w.web_port || null, tr064_port: w.tr064_port || null } })
    wizard.value = null
    await load()
    router.push(`/devices/fritzbox/${r.id}`)
  } catch (e) { w.error = e.message } finally { busy.value = false }
}

function onKey(e) { if (e.key === 'Escape' && wizard.value && !busy.value) wizard.value = null }
onMounted(() => { window.addEventListener('keydown', onKey); load() })
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<style scoped>
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; }
.fb-empty { display: flex; flex-direction: column; align-items: center; gap: .5rem; text-align: center; padding: 2rem 1rem; color: var(--color-text-secondary); }
.fb-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fill, minmax(min(100%, 22rem), 1fr)); }
.fb-card { padding: 1rem; display: flex; flex-direction: column; gap: .6rem; color: inherit; text-decoration: none; }
.fb-card:hover { border-color: var(--color-primary); }
.fb-head { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; font-size: 1rem; }
.fb-facts { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem 1rem; margin: 0; font-size: .875rem; }
.fb-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.fb-facts dd { margin: 0; overflow-wrap: anywhere; }
.fb-facts .is-bad { color: var(--color-danger); }
.fb-problems { margin: 0; padding-left: 1rem; font-size: .8rem; }
.fb-problems .is-bad { color: var(--color-danger); }
.fb-problems .is-warn { color: var(--color-warning); }
.fb-found { display: flex; gap: .75rem; align-items: flex-start; padding: .75rem; border: 1px solid var(--color-border); border-radius: var(--radius); }
</style>
