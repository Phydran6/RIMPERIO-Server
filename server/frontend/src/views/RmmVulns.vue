<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Schwachstellen: alle Rechner nach Risiko und alle
                   Lücken mit betroffenen Rechnern (CVEs der Pakete, fehlende
                   Sicherheitsupdates, Konfigurationsmängel, Support-Ende);
                   automatische Behebung: was läuft, was dich braucht, Einstellungen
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
          Was sich automatisch beheben lässt, behebt RIMPERIO selbst – gemeldet wird nur, was dich braucht.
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
    <LiveStrip about="vulns" auto />

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="status.last_error" class="rmm-note is-info">Letzter Fehler beim Abgleich: {{ status.last_error }}</p>
    <p v-if="config && !config.enabled" class="rmm-note is-info">Der CVE-Abgleich ist abgeschaltet.</p>
    <p v-if="config && config.autofix === false" class="rmm-note is-info">
      Die automatische Behebung ist abgeschaltet – jeder Befund wird sofort gemeldet.</p>

    <div class="vl-tiles mb-4">
      <div class="card vl-tile"><div class="card-body"><dt>aktiv ausgenutzt</dt><dd :class="totals.kev ? 'is-bad' : ''">{{ totals.kev }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>kritisch</dt><dd :class="totals.critical ? 'is-bad' : ''">{{ totals.critical }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>hoch</dt><dd :class="totals.high ? 'is-warn' : ''">{{ totals.high }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>Konfigurationsmängel</dt><dd :class="totals.config ? 'is-warn' : ''">{{ totals.config }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>ohne Support</dt><dd :class="totals.eol ? 'is-bad' : ''">{{ totals.eol }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>Ø Kennzahl</dt><dd>{{ totals.avg ?? '–' }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>wird automatisch behoben</dt><dd>{{ totals.fixing }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>automatisch behoben (7 Tage)</dt><dd :class="totals.fixed ? 'is-ok' : ''">{{ totals.fixed }}</dd></div></div>
      <div class="card vl-tile"><div class="card-body"><dt>braucht dich</dt><dd :class="totals.needs ? 'is-bad' : ''">{{ totals.needs }}</dd></div></div>
    </div>

    <nav class="rmm-tabs">
      <button :class="{ 'is-active': view === 'hosts' }" @click="view = 'hosts'">Nach Rechner</button>
      <button :class="{ 'is-active': view === 'cves' }" @click="view = 'cves'">Nach Lücke ({{ cves.length }})</button>
      <button v-if="auth.isAdmin && config" :class="{ 'is-active': view === 'settings' }" @click="view = 'settings'">Automatische Behebung</button>
    </nav>

    <div v-if="view === 'settings'" class="card">
      <div class="card-body">
        <label class="vl-check"><input v-model="form.autofix" type="checkbox" />
          <b>Automatisch beheben, was ohne dich geht</b> (Standard)</label>
        <p class="rmm-muted vl-small">
          Konfigurationsmängel per Auftrag an den Agent, danach Nachprüfung mit frischer Inventur; ausstehende Neustarts
          im Wartungsfenster der Patch-Richtlinie; Lücken in Paketen über das Patchmanagement. Gemeldet wird nur, was
          dich braucht (z. B. BitLocker, SSH, Support-Ende), was nach {{ maxAttempts }} Versuchen nicht geklappt hat
          oder wenn ein Rechner danach nicht zurückkommt.
        </p>
        <h3 class="vl-h">Automatisch behoben werden</h3>
        <table class="table">
          <tbody>
            <tr v-for="c in catalog" :key="c.key">
              <td class="vl-cb"><input type="checkbox" :checked="!form.autofix_skip.includes(c.key)" :disabled="!form.autofix"
                                       @change="toggleSkip(c.key, $event.target.checked)" /></td>
              <td>{{ c.how }}</td><td class="rmm-muted vl-small">{{ c.platforms.map(p => p === 'windows' ? 'Windows' : 'Linux').join(', ') }} · {{ c.key }}</td>
            </tr>
          </tbody>
        </table>
        <div class="vl-grid">
          <label>Aktiv ausgenutzte Lücke melden, wenn nach … Stunden noch offen
            <input v-model.number="form.kev_grace_hours" class="input" type="number" min="1" max="720" /></label>
          <label>Kritische Lücke (CVSS ≥ 9) melden, wenn nach … Stunden noch offen
            <input v-model.number="form.cve_grace_hours" class="input" type="number" min="1" max="720" /></label>
        </div>
        <p class="rmm-muted vl-small">Ein fehlgeschlagenes Update wird sofort gemeldet, ein im Patch-Center abgelehntes nie.</p>
        <button class="btn btn-primary btn-sm" :disabled="saving" @click="save">Speichern</button>
        <span v-if="saved" class="rmm-muted vl-small"> gespeichert</span>
      </div>
    </div>

    <div v-else class="card">
      <div class="card-body vl-scroll">
        <input v-model="q" class="input vl-filter" type="search" :placeholder="view === 'hosts' ? 'Rechner suchen' : 'CVE oder Paket suchen'" />

        <table v-if="view === 'hosts'" class="table">
          <thead><tr><th>Rechner</th><th>Kennzahl</th><th>Lücken (Update verfügbar)</th><th>Konfiguration</th><th>Automatisch</th><th>Updates</th><th>Betriebssystem</th></tr></thead>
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
              <td class="vl-small">
                <span v-if="h.offline_after_fix" class="badge badge-danger">nach Behebung offline</span>
                <span v-if="h.summary.needs_you" class="badge badge-danger">{{ h.summary.needs_you }} braucht dich</span>
                <span v-if="h.summary.fixing" class="badge badge-primary">{{ h.summary.fixing }} läuft</span>
                <span v-if="h.summary.fixed" class="badge badge-success">{{ h.summary.fixed }} behoben</span>
                <span v-if="!h.summary.needs_you && !h.summary.fixing && !h.summary.fixed && !h.offline_after_fix" class="rmm-muted">–</span>
              </td>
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
import LiveStrip from '../components/LiveStrip.vue'
import AppIcon from '../components/AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo } from '../utils/rmm'
import { serverDate } from '../utils/time'
import { every } from '../utils/poll'

const auth = useAuthStore()
const hosts = ref([])
const cves = ref([])
const status = ref({})
const config = ref(null)
const view = ref('hosts')
const q = ref('')
const loaded = ref(false)
const error = ref('')
const catalog = ref([])
const form = ref({ autofix: true, autofix_skip: [], kev_grace_hours: 12, cve_grace_hours: 48 })
const saving = ref(false)
const saved = ref(false)
const maxAttempts = 3
let timer = null

const SEV_LABEL = { critical: 'kritisch', high: 'hoch', medium: 'mittel', low: 'niedrig', unknown: 'unbekannt' }
const SEV_BADGE = { critical: 'badge-danger', high: 'badge-warning', medium: 'badge-primary', low: 'badge-neutral', unknown: 'badge-neutral' }

const totals = computed(() => {
  const t = { kev: 0, critical: 0, high: 0, config: 0, eol: 0, avg: null, fixing: 0, fixed: 0, needs: 0 }
  const scores = []
  for (const h of hosts.value) {
    const s = h.summary || {}
    t.kev += s.kev || 0; t.critical += s.critical || 0; t.high += s.high || 0; t.config += s.config || 0
    if (s.eol) t.eol++
    t.fixing += s.fixing || 0; t.fixed += s.fixed || 0; t.needs += s.needs_you || 0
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
function fmtDate (v) { const d = serverDate(v); return isNaN(d) ? v : d.toLocaleDateString('de-DE') }
function cveLink (id) { return id.startsWith('CVE-') ? `https://nvd.nist.gov/vuln/detail/${id}` : `https://osv.dev/vulnerability/${id}` }

async function load () {
  try {
    const d = await auth.api('/api/rmm/vulns')
    hosts.value = d.hosts; cves.value = d.cves; status.value = d.status || {}; config.value = d.config
    catalog.value = d.autofix_catalog || []
    if (!saving.value && view.value !== 'settings') {
      form.value = { autofix: d.config.autofix !== false, autofix_skip: [...(d.config.autofix_skip || [])],
        kev_grace_hours: d.config.kev_grace_hours || 12, cve_grace_hours: d.config.cve_grace_hours || 48 }
    }
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
function toggleSkip (key, on) {
  const skip = new Set(form.value.autofix_skip)
  if (on) skip.delete(key); else skip.add(key)
  form.value.autofix_skip = [...skip]
}
async function save () {
  saving.value = true; saved.value = false
  try {
    config.value = await auth.api('/api/rmm/vulns/config', { method: 'PUT', body: form.value })
    saved.value = true; error.value = ''
  } catch (e) { error.value = e.message } finally { saving.value = false }
}
async function scan () {
  try {
    await auth.api('/api/rmm/vulns/scan', { method: 'POST' })
    status.value = { ...status.value, running: true }
    setTimeout(load, 15000)
  } catch (e) { error.value = e.message }
}

onMounted(() => { load(); timer = every(load, 120000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.vl-actions { display: flex; gap: .75rem; align-items: center; }
.vl-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: .75rem; }
.vl-tile dt { font-size: .8rem; opacity: .7; }
.vl-tile dd { font-size: 1.6rem; font-weight: 700; margin: 0; }
.vl-tile dd.is-warn { color: var(--color-warning, #f59e0b); }
.vl-tile dd.is-bad, .vl-bad { color: var(--color-danger); }
.vl-tile dd.is-ok { color: var(--color-success, #16a34a); }
.vl-check { display: flex; gap: .5rem; align-items: center; }
.vl-h { font-size: 1rem; margin: 1rem 0 .5rem; }
.vl-cb { width: 2rem; }
.vl-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr)); gap: .75rem; margin: 1rem 0 .5rem; }
.vl-grid label { display: flex; flex-direction: column; gap: .3rem; font-size: .9rem; }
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
