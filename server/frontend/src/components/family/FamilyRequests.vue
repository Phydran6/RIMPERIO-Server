<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: offene Wuensche der Kinder
     ============================================================================== -->
<template>
  <section v-if="rows.length" class="card fr-card">
    <div class="card-header"><h2 class="card-title">{{ rows.length === 1 ? 'Ein Wunsch' : `${rows.length} Wünsche` }}</h2></div>
    <ul class="fr-list">
      <li v-for="r in rows" :key="r.id">
        <div><strong>{{ child || r.text.startsWith(r.child) ? '' : r.child + ': ' }}{{ r.text }}</strong>
          <div class="rmm-muted">{{ r.data.note ? `„${r.data.note}“ · ` : '' }}{{ fmtAgo(r.created_at) }}</div></div>
        <div class="rmm-actions">
          <select v-if="r.data.minutes" v-model.number="r.data.minutes" class="select fr-minutes" aria-label="Wie viel Zeit?"><option v-for="m in choices(r)" :key="m" :value="m">{{ fmtMinutes(m) }}</option></select>
          <button type="button" class="btn btn-primary btn-sm" :disabled="busy" @click="decide(r, true)">Erlauben</button>
          <button type="button" class="btn btn-secondary btn-sm" :disabled="busy" @click="decide(r, false)">Ablehnen</button>
        </div>
      </li>
    </ul>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'
import { fmtMinutes } from '../../utils/family'

const props = defineProps({ child: { type: Number, default: 0 } })
const emit = defineEmits(['done'])
const auth = useAuthStore()
const rows = ref([])
const busy = ref(false)
const error = ref('')

const choices = r => [...new Set([10, 15, 30, 45, 60, 90, 120, r.data.minutes])].sort((a, b) => a - b)
async function load() {
  try { rows.value = (await auth.api('/api/family/requests')).filter(r => !props.child || r.child_id === props.child) } catch (e) { error.value = e.message }
}
async function decide(r, approve) {
  busy.value = true; error.value = ''
  try { await auth.api(`/api/family/requests/${r.id}`, { method: 'POST', body: { approve, minutes: r.data.minutes || 0 } }); emit('done') } catch (e) { error.value = e.message }
  await load()
  busy.value = false
}
defineExpose({ load })
onMounted(load)
</script>

<style scoped>
.fr-card { margin-bottom: 1rem; border-color: var(--color-primary); }
.fr-list li { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: .5rem 1rem; padding: .75rem 1rem; border-top: 1px solid var(--color-border); }
.fr-list li:first-child { border-top: 0; }
.fr-minutes { width: auto; }
</style>
