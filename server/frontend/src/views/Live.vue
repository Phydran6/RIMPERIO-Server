<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Live: alles, was gerade läuft, auf einer Seite - links die Vorgänge,
                   rechts das Protokoll des gewählten, das mitläuft. Adresse mit ?run= zum Merken.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Live</h1>
        <p class="page-subtitle">Zusehen, was gerade passiert: Handy-Sicherungen, Backups, Updates, Suchläufe und mehr. Fertiges bleibt noch etwa eine Stunde stehen.</p>
      </div>
      <div class="rmm-actions">
        <select v-model="area" class="select" aria-label="Bereich">
          <option value="">alle Bereiche</option>
          <option v-for="a in areas" :key="a.key" :value="a.key">{{ a.label }}</option>
        </select>
      </div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <section v-if="loaded && !rows.length" class="card"><div class="card-body rmm-muted">
      Gerade läuft nichts. Sobald etwas startet, erscheint es hier von selbst.</div></section>

    <div v-else class="live-grid">
      <section class="card live-list" aria-label="Vorgänge">
        <template v-for="group in groups" :key="group.title">
          <h2 v-if="group.rows.length" class="live-group">{{ group.title }}</h2>
          <button v-for="r in group.rows" :key="r.id" type="button" class="live-entry" :class="{ 'is-active': r.id === picked }" :aria-pressed="r.id === picked" @click="pick(r)">
            <span class="live-line1"><span class="live-dot" :class="{ 'is-on': r.open, 'is-bad': r.state === 'error' }"></span>
              <strong>{{ r.title }}</strong><span class="badge" :class="LIVE_STATE[r.state]?.[0]">{{ LIVE_STATE[r.state]?.[1] || r.state }}</span></span>
            <span v-if="r.target" class="live-target">{{ r.target }}</span>
            <span class="rmm-muted live-small">{{ r.open ? (r.step || r.last) : fmtTime(r.finished_at) }}</span>
            <span v-if="r.open && r.percent != null" class="rmm-bar"><span :style="{ width: r.percent + '%' }"></span></span>
          </button>
        </template>
      </section>

      <section v-if="picked" ref="detail" class="card live-detail">
        <div class="card-header">
          <h2 class="card-title">{{ current ? current.title : 'Vorgang' }}<template v-if="current?.target"> · {{ current.target }}</template></h2>
          <router-link v-if="current?.link" :to="current.link" class="btn btn-secondary btn-sm">Zur Seite</router-link>
        </div>
        <div class="card-body">
          <p v-if="current" class="rmm-muted live-small">seit {{ fmtTime(current.started_at) }}<template v-if="current.finished_at"> · fertig {{ fmtTime(current.finished_at) }}</template></p>
          <LiveLog :id="picked" tall @run="fresh = $event" />
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import LiveLog from '../components/LiveLog.vue'
import { LIVE_STATE, follow } from '../utils/live'
import { every } from '../utils/poll'
import { fmtTime } from '../utils/rmm'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const rows = ref([])
const areas = ref([])
const area = ref('')
const picked = ref(route.query.run ? String(route.query.run) : '')
const fresh = ref(null)
const loaded = ref(false)
const error = ref('')
const detail = ref(null)
let about = []

const current = computed(() => (fresh.value?.id === picked.value ? fresh.value : rows.value.find(r => r.id === picked.value)))
const groups = computed(() => [{ title: 'Läuft gerade', rows: rows.value.filter(r => r.open) }, { title: 'Zuletzt', rows: rows.value.filter(r => !r.open) }])

async function load() {
  const wanted = area.value
  try {
    const found = await auth.api('/api/live?area=' + encodeURIComponent(wanted))
    if (wanted !== area.value) return
    rows.value = found.runs; areas.value = found.areas; error.value = ''
    const next = picked.value && about.length ? follow(found.runs, picked.value, about) || picked.value : picked.value || found.runs.find(r => r.open)?.id || ''
    if (next !== picked.value) picked.value = next
    about = found.runs.find(r => r.id === picked.value)?.about || about
  } catch (e) { error.value = loaded.value ? 'Der Server antwortet gerade nicht. Es geht von selbst weiter …' : e.message } finally { loaded.value = true }
}
async function pick(r) {
  picked.value = r.id; about = r.about
  await nextTick()
  // Schmaler Bildschirm: Das Protokoll steht unter der Liste.
  if (window.innerWidth < 900) detail.value?.scrollIntoView({ behavior: 'smooth' })
}
watch(picked, id => router.replace({ query: id ? { run: id } : {} }))
watch(area, load, { immediate: true })
onBeforeUnmount(every(load, 3000))
</script>

<style scoped>
.live-grid { display: grid; grid-template-columns: minmax(0, 21rem) minmax(0, 1fr); gap: 1rem; align-items: start; }
@media (max-width: 899px) { .live-grid { grid-template-columns: minmax(0, 1fr); } }
.live-list { padding: .5rem; max-height: 80vh; overflow: auto; }
.live-group { font-size: .75rem; font-weight: 600; color: var(--color-text-muted); padding: .5rem .5rem .25rem; }
.live-entry { display: grid; gap: .2rem; width: 100%; text-align: left; padding: .6rem .5rem; border-radius: var(--radius-sm); font-size: .875rem; }
.live-entry:hover { background: var(--color-surface-elevated); }
.live-entry.is-active { background: var(--primary-soft); }
.live-line1 { display: flex; align-items: center; gap: .5rem; }
.live-line1 strong { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.live-target, .live-small { overflow-wrap: anywhere; }
.live-small { font-size: .78rem; }
</style>
