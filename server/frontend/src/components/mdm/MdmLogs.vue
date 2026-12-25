<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: Logs eines Android-Geraets, neueste zuerst.
     ============================================================================== -->
<template>
  <section class="card">
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="data && !data.sources.length" class="rmm-note is-info">Dieses Gerät schickt keine Logs. Einschalten unter <router-link to="/mdm/setup">Einrichtung → Vorgaben</router-link>. Das geht nur auf vollständig verwalteten Geräten, nicht im Arbeitsprofil.</p>
    <form class="card-body rmm-actions" @submit.prevent="load()">
      <input v-model="q" class="input ml-search" type="search" placeholder="Text suchen" aria-label="Text suchen" />
      <select v-model="level" class="select ml-pick" aria-label="Stufe" @change="load()"><option value="">alle Stufen</option><option value="info">ab Info</option><option value="warning">ab Warnung</option><option value="error">nur Fehler</option></select>
      <select v-model="source" class="select ml-pick" aria-label="Quelle" @change="load()"><option value="">alle Quellen</option><option v-for="(name, key) in SOURCE" :key="key" :value="key">{{ name }}</option></select>
      <button class="btn btn-secondary btn-sm" :disabled="busy">Suchen</button>
    </form>
    <div class="rmm-table-wrap"><table class="table">
      <thead><tr><th>Zeit</th><th>Stufe</th><th>Quelle</th><th>Meldung</th></tr></thead>
      <tbody>
        <tr v-for="l in lines" :key="l.id"><td class="ml-time">{{ fmtTime(l.at) }}</td><td><span class="badge" :class="LEVEL[l.level]?.[0]">{{ LEVEL[l.level]?.[1] || l.level }}</span></td><td>{{ SOURCE[l.source] || l.source }}</td><td class="ml-text">{{ l.message }}</td></tr>
        <tr v-if="data && !lines.length"><td colspan="4" class="rmm-muted">{{ q || level || source ? 'Keine Zeile passt.' : 'Noch keine Logs. Android gibt das Sicherheitsprotokoll gebündelt heraus, das kann einige Stunden dauern.' }}</td></tr>
      </tbody></table></div>
    <p v-if="data?.more" class="card-body"><button class="btn btn-secondary btn-sm" :disabled="busy" @click="load(true)">Ältere laden</button></p>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtTime } from '../../utils/rmm'

const SOURCE = { agent: 'Verwaltungs-App', security: 'Android', network: 'Netzwerk' }
const LEVEL = { debug: ['badge-neutral', 'Detail'], info: ['badge-neutral', 'Info'], warning: ['badge-warning', 'Warnung'], error: ['badge-danger', 'Fehler'] }
const props = defineProps({ base: { type: String, required: true } })
const auth = useAuthStore()
const data = ref(null)
const lines = ref([])
const error = ref('')
const busy = ref(false)
const q = ref('')
const level = ref('')
const source = ref('')

async function load(older = false) {
  busy.value = true
  try {
    const query = new URLSearchParams({ q: q.value, level: level.value, source: source.value, before: older ? lines.value.at(-1).id : 0 })
    data.value = await auth.api(`${props.base}/logs?${query}`)
    lines.value = older ? [...lines.value, ...data.value.lines] : data.value.lines
    error.value = ''
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(() => load())
</script>

<style scoped>
.ml-search { width: 18rem; max-width: 100%; }
.ml-pick { width: auto; }
.ml-time { white-space: nowrap; }
.ml-text { overflow-wrap: anywhere; }
</style>
