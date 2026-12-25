<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.22.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Geraete: Liste mit Suche, Filter und Sammelbefehlen.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Geräte</h1><p class="page-subtitle">Alle registrierten Telefone und Tablets.</p></div>
      <router-link v-if="auth.isAdmin" class="btn btn-primary btn-sm" to="/mdm/enroll"><AppIcon name="plus" :size="16" /> Gerät hinzufügen</router-link>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section v-if="underway.length" class="card md-underway" aria-live="polite">
      <div class="card-header"><h2 class="card-title">Noch nicht angemeldet</h2><router-link class="btn btn-ghost btn-sm" to="/mdm/enroll">Einladungen</router-link></div>
      <ul class="card-body text-sm"><li v-for="e in underway" :key="e.id"><strong>{{ e.label || e.user_name || e.user_email || `Einladung Nr. ${e.id}` }}</strong><MdmProgress :row="e" /></li></ul>
    </section>

    <div v-if="areas" class="rmm-tabs" role="tablist"><button v-for="a in AREAS" :key="a.key" role="tab" :aria-selected="area === a.key" :class="{ 'is-active': area === a.key }" @click="area = a.key">{{ a.label }}</button></div>

    <div class="rmm-actions md-filter">
      <input v-model="q" type="search" class="input" placeholder="Name, Person, Seriennummer, IMEI" aria-label="Geräte suchen" />
      <select v-model="status" class="select" aria-label="Status"><option value="">Alle Status</option><option value="enrolled">Verwaltet</option><option value="pending">Registrierung läuft</option><option value="unenrolled">Nicht mehr verwaltet</option><option value="wiped">Zurückgesetzt</option></select>
      <select v-model="compliance" class="select" aria-label="Regeln"><option value="">Alle Regel-Zustände</option><option v-for="(v, k) in COMPLIANCE" :key="k" :value="k">{{ v[1] }}</option></select>
      <select v-model="group" class="select" aria-label="Gruppe"><option value="">Alle Gruppen</option><option v-for="g in groups" :key="g.id" :value="g.id">{{ g.name }}</option></select>
      <template v-if="auth.isAdmin && picked.length">
        <span class="rmm-muted">{{ picked.length }} ausgewählt:</span>
        <button v-for="c in BULK" :key="c.key" class="btn btn-secondary btn-sm" @click="command = c">{{ c.label }}</button>
      </template>
    </div>

    <div class="card">
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr>
            <th v-if="auth.isAdmin"><input type="checkbox" :checked="rows.length && picked.length === rows.length" aria-label="Alle auswählen" @change="picked = $event.target.checked ? rows.map(r => r.id) : []" /></th>
            <th>Gerät</th><th>Person</th><th>System</th><th>Art</th><th>Regeln</th><th>Zuletzt gesehen</th></tr></thead>
          <tbody>
            <tr v-for="d in rows" :key="d.id">
              <td v-if="auth.isAdmin"><input v-model="picked" type="checkbox" :value="d.id" :aria-label="`${deviceName(d)} auswählen`" /></td>
              <td><router-link :to="`/mdm/devices/${d.id}`"><strong>{{ deviceName(d) }}</strong></router-link>
                <router-link v-if="d.child" class="badge badge-primary md-child" :to="`/family/${d.child.id}`" title="Steht unter der Kindersicherung">{{ d.child.name }}</router-link>
                <span v-if="d.lost_mode" class="badge badge-danger">verloren</span>
                <div class="rmm-muted">{{ d.model }}{{ d.serial ? ` · ${d.serial}` : '' }}</div></td>
              <td>{{ d.user_name || '–' }}<div class="rmm-muted">{{ d.user_email }}</div></td>
              <td>{{ PLATFORM[d.platform] }} {{ d.os_version }}</td>
              <td>{{ d.ownership === 'personal' ? 'privat' : 'eigenes Gerät' }}<div class="rmm-muted">{{ d.channel_label }}{{ d.supervised && d.platform !== 'android' ? ' · betreut' : '' }}</div></td>
              <td><span v-if="d.status === 'enrolled'" class="badge" :class="badge(COMPLIANCE, d.compliance)[0]">{{ badge(COMPLIANCE, d.compliance)[1] }}</span>
                <span v-else class="badge" :class="DEVICE_STATUS[d.status]">{{ d.status_label }}</span></td>
              <td><span class="rmm-dot" :class="d.online ? 'is-online' : ''" /> {{ fmtAgo(d.last_seen_at) }}
                <div v-if="d.push_error" class="is-warn" :title="d.push_error">nicht zu wecken</div></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="loaded && !rows.length" class="empty-state">
        <p class="empty-state-title">{{ filtered ? 'Kein Gerät passt zu diesem Filter.' : 'Noch kein Gerät registriert.' }}</p>
        <router-link v-if="!filtered && auth.isAdmin" class="btn btn-primary btn-sm" to="/mdm/enroll">Erstes Gerät hinzufügen</router-link>
      </div>
    </div>

    <MdmCommandDialog v-if="command" :command="command" :devices="rows.filter(r => picked.includes(r.id))" @close="command = null" @done="done" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import MdmProgress from '../../components/mdm/MdmProgress.vue'
import MdmCommandDialog from '../../components/mdm/MdmCommandDialog.vue'
import { fmtAgo } from '../../utils/rmm'
import { badge, COMPLIANCE, DEVICE_STATUS, deviceName, PLATFORM } from '../../utils/mdm'
import { every } from '../../utils/poll'

const BULK = [
  { key: 'sync', label: 'Jetzt abgleichen', hint: 'Geräte wecken, fehlende Einstellungen und Apps nachschicken.', fields: [] },
  { key: 'refresh', label: 'Bestand abfragen', hint: 'Gerätedaten, Sicherheit und Apps neu einlesen.', fields: [] },
  { key: 'lock', label: 'Sperren', hint: 'Bildschirm sofort sperren.', fields: [{ name: 'message', label: 'Text auf dem Sperrbildschirm', type: 'string', max: 250 }] },
  { key: 'restart', label: 'Neu starten', hint: 'Nur betreute oder vollständig verwaltete Geräte.', danger: true, fields: [] },
]
// Die zwei Bereiche im Family-Betrieb
const AREAS = [{ key: '', label: 'Alle' }, { key: 'family', label: 'Familiengeräte' }, { key: 'child', label: 'Kindersicherung' }]
const auth = useAuthStore()
const route = useRoute()
const rows = ref([])
const groups = ref([])
const invites = ref([])
const underway = computed(() => invites.value.filter(e => !e.blocked && !['waiting', 'done'].includes(e.progress?.step)))
const loaded = ref(false)
const error = ref('')
const notice = ref('')
const q = ref('')
const status = ref('')
const compliance = ref(String(route.query.compliance || ''))
const group = ref(route.query.group ? Number(route.query.group) : '')
const area = ref(['family', 'child'].includes(route.query.area) ? route.query.area : '')
const areas = ref(!!area.value)
const picked = ref([])
const command = ref(null)
const filtered = computed(() => !!(q.value || status.value || compliance.value || group.value || area.value))
let timer = null
let delay = null
let run = 0

async function load() {
  const mine = ++run
  const p = new URLSearchParams()
  if (q.value) p.set('q', q.value)
  if (status.value) p.set('status', status.value)
  if (compliance.value) p.set('compliance_state', compliance.value)
  if (group.value) p.set('group', group.value)
  if (area.value) p.set('area', area.value)
  try {
    const out = await auth.api(`/api/mdm/devices?${p}`)
    if (mine !== run) return               // eine neuere Suche ist schon unterwegs
    rows.value = out
    picked.value = picked.value.filter(id => out.some(r => r.id === id))
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function loadInvites() {
  try { invites.value = await auth.api('/api/mdm/enrollments') } catch { /* Hinweis bleibt aus */ }
}
function done(text) { command.value = null; notice.value = text; picked.value = []; load() }
watch([status, compliance, group, area], load)
watch(q, () => { clearTimeout(delay); delay = setTimeout(load, 250) })
onMounted(async () => {
  load()
  loadInvites()
  timer = every(() => { load(); loadInvites() }, 10000)
  try { groups.value = await auth.api('/api/mdm/groups') } catch { /* Filter bleibt leer */ }
  try { areas.value = (await auth.api('/api/mdm/org')).settings.mode === 'home' } catch { /* ohne Reiter */ }
})
onBeforeUnmount(() => { timer?.(); clearTimeout(delay) })
</script>

<style scoped>
.md-child { margin-left: .4rem; }
.md-filter, .md-underway { margin-bottom: 1rem; }
.md-underway ul { display: grid; gap: .9rem; }
.md-underway li { display: grid; gap: .25rem; }
.md-filter .input { width: 18rem; max-width: 100%; }
.md-filter .select { width: auto; }
</style>
