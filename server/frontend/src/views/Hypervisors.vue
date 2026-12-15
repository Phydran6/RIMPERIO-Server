<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Überwachung -> Hypervisoren: alle Proxmox-VE- und
                   Hyper-V-Hosts auf einen Blick (Knoten, Gäste, Auslastung,
                   offene Probleme), dazu Takt und Schwellen der Überwachung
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
          <strong>Hyper-V</strong> meldet der RIMPERIO-Agent auf dem Hyper-V-Host alle 5 Minuten (Agent ab 0.35.0).
        </p>
      </div>
      <div class="rmm-actions">
        <label class="rmm-muted"><input v-model="onlyProblems" type="checkbox" /> nur Probleme</label>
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
          <label>Proxmox abfragen alle (Sekunden)<input v-model.number="settings.interval" type="number" min="60" max="3600" class="input" /></label>
          <label>Speicher: Warnung ab %<input v-model.number="settings.storage_warn" type="number" min="50" max="99" class="input" /></label>
          <label>Speicher: kritisch ab %<input v-model.number="settings.storage_crit" type="number" min="51" max="100" class="input" /></label>
          <label>Knoten-RAM: Warnung ab %<input v-model.number="settings.mem_warn" type="number" min="50" max="100" class="input" /></label>
          <label>Prüfpunkt/Snapshot zu alt ab Tagen (0 = aus)<input v-model.number="settings.checkpoint_days" type="number" min="0" max="365" class="input" /></label>
          <label>Zertifikat: Warnung ab Tagen vor Ablauf<input v-model.number="settings.cert_days" type="number" min="0" max="90" class="input" /></label>
          <label>SSD: Warnung ab % Restlebensdauer<input v-model.number="settings.wearout_warn" type="number" min="0" max="50" class="input" /></label>
          <label>Proxmox nicht erreichbar: melden nach Fehlversuchen<input v-model.number="settings.unreachable_after" type="number" min="1" max="20" class="input" /></label>
          <label class="hv-check"><input v-model="settings.guest_down" type="checkbox" /> melden, wenn ein Gast läuft und dann nicht mehr</label>
        </div>
        <div class="rmm-actions mt-3">
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="saveSettings">Speichern</button>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="settings = { ...defaults }">Standard</button>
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
          beginnt von selbst. Hyper-V: den RIMPERIO-Agent auf dem Hyper-V-Host installieren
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
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo } from '../utils/rmm'
import { PLATFORM_BADGE, barClass, fmtBytes, pct } from '../utils/hypervisor'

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

onMounted(() => { load(); loadSettings(); timer = setInterval(load, 60000) })
onBeforeUnmount(() => clearInterval(timer))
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
</style>
