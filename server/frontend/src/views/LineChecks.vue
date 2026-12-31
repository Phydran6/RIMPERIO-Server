<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Geraete -> Provider-Check: alle Internetleitungen
                   auf einen Blick (gemessen gegen Modem bzw. Vertrag), eine
                   Leitung im Detail, Check ohne Modem anlegen
     ============================================================================== -->
<template>
  <div class="page">
    <template v-if="route.params.id">
      <div class="page-header">
        <div>
          <router-link to="/devices/linechecks" class="rmm-muted">← Provider-Check</router-link>
          <h1 class="page-title">{{ current?.name || 'Leitung' }}</h1>
          <p v-if="current?.device" class="page-subtitle">
            <router-link :to="current.device.link">{{ current.device.kind === 'fritzbox' ? 'FRITZ!Box' : 'SNMP-Gerät' }} „{{ current.device.name }}“</router-link>
            <template v-if="current.device.model"> · {{ current.device.model }}</template></p>
        </div>
      </div>
      <LiveStrip :about="`line:${route.params.id}`" auto />
      <LineCheckCard :check-id="route.params.id" title="Leitung" @loaded="current = $event" @removed="router.push('/devices/linechecks')" />
    </template>

    <template v-else>
      <div class="page-header">
        <div>
          <h1 class="page-title">Provider-Check</h1>
          <p class="page-subtitle">
            Alle 30 Minuten misst ein RIMPERIO-Agent im Netz des Modems Download und Upload und vergleicht sie mit dem, was
            das Modem (FRITZ!Box, Digitalisierungsbox) bzw. der Vertrag sagt. Eine <strong>Provider-Störung</strong> meldet RIMPERIO
            erst, wenn die Leitung länger als 4 Stunden deutlich darunter liegt – einzelne Ausreißer und Latenz lösen nichts aus.
            Jede FRITZ!Box und jede Digitalisierungsbox (SNMP-Vorlage „DSL-Leitung“) bekommt den Check von selbst.
          </p>
        </div>
        <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" @click="openNew"><AppIcon name="plus" :size="16" /> Leitung ohne Modem</button>
      </div>

      <p v-if="error" class="rmm-note is-error">{{ error }}</p>
      <div v-if="!items.length && loaded" class="card"><div class="card-body text-sm">
        <p><strong>Noch keine Leitung.</strong></p>
        <p class="rmm-muted">Den Check bekommt jedes Modem von selbst: <router-link to="/devices/fritzbox">FRITZ!Box verbinden</router-link>
          oder eine Digitalisierungsbox als <router-link to="/rmm/snmp">SNMP-Gerät</router-link> mit der Vorlage „DSL-Leitung“ anlegen.</p>
      </div></div>

      <div v-else class="card">
        <div class="rmm-table-wrap">
          <table class="table">
            <thead><tr><th>Leitung</th><th>Status</th><th>Download</th><th>Upload</th><th>Ping</th><th>Gemessen</th><th>Misst</th></tr></thead>
            <tbody>
              <tr v-for="c in items" :key="c.id" class="lc-row" :style="c.enabled ? '' : 'opacity:.6'" @click="router.push(`/devices/linechecks/${c.id}`)">
                <td><strong>{{ c.name }}</strong>
                  <div class="rmm-muted">{{ c.device ? (c.device.kind === 'fritzbox' ? 'FRITZ!Box' : 'SNMP') : 'ohne Modem' }}{{ c.device?.model ? ' · ' + c.device.model : '' }}{{ showTenant ? ' · ' + tenantName(c.tenant_id) : '' }}</div></td>
                <td><span class="badge" :class="STATUS[c.status]?.[0] || 'badge-neutral'">{{ STATUS[c.status]?.[1] || c.status }}</span>
                  <div v-if="c.bad_since" class="rmm-muted">seit {{ fmtTime(c.bad_since) }}</div></td>
                <td>{{ mb(c.last.down_mbps) }}<div class="rmm-muted">von {{ mb(c.last.expected_down_mbps) }}</div></td>
                <td>{{ mb(c.last.up_mbps) }}<div class="rmm-muted">von {{ mb(c.last.expected_up_mbps) }}</div></td>
                <td>{{ c.last.ping_ms != null ? Math.round(c.last.ping_ms) + ' ms' : '–' }}</td>
                <td>{{ fmtAgo(c.last_run_at) }}</td>
                <td><template v-if="c.agent"><span class="rmm-dot" :class="c.agent.ready ? 'is-online' : 'is-offline'" /> {{ c.agent.hostname }}</template>
                  <span v-else class="rmm-muted">–</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <div v-if="form" class="modal-backdrop" @click.self="form = null">
      <div class="modal max-w-2xl">
        <div class="card-header">
          <h2 class="card-title">Leitung ohne Modem</h2>
          <button class="btn-icon" aria-label="Schließen" @click="form = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body text-sm space-y-3">
          <p class="rmm-muted">Für Router, die RIMPERIO nicht abfragen kann: Ein Agent im Netz misst, die Erwartung kommt aus dem Vertrag.</p>
          <div class="rmm-form">
            <label class="is-wide">Name<input v-model="form.name" class="input" placeholder="z. B. Büro Köln – Telekom" /></label>
            <label class="is-wide">Misst
              <select v-model="form.agent_id" class="select">
                <option v-for="a in agents" :key="a.id" :value="a.id">{{ a.hostname }} · {{ a.site }}{{ !a.live ? ' · nicht verbunden' : (a.capable ? '' : ' · zu alt') }}</option>
              </select></label>
            <label>Vertrag Download (Mbit/s)<input v-model.number="form.booked_down_mbps" type="number" min="0" step="any" class="input" /></label>
            <label>Vertrag Upload (Mbit/s)<input v-model.number="form.booked_up_mbps" type="number" min="0" step="any" class="input" /></label>
          </div>
          <p v-if="form.error" class="rmm-note is-error">{{ form.error }}</p>
          <div class="rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="busy || !form.name || !form.agent_id" @click="create">Anlegen</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LiveStrip from '../components/LiveStrip.vue'
import { useAuthStore } from '../stores/auth'
import { useTenantStore } from '../stores/tenantStore'
import AppIcon from '../components/AppIcon.vue'
import LineCheckCard from '../components/LineCheckCard.vue'
import { fmtAgo, fmtTime } from '../utils/rmm'
import { every } from '../utils/poll'

const auth = useAuthStore()
const tenantStore = useTenantStore()
const route = useRoute()
const router = useRouter()
const items = ref([])
const loaded = ref(false)
const error = ref('')
const current = ref(null)
const form = ref(null)
const agents = ref([])
const busy = ref(false)
let timer = null

const showTenant = computed(() => tenantStore.enabled && tenantStore.isProvider)
function tenantName(id) { return id ? tenantStore.tenants.find(t => t.id === id)?.name || `#${id}` : 'Betreiber' }

const STATUS = {
  ok: ['badge-success', 'in Ordnung'], degraded: ['badge-warning', 'zu langsam – beobachtet'],
  fault: ['badge-danger', 'Provider-Störung'], unknown: ['badge-neutral', 'ungeprüft'], error: ['badge-neutral', 'misst nicht'],
}
function mb(v) { return v == null ? '–' : `${Number(v).toLocaleString('de-DE', { maximumFractionDigits: v >= 100 ? 0 : 1 })} Mbit/s` }

async function load() {
  if (route.params.id) return
  try { items.value = await auth.api('/api/linechecks'); error.value = '' } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function openNew() {
  form.value = { name: '', agent_id: null, booked_down_mbps: null, booked_up_mbps: null, error: '' }
  try { agents.value = await auth.api('/api/linechecks/agents'); form.value.agent_id = agents.value[0]?.id || null } catch (e) { form.value.error = e.message }
}
async function create() {
  const f = form.value
  busy.value = true; f.error = ''
  try {
    const c = await auth.api('/api/linechecks', { method: 'POST', body: { name: f.name, agent_id: f.agent_id,
      booked_down_mbps: f.booked_down_mbps || null, booked_up_mbps: f.booked_up_mbps || null } })
    form.value = null
    router.push(`/devices/linechecks/${c.id}`)
  } catch (e) { f.error = e.message } finally { busy.value = false }
}

watch(() => route.params.id, load)
onMounted(() => { load(); timer = every(load, 60000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.lc-row { cursor: pointer; }
.lc-row:hover td { background: var(--color-surface-hover, var(--color-surface)); }
</style>
