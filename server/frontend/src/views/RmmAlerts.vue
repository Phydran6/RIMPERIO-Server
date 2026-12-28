<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Alarme (quittierbar) und Schwellen; ohne das Modul
                   RMM bleibt von den Schwellen nur die Erinnerung
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">{{ rmm ? 'Rechner-Alarme' : 'Alarme' }}</h1>
        <p class="page-subtitle">
          <template v-if="rmm">RAID, Offline, Schwellen, Checks, SNMP. </template><b>Quittieren</b> heißt „gesehen, wird erledigt“: Der Alarm bleibt
          sichtbar, bis der Zustand behoben ist, erinnert aber nicht mehr. Ein kritischer Alarm, der sich von selbst
          erledigt hat, bleibt offen, bis ihn jemand quittiert. Wohin gemeldet wird (Mail, Telegram, n8n, App), steht unter
          <router-link to="/alerts">Benachrichtigungen</router-link>.
        </p>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <section class="card mb-4">
      <div class="card-body">
        <AlertList />
      </div>
    </section>

    <section class="card">
      <div class="card-header"><h2 class="card-title">{{ rmm ? 'Schwellen' : 'Erinnerung' }}</h2></div>
      <div class="card-body rmm-form">
        <template v-if="rmm">
        <label>CPU ab (%)<input v-model.number="th.cpu_percent" type="number" min="1" max="100" class="input" :disabled="!auth.isAdmin" /></label>
        <label>Arbeitsspeicher ab (%)<input v-model.number="th.mem_percent" type="number" min="1" max="100" class="input" :disabled="!auth.isAdmin" /></label>
        <label>Platte ab (%)<input v-model.number="th.disk_percent" type="number" min="1" max="100" class="input" :disabled="!auth.isAdmin" /></label>
        <label>Server offline nach (s)<input v-model.number="th.offline_after" type="number" min="60" class="input" :disabled="!auth.isAdmin" /></label>
        <label>Server nach Abmeldung: Neustart-Frist (min)<input v-model.number="th.reboot_grace_minutes" type="number" min="1" max="1440" class="input" :disabled="!auth.isAdmin" /></label>
        <label>Arbeitsplatz verstummt ohne Abmeldung: melden nach (h, 0 = nie)<input v-model.number="th.workstation_offline_hours" type="number" min="0" max="720" class="input" :disabled="!auth.isAdmin" /></label>
        </template>
        <label>Unquittierte kritische Alarme erneut melden alle (h, 0 = nie)<input v-model.number="th.remind_hours" type="number" min="0" max="720" class="input" :disabled="!auth.isAdmin" /></label>
        <p v-if="rmm" class="is-wide rmm-muted">
          Ausgeschaltet ist nicht ausgefallen: Der Agent meldet sich ab, bevor der Rechner herunterfährt oder schläft.
          Ein <b>Arbeitsplatz</b> (Windows ohne „Server“, macOS) gilt dann als ausgeschaltet – kein Alarm.
          Ein <b>Server</b> bekommt die Neustart-Frist und meldet erst, wenn er danach nicht zurück ist.
          Je Rechner umstellbar in seiner Detailansicht.
        </p>
        <div v-if="auth.isAdmin" class="is-wide rmm-actions">
          <button class="btn btn-primary btn-sm" @click="saveThresholds">Speichern</button>
          <span v-if="saved" class="rmm-muted">Gespeichert.</span>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import AlertList from '../components/AlertList.vue'
import { useAuthStore } from '../stores/auth'
import { useModuleStore } from '../stores/moduleStore'

const auth = useAuthStore()
const moduleStore = useModuleStore()
const rmm = computed(() => moduleStore.has('rmm'))
const th = ref({ cpu_percent: 90, mem_percent: 90, disk_percent: 90, offline_after: 300, reboot_grace_minutes: 30, workstation_offline_hours: 0, remind_hours: 12 })
const saved = ref(false)
const error = ref('')

async function load() {
  try {
    const s = await auth.api('/api/rmm/settings')
    th.value = { ...th.value, ...s.thresholds }
    error.value = ''
  } catch (e) { error.value = e.message }
}

async function saveThresholds() {
  try {
    th.value = await auth.api('/api/rmm/settings/thresholds', { method: 'PUT', body: { ...th.value } })
    saved.value = true
    setTimeout(() => { saved.value = false }, 3000)
  } catch (e) { error.value = e.message }
}

onMounted(load)
</script>
