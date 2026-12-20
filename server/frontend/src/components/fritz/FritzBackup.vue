<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.20.16.09.50
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - FRITZ!Box: Konfigurationssicherung (.export) - ein Auftrag mit beliebig vielen Orten,
                   sofort herunterladen, als Backup-Auftrag mit Zeitplan,
                   Kennwort, Wiederherstellen
     ============================================================================== -->
<template>
  <div class="fz-stack">
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Konfiguration sichern</h2></div>
      <div class="card-body text-sm fz-stack">
        <p>Die Sicherung enthält alle Einstellungen der Box (Internet, WLAN, Telefonie, Heimnetz, Benutzer) – dieselbe
          Datei wie <em>System → Sicherung → Sichern</em> an der Box. Zugangsdaten darin sind mit dem
          <strong>Kennwort der Sicherung</strong> verschlüsselt; RIMPERIO legt es beim ersten Mal an und verwahrt es im Tresor.</p>
        <div v-if="auth.isAdmin" class="rmm-actions">
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="download"><AppIcon name="download" :size="15" /> {{ busy === 'export' ? 'Sichere …' : 'Jetzt sichern und herunterladen' }}</button>
          <button class="btn btn-secondary btn-sm" :disabled="!!busy" @click="showPassword">Kennwort der Sicherung anzeigen</button>
        </div>
        <p v-if="busy === 'export'" class="rmm-muted">Verlangt die Box eine Bestätigung, kommt eine Meldung: dann an der Box
          eine Taste drücken bzw. am Telefon den genannten Code wählen (innerhalb von 2 Minuten).</p>
        <p v-if="password" class="fz-pw">Kennwort: <code class="rmm-code">{{ password }}</code>
          <button class="btn btn-ghost btn-sm" @click="copy">{{ copied ? 'kopiert' : 'kopieren' }}</button></p>
      </div>
    </section>

    <section class="card">
      <div class="card-header fz-head">
        <h2 class="card-title">Regelmäßig sichern</h2>
        <router-link v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :to="data.jobs.length ? { path: '/backups/jobs', query: { edit: data.jobs[0].id } } : { path: '/backups/jobs', query: { new: 'fritz_config', fritz: box.id } }">{{ data.jobs.length ? 'Weiteres Ziel hinzufügen' : 'Backup-Auftrag anlegen' }}</router-link>
      </div>
      <div class="card-body text-sm">
        <p v-if="!data.jobs.length" class="rmm-muted">Noch kein Auftrag. Ein Backup-Auftrag sichert nach Zeitplan an einen Ort außerhalb von RIMPERIO
          (NAS, SFTP, HiDrive, S3), behält die letzten Stände und läuft automatisch vor jedem FRITZ!OS-Update aus RIMPERIO.
          Ein Auftrag kann an beliebig viele Orte sichern – die Box wird dabei nur einmal abgefragt.</p>
        <ul v-else class="fz-list">
          <li v-for="j in data.jobs" :key="j.id">
            <span class="badge" :class="j.last_status === 'done' ? 'badge-success' : (j.last_status === 'error' ? 'badge-danger' : 'badge-neutral')">{{ STATUS[j.last_status] || 'noch nie' }}</span>
            <router-link :to="'/backups/jobs'"><strong>{{ j.name }}</strong></router-link>
            <span class="rmm-muted">{{ scheduleText(j.schedule) }} · {{ (j.targets || []).map(t => t.name).join(', ') || 'kein Ort' }} · zuletzt {{ fmtAgo(j.last_ok_at) }}</span>
            <button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" :disabled="!!busy || j.running" @click="runJob(j)">{{ j.running ? 'läuft …' : 'Jetzt sichern' }}</button>
          </li>
        </ul>
      </div>
      <div v-if="data.runs.length" class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Zeit</th><th>Ergebnis</th><th>Datei</th><th>Größe</th><th>FRITZ!OS</th></tr></thead>
          <tbody>
            <tr v-for="r in data.runs" :key="r.id">
              <td>{{ fmtTime(r.started_at) }}</td>
              <td><span class="badge" :class="r.status === 'done' ? 'badge-success' : (r.status === 'error' ? 'badge-danger' : 'badge-neutral')">{{ STATUS[r.status] || r.status }}</span>
                <div v-if="r.status === 'running' && r.detail?.confirm" class="fz-confirm">{{ r.detail.confirm }}</div>
                <div v-if="r.error" class="rmm-muted">{{ r.error }}</div></td>
              <td class="rmm-code">{{ r.location || r.file_name || '–' }}</td>
              <td>{{ fmtBytes(r.size_bytes) }}</td>
              <td>{{ r.detail?.firmware || '–' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="data.runs.length" class="card-body"><router-link class="btn btn-ghost btn-sm" to="/backups/runs">Alle Läufe, Herunterladen, Prüfen</router-link></div>
    </section>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Wiederherstellen</h2></div>
      <div class="card-body text-sm fz-stack">
        <ol class="fz-steps">
          <li>Sicherung herunterladen (oben oder unter <em>Backup → Läufe</em> – RIMPERIO entschlüsselt dort beim Herunterladen).</li>
          <li><button class="btn btn-secondary btn-sm" @click="$emit('open-web')">Oberfläche der Box öffnen</button>
            → <em>System → Sicherung → Wiederherstellen</em>.</li>
          <li>Datei wählen, <strong>Kennwort der Sicherung</strong> eingeben (oben anzeigen lassen), Einstellungen auswählen.</li>
          <li>Die Box verlangt dabei meist eine Bestätigung direkt am Gerät (Taste drücken oder Telefon) – das geht nur vor Ort.</li>
        </ol>
        <p class="rmm-muted">Eine Sicherung passt zu diesem Modell; auf eine andere Box lassen sich nur ausgewählte Einstellungen übertragen.</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { fmtAgo, fmtTime } from '../../utils/rmm'

const props = defineProps({ box: { type: Object, required: true } })
defineEmits(['open-web'])
const auth = useAuthStore()
const STATUS = { done: 'erledigt', error: 'fehlgeschlagen', running: 'läuft', waiting: 'wartet' }
const data = ref({ jobs: [], runs: [] })
const busy = ref('')
const error = ref('')
const notice = ref('')
const password = ref('')
const copied = ref(false)
let timer = null

function fmtBytes(v) {
  if (!v) return '–'
  const u = ['B', 'KB', 'MB', 'GB']; let n = Number(v); let i = 0
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`
}
function scheduleText(s = {}) {
  const t = s.type || 'daily'
  if (t === 'manual') return 'nur von Hand'
  if (t === 'hourly') return `alle ${s.every_hours || 6} h`
  if (t === 'weekly') return `wöchentlich ${s.time || ''}`
  return `täglich ${s.time || ''}`
}
async function load() {
  try {
    data.value = await auth.api(`/api/fritzbox/${props.box.id}/backups`)
    clearTimeout(timer)
    if (data.value.jobs.some(j => j.running)) timer = setTimeout(load, 4000)
  } catch (e) { error.value = e.message }
}
async function download() {
  busy.value = 'export'; error.value = ''; notice.value = ''
  try {
    const res = await fetch(`/api/fritzbox/${props.box.id}/export`, { method: 'POST', headers: { Authorization: `Bearer ${auth.token}` } })
    if (!res.ok) { let m = `HTTP ${res.status}`; try { m = (await res.json()).detail || m } catch { /* Text */ } throw new Error(m) }
    const name = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'FRITZ.Box.export'
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a'); a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
    notice.value = `${name} heruntergeladen. Zum Wiederherstellen braucht die Box das Kennwort der Sicherung.`
  } catch (e) { error.value = e.message } finally { busy.value = '' }
}
async function showPassword() {
  busy.value = 'pw'; error.value = ''
  try { password.value = (await auth.api(`/api/fritzbox/${props.box.id}/export-password`)).password } catch (e) { error.value = e.message } finally { busy.value = '' }
}
async function copy() {
  try { await navigator.clipboard.writeText(password.value); copied.value = true; setTimeout(() => { copied.value = false }, 2000) } catch { /* ohne Zwischenablage */ }
}
async function runJob(j) {
  busy.value = 'run'; error.value = ''
  try { await auth.api(`/api/backups/jobs/${j.id}/run`, { method: 'POST' }); notice.value = `Auftrag „${j.name}“ gestartet.`; await load() } catch (e) { error.value = e.message } finally { busy.value = '' }
}
onMounted(load)
</script>

<style scoped>
.fz-stack { display: flex; flex-direction: column; gap: .75rem; }
.fz-head { display: flex; flex-wrap: wrap; gap: .5rem; justify-content: space-between; align-items: center; }
.fz-list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: .4rem; }
.fz-list li { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.fz-steps { margin: 0; padding-left: 1.2rem; display: flex; flex-direction: column; gap: .4rem; }
.fz-pw { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.fz-confirm { color: var(--color-warning); font-weight: 600; }
</style>
