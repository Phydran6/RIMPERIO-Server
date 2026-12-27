<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Überwachung -> Hypervisoren: alle Proxmox-VE-, VMware-
                   (vCenter/ESXi) und Hyper-V-Hosts auf einen Blick (Knoten, Gäste,
                   Auslastung, offene Probleme), VMware anbinden (direkt oder über
                   einen Agent am Standort), Takt und Schwellen der Überwachung
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Hypervisoren</h1>
        <p class="page-subtitle">
          Alle Hypervisoren mit Knoten, Gästen, Speicher, Replikation und Sicherungen.
          <strong>Proxmox VE</strong> fragt der Server alle {{ minutes }} Minuten selbst ab – über die Anbindung unter
          <router-link to="/devices/proxmox">Geräte → Proxmox</router-link>, ohne Agent auf den Knoten.
          <strong>VMware vCenter/ESXi</strong> fragt der Server genauso über die vSphere-API ab – mit einem Lesekonto,
          direkt oder über einen Agent am Standort.
          <strong>Hyper-V</strong> meldet der RIMPERIO-Agent auf dem Hyper-V-Host alle 5 Minuten (Agent ab 0.36.0).
        </p>
      </div>
      <div class="rmm-actions">
        <label class="rmm-muted"><input v-model="onlyProblems" type="checkbox" /> nur Probleme</label>
        <button v-if="auth.isSystemAdmin" class="btn btn-primary btn-sm" @click="openVmw()">
          <AppIcon name="plus" :size="16" /> VMware verbinden
        </button>
        <button v-if="auth.isSystemAdmin" class="btn btn-secondary btn-sm" @click="showSettings = !showSettings">
          <AppIcon name="settings" :size="16" /> Schwellen
        </button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section v-if="showSettings && settings" class="card mb-4">
      <div class="card-header"><h2 class="card-title">Takt und Schwellen</h2></div>
      <div class="card-body">
        <div class="hv-settings">
          <label>Proxmox/VMware abfragen alle (Sekunden)<input v-model.number="settings.interval" type="number" min="60" max="3600" class="input" /></label>
          <label>Speicher: Warnung ab %<input v-model.number="settings.storage_warn" type="number" min="50" max="99" class="input" /></label>
          <label>Speicher: kritisch ab %<input v-model.number="settings.storage_crit" type="number" min="51" max="100" class="input" /></label>
          <label>Knoten-RAM: Warnung ab %<input v-model.number="settings.mem_warn" type="number" min="50" max="100" class="input" /></label>
          <label>Prüfpunkt/Snapshot zu alt ab Tagen (0 = aus)<input v-model.number="settings.checkpoint_days" type="number" min="0" max="365" class="input" /></label>
          <label>Zertifikat: Warnung ab Tagen vor Ablauf<input v-model.number="settings.cert_days" type="number" min="0" max="90" class="input" /></label>
          <label>SSD: Warnung ab % Restlebensdauer<input v-model.number="settings.wearout_warn" type="number" min="0" max="50" class="input" /></label>
          <label>Proxmox/VMware nicht erreichbar: melden nach Fehlversuchen<input v-model.number="settings.unreachable_after" type="number" min="1" max="20" class="input" /></label>
          <label>VMware-Lizenz: Warnung ab Tagen vor Ablauf (0 = aus)<input v-model.number="settings.license_days" type="number" min="0" max="180" class="input" /></label>
          <label class="hv-check"><input v-model="settings.guest_down" type="checkbox" /> melden, wenn ein Gast läuft und dann nicht mehr</label>
          <label class="hv-check"><input v-model="settings.pve_smart" type="checkbox" /> Proxmox: SMART der Platten mit abfragen (ruft dort bei jeder Abfrage smartctl auf – manche USB-Adapter hängen sich daran auf)</label>
          <label class="hv-check"><input v-model="settings.vcenter_alarms" type="checkbox" /> ausgelöste vCenter-Alarme übernehmen (in vCenter quittierte nicht)</label>
        </div>
        <div class="rmm-actions mt-3">
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="saveSettings">Speichern</button>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="settings = { ...defaults }">Standard</button>
        </div>
      </div>
    </section>

    <section v-if="vmwForm" class="card mb-4">
      <div class="card-header"><h2 class="card-title">{{ vmwForm.id ? `VMware „${vmwForm.name}“ ändern` : 'VMware vCenter oder ESXi verbinden' }}</h2>
        <button class="btn btn-secondary btn-sm" @click="vmwForm = null">schließen</button></div>
      <div class="card-body">
        <p class="rmm-muted mb-3">
          Ein Konto mit der Rolle <strong>Nur Lesen</strong> genügt (vCenter: auf der obersten Ebene, an die Unterobjekte
          weitergegeben; ESXi: unter <em>Host → Berechtigungen</em>). Ein vCenter bringt alle Hosts, Cluster, VMs und
          Datastores mit – die Hosts darunter nicht noch einmal einzeln verbinden.
        </p>
        <div class="hv-settings">
          <label>Name<input v-model.trim="vmwForm.name" class="input" placeholder="vCenter Zentrale" /></label>
          <label>Adresse<input v-model.trim="vmwForm.url" class="input" placeholder="https://vcenter.firma.local" /></label>
          <label>Benutzer<input v-model.trim="vmwForm.username" class="input" autocomplete="off" placeholder="monitor@vsphere.local" /></label>
          <label>Passwort<input v-model="vmwForm.password" class="input" type="password" autocomplete="new-password"
                                :placeholder="vmwForm.id ? 'unverändert lassen' : ''" /></label>
          <label>Weg
            <select v-model="vmwForm.via_agent_id" class="input">
              <option :value="null">direkt vom RIMPERIO-Server</option>
              <option v-for="a in relayAgents" :key="a.id" :value="a.id">über Agent {{ a.hostname }} ({{ a.site }}){{ a.ready ? '' : ' – gerade nicht bereit' }}</option>
            </select>
          </label>
          <label class="hv-check"><input v-model="vmwForm.verify_tls" type="checkbox" /> Zertifikat prüfen (nur bei einem gültigen, nicht selbst signierten Zertifikat)</label>
          <label v-if="vmwForm.id" class="hv-check"><input v-model="vmwForm.enabled" type="checkbox" /> überwachen</label>
        </div>
        <p v-if="vmwTest" class="rmm-note mt-3" :class="vmwTest.ok ? 'is-ok' : 'is-error'">
          {{ vmwTest.message }}
          <template v-if="vmwTest.certificate"> · Zertifikat bis {{ fmtDate(vmwTest.certificate.not_after) }}{{ vmwTest.certificate.self_signed ? ', selbst signiert' : '' }}</template>
        </p>
        <div class="rmm-actions mt-3">
          <button class="btn btn-secondary btn-sm" :disabled="busy || !vmwForm.url" @click="testVmw">Verbindung prüfen</button>
          <button class="btn btn-primary btn-sm" :disabled="busy || !vmwForm.name || !vmwForm.url || (!vmwForm.id && (!vmwForm.username || !vmwForm.password))" @click="saveVmw">
            {{ vmwForm.id ? 'Speichern' : 'Verbinden' }}
          </button>
        </div>
      </div>
    </section>

    <div class="hv-tiles mb-4">
      <div class="card hv-tile"><div class="card-body"><dt>Hypervisoren</dt><dd>{{ items.length }}</dd></div></div>
      <div class="card hv-tile"><div class="card-body"><dt>Knoten online</dt><dd :class="totals.nodes_online < totals.nodes ? 'is-bad' : ''">{{ totals.nodes_online }} / {{ totals.nodes }}</dd></div></div>
      <div class="card hv-tile"><div class="card-body"><dt>Gäste laufen</dt><dd>{{ totals.running }} / {{ totals.guests }}</dd></div></div>
      <div class="card hv-tile"><div class="card-body"><dt>offene Probleme</dt><dd :class="totals.problems ? 'is-bad' : 'is-ok'">{{ totals.problems }}</dd></div></div>
    </div>

    <div v-if="loaded && !items.length" class="card">
      <div class="card-body hv-empty">
        <AppIcon name="stacks" :size="28" />
        <p><strong>Noch kein Hypervisor.</strong></p>
        <p class="rmm-muted">
          Proxmox: Host unter <router-link to="/devices/proxmox">Geräte → Proxmox</router-link> verbinden – die Überwachung
          beginnt von selbst. VMware: oben <em>VMware verbinden</em>. Hyper-V: den RIMPERIO-Agent auf dem Hyper-V-Host installieren
          (<router-link to="/rmm">Geräte → Rechner → Agent hinzufügen</router-link>).
        </p>
      </div>
    </div>
    <p v-else-if="loaded && !shown.length" class="rmm-muted">Keine Probleme.</p>

    <div class="hv-cards">
      <router-link v-for="h in shown" :key="h.key" :to="`/rmm/hypervisors/${h.key}`" class="card hv-card">
        <header class="hv-card-head">
          <span class="rmm-dot" :class="dot(h)" />
          <strong>{{ h.name }}</strong>
          <span class="badge" :class="PLATFORM_BADGE[h.platform]">{{ h.platform_label }}</span>
          <span v-if="h.cluster" class="badge badge-neutral" title="Cluster">{{ h.cluster }}</span>
          <span v-if="h.problems" class="badge badge-danger hv-problems">{{ h.problems }} Problem{{ h.problems === 1 ? '' : 'e' }}</span>
        </header>
        <p v-if="h.pending" class="rmm-muted">Wird gleich zum ersten Mal abgefragt …</p>
        <p v-else-if="h.error" class="rmm-muted is-bad hv-err">{{ h.error }}</p>
        <p v-else-if="h.stale" class="rmm-muted is-warn">Stand veraltet ({{ fmtAgo(h.collected_at) }}){{ h.power_state && h.power_state !== 'online' ? ' – Agent offline' : '' }}</p>
        <dl class="hv-facts">
          <div><dt>Knoten</dt><dd :class="h.nodes_online < h.nodes ? 'is-bad' : ''">{{ h.nodes_online }} / {{ h.nodes }}</dd></div>
          <div><dt>Gäste</dt><dd>{{ h.running }} laufen<span class="rmm-muted"> · {{ h.guests - h.running }} aus</span></dd></div>
          <div><dt>Speicher</dt><dd>{{ h.storages }}</dd></div>
          <div><dt>Version</dt><dd class="hv-ver">{{ h.version || '–' }}</dd></div>
        </dl>
        <div v-if="h.cpu !== null && h.cpu !== undefined" class="hv-load">
          <span class="rmm-muted">CPU</span>
          <div class="rmm-bar"><span :class="barClass(h.cpu, 80, 95)" :style="{ width: h.cpu + '%' }" /></div>
          <span>{{ Math.round(h.cpu) }} %</span>
          <span class="rmm-muted">RAM</span>
          <div class="rmm-bar"><span :class="barClass(pct(h.mem, h.maxmem), 85, 95)" :style="{ width: (pct(h.mem, h.maxmem) || 0) + '%' }" /></div>
          <span>{{ fmtBytes(h.mem) }} / {{ fmtBytes(h.maxmem) }}</span>
        </div>
        <footer class="rmm-muted">Stand {{ h.collected_at ? fmtAgo(h.collected_at) : '–' }}</footer>
      </router-link>
    </div>

    <section v-if="auth.isSystemAdmin && vmwHosts.length" class="card mt-4">
      <div class="card-header"><h2 class="card-title">VMware-Anbindungen</h2></div>
      <div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Name</th><th>Adresse</th><th>Art</th><th>Weg</th><th>Benutzer</th><th>zuletzt</th><th></th></tr></thead>
        <tbody><tr v-for="v in vmwHosts" :key="v.id">
          <td><strong>{{ v.name }}</strong> <span v-if="!v.enabled" class="badge badge-neutral">aus</span></td>
          <td class="rmm-code">{{ v.url }}</td>
          <td>{{ v.kind === 'vcenter' ? 'vCenter' : (v.kind === 'esxi' ? 'ESXi' : '–') }} <span class="rmm-muted">{{ (v.version || '').replace(/^VMware (vCenter Server|ESXi)\s*/, '') }}</span></td>
          <td>{{ v.via_agent ? `Agent ${v.via_agent.hostname}` : 'direkt' }}</td>
          <td>{{ v.secret?.username || (v.secret?.backend === 'vaultwarden' ? 'Vaultwarden' : '–') }}</td>
          <td :class="v.last_error ? 'is-bad' : ''">{{ v.last_error ? v.last_error : (v.last_ok_at ? fmtAgo(v.last_ok_at) : '–') }}</td>
          <td class="hv-row-actions">
            <button class="btn btn-secondary btn-sm" @click="openVmw(v)">Ändern</button>
            <button class="btn btn-secondary btn-sm" title="Zugang ändern oder Vaultwarden-Eintrag zuordnen" @click="accessVmw = v">Zugang</button>
            <button class="btn btn-secondary btn-sm" :disabled="busy" @click="removeVmw(v)">Entfernen</button>
          </td>
        </tr></tbody>
      </table></div>
    </section>

    <div v-if="accessVmw" class="modal-backdrop" @click.self="accessVmw = null">
      <div class="modal max-w-3xl">
        <div class="card-header">
          <h2 class="card-title">Zugang · {{ accessVmw.name }}</h2>
          <button class="btn-icon" aria-label="Schließen" @click="accessVmw = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body overflow-y-auto">
          <SystemAccess kind="vmware" :id="accessVmw.id" @changed="loadVmw" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import SystemAccess from '../components/SystemAccess.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo } from '../utils/rmm'
import { PLATFORM_BADGE, barClass, fmtBytes, pct } from '../utils/hypervisor'
import { serverDate } from '../utils/time'
import { every } from '../utils/poll'

const auth = useAuthStore()
const items = ref([])
const loaded = ref(false)
const error = ref('')
const notice = ref('')
const onlyProblems = ref(false)
const showSettings = ref(false)
const settings = ref(null)
const defaults = ref({})
const busy = ref(false)
const vmwHosts = ref([])
const vmwForm = ref(null)
const accessVmw = ref(null)
const vmwTest = ref(null)
const relayAgents = ref([])
let timer = null

const minutes = computed(() => Math.round((settings.value?.interval || 300) / 60))
const problem = h => h.problems > 0 || !!h.error || (h.nodes_online < h.nodes)
const shown = computed(() => items.value.filter(h => !onlyProblems.value || problem(h)))
const totals = computed(() => {
  const t = { nodes: 0, nodes_online: 0, guests: 0, running: 0, problems: 0 }
  for (const h of items.value) for (const k of Object.keys(t)) t[k] += Number(h[k]) || 0
  return t
})
const dot = h => (h.error || h.problems ? 'is-offline' : (h.stale ? '' : 'is-online'))

async function load() {
  try {
    items.value = await auth.api('/api/hypervisors')
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}

const fmtDate = iso => (iso ? serverDate(iso).toLocaleDateString('de-DE') : '–')

async function loadVmw() {
  if (!auth.isSystemAdmin) return
  try { vmwHosts.value = await auth.api('/api/hypervisors/vmware') } catch { vmwHosts.value = [] }
}

async function openVmw(v = null) {
  vmwTest.value = null
  vmwForm.value = v
    ? { id: v.id, name: v.name, url: v.url, username: v.secret?.username || '', password: '', verify_tls: v.verify_tls,
        enabled: v.enabled, via_agent_id: v.via_agent_id || null }
    : { id: null, name: '', url: '', username: '', password: '', verify_tls: false, enabled: true, via_agent_id: null }
  if (!relayAgents.value.length) {
    try { relayAgents.value = await auth.api('/api/nas/relay-agents') } catch { relayAgents.value = [] }
  }
}

async function testVmw() {
  busy.value = true
  vmwTest.value = null
  const f = vmwForm.value
  try {
    vmwTest.value = await auth.api('/api/hypervisors/vmware/test', { method: 'POST', body: {
      url: f.url, username: f.username, password: f.password, verify_tls: f.verify_tls,
      via_agent_id: f.via_agent_id, host_id: f.id } })
  } catch (e) { vmwTest.value = { ok: false, message: e.message } } finally { busy.value = false }
}

async function saveVmw() {
  busy.value = true
  const f = vmwForm.value
  const body = { name: f.name, url: f.url, username: f.username, password: f.password || null, verify_tls: f.verify_tls,
                 enabled: f.enabled, via_agent_id: f.via_agent_id }
  try {
    await auth.api(f.id ? `/api/hypervisors/vmware/${f.id}` : '/api/hypervisors/vmware', { method: f.id ? 'PUT' : 'POST', body })
    notice.value = f.id ? 'Gespeichert.' : `„${f.name}“ verbunden – die erste Abfrage läuft.`
    setTimeout(() => { notice.value = '' }, 5000)
    vmwForm.value = null
    await Promise.all([loadVmw(), load()])
    setTimeout(load, 15000)
  } catch (e) { vmwTest.value = { ok: false, message: e.message } } finally { busy.value = false }
}

async function removeVmw(v) {
  if (!confirm(`VMware „${v.name}“ nicht mehr überwachen? Offene Alarme werden geschlossen, der Verlauf gelöscht.`)) return
  busy.value = true
  try {
    await auth.api(`/api/hypervisors/vmware/${v.id}`, { method: 'DELETE' })
    await Promise.all([loadVmw(), load()])
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

async function loadSettings() {
  try {
    const r = await auth.api('/api/hypervisors/settings')
    settings.value = { ...r.settings }
    defaults.value = r.defaults
  } catch { /* Mandanten sehen die Schwellen nicht */ }
}

async function saveSettings() {
  busy.value = true
  try {
    const r = await auth.api('/api/hypervisors/settings', { method: 'PUT', body: settings.value })
    settings.value = { ...r.settings }
    notice.value = 'Gespeichert.'
    setTimeout(() => { notice.value = '' }, 3000)
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

onMounted(() => { load(); loadSettings(); loadVmw(); timer = every(load, 60000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.hv-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .75rem; }
.hv-tile dt { font-size: .8rem; opacity: .7; }
.hv-tile dd { font-size: 1.6rem; font-weight: 700; margin: 0; }
.hv-tile dd.is-ok { color: var(--color-success, #16a34a); }
.hv-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(21rem, 1fr)); gap: 1rem; }
.hv-card { display: flex; flex-direction: column; gap: .6rem; padding: 1rem; color: inherit; text-decoration: none; }
.hv-card:hover { border-color: var(--color-primary); }
.hv-card-head { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.hv-problems { margin-left: auto; }
.hv-facts { display: grid; grid-template-columns: repeat(2, 1fr); gap: .4rem 1rem; margin: 0; }
.hv-facts dt { font-size: .72rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: .03em; }
.hv-facts dd { margin: 0; font-weight: 500; }
.hv-ver { font-size: .8rem; overflow-wrap: anywhere; }
.hv-load { display: grid; grid-template-columns: auto 1fr auto; gap: .3rem .6rem; align-items: center; font-size: .8rem; }
.hv-err { overflow-wrap: anywhere; }
.hv-empty { text-align: center; display: flex; flex-direction: column; align-items: center; gap: .4rem; }
.hv-settings { display: grid; grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr)); gap: .75rem 1.25rem; }
.hv-settings label { display: flex; flex-direction: column; gap: .25rem; font-size: .85rem; }
.hv-settings .hv-check { flex-direction: row; align-items: center; gap: .5rem; }
.hv-row-actions { display: flex; gap: .4rem; justify-content: flex-end; white-space: nowrap; }
</style>
