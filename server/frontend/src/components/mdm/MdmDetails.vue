<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: alles, was ein Android-Geraet ueber sich verraet.
     ============================================================================== -->
<template>
  <div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="data && !data.allowed" class="rmm-note is-info">Für dieses Gerät ist das aus: Es gehört der Person (Arbeitsprofil), oder das Einlesen ist unter <router-link to="/mdm/setup">Einrichtung</router-link> abgeschaltet.</p>
    <p v-else-if="data && !data.sections.length" class="rmm-note is-info">Noch nichts empfangen. Das Gerät braucht „RIMPERIO Verwaltung“ ab 1.3.0 und meldet sich etwa alle 15 Minuten.</p>
    <template v-else-if="data">
      <div class="rmm-actions md-gap"><input v-model="q" class="input md-search" type="search" placeholder="In allen Daten suchen" aria-label="In allen Daten suchen" /><span class="rmm-muted">Stand: {{ fmtAgo(data.at) }}</span></div>
      <details v-for="s in shown" :key="s.title" class="card md-gap" :open="!!q || s.rows.length <= 30">
        <summary class="card-header"><span class="card-title">{{ s.title }}</span> <span class="rmm-muted">{{ s.rows.length }}</span></summary>
        <dl class="card-body rmm-grid"><div v-for="([k, v], i) in s.rows" :key="i"><dt>{{ k }}</dt><dd class="md-value">{{ v }}</dd></div></dl>
      </details>
      <p v-if="!shown.length" class="rmm-muted">Nichts gefunden.</p>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'

const props = defineProps({ base: { type: String, required: true } })
const auth = useAuthStore()
const data = ref(null)
const error = ref('')
const q = ref('')
const shown = computed(() => {
  const text = q.value.trim().toLowerCase()
  if (!text) return data.value.sections
  return data.value.sections.map(s => ({ ...s, rows: s.title.toLowerCase().includes(text) ? s.rows : s.rows.filter(r => r.join(' ').toLowerCase().includes(text)) })).filter(s => s.rows.length)
})
onMounted(async () => { try { data.value = await auth.api(`${props.base}/details`) } catch (e) { error.value = e.message } })
</script>

<style scoped>
.md-gap { margin-bottom: 1rem; }
.md-search { width: 20rem; max-width: 100%; }
.md-value { overflow-wrap: anywhere; white-space: pre-line; }
summary { cursor: pointer; }
</style>
