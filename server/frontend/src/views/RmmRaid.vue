<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - RAID-Übersicht: alle Verbünde aller Rechner, Probleme
                   zuerst, dazu Controller, die nicht überwacht werden
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">RAID</h1>
        <p class="page-subtitle">
          Alle RAID-Verbünde der Rechner mit Agent: Hardware-Controller (Dell PERC, Broadcom/LSI MegaRAID, HPE Smart
          Array, Adaptec), Linux (mdadm, ZFS, Btrfs) und Windows (Speicherplätze, gespiegelte Datenträger). Der Agent
          prüft alle 5 Minuten, Linux-Software-RAID (mdadm) alle 10 Sekunden; fällt eine Platte aus, kommt ein kritischer Alarm.
          NAS (Synology, TrueNAS) stehen unter <router-link to="/devices/nas">NAS</router-link>.
        </p>
      </div>
      <label class="rmm-muted"><input v-model="onlyProblems" type="checkbox" /> nur Probleme</label>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div class="rr-tiles mb-4">
      <div class="card rr-tile"><div class="card-body"><dt>Verbünde</dt><dd>{{ totals.arrays }}</dd></div></div>
      <div class="card rr-tile"><div class="card-body"><dt>in Ordnung</dt><dd class="is-ok">{{ totals.ok }}</dd></div></div>
      <div class="card rr-tile"><div class="card-body"><dt>Wiederaufbau</dt><dd :class="totals.rebuilding ? 'is-warn' : ''">{{ totals.rebuilding }}</dd></div></div>
      <div class="card rr-tile"><div class="card-body"><dt>eingeschränkt / ausgefallen</dt><dd :class="totals.bad ? 'is-bad' : ''">{{ totals.bad }}</dd></div></div>
      <div class="card rr-tile"><div class="card-body"><dt>nicht überwacht</dt><dd :class="totals.gaps ? 'is-bad' : ''">{{ totals.gaps }}</dd></div></div>
    </div>

    <p v-if="loaded && !shown.length" class="rmm-muted">
      {{ onlyProblems ? 'Keine RAID-Probleme.' : 'Noch kein Rechner mit RAID gemeldet (Agent ab 0.25.0).' }}
    </p>

    <section v-for="h in shown" :key="h.agent_uid" class="card mb-4">
      <div class="card-header">
        <h2 class="card-title">
          <router-link :to="`/rmm/agents/${h.agent_uid}?tab=raid`">{{ h.hostname }}</router-link>
          <span class="rmm-muted"> · {{ h.site }}</span>
          <span v-if="h.power_state !== 'online'" class="badge badge-neutral">{{ h.power_state === 'off' ? 'ausgeschaltet' : 'offline – Stand veraltet' }}</span>
        </h2>
      </div>
      <div class="card-body"><RaidPanel :data="h" :uid="h.agent_uid" @changed="load" /></div>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import RaidPanel from '../components/RaidPanel.vue'
import { useAuthStore } from '../stores/auth'
import { every } from '../utils/poll'

const auth = useAuthStore()
const hosts = ref([])
const onlyProblems = ref(false)
const loaded = ref(false)
const error = ref('')
let timer = null

const RANK = { failed: 5, degraded: 4, rebuilding: 3, unknown: 2, checking: 1, ok: 0 }
const problem = h => (h.unmonitored || []).length > 0 || (h.missing || []).length > 0
  || (h.arrays || []).some(a => !a.ignored && ['failed', 'degraded', 'rebuilding', 'unknown'].includes(a.state))
const score = h => Math.max(-1, ...(h.arrays || []).filter(a => !a.ignored).map(a => RANK[a.state] ?? 2))
  + ((h.missing || []).length ? 10 : 0) + ((h.unmonitored || []).length ? 1 : 0)

const shown = computed(() => [...hosts.value]
  .filter(h => !onlyProblems.value || problem(h))
  .sort((a, b) => score(b) - score(a) || a.hostname.localeCompare(b.hostname)))

const totals = computed(() => {
  const t = { arrays: 0, ok: 0, rebuilding: 0, bad: 0, gaps: 0 }
  for (const h of hosts.value) {
    t.gaps += (h.unmonitored || []).length
    t.bad += (h.missing || []).length
    for (const a of h.arrays || []) {
      if (a.ignored) continue
      t.arrays++
      if (a.state === 'ok' || a.state === 'checking') t.ok++
      else if (a.state === 'rebuilding') t.rebuilding++
      else if (a.state === 'degraded' || a.state === 'failed') t.bad++
    }
  }
  return t
})

async function load() {
  try {
    hosts.value = await auth.api('/api/rmm/raid')
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}

onMounted(() => { load(); timer = every(load, 60000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.rr-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .75rem; }
.rr-tile dt { font-size: .8rem; opacity: .7; }
.rr-tile dd { font-size: 1.6rem; font-weight: 700; margin: 0; }
.rr-tile dd.is-ok { color: var(--color-success, #16a34a); }
.rr-tile dd.is-warn { color: var(--color-warning, #f59e0b); }
.rr-tile dd.is-bad { color: var(--color-danger); }
</style>
