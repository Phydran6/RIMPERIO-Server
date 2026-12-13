<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Sicherheit eines Rechners: Kennzahl, CVEs der Pakete
                   mit Update, fehlende Sicherheitsupdates, Prüfungen, Support-Ende
     ============================================================================== -->
<template>
  <div>
    <p v-if="!data || (!data.cve && !data.config)" class="rmm-muted">
      Noch keine Sicherheitsangaben. Sie kommen mit der nächsten Inventur (Prüfungen ab Agent 0.28.0).
    </p>
    <template v-else>
      <div class="sp-head">
        <div class="sp-score" :class="scoreClass(s.score)" :title="'100 = keine bekannten Mängel'">
          <b>{{ s.score ?? '–' }}</b><span>von 100</span>
        </div>
        <div class="sp-counts">
          <span v-if="s.kev" class="badge badge-danger">{{ s.kev }} aktiv ausgenutzt</span>
          <span class="badge" :class="s.critical ? 'badge-danger' : 'badge-neutral'">{{ s.critical || 0 }} kritisch</span>
          <span class="badge" :class="s.high ? 'badge-warning' : 'badge-neutral'">{{ s.high || 0 }} hoch</span>
          <span class="badge badge-neutral">{{ s.medium || 0 }} mittel</span>
          <span class="badge badge-neutral">{{ s.low || 0 }} niedrig</span>
          <span class="badge" :class="s.config ? 'badge-warning' : 'badge-success'">{{ s.config || 0 }} Konfigurationsmängel</span>
          <span v-if="s.updates" class="badge badge-warning">{{ s.updates }} Sicherheitsupdates offen</span>
        </div>
        <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="scanning" @click="scan">
          <AppIcon name="refresh" :size="16" /> {{ scanning ? 'Abgleich läuft …' : 'Jetzt prüfen' }}
        </button>
      </div>

      <p v-if="eol" class="rmm-note" :class="eol.ended ? 'is-error' : 'is-info'">
        <b>{{ eol.name }}</b>:
        <template v-if="eol.ended">keine Sicherheitsupdates mehr seit {{ fmtDate(eol.until) }} – System erneuern oder aktualisieren.</template>
        <template v-else>Support bis {{ fmtDate(eol.until) }}<template v-if="eol.days < 180"> (noch {{ eol.days }} Tage)</template>.</template>
      </p>

      <!-- Prüfungen -->
      <h3 class="sp-h">Sicherheitsprüfungen</h3>
      <p v-if="!checks.length" class="rmm-muted">Keine Prüfungen gemeldet (Agent ab 0.28.0).</p>
      <table v-else class="table">
        <tbody>
          <tr v-for="c in sortedChecks" :key="c.key">
            <td class="sp-icon"><span class="badge" :class="c.ok ? 'badge-success' : (c.severity === 'high' ? 'badge-danger' : 'badge-warning')">
              {{ c.ok ? 'ok' : SEV_LABEL[c.severity] || c.severity }}</span></td>
            <td><b>{{ c.title }}</b><div v-if="c.detail" class="rmm-muted sp-small">{{ c.detail }}</div></td>
          </tr>
        </tbody>
      </table>

      <!-- Sicherheitsupdates -->
      <template v-if="updates.length">
        <h3 class="sp-h">Fehlende Sicherheitsupdates</h3>
        <ul class="sp-list">
          <li v-for="(u, i) in updates" :key="i">{{ u.title }}<span v-if="u.kb" class="rmm-muted"> · {{ u.kb }}</span>
            <span v-if="u.severity" class="rmm-muted"> · {{ u.severity }}</span></li>
        </ul>
        <router-link :to="`/rmm/agents/${uid}?tab=patches`" class="sp-small">Zu den Patches</router-link>
      </template>

      <!-- CVEs -->
      <h3 class="sp-h">Lücken in installierten Paketen
        <span v-if="cve && cve.scanned_at" class="rmm-muted sp-small">Stand {{ fmtAgo(cve.scanned_at) }}</span>
      </h3>
      <p v-if="!cve" class="rmm-muted">Noch nicht abgeglichen – läuft automatisch im Hintergrund.</p>
      <p v-else-if="!cve.supported" class="rmm-muted">{{ cve.reason }}</p>
      <template v-else>
        <p class="rmm-muted sp-small">
          {{ cve.packages }} Pakete gegen OSV ({{ cve.ecosystem }}) geprüft.
          {{ cve.items.length }} Lücken lassen sich per Update beheben<template v-if="cve.unfixed">; {{ cve.unfixed }} weitere ohne Update vom Hersteller (nicht aufgeführt)</template>.
        </p>
        <input v-if="cve.items.length > 10" v-model="q" class="input sp-filter" type="search" placeholder="Paket oder CVE filtern" />
        <table v-if="cve.items.length" class="table">
          <thead><tr><th>Schwere</th><th>Lücke</th><th>Paket</th><th>Installiert</th><th>Behoben in</th></tr></thead>
          <tbody>
            <tr v-for="i in shownItems" :key="i.package + i.id">
              <td><span class="badge" :class="SEV_BADGE[i.severity]">{{ SEV_LABEL[i.severity] }}</span>
                <span v-if="i.score" class="rmm-muted sp-small"> {{ i.score.toFixed(1) }}</span>
                <div v-if="i.kev" class="sp-kev">aktiv ausgenutzt</div></td>
              <td><a :href="cveLink(i.id)" target="_blank" rel="noopener">{{ i.id }}</a>
                <div v-if="i.summary" class="rmm-muted sp-small">{{ i.summary }}</div></td>
              <td>{{ i.package }}<div v-if="i.binaries?.length && i.binaries.join() !== i.package" class="rmm-muted sp-small">{{ i.binaries.join(', ') }}</div></td>
              <td class="sp-mono">{{ i.installed }}</td>
              <td class="sp-mono">{{ i.fixed }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="filtered.length > shownItems.length" class="rmm-muted">
          {{ filtered.length - shownItems.length }} weitere – <a href="#" @click.prevent="limit += 200">mehr zeigen</a>
        </p>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo } from '../utils/rmm'

const props = defineProps({ data: { type: Object, default: null }, uid: { type: String, default: '' } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()
const q = ref('')
const limit = ref(100)
const scanning = ref(false)

const SEV_LABEL = { critical: 'kritisch', high: 'hoch', medium: 'mittel', low: 'niedrig', unknown: 'unbekannt' }
const SEV_BADGE = { critical: 'badge-danger', high: 'badge-warning', medium: 'badge-primary', low: 'badge-neutral', unknown: 'badge-neutral' }
const SEV_RANK = { high: 3, medium: 2, low: 1 }

const s = computed(() => props.data?.summary || {})
const cve = computed(() => props.data?.cve || null)
const eol = computed(() => props.data?.config?.eol || null)
const updates = computed(() => props.data?.config?.updates || [])
const checks = computed(() => props.data?.checks || [])
const sortedChecks = computed(() => [...checks.value].sort((a, b) =>
  Number(a.ok) - Number(b.ok) || (SEV_RANK[b.severity] || 0) - (SEV_RANK[a.severity] || 0)))
const filtered = computed(() => {
  const n = q.value.trim().toLowerCase()
  const items = cve.value?.items || []
  return n ? items.filter(i => [i.id, i.package, ...(i.binaries || [])].some(v => String(v).toLowerCase().includes(n))) : items
})
const shownItems = computed(() => filtered.value.slice(0, limit.value))

function scoreClass (v) { return v == null ? '' : v >= 80 ? 'is-ok' : v >= 50 ? 'is-warn' : 'is-bad' }
function fmtDate (v) { const d = new Date(v); return isNaN(d) ? v : d.toLocaleDateString('de-DE') }
function cveLink (id) {
  return id.startsWith('CVE-') ? `https://nvd.nist.gov/vuln/detail/${id}` : `https://osv.dev/vulnerability/${id}`
}
async function scan () {
  scanning.value = true
  try {
    await auth.api(`/api/rmm/vulns/scan?agent_uid=${encodeURIComponent(props.uid)}`, { method: 'POST' })
    setTimeout(() => { scanning.value = false; emit('changed') }, 20000)
  } catch (e) { scanning.value = false }
}
</script>

<style scoped>
.sp-head { display: flex; flex-wrap: wrap; gap: 1rem; align-items: center; margin-bottom: 1rem; }
.sp-score { display: flex; flex-direction: column; align-items: center; min-width: 5rem; padding: .5rem .75rem; border-radius: .5rem;
  border: 2px solid var(--border-color, rgba(127,127,127,.3)); }
.sp-score b { font-size: 1.8rem; line-height: 1; }
.sp-score span { font-size: .75rem; opacity: .7; }
.sp-score.is-ok { border-color: var(--color-success, #16a34a); }
.sp-score.is-warn { border-color: var(--color-warning, #f59e0b); }
.sp-score.is-bad { border-color: var(--color-danger); }
.sp-counts { display: flex; flex-wrap: wrap; gap: .4rem; flex: 1; }
.sp-h { display: flex; align-items: baseline; gap: .6rem; margin: 1.25rem 0 .5rem; font-size: 1.05rem; }
.sp-small { font-size: .85rem; font-weight: normal; }
.sp-mono { font-family: var(--font-mono, monospace); font-size: .85rem; }
.sp-icon { width: 7rem; }
.sp-kev { color: var(--color-danger); font-size: .8rem; font-weight: 600; }
.sp-list { margin: 0 0 .5rem 1.2rem; }
.sp-filter { max-width: 20rem; margin-bottom: .5rem; }
</style>
