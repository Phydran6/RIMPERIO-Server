<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.06.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: alles Gesicherte eines Handys auf ein anderes holen (neues Handy, altes kaputt oder zurueckgesetzt).
     ============================================================================== -->
<template>
  <section v-if="devices" class="card">
    <div class="card-header"><h2 class="card-title">Auf ein anderes Handy übertragen</h2></div>
    <div class="card-body text-sm space-y-3">
      <p class="rmm-muted">Für ein neues Handy, oder wenn das alte kaputt oder zurückgesetzt ist. Das neue Handy zuerst ganz normal mit RIMPERIO verbinden.</p>
      <p v-if="!sources.length" class="rmm-muted">Noch ist von keinem Handy etwas gesichert.</p>
      <div v-else class="rmm-form">
        <label>Von<select v-model="from" class="select" :disabled="busy"><option v-for="d in sources" :key="d.device_id" :value="d.device_id">{{ name(d) }}</option></select></label>
        <label>Auf<select v-model="to" class="select" :disabled="busy"><option :value="null" disabled>Bitte wählen</option><option v-for="d in targets" :key="d.device_id" :value="d.device_id">{{ name(d) }}</option></select></label></div>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-for="line in said" :key="line" class="rmm-note is-ok">{{ line }}</p>
      <template v-if="offer">
        <p v-if="offer.reason" class="rmm-note is-warning">{{ offer.reason }}</p>
        <template v-else-if="offer.running">
          <p class="rmm-note is-info">{{ offer.running.result.text ? `Vom Handy „${offer.running.payload.name}“. Stand: ${offer.running.result.text}` : `Der Stand von „${offer.running.payload.name}“ steht bereit. Am Handy erscheint ein Hinweis: antippen und auf „Jetzt zurückholen“ gehen.` }}</p>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="cancel">{{ sure ? 'Wirklich nicht weiter übertragen?' : 'Abbrechen' }}</button></template>
        <form v-else class="space-y-3" @submit.prevent="start">
          <p v-if="offer.apps.count"><label><input v-model="form.apps" type="checkbox" /> {{ offer.apps.count === 1 ? 'eine App' : `${offer.apps.count} Apps` }} ({{ kb(offer.apps.size) }})</label><template v-if="offer.manual"><br /><span class="rmm-muted">Android fragt am neuen Handy bei jeder App einmal nach.</span></template></p>
          <p v-for="k in offer.data" :key="k.kind"><label><input v-model="form.data" type="checkbox" :value="k.kind" :disabled="!k.possible" /> {{ k.label }} ({{ k.text }}, {{ fmtAgo(k.seen_at) }})</label>
            <template v-if="!k.possible"><br /><span class="rmm-muted">Nur auf ein Handy derselben Person. Beim Zielgerät unter Übersicht → Zuordnung dieselbe Person eintragen, dann klappt es.</span></template></p>
          <p v-if="offer.files.count"><label><input v-model="form.files" type="checkbox" /> {{ offer.files.count === 1 ? 'eine Datei' : `${offer.files.count.toLocaleString('de')} Bilder und Dateien` }} ({{ kb(offer.files.size) }})</label><br /><span class="rmm-muted">Was schon da ist, wird übersprungen.</span></p>
          <button class="btn btn-primary btn-sm" :disabled="busy || !(form.apps || form.files || form.data.length)">{{ from === to ? 'Zurückholen' : 'Übertragen' }}</button></form>
      </template>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'
import { kb } from '../../utils/mdm'
import { every } from '../../utils/poll'

const props = defineProps({ id: { type: Number, required: true } })
const auth = useAuthStore()
const devices = ref(null)
const from = ref(null)
const to = ref(null)
const offer = ref(null)
const form = reactive({ apps: false, files: false, data: [] })
const said = ref([])
const busy = ref(false)
const sure = ref(false)
const error = ref('')
let timer, round = 0

const full = d => d.backups > 0 || d.media.present > 0 || d.data.some(k => k.text)
const sources = computed(() => devices.value.filter(full))
const targets = computed(() => devices.value.filter(d => d.enrolled && d.supported))
const name = d => `${d.name}${d.user_name && !d.name.includes(d.user_name) ? ` (${d.user_name})` : ''}${d.device_id === props.id ? ' – dieses' : d.enrolled ? '' : ' – nicht mehr verbunden'}`
/** quiet: nur der Fortschritt, die Auswahl bleibt stehen. */
async function ask(quiet = false) {
  if (!from.value || !to.value) { offer.value = null; return }
  const mine = ++round
  try {
    const got = await auth.api(`/api/mdm/devices/${from.value}/transfer?to=${to.value}`)
    if (mine !== round) return
    offer.value = got; error.value = ''
    if (!quiet) Object.assign(form, { apps: got.apps.count > 0, files: got.files.count > 0, data: got.data.filter(k => k.possible).map(k => k.kind) })
  } catch (e) { if (mine === round) { offer.value = null; error.value = e.message } }
}
async function act(work) {
  busy.value = true; error.value = ''; said.value = []; sure.value = false
  let failed = ''
  try { await work() } catch (e) { failed = e.message } finally { busy.value = false }
  await ask()
  if (failed) error.value = failed
}
const start = () => act(async () => { said.value = (await auth.api(`/api/mdm/devices/${from.value}/transfer`, { method: 'POST', body: { device_id: to.value, ...form } })).text })
function cancel() {
  if (!sure.value) { sure.value = true; return }
  act(() => auth.api(`/api/mdm/commands/${offer.value.running.id}`, { method: 'DELETE' }))
}
watch([from, to], () => { said.value = []; sure.value = false; ask() })
onMounted(async () => {
  timer = every(() => { if (offer.value?.running) ask(true) }, 5000)
  try {
    devices.value = (await auth.api('/api/mdm/backups')).devices
    const mine = devices.value.find(d => d.device_id === props.id), others = list => list.filter(d => d.device_id !== props.id)
    // Von diesem Handy ist etwas da: dann woandershin. Sonst ist es wohl das neue.
    if (mine && full(mine)) { from.value = props.id; to.value = others(targets.value).length === 1 ? others(targets.value)[0].device_id : null }
    else { to.value = targets.value.some(d => d.device_id === props.id) ? props.id : null; from.value = others(sources.value)[0]?.device_id ?? null }
  } catch (e) { error.value = e.message }
})
onBeforeUnmount(() => { round++; timer?.() })
</script>
