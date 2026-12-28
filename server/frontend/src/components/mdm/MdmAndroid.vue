<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.20.22.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Einrichtung: Verwaltungs-App fuer Android und ihre Zusatz-App fuer SMS.
     ============================================================================== -->
<template>
  <section class="card ma-gap"><div class="card-header"><h2 class="card-title">Android</h2><span v-if="agent?.version" class="badge badge-success">bereit</span></div>
    <div class="card-body space-y-3 text-sm">
      <p>Android-Geräte verwaltet RIMPERIO mit einer eigenen App – ohne Google-Konto und ohne Vertrag mit Google. Der Server holt sie sich von GitHub und gibt sie an die Geräte weiter; Updates kommen von selbst.</p>
      <p v-if="agent?.version">Hinterlegt ist Version <strong>{{ agent.version }}</strong> ({{ kb(agent.size) }}, seit {{ day(agent.at) }}). <a class="link" href="/api/mdm/android/agent.apk">App laden</a></p>
      <p v-else-if="agent" class="rmm-muted">Noch nicht geladen – das geschieht spätestens mit der ersten Einladung für Android.</p>
      <p v-if="agent?.sms.version">Dazu die Zusatz-App <strong>RIMPERIO SMS</strong> {{ agent.sms.version }} ({{ kb(agent.sms.size) }}). Sie kommt nur auf Handys, die ihre SMS sichern sollen.</p>
      <p v-if="agent?.error" class="rmm-note is-warning">Letzter Versuch: {{ agent.error }}</p>
      <p v-if="agent?.sms.error && !agent.error" class="rmm-note is-warning">Zusatz-App für SMS: {{ agent.sms.error }}</p>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p>
      <div v-if="auth.isProvider && auth.isAdmin" class="rmm-actions"><button class="btn btn-secondary btn-sm" :disabled="busy" @click="refresh">{{ busy ? 'Einen Moment …' : 'Nach neuer Version suchen' }}</button>
        <label class="btn btn-ghost btn-sm">Datei hochladen (Server ohne Internet)<input type="file" class="sr-only" accept=".apk" :disabled="busy" @change="upload" /></label></div>
    </div></section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { day, kb, sendFile } from '../../utils/mdm'

const auth = useAuthStore()
const agent = ref(null)
const busy = ref(false)
const error = ref('')
async function run(work) {
  busy.value = true; error.value = ''
  try { agent.value = await work() } catch (e) { error.value = e.message } finally { busy.value = false }
}
const refresh = () => run(() => auth.api('/api/mdm/android-agent/refresh', { method: 'POST' }))
function upload(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (file) run(() => sendFile(auth, '/api/mdm/android-agent/upload', file))
}
onMounted(() => run(() => auth.api('/api/mdm/android-agent')))
</script>

<style scoped>.ma-gap { margin-bottom: 1rem; }</style>
