<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.06.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: gesicherte Apps eines Geraets ansehen, anstossen, zurueckspielen, loeschen.
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><h2 class="card-title">Apps</h2><button v-if="data?.active && data.ready && data.enrolled" class="btn btn-primary btn-sm" :disabled="busy" @click="run">Jetzt sichern</button></div>
    <div v-if="data" class="card-body text-sm space-y-3">
      <p v-if="data.problem" class="rmm-note is-warning">{{ data.problem }}</p>
      <p v-else-if="!data.active" class="rmm-note is-info">Sicherungen sind ausgeschaltet. Einschalten unter <router-link to="/mdm/setup">Einrichtung → Sicherungen</router-link> (nur im Family-Betrieb).</p>
      <p class="rmm-muted">{{ data.last.at ? `Letzter Lauf ${fmtAgo(data.last.at)}` : 'Noch nie gesichert' }}{{ data.backups ? ` · belegt ${kb(data.used)}` : '' }}. Das Gerät sichert einmal am Tag im WLAN am Ladekabel und schickt nur, was sich geändert hat.</p>
      <p v-if="data.last.error" class="is-bad">{{ data.last.error }}</p>
      <details v-if="data.last.failed?.length"><summary class="is-warn">{{ data.last.failed.length === 1 ? 'Eine App wurde' : `${data.last.failed.length} Apps wurden` }} nicht vollständig gesichert</summary><ul class="ab-failed"><li v-for="f in data.last.failed" :key="f.package">{{ f.name || f.package }}: {{ f.text }}</li></ul></details>
      <input v-if="data.apps > 8" v-model="q" class="input ab-search" type="search" placeholder="App suchen" aria-label="App suchen" />
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <div class="rmm-table-wrap"><table class="table">
      <thead><tr><th>App</th><th>Gesichert</th><th>Enthält</th><th></th></tr></thead>
      <tbody><tr v-for="b in shown" :key="b.id"><td><strong>{{ b.name }}</strong> {{ b.version }}<div class="rmm-muted rmm-code">{{ b.package }}</div></td>
        <td>{{ fmtTime(b.created_at) }}</td>
        <td>{{ parts(b) }}<div class="rmm-muted">{{ kb(b.size) }}</div><div v-if="b.note" class="is-warn">{{ b.note }}</div><div v-if="!b.complete" class="is-bad">Dateien fehlen auf dem Server</div></td>
        <td class="ab-right"><button class="btn btn-secondary btn-sm" :disabled="!b.complete" @click="open(b)">Wiederherstellen</button> <button class="btn btn-ghost btn-sm" @click="remove(b)">{{ sure === b.id ? 'Wirklich löschen?' : 'Löschen' }}</button></td></tr>
        <tr v-if="data && !shown.length"><td colspan="4" class="rmm-muted">{{ q ? 'Keine App passt.' : 'Noch keine Sicherung.' }}</td></tr></tbody></table></div>

    <div v-if="picked" class="modal-backdrop" @click.self="picked = null"><form class="modal max-w-lg" role="dialog" aria-modal="true" aria-label="App wiederherstellen" @submit.prevent="restore">
      <div class="card-header"><h2 class="card-title">{{ picked.name }} wiederherstellen</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="picked = null"><AppIcon name="close" :size="18" /></button></div>
      <div class="card-body space-y-3 text-sm overflow-y-auto">
        <p class="rmm-muted">Stand vom {{ fmtTime(picked.created_at) }}, Version {{ picked.version }}</p>
        <label v-if="targets.length > 1">Auf welches Gerät?<select v-model="form.device_id" class="select"><option v-for="t in targets" :key="t.device_id" :value="t.device_id">{{ t.name }}{{ t.device_id === id ? ' (dieses)' : '' }}</option></select></label>
        <p><label><input v-model="form.app" type="checkbox" /> die App installieren</label></p>
        <p v-if="picked.permissions"><label><input v-model="form.permissions" type="checkbox" /> ihre Rechte wieder setzen</label></p>
        <p v-if="picked.files"><label><input v-model="form.files" type="checkbox" /> {{ picked.files === 1 ? 'eine Datei' : `${picked.files} Dateien` }} zurücklegen ({{ kb(picked.files_size) }})</label><br /><span class="rmm-muted">Überschreibt gleichnamige Dateien am Gerät, andere bleiben liegen.</span></p>
        <p v-if="form.app"><label><input v-model="form.replace" type="checkbox" /> eine neuere Fassung vorher entfernen</label><br /><span class="rmm-muted">Android geht sonst nicht auf eine ältere Version zurück. <strong>Dabei gehen die Daten in der App verloren</strong> – Anmeldungen, Chats, Spielstände.</span></p>
        <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
        <div class="rmm-actions"><button class="btn btn-sm" :class="form.app && form.replace ? 'btn-danger' : 'btn-primary'" :disabled="busy || !(form.app || form.permissions || form.files)">Wiederherstellen</button><button type="button" class="btn btn-ghost btn-sm" @click="picked = null">Abbrechen</button></div>
      </div></form></div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { fmtAgo, fmtTime } from '../../utils/rmm'
import { kb } from '../../utils/mdm'
import { every } from '../../utils/poll'

const props = defineProps({ id: { type: Number, required: true } })
const auth = useAuthStore()
const base = `/api/mdm/devices/${props.id}/backups`
const data = ref(null)
const targets = ref([])
const picked = ref(null)
const sure = ref(null)
const q = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const problem = ref('')
const form = reactive({ device_id: props.id, app: true, permissions: true, files: false, replace: false })
let timer
const shown = computed(() => (data.value?.rows || []).filter(b => `${b.name} ${b.package}`.toLowerCase().includes(q.value.toLowerCase())))
const parts = b => ['App', b.permissions && (b.permissions === 1 ? 'ein Recht' : `${b.permissions} Rechte`), b.files && (b.files === 1 ? 'eine Datei' : `${b.files} Dateien`)].filter(Boolean).join(', ')
async function load() {
  try { data.value = await auth.api(base); error.value = '' } catch (e) { error.value = e.message }
}
async function run() {
  busy.value = true; notice.value = ''
  try { await auth.api(`${base}/run`, { method: 'POST' }); notice.value = 'Das Gerät sichert jetzt. Hochgeladen wird nur im WLAN; der Stand steht danach hier.' } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function open(b) {
  Object.assign(form, { device_id: props.id, app: true, permissions: b.permissions > 0, files: false, replace: false })
  problem.value = ''; picked.value = b
  try { targets.value = (await auth.api('/api/mdm/backups')).devices.filter(d => d.active && d.ready && d.enrolled) } catch { targets.value = [] }
  if (targets.value.length && !targets.value.some(t => t.device_id === props.id)) form.device_id = targets.value[0].device_id
}
async function restore() {
  busy.value = true; problem.value = ''; notice.value = ''
  try { await auth.api(`/api/mdm/backups/${picked.value.id}/restore`, { method: 'POST', body: { ...form } }); notice.value = `„${picked.value.name}“ wird wiederhergestellt. Das Ergebnis steht unter Verlauf.`; picked.value = null } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove(b) {
  if (sure.value !== b.id) { sure.value = b.id; return }
  sure.value = null
  try { await auth.api(`/api/mdm/backups/${b.id}`, { method: 'DELETE' }); await load() } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = every(load, 15000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.ab-search { width: 18rem; max-width: 100%; }
.ab-right { text-align: right; white-space: nowrap; }
.ab-failed { padding-left: 1.2rem; list-style: disc; margin-top: .3rem; }
</style>
