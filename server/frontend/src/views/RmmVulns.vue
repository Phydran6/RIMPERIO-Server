<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Schwachstellen: alle Rechner nach Risiko und alle
                   Lücken mit betroffenen Rechnern (CVEs der Pakete, fehlende
                   Sicherheitsupdates, Konfigurationsmängel, Support-Ende)
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Schwachstellen</h1>
        <p class="page-subtitle">
          Sicherheitslage aller Rechner: Lücken in installierten Paketen (Linux, Abgleich mit OSV, nur Lücken mit
          Update), aktiv ausgenutzte Lücken (CISA KEV), fehlende Sicherheitsupdates, Konfigurationsmängel
          (SMBv1, RDP ohne NLA, Virenschutz, Firewall, SSH …) und Betriebssysteme ohne Support.
        </p>
      </div>
      <div class="vl-actions">
        <span v-if="status.running" class="rmm-muted">Abgleich läuft …</span>
        <span v-else-if="status.last_run" class="rmm-muted">letzter Abgleich {{ fmtAgo(status.last_run) }}</span>
        <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="status.running" @click="scan">
          <AppIcon name="refresh" :size="16" /> Alle jetzt prüfen
        </button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="status.last_error" class="rmm-note is-info">Letzter Fehler beim Abgleich: {{ status.last_error }}</p>
    <p v-if="config && !config.enabled" class="rmm-note is-info">Der CVE-Abgleich ist abgeschaltet.</p>

    <div class="vl-tiles mb-4">
      <div class="card vl-tile"><div class="card-body"><dt>aktiv ausgenutzt</dt><dd :class="totals.kev ? 'is-bad' : ''">{{ totals.kev }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>kritisch</dt><dd :class="totals.critical ? 'is-bad' : ''">{{ totals.critical }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>hoch</dt><dd :class="totals.high ? 'is-warn' : ''">{{ totals.high }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>Konfigurationsmängel</dt><dd :class="totals.config ? 'is-warn' : ''">{{ totals.config }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>ohne Support</dt><dd :class="totals.eol ? 'is-bad' : ''">{{ totals.eol }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>Ø Kennzahl</dt><dd>{{ totals.avg ?? '–' }}</dd></div></div>
    </div>

    <nav class="rmm-tabs">
      <button :class="{ 'is-active': view === 'hosts' }" @click="view = 'hosts'">Nach Rechner</button>
      <button :class="{ 'is-active': view === 'cves' }" @click="view = 'cves'">Nach Lücke ({{ cves.length }})</button>
    </nav>

    <div class="card">
      <div class="card-body vl-scroll">
        <input v-model="q" class="input vl-filter" type="search" :placeholder="view === 'hosts' ? 'Rechner suchen' : 'CVE oder Paket suchen'" />

        <table v-if="view === 'hosts'" class="table">
          <thead><tr><th>Rechner</th><th>Kennzahl</th><th>Lücken (Update verfügbar)</th><th>Konfiguration</th><th>Updates</th><th>Betriebssystem</th></tr></thead>
          <tbody>
            <tr v-for="h in shownHosts" :key="h.agent_uid">
              <td><router-link :to="`/rmm/agents/${h.agent_uid}?tab=security`"><b>{{ h.hostname }}</b></router-link>
                <div class="rmm-muted vl-small">{{ h.site }}</div></td>
              <td><span class="vl-score" :class="scoreClass(h.summary.score, h.summary.state)">{{ h.summary.state ? h.summary.score : '–' }}</span></td>
              <td>
                <template v-if="h.supported === false"><span class="rmm-muted vl-small">{{ h.reason }}</span></template>
                <template v-else-if="h.scanned_at">
                  <span v-if="h.summary.kev" class="badge badge-danger">{{ h.summary.kev }} ausgenutzt</span>
                  <span class="badge" :class="h.summary.critical ? 'badge-danger' : 'badge-neutral'">{{ h.summary.critical }} krit.</span>
                  <span class="badge" :class="h.summary.high ? 'badge-warning' : 'badge-neutral'">{{ h.summary.high }} hoch</span>
                  <span class="rmm-muted vl-small"> {{ h.summary.medium + h.summary.low + h.summary.unknown }} weitere</span>
                </template>
                <span v-else class="rmm-muted vl-small">noch nicht geprüft</span>
              </td>
              <td><span v-if="!h.checks.length" class="rmm-muted">–</span>
                <span v-for="c in h.checks.slice(0, 3)" :key="c.key" class="badge vl-chk" :class="c.severity === 'high' ? 'badge-danger' : 'badge-warning'" :title="c.detail">{{ c.title }}</span>
                <span v-if="h.checks.length > 3" class="rmm-muted vl-small"> +{{ h.checks.length - 3 }}</span></td>
              <td>{{ h.updates || '–' }}</td>
              <td>{{ h.os }}<div v-if="h.eol" class="vl-small" :class="h.eol.ended ? 'vl-bad' : 'rmm-muted'">
                {{ h.eol.ended ? 'ohne Support seit' : 'Support bis' }} {{ fmtDate(h.eol.until) }}</div></td>
            </tr>
          </tbody>
        </table>

        <table v-else class="table">
          <thead><tr><th>Schwere</th><th>Lücke</th><th>Pakete</th><th>Rechner</th></tr></thead>
          <tbody>
            <tr v-for="c in shownCves" :key="c.id">
              <td><span class="badge" :class="SEV_BADGE[c.severity]">{{ SEV_LABEL[c.severity] }}</span>
                <span v-if="c.score" class="rmm-muted vl-small"> {{ c.score.toFixed(1) }}</span>
                <div v-if="c.kev" class="vl-bad vl-small"><b>aktiv ausgenutzt</b></div></td>
              <td><a :href="cveLink(c.id)" target="_blank" rel="noopener">{{ c.id }}</a>
                <div v-if="c.summary" class="rmm-muted vl-small">{{ c.summary }}</div></td>
              <td>{{ c.packages.join(', ') }}</td>
              <td>
                <span v-for="h in c.hosts.slice(0, 6)" :key="h.agent_uid" class="vl-host">
                  <router-link :to="`/rmm/agents/${h.agent_uid}?tab=security`" :title="`${h.package} ${h.installed} → ${h.fixed}`">{{ h.hostname }}</router-link>
                </span>
                <span v-if="c.hosts.length > 6" class="rmm-muted vl-small">+{{ c.hosts.length - 6 }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="loaded && !(view === 'hosts' ? shownHosts : shownCves).length" class="rmm-muted">Nichts gefunden.</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo } from '../utils/rmm'

const auth = useAuthStore()
const hosts = ref([])
const cves = ref([])
const status = ref({})
const config = ref(null)
const view = ref('hosts')
const q = ref('')
const loaded = ref(false)
const error = ref('')
let timer = null

const SEV_LABEL = { critical: 'kritisch', high: 'hoch', medium: 'mittel', low: 'niedrig', unknown: 'unbekannt' }
const SEV_BADGE = { critical: 'badge-danger', high: 'badge-warning', medium: 'badge-primary', low: 'badge-neutral', unknown: 'badge-neutral' }

const totals = computed(() => {
  const t = { kev: 0, critical: 0, high: 0, config: 0, eol: 0, avg: null }
  const scores = []
  for (const h of hosts.value) {
    const s = h.summary || {}
    t.kev += s.kev || 0; t.critical += s.critical || 0; t.high += s.high || 0; t.config += s.config || 0
    if (s.eol) t.eol++
    if (s.state) scores.push(s.score)
  }
  if (scores.length) t.avg = Math.round(scores.reduce((a, b) => a + b, 0) / scores.length)
  return t
})

const shownHosts = computed(() => {
  const n = q.value.trim().toLowerCase()
  return hosts.value.filter(h => !n || [h.hostname, h.site, h.os].some(v => String(v || '').toLowerCase().includes(n)))
    .sort((a, b) => (a.summary.state ? a.summary.score : 101) - (b.summary.state ? b.summary.score : 101) || a.hostname.localeCompare(b.hostname))
})
const shownCves = computed(() => {
  const n = q.value.trim().toLowerCase()
  return cves.value.filter(c => !n || c.id.toLowerCase().includes(n) || c.packages.some(p => p.toLowerCase().includes(n))
    || c.hosts.some(h => h.hostname.toLowerCase().includes(n))).slice(0, 300)
})

function scoreClass (v, state) { return !state ? '' : v >= 80 ? 'is-ok' : v >= 50 ? 'is-warn' : 'is-bad' }
function fmtDate (v) { const d = new Date(v); return isNaN(d) ? v : d.toLocaleDateString('de-DE') }
function cveLink (id) { return id.startsWith('CVE-') ? `https://nvd.nist.gov/vuln/detail/${id}` : `https://osv.dev/vulnerability/${id}` }

async function load () {
  try {
    const d = await auth.api('/api/rmm/vulns')
    hosts.value = d.hosts; cves.value = d.cves; status.value = d.status || {}; config.value = d.config
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function scan () {
  try {
    await auth.api('/api/rmm/vulns/scan', { method: 'POST' })
    status.value = { ...status.value, running: true }
    setTimeout(load, 15000)
  } catch (e) { error.value = e.message }
}

onMounted(() => { load(); timer = setInterval(load, 120000) })
onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.vl-actions { display: flex; gap: .75rem; align-items: center; }
.vl-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: .75rem; }
.vl-tile dt { font-size: .8rem; opacity: .7; }
.vl-tile dd { font-size: 1.6rem; font-weight: 700; margin: 0; }
.vl-tile dd.is-warn { color: var(--color-warning, #f59e0b); }
.vl-tile dd.is-bad, .vl-bad { color: var(--color-danger); }
.vl-scroll { overflow-x: auto; }
.vl-filter { max-width: 20rem; margin-bottom: .75rem; }
.vl-small { font-size: .85rem; }
.vl-chk { margin: 0 .25rem .25rem 0; }
.vl-host { margin-right: .5rem; white-space: nowrap; }
.vl-score { display: inline-block; min-width: 2.6rem; text-align: center; font-weight: 700; padding: .1rem .4rem; border-radius: .4rem;
  border: 2px solid var(--border-color, rgba(127,127,127,.3)); }
.vl-score.is-ok { border-color: var(--color-success, #16a34a); }
.vl-score.is-warn { border-color: var(--color-warning, #f59e0b); }
.vl-score.is-bad { border-color: var(--color-danger); color: var(--color-danger); }
</style>
