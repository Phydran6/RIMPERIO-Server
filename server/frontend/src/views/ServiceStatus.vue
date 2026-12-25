<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.11.29.05
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Dienste & Endpunkte: sind alle Teile des Servers online?

     Auf einen Blick: jeder Dienst des Servers mit Ampel und Antwortzeit
     (GET /api/health/services, app/status.py). Aufgeklappt: die Endpunkte und
     Seiten, die zu dem Dienst gehoeren, und Pruefschritte zum Selbermachen -
     im Browser ausfuehrbar oder als curl-/Shell-Befehl zum Kopieren
     (utils/serviceCatalog.js).
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">Dienste &amp; Endpunkte</h2>
        <p class="page-subtitle">
          Health-Check aller Teile des RIMPERIO-Servers – mit Links zu den Endpunkten und Prüfschritten zum Selbermachen.
        </p>
      </div>
      <div class="flex items-center gap-2 flex-wrap">
        <label class="auto-toggle">
          <input v-model="autoRefresh" type="checkbox" />
          alle {{ AUTO_SECONDS }} s
        </label>
        <button class="btn btn-primary btn-sm" :disabled="loading" @click="load(true)">
          <AppIcon name="refresh" :size="16" :class="loading ? 'spin' : ''" />
          Jetzt prüfen
        </button>
      </div>
    </div>

    <p v-if="error" class="note-fail mb-4">{{ error }}</p>

    <!-- Gesamtzustand -->
    <div v-if="data" class="overall mb-4" :style="{ borderColor: colorOf(data.overall), backgroundColor: softOf(data.overall) }">
      <span class="overall-icon" :style="{ color: colorOf(data.overall) }">
        <AppIcon :name="data.overall === 'ok' ? 'check' : 'warning'" :size="26" />
      </span>
      <div class="min-w-0">
        <p class="overall-title" :style="{ color: colorOf(data.overall) }">{{ headline }}</p>
        <p class="text-xs muted">
          {{ data.counts.ok }} online
          <template v-if="data.counts.warn"> · {{ data.counts.warn }} mit Hinweis</template>
          <template v-if="data.counts.fail"> · {{ data.counts.fail }} gestört</template>
          · geprüft {{ checkedAt }} in {{ Math.round(data.duration_ms) }} ms · Version {{ data.version }}
        </p>
      </div>
    </div>
    <div v-else-if="loading" class="skeleton mb-4" style="height: 4.5rem" />

    <!-- Kacheln: alles auf einen Blick -->
    <div v-if="data" class="tiles mb-6">
      <button
        v-for="svc in data.services"
        :key="svc.id"
        class="tile"
        :class="{ 'is-open': opened === svc.id }"
        :style="{ '--tone': colorOf(svc.status) }"
        @click="openService(svc.id)"
      >
        <span class="dot" :class="{ pulse: svc.status === 'fail' }" />
        <span class="tile-main">
          <span class="tile-name">{{ svc.name }}</span>
          <span class="tile-summary">{{ svc.summary }}</span>
        </span>
        <span v-if="svc.latency_ms != null" class="tile-ms">{{ fmtMs(svc.latency_ms) }}</span>
      </button>
    </div>

    <!-- Je Dienst: Befund, Endpunkte, Seiten, Pruefschritte -->
    <div v-for="group in groups" :key="group" class="mb-6">
      <p class="section-title mb-2">{{ groupTitle(group) }}</p>
      <div class="space-y-3">
        <div
          v-for="svc in servicesOf(group)"
          :id="`svc-${svc.id}`"
          :key="svc.id"
          class="card svc"
          :style="{ '--tone': colorOf(svc.status) }"
        >
          <button class="svc-head" @click="toggle(svc.id)">
            <span class="dot" />
            <span class="svc-name">{{ svc.name }}</span>
            <span class="badge" :class="badgeOf(svc.status)">{{ statusLabel(svc.status) }}</span>
            <span class="svc-summary">{{ svc.summary }}</span>
            <span class="flex-1" />
            <span v-if="svc.latency_ms != null" class="tile-ms">{{ fmtMs(svc.latency_ms) }}</span>
            <AppIcon name="chevronDown" :size="16" class="chevron" :class="{ 'is-open': opened === svc.id }" />
          </button>

          <div v-if="opened === svc.id" class="svc-body">
            <p v-if="info(svc.id).description" class="text-sm mb-2" style="color: var(--color-text-secondary)">
              {{ info(svc.id).description }}
            </p>
            <p v-if="svc.detail" class="finding" :style="{ borderColor: colorOf(svc.status) }">
              <span class="font-semibold">Befund:</span> {{ svc.detail }}
            </p>

            <div v-if="info(svc.id).endpoints?.length" class="mt-4">
              <p class="sub-title">Endpunkte</p>
              <ul class="endpoint-list">
                <li v-for="ep in info(svc.id).endpoints" :key="ep.method + ep.path">
                  <RequestRunner :request="ep" :ctx="ctx" :label="ep.label" />
                </li>
              </ul>
            </div>

            <div v-if="pagesOf(svc.id).length" class="mt-4">
              <p class="sub-title">In der Oberfläche</p>
              <div class="flex flex-wrap gap-2">
                <router-link v-for="page in pagesOf(svc.id)" :key="page.to" :to="page.to" class="btn btn-secondary btn-sm">
                  {{ page.label }}
                </router-link>
              </div>
            </div>

            <div v-if="info(svc.id).steps?.length" class="mt-4">
              <p class="sub-title">Selbst prüfen</p>
              <ol class="steps">
                <CheckStep v-for="(step, i) in info(svc.id).steps" :key="i" :step="step" :ctx="ctx" :number="i + 1" />
              </ol>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Fuer externe Monitore -->
    <div class="card mb-4">
      <div class="card-header">
        <div>
          <span class="card-title">Für externe Monitore</span>
          <p class="text-xs mt-0.5 muted">Uptime Kuma, Zabbix, Nagios, PRTG … – ohne Anmeldung abrufbar.</p>
        </div>
      </div>
      <div class="card-body space-y-4">
        <div v-for="ep in MONITORING_ENDPOINTS" :key="ep.path">
          <RequestRunner :request="ep" :ctx="ctx" :label="ep.label" />
          <p class="text-xs mt-1 muted">{{ ep.note }}</p>
          <p class="text-xs mt-1">
            Adresse für den Monitor: <code class="font-mono">{{ ctx.origin }}{{ ep.path }}</code>
          </p>
        </div>
      </div>
    </div>

    <!-- Vorbereitung fuer curl -->
    <div class="card mb-4">
      <div class="card-header">
        <div>
          <span class="card-title">Vorbereitung für curl</span>
          <p class="text-xs mt-0.5 muted">
            Die curl-Befehle oben setzen <code>$TOKEN</code> voraus. „Ausführen“ im Browser braucht das nicht – es nutzt diese Anmeldung.
          </p>
        </div>
        <router-link v-if="auth.isAdmin" to="/help/api" class="btn btn-secondary btn-sm">
          <AppIcon name="code" :size="15" />
          API-Referenz
        </router-link>
      </div>
      <div class="card-body">
        <ol class="steps">
          <CheckStep v-for="(step, i) in TOKEN_STEPS" :key="i" :step="step" :ctx="ctx" :number="i + 1" />
        </ol>
        <p class="text-xs muted mt-2">
          Befehle „auf dem Server“ gehen vom Installationsordner aus (Standard <code>{{ ctx.dir }}</code>,
          bei benannten Instanzen <code>/opt/rimperio-NAME</code>).
        </p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import CheckStep from '../components/CheckStep.vue'
import RequestRunner from '../components/RequestRunner.vue'
import { MONITORING_ENDPOINTS, SERVICE_INFO, TOKEN_STEPS } from '../utils/serviceCatalog'
import { serverDate } from '../utils/time'

const AUTO_SECONDS = 30
const AUTO_KEY = 'rimperio.status.auto'

const auth = useAuthStore()
const data = ref(null)
const loading = ref(false)
const error = ref('')
const opened = ref('')
const autoRefresh = ref(readAuto())
let timer = null

const ctx = {
  origin: window.location.origin,
  host: window.location.hostname,
  dir: '/opt/rimperio',
}

const GROUP_TITLES = { Kern: 'Kern', Dienste: 'Dienste (Container)', Anbindung: 'Anbindung' }

const groups = computed(() => (data.value?.groups || []).filter(g => servicesOf(g).length))
const headline = computed(() => {
  const d = data.value
  if (!d) return ''
  if (d.overall === 'ok') return 'Alle Systeme online'
  if (d.overall === 'fail') return d.counts.fail === 1 ? '1 System gestört' : `${d.counts.fail} Systeme gestört`
  const n = d.counts.warn + d.counts.fail
  return n === 1 ? 'Läuft – 1 Hinweis' : `Läuft – ${n} Hinweise`
})
const checkedAt = computed(() => {
  const value = data.value?.checked_at
  return value ? serverDate(value).toLocaleTimeString('de-DE') : '–'
})

function servicesOf(group) {
  return (data.value?.services || []).filter(s => s.group === group)
}
function info(id) {
  return SERVICE_INFO[id] || {}
}
function pagesOf(id) {
  return (info(id).pages || []).filter(p => !p.admin || auth.isAdmin)
}
function groupTitle(group) {
  return GROUP_TITLES[group] || group
}

function colorOf(status) {
  return {
    ok: 'var(--color-success)', warn: 'var(--color-warning)',
    fail: 'var(--color-danger)', skip: 'var(--color-text-muted)',
  }[status] || 'var(--color-text-muted)'
}
function softOf(status) {
  return { ok: 'var(--success-soft)', warn: 'var(--warning-soft)', fail: 'var(--danger-soft)' }[status] || 'transparent'
}
function badgeOf(status) {
  return { ok: 'badge-success', warn: 'badge-warning', fail: 'badge-danger' }[status] || 'badge-neutral'
}
function statusLabel(status) {
  return { ok: 'online', warn: 'Hinweis', fail: 'gestört', skip: 'nicht prüfbar' }[status] || status
}
function fmtMs(ms) {
  return ms < 1 ? '< 1 ms' : `${Math.round(ms)} ms`
}

function toggle(id) {
  opened.value = opened.value === id ? '' : id
}
async function openService(id) {
  opened.value = id
  await nextTick()
  document.getElementById(`svc-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function load(force = false) {
  loading.value = true
  try {
    data.value = await auth.api(`/api/health/services${force ? '?force=true' : ''}`)
    error.value = ''
    // Beim ersten Laden den ersten gestoerten Dienst aufklappen.
    if (!opened.value) {
      const broken = data.value.services.find(s => s.status === 'fail') || data.value.services.find(s => s.status === 'warn')
      if (broken) opened.value = broken.id
    }
  } catch (e) {
    error.value = `Status nicht abrufbar: ${e.message}`
  } finally {
    loading.value = false
  }
}

function readAuto() {
  try { return localStorage.getItem(AUTO_KEY) !== '0' } catch { return true }
}
function schedule() {
  clearInterval(timer)
  timer = autoRefresh.value ? setInterval(() => { if (!document.hidden) load(false) }, AUTO_SECONDS * 1000) : null
}
watch(autoRefresh, value => {
  try { localStorage.setItem(AUTO_KEY, value ? '1' : '0') } catch { /* egal */ }
  schedule()
})

onMounted(() => {
  load(false)
  schedule()
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.muted { color: var(--color-text-muted); }

.auto-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  font-size: 0.8125rem;
  color: var(--color-text-secondary);
  cursor: pointer;
}

.note-fail {
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius);
  background-color: var(--danger-soft);
  color: var(--color-danger);
  font-size: 0.875rem;
}

.overall {
  display: flex;
  align-items: center;
  gap: 0.875rem;
  padding: 1rem 1.125rem;
  border: 1px solid;
  border-radius: var(--radius-lg);
}

.overall-title {
  font-size: 1.125rem;
  font-weight: 700;
}

.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr));
  gap: 0.625rem;
}

.tile {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  padding: 0.75rem 0.875rem;
  border: 1px solid var(--color-border);
  border-left: 3px solid var(--tone);
  border-radius: var(--radius);
  background-color: var(--color-surface-elevated);
  text-align: left;
  transition: background-color var(--duration) var(--ease);
}

.tile:hover,
.tile.is-open {
  background-color: var(--hover-surface);
}

.tile-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
}

.tile-name {
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--color-text-primary);
}

.tile-summary {
  font-size: 0.75rem;
  color: var(--color-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tile-ms {
  flex-shrink: 0;
  font-size: 0.6875rem;
  font-variant-numeric: tabular-nums;
  color: var(--color-text-muted);
}

.dot {
  flex-shrink: 0;
  width: 0.625rem;
  height: 0.625rem;
  border-radius: var(--radius-full);
  background-color: var(--tone);
}

.dot.pulse {
  animation: pulse 1.6s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% { box-shadow: 0 0 0 0 transparent; }
  50% { box-shadow: 0 0 0 4px var(--danger-soft); }
}

.svc {
  border-left: 3px solid var(--tone);
  overflow: hidden;
}

.svc-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem 0.75rem;
  width: 100%;
  padding: 0.75rem 1rem;
  text-align: left;
}

.svc-name {
  font-weight: 600;
  color: var(--color-text-primary);
}

.svc-summary {
  font-size: 0.8125rem;
  color: var(--color-text-secondary);
}

.chevron {
  color: var(--color-text-muted);
  transition: transform var(--duration) var(--ease);
}

.chevron.is-open {
  transform: rotate(180deg);
}

.svc-body {
  padding: 0.25rem 1rem 1rem;
  border-top: 1px solid var(--color-border);
  padding-top: 0.875rem;
}

.finding {
  padding: 0.5rem 0.75rem;
  border-left: 3px solid;
  border-radius: var(--radius-sm);
  background-color: var(--color-surface);
  font-size: 0.8125rem;
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
}

.sub-title {
  margin-bottom: 0.5rem;
  font-size: 0.6875rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--color-text-muted);
}

.endpoint-list > li {
  padding: 0.5rem 0;
}

.endpoint-list > li + li {
  border-top: 1px dashed var(--color-border);
}

.steps {
  list-style: none;
  margin: 0;
  padding: 0;
}

.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 640px) {
  .tiles { grid-template-columns: 1fr; }
}
</style>
