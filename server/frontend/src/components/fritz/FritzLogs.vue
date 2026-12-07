<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.07.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - FRITZ!Box: Ereignisprotokoll (gespeichert, mit
                   Filter) und Anrufliste (live von der Box)
     ============================================================================== -->
<template>
  <div>
    <nav class="rmm-tabs fz-sub">
      <button :class="{ 'is-active': view === 'events' }" @click="view = 'events'">Ereignisprotokoll</button>
      <button v-if="auth.isAdmin" :class="{ 'is-active': view === 'calls' }" @click="showCalls">Anrufliste</button>
    </nav>

    <section v-if="view === 'events'" class="card">
      <div class="card-header fz-head">
        <div class="fz-filters">
          <select v-model="level" class="select" @change="load()">
            <option value="">alle Stufen</option>
            <option value="emergency,alert,critical,error">Fehler</option>
            <option value="warning">Warnungen</option>
            <option value="notice">Hinweise</option>
            <option value="info">Info</option>
          </select>
          <select v-model="source" class="select" @change="load()">
            <option value="">alle Bereiche</option>
            <option v-for="(label, k) in SOURCES" :key="k" :value="k">{{ label }}</option>
          </select>
          <input v-model="q" class="input" placeholder="Suchen …" @keydown.enter="load()" />
          <button class="btn btn-ghost btn-sm" @click="load()">Filtern</button>
        </div>
        <div class="rmm-actions">
          <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="busy" @click="fetchNow">
            <AppIcon name="refresh" :size="15" /> Jetzt von der Box holen</button>
          <router-link v-if="box.name" class="btn btn-ghost btn-sm" :to="`/devices/${encodeURIComponent(box.name)}`">In den Logs öffnen</router-link>
        </div>
      </div>
      <p v-if="!box.collect_logs" class="rmm-note">Das Ereignisprotokoll wird für diese Box nicht übernommen (Einstellungen).</p>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p>
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Zeit</th><th>Stufe</th><th>Bereich</th><th>ID</th><th>Meldung</th></tr></thead>
          <tbody>
            <tr v-if="!items.length"><td colspan="5" class="rmm-muted">{{ busy ? 'Lade …' : 'Keine Einträge.' }}</td></tr>
            <tr v-for="e in items" :key="e.id">
              <td class="fz-nowrap">{{ fmtTime(e.timestamp) }}</td>
              <td><span class="badge" :class="LEVEL[e.level]?.[0] || 'badge-neutral'">{{ LEVEL[e.level]?.[1] || e.level }}</span></td>
              <td class="fz-nowrap">{{ SOURCES[e.source] || e.source }}</td>
              <td class="rmm-code">{{ e.event_id ?? '' }}</td>
              <td>{{ e.message }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="more" class="card-body"><button class="btn btn-ghost btn-sm" :disabled="busy" @click="load(true)">Ältere laden</button></div>
    </section>

    <section v-if="view === 'calls'" class="card">
      <div class="card-header fz-head">
        <h2 class="card-title">Anrufliste <span class="rmm-muted">· live von der Box</span></h2>
        <div class="rmm-actions">
          <select v-model="callFilter" class="select">
            <option value="">alle</option><option value="2">verpasst</option><option value="1">eingehend</option>
            <option value="3">ausgehend</option><option value="10">abgewiesen</option>
          </select>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="loadCalls"><AppIcon name="refresh" :size="15" /> Neu laden</button>
        </div>
      </div>
      <p v-if="callError" class="rmm-note is-error">{{ callError }}</p>
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Zeit</th><th>Art</th><th>Nummer</th><th>Name</th><th>Eigene Nummer</th><th>Gerät</th><th>Dauer</th></tr></thead>
          <tbody>
            <tr v-if="!shownCalls.length"><td colspan="7" class="rmm-muted">{{ busy ? 'Lade …' : 'Keine Anrufe.' }}</td></tr>
            <tr v-for="c in shownCalls" :key="c.id">
              <td class="fz-nowrap">{{ fmtTime(c.timestamp) }}</td>
              <td><span class="badge" :class="c.type === '2' ? 'badge-danger' : (c.type === '10' ? 'badge-warning' : 'badge-neutral')">{{ c.type_label }}</span></td>
              <td class="rmm-code">{{ c.number || 'unbekannt' }}</td>
              <td>{{ c.name }}</td>
              <td class="rmm-code">{{ c.own_number }}</td>
              <td>{{ c.device }}</td>
              <td>{{ c.duration }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { fmtTime } from '../../utils/rmm'

const props = defineProps({ box: { type: Object, required: true } })
const emit = defineEmits(['refreshed'])
const auth = useAuthStore()

const SOURCES = { 'fritzbox-sys': 'System', 'fritzbox-net': 'Internet', 'fritzbox-wlan': 'WLAN', 'fritzbox-fon': 'Telefonie',
  'fritzbox-usb': 'USB', 'fritzbox-auth': 'Anmeldung', 'fritzbox-audit': 'Einstellungen', fritzbox: 'sonstige' }
const LEVEL = { emergency: ['badge-danger', 'Notfall'], alert: ['badge-danger', 'Alarm'], critical: ['badge-danger', 'kritisch'],
  error: ['badge-danger', 'Fehler'], warning: ['badge-warning', 'Warnung'], notice: ['badge-primary', 'Hinweis'],
  info: ['badge-neutral', 'Info'], debug: ['badge-neutral', 'Debug'] }

const view = ref('events')
const items = ref([])
const more = ref(false)
const level = ref('')
const source = ref('')
const q = ref('')
const busy = ref(false)
const error = ref('')
const calls = ref([])
const callsLoaded = ref(false)
const callError = ref('')
const callFilter = ref('')
const shownCalls = computed(() => (callFilter.value ? calls.value.filter(c => c.type === callFilter.value) : calls.value))

async function load(older = false) {
  busy.value = true; error.value = ''
  try {
    const p = new URLSearchParams({ limit: '200' })
    if (level.value) p.set('level', level.value)
    if (source.value) p.set('source', source.value)
    if (q.value.trim()) p.set('q', q.value.trim())
    if (older && items.value.length) p.set('before_id', String(items.value[items.value.length - 1].id))
    const r = await auth.api(`/api/fritzbox/${props.box.id}/logs?${p}`)
    items.value = older ? [...items.value, ...r.items] : r.items
    more.value = r.more
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function fetchNow() {
  busy.value = true; error.value = ''
  try {
    const b = await auth.api(`/api/fritzbox/${props.box.id}/refresh?logs=true`, { method: 'POST' })
    emit('refreshed', b)
    if (b.state?.errors?.logs) error.value = b.state.errors.logs
  } catch (e) { error.value = e.message } finally { busy.value = false }
  await load()
}
async function loadCalls() {
  busy.value = true; callError.value = ''
  try { calls.value = await auth.api(`/api/fritzbox/${props.box.id}/calls?limit=300`); callsLoaded.value = true } catch (e) { callError.value = e.message } finally { busy.value = false }
}
function showCalls() {
  view.value = 'calls'
  if (!callsLoaded.value) loadCalls()
}
onMounted(() => load())
</script>

<style scoped>
.fz-sub { margin-top: -.25rem; }
.fz-head { display: flex; flex-wrap: wrap; gap: .5rem; justify-content: space-between; align-items: center; }
.fz-filters { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; }
.fz-filters .select, .fz-filters .input { width: auto; min-width: 9rem; }
.fz-nowrap { white-space: nowrap; }
</style>
