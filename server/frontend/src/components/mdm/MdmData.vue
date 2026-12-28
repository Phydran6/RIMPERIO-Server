<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.20.22.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: Kontakte, Kalender, Anrufliste, SMS, Hintergrundbild und Einstellungen eines Handys zurueckholen oder vom Server loeschen.
     ============================================================================== -->
<template>
  <section v-if="data" class="card">
    <div class="card-header"><h2 class="card-title">Kontakte, Kalender und mehr</h2></div>
    <div class="card-body text-sm space-y-3">
      <p v-if="consent" class="rmm-note is-warning">Am Handy noch nicht erlaubt: {{ consent }}. Dort in „RIMPERIO Verwaltung“ unter „Sicherung“ auf „Ansehen und entscheiden“ tippen.</p>
      <p v-if="data.active && !data.on" class="rmm-note is-info">Davon ist noch nichts eingeschaltet. Das geht unter <router-link to="/mdm/setup">Einrichtung → Sicherungen</router-link>.</p>
      <p class="rmm-muted">Der Inhalt liegt verschlüsselt auf dem Server und ist auch hier nicht zu lesen, nur wie viel es ist. Beim Zurückholen kommt dazu, was am Handy fehlt; was da ist, bleibt.</p>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    </div>
    <div class="rmm-table-wrap"><table class="table">
      <thead><tr><th>Was</th><th>Stand</th><th></th></tr></thead>
      <tbody><tr v-for="k in data.kinds" :key="k.key">
        <td><strong>{{ k.label }}</strong> <span class="badge" :class="STATE[k.state][0]">{{ STATE[k.state][1] }}</span><div v-if="k.error && k.state !== 'grant'" :class="k.state === 'error' ? 'is-bad' : 'rmm-muted'">{{ k.error }}</div></td>
        <td><template v-if="k.versions.length">
          <select v-if="k.versions.length > 1" v-model="picked[k.key]" class="select md-pick" :aria-label="`${k.label}: welcher Stand?`"><option v-for="v in k.versions" :key="v.id" :value="v.id">{{ v.text }}, {{ fmtTime(v.created_at) }}</option></select>
          <template v-else>{{ k.versions[0].text }}, {{ fmtTime(k.versions[0].created_at) }}</template>
          <div class="rmm-muted">{{ [chosen(k).seen_at !== chosen(k).created_at && `unverändert bis ${fmtTime(chosen(k).seen_at)}`, chosen(k).note].filter(Boolean).join(' · ') }}</div></template><span v-else class="rmm-muted">–</span></td>
        <td class="md-right"><template v-if="k.versions.length"><button class="btn btn-secondary btn-sm" :disabled="busy" @click="restore(k)">Zurückholen</button> <button class="btn btn-ghost btn-sm" :disabled="busy" @click="remove(k)">{{ sure === chosen(k).id ? 'Wirklich löschen?' : 'Löschen' }}</button></template></td></tr></tbody></table></div>
  </section>
  <p v-else-if="error" class="rmm-note is-error">{{ error }}</p>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtTime } from '../../utils/rmm'
import { every } from '../../utils/poll'

const props = defineProps({ id: { type: Number, required: true } })
const STATE = { ok: ['badge-success', 'gesichert'], grant: ['badge-warning', 'am Handy erlauben'], error: ['badge-danger', 'Fehler'], off: ['badge-neutral', 'am Handy aus'],
  waiting: ['badge-neutral', 'kommt noch'], empty: ['badge-neutral', 'leer'], disabled: ['badge-neutral', 'aus'] }
const auth = useAuthStore()
const data = ref(null)
const picked = reactive({})
const sure = ref(null)
const busy = ref(false)
const error = ref('')
const notice = ref('')
let timer
const consent = computed(() => data.value.kinds.filter(k => k.state === 'grant').map(k => k.label).join(', '))
const chosen = k => k.versions.find(v => v.id === picked[k.key]) || k.versions[0]
async function load() {
  try {
    data.value = await auth.api(`/api/mdm/devices/${props.id}/data`)
    for (const k of data.value.kinds) if (k.versions.length) picked[k.key] = chosen(k).id
    error.value = ''
  } catch (e) { error.value = e.message }
}
async function act(work) {
  busy.value = true; error.value = ''; notice.value = ''; sure.value = null
  let failed = ''
  try { notice.value = (await work()).text || 'Vom Server gelöscht.' } catch (e) { failed = e.message } finally { busy.value = false }
  await load()
  if (failed) error.value = failed
}
const restore = k => act(() => auth.api(`/api/mdm/data/${chosen(k).id}/restore`, { method: 'POST', body: {} }))
function remove(k) {
  if (sure.value !== chosen(k).id) { sure.value = chosen(k).id; return }
  act(() => auth.api(`/api/mdm/data/${chosen(k).id}`, { method: 'DELETE' }))
}
onMounted(() => { load(); timer = every(load, 15000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.md-pick { min-width: 13rem; max-width: 22rem; }
.md-right { text-align: right; white-space: nowrap; }
</style>
