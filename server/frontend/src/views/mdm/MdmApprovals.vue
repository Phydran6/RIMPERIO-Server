<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Freigaben: Zuruecksetzen und Abmelden erst nach dem Ja einer zweiten Person.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Freigaben</h1>
      <p class="page-subtitle">Zurücksetzen und „Verwaltung beenden“ laufen erst, wenn ein zweiter Administrator zustimmt. Ohne Entscheidung verfällt der Befehl.</p></div></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <div v-for="a in rows" :key="a.id" class="card ma-card">
      <div class="card-body">
        <p><strong>{{ a.label }}</strong> – <router-link :to="`/mdm/devices/${a.device.id}`">{{ deviceName(a.device) }}</router-link>
          <span class="rmm-muted"> · {{ a.device.user_name || 'ohne Person' }} · {{ a.device.model }}</span></p>
        <p class="rmm-muted">Beauftragt von {{ a.created_by }}, {{ fmtTime(a.created_at) }}. Gilt bis {{ fmtTime(a.expires_at) }}.</p>
        <p v-if="a.own" class="rmm-muted">Das ist Ihr eigener Auftrag – freigeben muss jemand anderes. Zurückziehen können Sie ihn.</p>
        <div v-if="auth.isAdmin" class="rmm-actions">
          <button v-if="!a.own" class="btn btn-danger btn-sm" :disabled="busy" @click="decide(a, 'approve')">Freigeben</button>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="decide(a, 'reject')">{{ a.own ? 'Zurückziehen' : 'Ablehnen' }}</button>
        </div>
      </div>
    </div>
    <div v-if="loaded && !rows.length" class="card"><div class="empty-state"><p class="empty-state-title">Nichts wartet auf eine Freigabe.</p></div></div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtTime } from '../../utils/rmm'
import { deviceName } from '../../utils/mdm'

const auth = useAuthStore()
const rows = ref([])
const loaded = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
async function load() {
  try { rows.value = await auth.api('/api/mdm/approvals') } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function decide(a, what) {
  busy.value = true; error.value = ''
  try {
    await auth.api(`/api/mdm/approvals/${a.id}/${what}`, { method: 'POST' })
    notice.value = `${a.label} für ${deviceName(a.device)}: ${what === 'approve' ? 'freigegeben' : a.own ? 'zurückgezogen' : 'abgelehnt'}.`
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.ma-card { margin-bottom: 1rem; }
.ma-card p { margin: 0 0 .5rem; }
</style>
