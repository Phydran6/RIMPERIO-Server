<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.06.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: ganzes Geraet als Backup-Auftrag (beliebig viele Orte), was dabei ist, letzte Laeufe.
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><h2 class="card-title">Ganzes Gerät an Backup-Orte sichern</h2>
      <router-link class="btn btn-secondary btn-sm" :to="{ path: '/backups/jobs', query: data?.jobs.length ? { edit: data.jobs[0].id } : { new: 'mdm_device', device: id } }">{{ data?.jobs.length ? 'Weiteres Ziel hinzufügen' : 'Backup-Auftrag anlegen' }}</router-link></div>
    <div class="card-body text-sm space-y-3">
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
      <p class="rmm-muted">Verschlüsselt und nach Zeitplan an einen oder mehrere Orte außerhalb von RIMPERIO (NAS, HiDrive, S3 …). Hilft, wenn der Server ausfällt oder ein neues Handy kommt.</p>
      <ul v-if="data" class="dj-parts"><li v-for="p in data.parts" :key="p.key"><span :class="p.ok ? 'is-ok' : 'rmm-muted'" aria-hidden="true">{{ p.ok ? '✓' : '–' }}</span>
        <span>{{ p.label }}<span v-if="!p.ok" class="rmm-muted"> – nicht dabei: {{ p.why }}</span></span></li></ul>
      <ul v-if="data?.jobs.length" class="dj-jobs"><li v-for="j in data.jobs" :key="j.id">
        <span class="badge" :class="(RUN[j.last_status] || RUN.none)[0]">{{ (RUN[j.last_status] || RUN.none)[1] }}</span>
        <router-link to="/backups/jobs"><strong>{{ j.name }}</strong></router-link>
        <span class="rmm-muted">{{ j.targets.map(t => t.name).join(', ') }} · zuletzt erfolgreich {{ j.last_ok_at ? fmtAgo(j.last_ok_at) : 'noch nie' }}</span>
        <button class="btn btn-ghost btn-sm" :disabled="busy || j.running" @click="run(j)">{{ j.running ? 'läuft …' : 'Jetzt sichern' }}</button></li></ul>
    </div>
    <div v-if="data?.runs.length" class="rmm-table-wrap"><table class="table">
      <thead><tr><th>Zeit</th><th>Ergebnis</th><th>Inhalt</th><th>Größe</th></tr></thead>
      <tbody><tr v-for="r in data.runs.slice(0, 6)" :key="r.id"><td>{{ fmtTime(r.started_at) }}</td>
        <td><span class="badge" :class="(RUN[r.status] || RUN.none)[0]">{{ (RUN[r.status] || RUN.none)[1] }}</span><div v-if="r.error" class="is-bad">{{ r.error }}</div></td>
        <td><template v-if="r.detail.apps !== undefined">{{ inside(r.detail) }}<div v-if="!r.detail.fresh && r.detail.apps" class="rmm-muted">letzter Stand auf dem Server</div><div v-if="r.detail.lost" class="is-warn">{{ r.detail.lost }} Dateien fehlten</div></template><template v-else>–</template></td>
        <td>{{ r.size_bytes ? kb(r.size_bytes) : '–' }}</td></tr></tbody></table></div>
    <div v-if="data?.runs.length" class="card-body"><router-link class="btn btn-ghost btn-sm" to="/backups/runs">Alle Läufe, Herunterladen, Zurückholen</router-link></div>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo, fmtTime } from '../../utils/rmm'
import { kb } from '../../utils/mdm'
import { every } from '../../utils/poll'

const props = defineProps({ id: { type: Number, required: true } })
const RUN = { done: ['badge-success', 'ok'], error: ['badge-danger', 'Fehler'], running: ['badge-primary', 'läuft'], paused: ['badge-warning', 'pausiert – nächstes Fenster'],
  deleted: ['badge-neutral', 'entfernt'], none: ['badge-neutral', 'noch nie'] }
const auth = useAuthStore()
const data = ref(null)
const busy = ref(false)
const error = ref('')
const notice = ref('')
let timer
const count = (n, one, many) => n && (n === 1 ? one : `${n} ${many}`)
const inside = d => [count(d.apps, 'eine App', 'Apps'), count(d.media, 'eine Datei', 'Dateien'), d.data && 'Persönliches'].filter(Boolean).join(', ') || 'Gerätedaten'
async function load() {
  try { data.value = await auth.api(`/api/mdm/devices/${props.id}/jobs`); error.value = '' } catch (e) { error.value = e.message }
}
async function run(j) {
  busy.value = true; notice.value = ''
  try { await auth.api(`/api/backups/jobs/${j.id}/run`, { method: 'POST' }); notice.value = 'Gestartet. Das Gerät schickt zuerst, was sich geändert hat – das kann bis zu 30 Minuten dauern.'; await load() } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(() => { load(); timer = every(load, 15000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.dj-parts, .dj-jobs { display: grid; gap: .4rem; list-style: none; padding: 0; margin: 0; }
.dj-parts li { display: flex; gap: .5rem; }
.dj-jobs li { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
</style>
