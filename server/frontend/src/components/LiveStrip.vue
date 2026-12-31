<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - „Läuft gerade“ zum Einbetten: zeigt auf einer Seite, was zu ihr gerade
                   läuft (about: „mdm:12“, „nas:3“ ...; area: „backup,phone“), mit Protokoll zum
                   Aufklappen. Läuft nichts, ist nichts zu sehen. Mit auto klappt ein einzelner
                   Vorgang von selbst auf. Meldet done, wenn etwas fertig wurde.
     ============================================================================== -->
<template>
  <section v-if="shown.length" class="card mb-4" aria-label="Läuft gerade">
    <div class="live-head">
      <span class="live-dot" :class="{ 'is-on': shown.some(r => r.open) }"></span>
      <strong>{{ shown.some(r => r.open) ? 'Läuft gerade' : 'Eben fertig' }}</strong>
      <router-link to="/live" class="link live-all">Alles live ansehen</router-link>
    </div>
    <div v-for="r in shown" :key="r.id" class="live-row">
      <button type="button" class="live-toggle" :aria-expanded="picked === r.id" @click="toggle(r)">
        <span class="badge" :class="LIVE_STATE[r.state]?.[0]">{{ LIVE_STATE[r.state]?.[1] || r.state }}</span>
        <span class="live-name"><strong>{{ r.title }}</strong><template v-if="r.target"> · {{ r.target }}</template>
          <span v-if="picked !== r.id" class="rmm-muted live-last">{{ r.step || r.last }}</span></span>
        <span class="rmm-muted live-facts">{{ r.percent != null && r.open ? r.percent + ' %' : liveFacts(r) }}</span>
        <AppIcon name="chevronDown" :size="16" :style="picked === r.id ? 'transform:rotate(180deg)' : ''" />
      </button>
      <div v-if="picked === r.id" class="live-body"><LiveLog :id="r.id" @gone="load" /></div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { every } from '../utils/poll'
import { LIVE_STATE, follow, liveFacts } from '../utils/live'
import AppIcon from './AppIcon.vue'
import LiveLog from './LiveLog.vue'

const props = defineProps({ about: { type: String, default: '' }, area: { type: String, default: '' }, auto: Boolean })
const emit = defineEmits(['done'])
const auth = useAuthStore()
const runs = ref([])
const picked = ref('')
let about = []          // worum es beim aufgeklappten Vorgang geht
let touched = false     // selbst auf- oder zugeklappt: dann nichts mehr von allein
let seen = new Set()    // was beim letzten Blick lief

const shown = computed(() => runs.value.filter(r => r.open || r.id === picked.value).slice(0, 8))

function toggle(r) {
  touched = true
  picked.value = picked.value === r.id ? '' : r.id
  about = r.about
}
async function load() {
  if (!auth.isAdmin) return
  const found = await auth.api(`/api/live?about=${encodeURIComponent(props.about)}&area=${encodeURIComponent(props.area)}`)
  runs.value = found.runs
  picked.value = follow(found.runs, picked.value, about)
  const open = found.runs.filter(r => r.open)
  if (props.auto && !touched && open.length === 1 && !open.some(r => r.id === picked.value)) { picked.value = open[0].id; about = open[0].about }
  const now = new Set(open.map(r => r.id))
  if ([...seen].some(id => !now.has(id))) emit('done')
  seen = now
}
watch(() => [props.about, props.area], () => { runs.value = []; picked.value = ''; touched = false; seen = new Set(); load().catch(() => {}) }, { immediate: true })
onBeforeUnmount(every(load, 4000))
</script>

<style scoped>
.live-head { display: flex; align-items: center; gap: .5rem; padding: .75rem 1rem .25rem; font-size: .875rem; }
.live-all { margin-left: auto; font-size: .8rem; }
.live-row + .live-row { border-top: 1px solid var(--color-border); }
.live-toggle { display: flex; align-items: center; gap: .75rem; width: 100%; padding: .6rem 1rem; text-align: left; font-size: .875rem; }
.live-toggle:hover { background: var(--color-surface-elevated); }
.live-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.live-last { display: block; font-size: .78rem; }
.live-facts { flex: none; font-size: .78rem; }
.live-body { padding: 0 1rem 1rem; }
</style>
