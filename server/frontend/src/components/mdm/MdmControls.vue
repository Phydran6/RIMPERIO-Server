<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.19.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: Einstellungen eines Android-Handys sehen, aendern,
                   festhalten und auf andere Handys uebertragen.
     ============================================================================== -->
<template>
  <div>
    <p v-if="problem || error" class="rmm-note is-error" role="alert">{{ problem || error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <p v-if="!data && !error" class="rmm-muted">Wird geladen …</p>
    <p v-else-if="data && !data.supported" class="rmm-note is-info">{{ data.reason }}</p>
    <template v-else-if="data">
      <section class="card mc-gap">
        <div class="card-header"><h2 class="card-title">{{ level.title }}</h2>
          <div class="rmm-actions">
            <span v-if="data.waiting" class="badge badge-warning">{{ data.waiting === 1 ? 'eine Änderung' : `${data.waiting} Änderungen` }} unterwegs</span>
            <span v-if="held" class="badge badge-primary">{{ held }} festgehalten</span>
            <span class="rmm-muted" aria-live="polite">{{ age }}</span>
          </div></div>
        <div class="card-body text-sm space-y-3">
          <p>{{ level.text }}</p>
          <p v-if="missing.length" class="rmm-muted">Am Handy noch nicht erlaubt: {{ missing.map(g => g.title).join(', ') }}.</p>
          <div v-if="data.access.level !== 'owner' || missing.length" class="rmm-actions">
            <button class="btn btn-sm" :class="data.access.level === 'basic' ? 'btn-primary' : 'btn-secondary'" :aria-expanded="help" @click="help = !help">{{ help ? 'Anleitung schließen' : level.more }}</button></div>
          <MdmUnlockHelp v-if="help" :access="data.access" />
        </div>
      </section>

      <div class="rmm-actions mc-gap">
        <input v-model="q" class="input mc-search" type="search" placeholder="Einstellung suchen" aria-label="Einstellung suchen" />
        <template v-if="auth.isAdmin">
          <button class="btn btn-secondary btn-sm" :disabled="!wanted.length" @click="startCopy">Auf andere Handys übertragen</button>
          <button class="btn btn-ghost btn-sm" :disabled="!wanted.length" title="Am Handy bleibt alles, wie es ist. Die Person kann danach alles wieder selbst ändern." @click="clearAll">{{ sure ? 'Wirklich alle aufheben?' : 'Alle Vorgaben aufheben' }}</button>
        </template>
        <button class="btn btn-ghost btn-sm" :aria-expanded="raw" @click="raw = !raw">Weitere Werte</button>
      </div>

      <section v-if="copying" class="card mc-gap">
        <div class="card-header"><h2 class="card-title">Auf andere Handys übertragen</h2></div>
        <div class="card-body text-sm space-y-3">
          <template v-if="!copied">
            <p>{{ wanted.length === 1 ? 'Eine Vorgabe' : `${wanted.length} Vorgaben` }} von „{{ name }}“ {{ wanted.length === 1 ? 'gilt' : 'gelten' }} danach auch hier:</p>
            <p v-if="!others.length" class="rmm-muted">Es gibt noch kein zweites Android-Handy, das das kann.</p>
            <label v-for="d in others" :key="d.id" class="mc-line"><input v-model="chosen" type="checkbox" :value="d.id" /> {{ d.display_name }}<span v-if="d.user_name" class="rmm-muted">{{ d.user_name }}</span></label>
          </template>
          <ul v-else class="mc-list"><li v-for="r in copied" :key="r.device_id"><span class="badge" :class="r.error ? 'badge-danger' : 'badge-success'">{{ r.name }}</span>
            {{ r.error || (r.copied === 1 ? 'eine Vorgabe übernommen' : `${r.copied} Vorgaben übernommen`) }}<span v-if="r.left?.length" class="rmm-muted"> · geht dort nicht: {{ r.left.join(', ') }}</span></li></ul>
          <div class="rmm-actions"><button v-if="!copied" class="btn btn-primary btn-sm" :disabled="busy || !chosen.length" @click="copy">Übertragen</button>
            <button class="btn btn-ghost btn-sm" @click="copying = false">{{ copied ? 'Schließen' : 'Abbrechen' }}</button></div>
        </div>
      </section>

      <MdmRawValues v-if="raw" :base="base" class="mc-gap" @changed="taken" />

      <p v-if="!groups.length" class="rmm-muted">Nichts gefunden.</p>
      <section v-for="g in groups" :key="g.key" class="card mc-gap">
        <div class="card-header"><h2 class="card-title">{{ g.title }}</h2><span v-if="g.key === 'bans'" class="rmm-muted">Gelten sofort und so lange, bis sie hier wieder erlaubt werden.</span></div>
        <ul class="mc-list"><MdmControl v-for="i in g.items" :key="i.key" :item="i" :admin="auth.isAdmin" :sending="sending[i.key]" @set="(value, hold) => set(i, value, hold)" @clear="put({ clear: [i.key] })" /></ul>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { every } from '../../utils/poll'
import { fmtAgo } from '../../utils/rmm'
import { serverDate } from '../../utils/time'
import MdmControl from './MdmControl.vue'
import MdmRawValues from './MdmRawValues.vue'
import MdmUnlockHelp from './MdmUnlockHelp.vue'

const LEVEL = {
  owner: { title: 'Vollständig verwaltet', text: 'Alle Einstellungen, Verbote und Regeln lassen sich hier steuern.', more: 'So geht noch mehr' },
  secure: { title: 'Alle Einstellungen freigeschaltet', text: 'Verbote, WLAN und Bluetooth brauchen zusätzlich die volle Verwaltung.', more: 'So geht noch mehr' },
  basic: { title: 'Erst die einfachen Einstellungen', text: 'Nachtlicht, Internet-Filter, Energiesparen und vieles mehr gibt Android erst nach einer einmaligen Freischaltung am Handy frei.', more: 'So schalte ich alles frei' },
}
// So viele Abrufe lang darf das Handy brauchen, bis es als „antwortet nicht“ gilt.
const PATIENCE = 15

const props = defineProps({ id: { type: Number, required: true }, name: { type: String, default: '' } })
const auth = useAuthStore()
const base = `/api/mdm/devices/${props.id}/controls`
const data = ref(null)
const q = ref('')
const help = ref(false)
const raw = ref(false)
const asking = ref(false)
const sending = reactive({})
const sure = ref(false)
const copying = ref(false)
const others = ref([])
const chosen = ref([])
const copied = ref(null)
const busy = ref(false)
const error = ref('')               // beim Laden
const problem = ref('')             // beim letzten Handgriff; bleibt stehen, bis der nächste kommt
const notice = ref('')
let ticks = 0, loading = false, stop = null

const items = computed(() => (data.value?.groups || []).flatMap(g => g.items))
const wanted = computed(() => items.value.filter(i => i.wanted))
const held = computed(() => wanted.value.filter(i => i.wanted.hold && !i.key.startsWith('ban:')).length)
const level = computed(() => LEVEL[data.value.access.level])
const missing = computed(() => data.value.access.grants.filter(g => !g.given))
const age = computed(() => {
  if (asking.value) return 'Das Handy wird gefragt …'
  const seen = data.value.seen_at
  const old = !seen || Date.now() - serverDate(seen).getTime() > 20 * 60000
  return `${old ? 'Gerade nicht erreichbar. ' : ''}Stand: ${fmtAgo(seen)}`
})
const groups = computed(() => {
  const find = q.value.trim().toLowerCase()
  return data.value.groups.map(g => ({ ...g, items: g.items.filter(i => `${i.title} ${i.hint} ${g.title}`.toLowerCase().includes(find)) })).filter(g => g.items.length)
})

async function load(ask = false) {
  if (loading) return
  loading = true
  try {
    const got = await auth.api(ask ? `${base}?ask=true` : base)
    if (got.asked) { asking.value = true; ticks = 0 } else if (got.seen_at !== data.value?.seen_at) asking.value = false
    data.value = got; error.value = ''
  } catch (e) { error.value = e.message } finally { loading = false }
}
// Solange etwas unterwegs ist, alle zwei Sekunden, danach einmal in der Minute.
function tick() {
  ticks++
  const moving = asking.value || data.value?.waiting > 0
  if (ticks > PATIENCE) asking.value = false
  if ((moving && ticks < 90) || ticks % 30 === 0) return load(ticks % 30 === 0)
}
function taken(got) { data.value = got; ticks = 0; error.value = '' }
async function act(work) {
  notice.value = ''; problem.value = ''
  try { await work(); return true } catch (e) { problem.value = e.message; return false }
}
const put = body => act(async () => taken(await auth.api(base, { method: 'PUT', body })))
async function set(item, value, hold) {
  sending[item.key] = value
  await put({ set: { [item.key]: { value, hold: hold ?? !!item.wanted?.hold } } })
  delete sending[item.key]
}
async function clearAll() {
  if (!sure.value) { sure.value = true; return }
  sure.value = false
  if (await put({ clear: wanted.value.map(i => i.key) })) notice.value = 'Alle Vorgaben sind aufgehoben. Am Handy bleibt alles, wie es ist.'
}
const startCopy = () => act(async () => {
  chosen.value = []; copied.value = null
  others.value = (await auth.api('/api/mdm/devices?status=enrolled')).filter(d => d.id !== props.id && d.platform === 'android' && ['app', 'owner'].includes(d.channel))
  copying.value = true
})
async function copy() {
  busy.value = true
  await act(async () => { copied.value = await auth.api(`${base}/copy`, { method: 'POST', body: { device_ids: chosen.value } }) })
  busy.value = false
}
watch(q, () => { sure.value = false })
onMounted(() => { load(true); stop = every(tick, 2000) })
onBeforeUnmount(() => stop?.())
</script>

<style scoped>
.mc-gap { margin-bottom: 1rem; }
.mc-search { width: 18rem; max-width: 100%; }
.mc-list { list-style: none; margin: 0; padding: 0; }
.mc-line { display: flex; gap: .5rem; align-items: center; }
</style>
