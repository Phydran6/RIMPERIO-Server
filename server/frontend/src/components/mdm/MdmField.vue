<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.15.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: EIN Eingabefeld aus dem Katalog.

     Der Server beschreibt jede Einstellung (Art, Auswahl, Vorgabe, ab welcher
     Version, nur betreute Geraete); dieses Feld zeichnet sie. Verschachtelte
     Felder und Listen ruft es ueber MdmFields wieder selbst auf.
     Wichtig: "nicht festgelegt" ist etwas anderes als "Nein" - ein leeres Feld
     geht gar nicht erst an das Geraet.
     ============================================================================== -->
<template>
  <div class="mf" :class="{ 'is-set': isSet, 'is-block': block }">
    <div class="mf-head">
      <label :for="uid" class="mf-label">{{ field.l || field.k }}<span v-if="field.r && !field.auto" class="mf-req" title="Pflichtfeld"> *</span></label>
      <span v-if="field.s && android" class="badge badge-neutral" title="Wirkt nicht im Arbeitsprofil">nur vollständig verwaltet</span>
      <span v-else-if="field.s" class="badge badge-neutral" title="Wirkt nur auf betreuten Geräten (Apple Business oder Apple Configurator)">nur betreut</span>
      <span v-if="field.w" class="badge badge-neutral">nur im Arbeitsprofil</span>
      <span v-if="field.nb" class="badge badge-neutral" title="Auf privaten Geräten der Mitarbeiter nicht möglich">nicht auf privaten</span>
      <span v-if="field.os && newer(field.os)" class="badge badge-neutral">ab {{ android ? 'Android' : 'iOS' }} {{ android ? parseInt(field.os) : field.os }}</span>
      <span v-if="field.rem" class="badge badge-danger">entfällt mit iOS {{ field.rem }}</span>
      <span v-else-if="field.dep" class="badge badge-warning">veraltet</span>
    </div>
    <p v-if="field.d" class="mf-hint" :class="{ 'is-open': more }" :lang="field.de ? 'en' : null" @click="more = !more">{{ field.d }}</p>

    <!-- Ja / Nein / nicht festgelegt -->
    <div v-if="field.t === 'boolean'" class="mf-tri" role="radiogroup" :aria-label="field.l">
      <button v-for="o in TRI" :key="o.label" type="button" role="radio" :aria-checked="value === o.value"
              :class="{ 'is-on': value === o.value }" :disabled="disabled" @click="value = o.value">{{ o.label }}</button>
      <span v-if="value === undefined && field.def !== undefined" class="rmm-muted">Vorgabe: {{ field.def ? 'Ja' : 'Nein' }}</span>
    </div>

    <!-- Verweis auf einen anderen Baustein -->
    <template v-else-if="field.ref && field.t === 'string'">
      <select :id="uid" v-model="value" class="select" :disabled="disabled">
        <option :value="undefined">– nichts –</option>
        <option v-for="s in targets" :key="s.id" :value="s.id">{{ s.title }}</option>
      </select>
      <p v-if="!targets.length" class="rmm-muted">Dafür zuerst den passenden Baustein in diese Richtlinie aufnehmen (z.&nbsp;B. Zertifikat).</p>
    </template>

    <select v-else-if="field.e" :id="uid" v-model="value" class="select" :disabled="disabled">
      <option :value="undefined">nicht festgelegt{{ field.def !== undefined ? ` (Vorgabe: ${enumLabel(field.def)})` : '' }}</option>
      <option v-for="e in field.e" :key="e" :value="e">{{ enumLabel(e) }}</option>
    </select>

    <!-- Kennwort: liegt verschluesselt und kommt nie zurueck -->
    <div v-else-if="field.secret && field.t === 'string'" class="mf-row">
      <template v-if="stored"><span class="badge badge-success">hinterlegt</span>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="value = ''">Ändern</button></template>
      <input v-else :id="uid" v-model="text" type="password" class="input" autocomplete="new-password" :disabled="disabled" />
    </div>

    <div v-else-if="field.t === 'data'" class="mf-row">
      <span v-if="stored || value" class="badge badge-success">{{ fileName || 'Datei hinterlegt' }}</span>
      <label class="btn btn-secondary btn-sm" :class="{ 'is-disabled': disabled }">{{ stored || value ? 'Andere Datei' : 'Datei wählen' }}
        <input type="file" class="sr-only" :accept="field.file || ''" :disabled="disabled" @change="pickFile" /></label>
      <button v-if="stored || value" type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="value = undefined; fileName = ''">Entfernen</button>
      <span v-if="problem" class="is-bad">{{ problem }}</span>
    </div>

    <input v-else-if="field.t === 'integer' || field.t === 'real'" :id="uid" v-model="number" type="number" class="input"
           :min="field.min" :max="field.max" :step="field.t === 'real' ? 'any' : 1" :disabled="disabled"
           :placeholder="field.def !== undefined ? `Vorgabe: ${field.def}` : ''" />
    <input v-else-if="field.t === 'date'" :id="uid" v-model="text" class="input" placeholder="2027-01-31T08:00:00Z" :disabled="disabled" />

    <div v-else-if="field.t === 'dictionary'" class="mf-nest">
      <MdmFields v-if="nested && (isSet || open)" :fields="field.keys || []" :values="nested" :sections="sections" :skip="skip" :disabled="disabled" />
      <button v-if="!isSet && !open" type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="start">Festlegen</button>
    </div>

    <!-- Listen -->
    <template v-else-if="field.t === 'array'">
      <div v-if="choices" class="mf-checks">
        <label v-for="c in choices" :key="c.value"><input type="checkbox" :checked="list.includes(c.value)" :disabled="disabled" @change="toggle(c.value)" /> {{ c.label }}</label>
      </div>
      <template v-else-if="element.t === 'dictionary'">
        <div v-for="(row, i) in list" :key="i" class="mf-item">
          <MdmFields :fields="element.keys || []" :values="row" :sections="sections" :skip="skip" :disabled="disabled" />
          <button type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="removeAt(i)">Eintrag entfernen</button>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="disabled" @click="value = [...list, {}]">Eintrag hinzufügen</button>
      </template>
      <template v-else-if="simple">
        <textarea :id="uid" v-model="lines" class="input mf-lines" rows="3" :disabled="disabled" placeholder="Ein Eintrag je Zeile" />
      </template>
      <MdmJson v-else :id="uid" v-model="value" :disabled="disabled" />
    </template>

    <MdmJson v-else-if="field.t === 'any'" :id="uid" v-model="value" :disabled="disabled" />

    <input v-else :id="uid" v-model="text" class="input" :disabled="disabled" autocomplete="off" spellcheck="false"
           :placeholder="field.def !== undefined ? `Vorgabe: ${field.def}` : field.vt || ''" />
  </div>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { readBase64 } from '../../utils/mdm'
import MdmFields from './MdmFields.vue'
import MdmJson from './MdmJson.vue'

const props = defineProps({
  field: { type: Object, required: true },
  values: { type: Object, required: true },      // Behaelter des Feldes - wird direkt geaendert
  sections: { type: Array, default: () => [] },  // Bausteine der Richtlinie, fuer Verweise
  skip: { type: Array, default: () => [] },
  disabled: Boolean,
})
const TRI = [{ label: 'nicht festgelegt', value: undefined }, { label: 'Ja', value: true }, { label: 'Nein', value: false }]
const uid = `mf-${Math.random().toString(36).slice(2, 9)}`
const own = inject('mdmSection', ref(''))
const android = inject('mdmPlatform', ref('apple')).value === 'android'
const more = ref(false)
const open = ref(!!props.field.r)
const fileName = ref('')
const problem = ref('')

const value = computed({
  get: () => props.values[props.field.k],
  set: v => { if (v === undefined) delete props.values[props.field.k]; else props.values[props.field.k] = v },
})
const stored = computed(() => !!(value.value && typeof value.value === 'object' && '$secret' in value.value))
const isSet = computed(() => {
  const v = value.value
  return !(v === undefined || v === null || v === '' || (Array.isArray(v) && !v.length)
    || (typeof v === 'object' && !Array.isArray(v) && !Object.keys(v).length))
})
const block = computed(() => ['dictionary', 'array', 'any', 'data'].includes(props.field.t))
const text = computed({ get: () => (value.value ?? ''), set: v => { value.value = v === '' ? undefined : v } })
const number = computed({ get: () => (value.value ?? ''), set: v => { value.value = v === '' || v === null ? undefined : Number(v) } })
// Unterfelder: der Behaelter entsteht erst beim Oeffnen; einen leeren verwirft der Server.
const nested = computed(() => (props.field.t === 'dictionary' ? props.values[props.field.k] : null))
function start() {
  if (!props.values[props.field.k]) props.values[props.field.k] = {}
  open.value = true
}
if (props.field.t === 'dictionary' && props.field.r && !props.disabled) start()
const targets = computed(() => props.sections.filter(s => (props.field.ref || []).includes(s.type) && s.id !== own.value))

// --- Listen
const element = computed(() => props.field.keys?.[0] || { t: 'any' })
const list = computed(() => (Array.isArray(value.value) ? value.value : []))
const simple = computed(() => ['string', 'integer', 'real'].includes(element.value.t))
const choices = computed(() => {
  if (props.field.k === 'SkipSetupItems') return props.skip.map(s => ({ value: s.key, label: s.l }))
  const ref = props.field.ref || element.value.ref
  if (ref) return props.sections.filter(s => ref.includes(s.type) && s.id !== own.value).map(s => ({ value: s.id, label: s.title }))
  return element.value.e ? element.value.e.map(e => ({ value: e, label: String(element.value.ev?.[e] || e) })) : null
})
// Zeilen beim Tippen als Text halten - sonst verschwindet jede neue, noch leere Zeile sofort.
const draft = ref(null)
const lines = computed({
  get: () => draft.value ?? list.value.join('\n'),
  set: v => {
    draft.value = v
    const rows = v.split('\n').map(x => x.trim()).filter(Boolean)
    value.value = rows.length ? (element.value.t === 'string' ? rows : rows.map(Number)) : undefined
  },
})
function toggle(v) {
  const next = list.value.includes(v) ? list.value.filter(x => x !== v) : [...list.value, v]
  value.value = next.length ? next : undefined
}
function removeAt(i) {
  const next = list.value.filter((_, n) => n !== i)
  value.value = next.length ? next : undefined
}
const enumLabel = e => props.field.ev?.[e] || String(e)
const newer = v => parseFloat(v) >= (android ? 10 : 15)

async function pickFile(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  problem.value = ''
  if (!file) return
  if (file.size > 5 * 1024 * 1024) { problem.value = 'Die Datei ist größer als 5 MB.'; return }
  try { value.value = await readBase64(file); fileName.value = file.name } catch (e) { problem.value = e.message }
}
</script>

<style scoped>
.mf { padding: .6rem 0; border-top: 1px solid var(--color-border); }
.mf:first-child { border-top: 0; }
.mf-head { display: flex; flex-wrap: wrap; gap: .35rem; align-items: center; margin-bottom: .2rem; }
.mf-label { font-weight: 500; font-size: .875rem; color: var(--color-text-primary); }
.mf.is-set > .mf-head .mf-label { font-weight: 700; }
.mf-req { color: var(--color-danger); }
.mf-hint { color: var(--color-text-muted); font-size: .8125rem; margin: 0 0 .4rem; cursor: pointer; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.mf-hint.is-open { display: block; white-space: pre-line; }
.mf-tri { display: flex; flex-wrap: wrap; gap: .25rem; align-items: center; }
.mf-tri button { border: 1px solid var(--color-border); background: none; border-radius: var(--radius-sm); padding: .25rem .7rem; font-size: .8125rem; color: var(--color-text-secondary); }
.mf-tri button.is-on { border-color: var(--color-primary); color: var(--color-primary); font-weight: 600; background: var(--primary-soft); }
.mf-row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
.mf-nest, .mf-item { border-left: 2px solid var(--color-border); padding-left: .9rem; }
.mf-item { margin-bottom: .75rem; }
.mf-checks { display: grid; grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); gap: .25rem .75rem; font-size: .875rem; }
.mf-lines { min-height: 4.5rem; }
.input, .select { max-width: 34rem; }
.is-disabled { opacity: .5; pointer-events: none; }
</style>
