<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Verlauf eines Hypervisor-Objekts (Knoten, Gast,
                   Speicher): CPU, RAM, Platte und - bei Proxmox - Netz und
                   Platten-IO, Zeitraum 6 h bis 14 Tage
     ============================================================================== -->
<template>
  <div class="hvc">
    <div class="rmm-actions hvc-bar">
      <button v-for="m in metrics" :key="m.key" class="btn btn-sm" :class="metric === m.key ? 'btn-primary' : 'btn-secondary'"
              @click="metric = m.key">{{ m.label }}</button>
      <select v-model.number="hours" class="input hvc-hours">
        <option :value="6">6 h</option><option :value="24">24 h</option><option :value="72">3 Tage</option>
        <option :value="168">7 Tage</option><option :value="336">14 Tage</option>
      </select>
    </div>
    <p v-if="error" class="rmm-muted is-bad">{{ error }}</p>
    <MetricChart :points="points" :unit="current.unit" :label="`${title}: ${current.label}`" />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import MetricChart from './MetricChart.vue'
import { useAuthStore } from '../stores/auth'

const props = defineProps({
  hvKey: { type: String, required: true },
  obj: { type: String, required: true },
  title: { type: String, default: '' },
  rates: { type: Boolean, default: false },
})
const auth = useAuthStore()
const raw = ref([])
const hours = ref(24)
const metric = ref('')
const error = ref('')

const GB = 1024 ** 3
const ALL = {
  cpu: { label: 'CPU', unit: '%', value: p => p.cpu },
  mem: { label: 'RAM', unit: 'GB', value: p => (p.mem === null ? null : p.mem / GB) },
  disk: { label: 'Belegung', unit: 'GB', value: p => (p.disk === null ? null : p.disk / GB) },
  netin: { label: 'Netz ein', unit: 'bit/s', value: p => (p.netin === null ? null : p.netin * 8) },
  netout: { label: 'Netz aus', unit: 'bit/s', value: p => (p.netout === null ? null : p.netout * 8) },
  diskread: { label: 'Lesen', unit: 'MB/s', value: p => (p.diskread === null ? null : p.diskread / 1e6) },
  diskwrite: { label: 'Schreiben', unit: 'MB/s', value: p => (p.diskwrite === null ? null : p.diskwrite / 1e6) },
}
const metrics = computed(() => {
  const keys = props.obj.startsWith('storage:') ? ['disk']
    : ['cpu', 'mem', ...(props.obj.startsWith('guest:') && props.rates ? ['netin', 'netout', 'diskread', 'diskwrite'] : [])]
  return keys.map(k => ({ key: k, ...ALL[k] }))
})
const current = computed(() => ALL[metric.value] || metrics.value[0])
const points = computed(() => raw.value
  .map(p => ({ ts: p.ts, value: current.value.value(p) }))
  .filter(p => p.value !== null && p.value !== undefined && !isNaN(p.value)))

async function load() {
  try {
    const q = new URLSearchParams({ obj: props.obj, hours: String(hours.value) })
    raw.value = (await auth.api(`/api/hypervisors/${encodeURIComponent(props.hvKey)}/history?${q}`)).points
    error.value = ''
  } catch (e) { error.value = e.message }
}

watch(() => props.obj, () => { metric.value = metrics.value[0].key; load() })
watch(hours, load)
onMounted(() => { metric.value = metrics.value[0].key; load() })
</script>

<style scoped>
.hvc { display: flex; flex-direction: column; gap: .5rem; }
.hvc-bar { gap: .35rem; }
.hvc-hours { max-width: 8rem; margin-left: auto; }
</style>
