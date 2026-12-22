<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.22.23.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - FRITZ!Box: alle Funktionen, die die Box ueber TR-064
                   anbietet - nach Themen, mit verstaendlichen Titeln und Feldern
                   (Texte vom Server, app/fritzlabels.py), jetziger Stand vorausgefuellt
     ============================================================================== -->
<template>
  <div class="fz-stack">
    <p class="rmm-note">Alles, was sich an der Box ansehen und einstellen lässt, nach Themen sortiert. <strong>Ansehen</strong> ändert
      nichts. <strong>Ändern</strong> fragt vorher nach und steht im Systemtagebuch. Etwas fehlt?
      <button class="btn btn-secondary btn-sm" @click="$emit('open-web')">Oberfläche der Box öffnen</button></p>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div class="fz-cols">
      <section class="card fz-nav">
        <div class="card-header fz-head">
          <input v-model="q" class="input" placeholder="Suchen, z. B. WLAN-Schlüssel" aria-label="Funktion suchen" />
          <button class="btn btn-ghost btn-sm" :disabled="loading" title="Funktionen neu von der Box holen" aria-label="Funktionen neu von der Box holen" @click="load(true)"><AppIcon name="refresh" :size="15" /></button>
        </div>
        <div class="card-body fz-tree">
          <div class="fz-seg" role="group" aria-label="Welche Funktionen zeigen">
            <button v-for="m in MODES" :key="m.key" :class="{ 'is-active': mode === m.key }" :aria-pressed="mode === m.key" @click="mode = m.key">{{ m.label }}</button>
          </div>
          <p v-if="loading && !services.length" class="rmm-muted">Frage die Box, was sie kann …</p>
          <p v-else-if="services.length && !groups.length" class="rmm-muted">Nichts gefunden.</p>
          <div v-for="g in groups" :key="g.key" class="fz-group">
            <h3 class="fz-group-title">{{ g.title }}</h3>
            <details v-for="s in g.services" :key="s.service" :open="!!q.trim()">
              <summary>
                <strong>{{ s.title }}</strong>
                <span class="fz-sub">{{ s.desc }}</span>
              </summary>
              <p v-if="s.error" class="rmm-muted">{{ s.error }}</p>
              <template v-for="part in s.parts" :key="part.label">
                <p class="fz-part">{{ part.label }}</p>
                <button v-for="a in part.actions" :key="a.name" class="fz-act"
                        :class="{ 'is-active': sel && sel.service === s.service && sel.action.name === a.name }" @click="pick(s, a)">
                  <span class="fz-dot" :class="a.readonly ? 'is-read' : 'is-write'" />
                  <span>{{ a.title }}<span v-if="a.hint" class="fz-sub">{{ a.hint }}</span></span>
                </button>
              </template>
            </details>
          </div>
        </div>
      </section>

      <section ref="main" class="card fz-main">
        <div v-if="!sel" class="card-body rmm-muted">Thema aufklappen und eine Funktion wählen.</div>
        <template v-else>
          <div class="card-header">
            <div>
              <p class="fz-sub">{{ sel.title }}</p>
              <h2 class="card-title">{{ sel.action.title }}
                <span class="badge" :class="sel.action.readonly ? 'badge-neutral' : 'badge-warning'">{{ sel.action.readonly ? 'nur ansehen' : 'ändert etwas' }}</span></h2>
            </div>
          </div>
          <div class="card-body text-sm">
            <p v-if="sel.action.hint" class="fz-hint">{{ sel.action.hint }}</p>
            <p v-if="sel.action.warn" class="rmm-note is-error"><strong>Achtung:</strong> {{ sel.action.warn }}</p>
            <p v-if="filling" class="rmm-muted">Lese den jetzigen Stand von der Box …</p>
            <p v-else-if="fillError" class="rmm-note is-error">Der jetzige Stand ließ sich nicht lesen – bitte alle Felder selbst ausfüllen. ({{ fillError }})</p>
            <p v-else-if="filled" class="rmm-muted">Die Felder zeigen den jetzigen Stand der Box.</p>

            <div v-if="sel.action.in.length" class="fz-form">
              <div v-for="arg in sel.action.in" :key="arg.name" class="fz-field">
                <label :for="'fz-' + arg.name">{{ arg.label }}<span v-if="arg.unit" class="rmm-muted"> ({{ arg.unit }})</span></label>
                <select v-if="arg.options" :id="'fz-' + arg.name" v-model="args[arg.name]" class="select" :disabled="filling">
                  <option v-if="missing(arg)" value="" disabled>Bitte wählen</option>
                  <option v-for="o in optionsOf(arg)" :key="o.value" :value="o.value">{{ o.label }}</option>
                </select>
                <div v-else class="fz-inline">
                  <input :id="'fz-' + arg.name" v-model="args[arg.name]" class="input" :disabled="filling"
                         :type="arg.secret && !shown[arg.name] ? 'password' : 'text'" :inputmode="/^(ui|i)\d$/.test(arg.type) ? 'numeric' : undefined"
                         autocomplete="new-password" />
                  <button v-if="arg.secret" type="button" class="btn btn-ghost btn-sm" @click="shown[arg.name] = !shown[arg.name]">{{ shown[arg.name] ? 'Verbergen' : 'Anzeigen' }}</button>
                </div>
                <span v-if="arg.hint" class="fz-sub">{{ arg.hint }}</span>
              </div>
            </div>
            <div class="rmm-actions" style="margin-top:.75rem">
              <button v-if="sel.action.prefill && sel.action.prefill.needs.length" class="btn btn-secondary btn-sm" :disabled="filling || busy || !canFill" @click="prefill">Jetzigen Stand laden</button>
              <button class="btn btn-sm" :class="sel.action.readonly ? 'btn-primary' : 'btn-danger'" :disabled="busy || filling || incomplete" @click="run">
                {{ busy ? 'Läuft …' : (sel.action.readonly ? (result ? 'Neu lesen' : 'Ansehen') : 'Ausführen') }}</button>
            </div>
            <p v-if="runError" class="rmm-note is-error">{{ runError }}</p>
            <div v-if="result" class="fz-result">
              <p v-if="!sel.action.readonly" class="rmm-note is-ok">Erledigt.</p>
              <dl v-if="result.length" class="fz-kv">
                <template v-for="r in result" :key="r.name">
                  <dt :title="r.name">{{ r.label }}</dt>
                  <dd><pre v-if="r.text.length > 80 || r.text.includes('\n')" class="rmm-pre">{{ r.text }}</pre><span v-else>{{ r.text }}</span></dd>
                </template>
              </dl>
              <p v-else-if="sel.action.readonly" class="rmm-muted">Die Box hat dazu nichts gemeldet.</p>
            </div>
            <details class="fz-tech">
              <summary>Technische Angaben</summary>
              <p class="rmm-code">{{ sel.service }}#{{ sel.action.name }}</p>
              <p v-for="arg in sel.action.in" :key="arg.name"><span class="rmm-code">{{ arg.name }}</span> ({{ arg.type }}) – {{ arg.label }}</p>
            </details>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const props = defineProps({ box: { type: Object, required: true } })
defineEmits(['open-web'])
const MODES = [{ key: 'all', label: 'Alle' }, { key: 'read', label: 'Ansehen' }, { key: 'write', label: 'Ändern' }]
const auth = useAuthStore()
const services = ref([])
const q = ref('')
const mode = ref('all')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const main = ref(null)
const sel = ref(null)
const args = ref({})
const shown = ref({})
const result = ref(null)
const runError = ref('')
const filling = ref(false)
const filled = ref(false)
const fillError = ref('')

// Gesucht wird in Titel, Erklärung, Feldnamen und im technischen Namen; jedes Wort muss vorkommen.
const groups = computed(() => {
  const words = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const out = []
  for (const s of services.value) {
    const base = `${s.group_title} ${s.title} ${s.desc} ${s.name}`
    const actions = s.actions.filter(a => (mode.value === 'all' || a.readonly === (mode.value === 'read'))
      && matches(`${base} ${a.title} ${a.hint} ${a.name} ${a.in.map(x => x.label).join(' ')}`, words))
    if (!actions.length && (words.length || !s.error)) continue
    const parts = [{ label: 'Ansehen', actions: actions.filter(a => a.readonly) }, { label: 'Ändern', actions: actions.filter(a => !a.readonly) }]
      .filter(p => p.actions.length)
    let g = out.find(x => x.key === s.group)
    if (!g) out.push(g = { key: s.group, title: s.group_title, services: [] })
    g.services.push({ ...s, parts })
  }
  return out
})
function matches(text, words) {
  const t = text.toLowerCase()
  return words.every(w => t.includes(w))
}

const missing = arg => !!arg.options && args.value[arg.name] === '' && !arg.options.some(o => o.value === '')
const incomplete = computed(() => !!sel.value && sel.value.action.in.some(missing))
const canFill = computed(() => !!sel.value?.action.prefill?.needs.every(n => String(args.value[n] ?? '').trim() !== ''))
// Meldet die Box einen Wert, den sie selbst nicht als erlaubt nennt, bleibt er wählbar.
function optionsOf(arg) {
  const v = args.value[arg.name]
  return v === '' || arg.options.some(o => o.value === v) ? arg.options : [...arg.options, { value: v, label: v }]
}

const post = (service, action, values, confirm) => auth.api(`/api/fritzbox/${props.box.id}/tr064`, { method: 'POST',
  body: { service, action, args: values, confirm } })

async function load(fresh = false) {
  loading.value = true; error.value = ''
  try { services.value = await auth.api(`/api/fritzbox/${props.box.id}/tr064${fresh ? '?fresh=true' : ''}`) } catch (e) { error.value = e.message } finally { loading.value = false }
}
function pick(s, a) {
  if (busy.value) return
  sel.value = { service: s.service, title: s.title, action: a }
  args.value = Object.fromEntries(a.in.map(x => [x.name, x.default || '']))
  shown.value = {}; result.value = null; runError.value = ''; filled.value = false; fillError.value = ''; filling.value = false
  if (a.readonly && !a.in.length) run()
  else if (a.prefill && !a.prefill.needs.length) prefill()
  // Schmaler Bildschirm: das Formular steht unter der Liste.
  if (window.matchMedia('(max-width: 860px)').matches) nextTick(() => main.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}
async function prefill() {
  const s = sel.value
  const p = s.action.prefill
  filling.value = true; filled.value = false; fillError.value = ''
  try {
    const r = await post(s.service, p.action, Object.fromEntries(p.needs.map(n => [n, args.value[n]])), false)
    if (sel.value !== s) return
    const got = Object.fromEntries(Object.entries(r.result).map(([k, v]) => [k.toLowerCase(), v]))
    for (const n of p.fields) {
      const arg = s.action.in.find(x => x.name === n)
      let v = got[n.toLowerCase()]
      if (v == null || /^\*+$/.test(v)) continue   // verdecktes Kennwort nicht zurückschreiben
      if (arg.type === 'boolean') v = /^(1|true)$/i.test(v) ? '1' : '0'
      args.value[n] = v
    }
    filled.value = true
  } catch (e) { if (sel.value === s) fillError.value = e.message } finally { if (sel.value === s) filling.value = false }
}
async function run() {
  const s = sel.value
  if (!s.action.readonly && !window.confirm(`${s.action.title}\n\n${s.action.warn || 'Das ändert etwas an der Box.'}\n\nAuf „${props.box.name}“ ausführen?`)) return
  busy.value = true; runError.value = ''; result.value = null
  try {
    result.value = (await post(s.service, s.action.name, args.value, !s.action.readonly)).rows
  } catch (e) { runError.value = e.message } finally { busy.value = false }
}
onMounted(() => load())
</script>

<style scoped>
.fz-stack { display: flex; flex-direction: column; gap: .75rem; }
.fz-head { display: flex; gap: .5rem; align-items: center; }
.fz-cols { display: grid; grid-template-columns: minmax(18rem, 26rem) minmax(0, 1fr); gap: .75rem; align-items: start; }
@media (max-width: 860px) { .fz-cols { grid-template-columns: minmax(0, 1fr); } }
.fz-tree { max-height: 70vh; overflow: auto; font-size: .875rem; display: flex; flex-direction: column; gap: .5rem; }
.fz-seg { display: flex; border: 1px solid var(--color-border); border-radius: var(--radius); overflow: hidden; flex: none; }
.fz-seg button { flex: 1; padding: .35rem .5rem; background: none; border: 0; color: inherit; cursor: pointer; font-size: .8rem; }
.fz-seg button.is-active { background: var(--primary-soft); color: var(--color-primary); font-weight: 600; }
.fz-group-title { font-size: .8rem; font-weight: 600; color: var(--color-primary); margin: .5rem 0 .25rem; }
.fz-group details { border-top: 1px solid var(--color-border); }
.fz-group summary { cursor: pointer; padding: .5rem 0; }
.fz-sub { display: block; font-size: .78rem; font-weight: 400; color: var(--color-text-muted); }
.fz-part { font-size: .75rem; font-weight: 600; color: var(--color-text-muted); margin: .35rem 0 .15rem; }
.fz-act { display: flex; align-items: baseline; gap: .5rem; width: 100%; text-align: left; background: none; border: 0; padding: .4rem;
  border-radius: var(--radius-sm); cursor: pointer; color: inherit; font-size: .85rem; }
.fz-act:hover, .fz-act.is-active { background: var(--color-surface); }
.fz-act.is-active { color: var(--color-primary); }
.fz-dot { width: .45rem; height: .45rem; border-radius: 50%; flex: none; }
.fz-dot.is-read { background: var(--color-text-muted); }
.fz-dot.is-write { background: var(--color-warning); }
.fz-hint { margin: 0 0 .75rem; }
.fz-form { display: flex; flex-direction: column; gap: .9rem; margin-top: .75rem; max-width: 32rem; }
.fz-field { display: flex; flex-direction: column; gap: .25rem; }
.fz-field label { font-weight: 600; }
.fz-inline { display: flex; gap: .5rem; }
.fz-result { margin-top: 1rem; }
.fz-kv { display: grid; grid-template-columns: minmax(9rem, 16rem) minmax(0, 1fr); gap: .4rem 1rem; margin: 0; }
.fz-kv dt { color: var(--color-text-muted); }
.fz-kv dd { margin: 0; overflow-wrap: anywhere; }
@media (max-width: 520px) { .fz-kv { grid-template-columns: minmax(0, 1fr); gap: .1rem; } .fz-kv dd { margin-bottom: .5rem; } }
.fz-tech { margin-top: 1.25rem; font-size: .78rem; color: var(--color-text-muted); }
.fz-tech summary { cursor: pointer; }
.fz-tech p { margin: .3rem 0; overflow-wrap: anywhere; }
</style>
