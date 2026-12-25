<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Aufbewahrung von Sicherungen einstellen: Vorlage
                   (Smart, Sparsam, Langes Archiv, Einfach) oder eigene Werte –
                   Generationen, Höchstalter, Speichergrenze, freier Platz – mit
                   Vorschau, was jetzt gelöscht würde.
     ============================================================================== -->
<template>
  <fieldset class="ret is-wide">
    <legend>Aufbewahrung – was bleibt, was wird automatisch gelöscht</legend>
    <div class="ret-presets">
      <button v-for="p in presets" :key="p.id" type="button" class="btn btn-sm"
              :class="activePreset === p.id ? 'btn-primary' : 'btn-ghost'" :title="p.hint" @click="applyPreset(p)">{{ p.label }}</button>
      <button type="button" class="btn btn-sm" :class="activePreset === 'custom' ? 'btn-primary' : 'btn-ghost'"
              @click="custom = true">Eigene</button>
    </div>
    <p class="ret-sum">{{ summary }}<span v-if="bound" class="rmm-muted"> – höchstens {{ bound }} Sicherungen</span></p>

    <div v-if="showFields" class="rmm-form ret-grid">
      <label>Immer die letzten<input v-model.number="model.keep_last" type="number" min="0" max="1000" class="input" /></label>
      <label>Alles aus den letzten … Tagen<input v-model.number="model.keep_days" type="number" min="0" max="3650" class="input" /></label>
      <label>je Tag eine, für … Tage<input v-model.number="model.daily" type="number" min="0" max="3650" class="input" /></label>
      <label>je Woche eine, für … Wochen<input v-model.number="model.weekly" type="number" min="0" max="520" class="input" /></label>
      <label>je Monat eine, für … Monate<input v-model.number="model.monthly" type="number" min="0" max="240" class="input" /></label>
      <label>je Jahr eine, für … Jahre<input v-model.number="model.yearly" type="number" min="0" max="100" class="input" /></label>
      <label>Höchstalter in Tagen (0 = aus)<input v-model.number="model.max_days" type="number" min="0" max="36500" class="input" /></label>
      <label>Speichergrenze in GB (0 = aus)<input v-model.number="model.max_gb" type="number" min="0" step="0.5" class="input" /></label>
      <label v-if="local">Mindestens frei auf der Platte (%)<input v-model.number="model.min_free_pct" type="number" min="0" max="90" class="input" /></label>
      <p class="is-wide rmm-muted ret-help">
        Generationen: aus jedem Tag, jeder Woche, jedem Monat bleibt die jeweils neueste Sicherung. So reicht der
        Rückblick weit zurück, ohne dass der Speicher vollläuft. Höchstalter und Speichergrenze gelten zusätzlich und
        schlagen alles andere – <strong>die neueste Sicherung wird aber nie gelöscht.</strong>
      </p>
    </div>
    <button v-else type="button" class="btn btn-ghost btn-sm ret-more" @click="custom = true">Einzelwerte, Höchstalter und Speichergrenze anpassen …</button>

    <div v-if="preview" class="ret-preview">
      <span>Jetzt: <strong>{{ preview.keep_count }}</strong> bleiben ({{ fmtBytes(preview.keep_bytes) }})</span>
      <span v-if="preview.delete_count" class="is-warn">· <strong>{{ preview.delete_count }}</strong> würden gelöscht ({{ fmtBytes(preview.delete_bytes) }})
        <button type="button" class="btn-link" @click="open = !open">{{ open ? 'ausblenden' : 'welche?' }}</button></span>
      <span v-else class="rmm-muted">· nichts zu löschen</span>
      <ul v-if="open && preview.delete_count" class="ret-list">
        <li v-for="d in preview.delete" :key="d.id">{{ fmtDate(d.at) }} · {{ fmtBytes(d.size) }} · <span class="rmm-muted">{{ d.reasons.join(', ') }}</span></li>
      </ul>
    </div>
  </fieldset>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { serverDate } from '../utils/time'

const props = defineProps({
  modelValue: { type: Object, required: true },
  local: { type: Boolean, default: false },      // Sicherungen am Server: freier Platz einstellbar
  preview: { type: Object, default: null },      // Ergebnis von …/retention/preview
})
const emit = defineEmits(['update:modelValue', 'change'])
const auth = useAuthStore()

const FIELDS = ['keep_last', 'keep_days', 'daily', 'weekly', 'monthly', 'yearly', 'max_days', 'max_gb', 'min_free_pct']
const GEN = [['daily', 'Tag', 'Tage'], ['weekly', 'Woche', 'Wochen'], ['monthly', 'Monat', 'Monate'], ['yearly', 'Jahr', 'Jahre']]
const FALLBACK = [
  { id: 'smart', label: 'Smart (Empfehlung)', hint: 'Eine Woche täglich, ein Monat wöchentlich, ein Jahr monatlich',
    policy: { keep_last: 3, keep_days: 0, daily: 7, weekly: 4, monthly: 12, yearly: 0, max_days: 0, max_gb: 0 } },
]
let cache = null

const presets = ref(FALLBACK)
const custom = ref(false)
const open = ref(false)
const model = computed(() => props.modelValue)

function num(v) { const n = Number(v); return isNaN(n) || n < 0 ? 0 : n }
function same(a, b) { return ['keep_last', 'keep_days', 'daily', 'weekly', 'monthly', 'yearly', 'max_days', 'max_gb'].every(k => num(a[k]) === num(b[k])) }

const activePreset = computed(() => {
  if (custom.value) return 'custom'
  const p = presets.value.find(x => same(x.policy, model.value))
  return p ? p.id : 'custom'
})
const showFields = computed(() => custom.value || activePreset.value === 'custom')

const summary = computed(() => {
  const m = model.value; const parts = []
  if (num(m.keep_last)) parts.push(`die letzten ${num(m.keep_last)}`)
  if (num(m.keep_days)) parts.push(`alles aus ${num(m.keep_days)} Tagen`)
  for (const [k, one, many] of GEN) if (num(m[k])) parts.push(`${num(m[k])} ${num(m[k]) === 1 ? one : many} je eine`)
  if (num(m.max_days)) parts.push(`höchstens ${num(m.max_days)} Tage alt`)
  if (num(m.max_gb)) parts.push(`max. ${String(num(m.max_gb)).replace('.', ',')} GB`)
  if (props.local && num(m.min_free_pct)) parts.push(`mind. ${num(m.min_free_pct)} % frei`)
  return parts.length ? 'Behalten: ' + parts.join(' · ') : 'Nur die neueste Sicherung bleibt.'
})
const bound = computed(() => {
  const m = model.value
  if (num(m.keep_days)) return null
  return Math.max(1, num(m.keep_last) + GEN.reduce((s, [k]) => s + num(m[k]), 0))
})

function applyPreset(p) {
  custom.value = false
  const next = { ...model.value }
  for (const k of FIELDS) if (k in p.policy) next[k] = p.policy[k]
  emit('update:modelValue', next)
  emit('change', next)
}
watch(() => FIELDS.map(k => model.value[k]).join('|'), () => emit('change', model.value))

function fmtBytes(v) {
  if (v == null || isNaN(v) || !v) return '0 B'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0; let x = Number(v)
  while (x >= 1024 && i < u.length - 1) { x /= 1024; i++ }
  return (i >= 2 ? x.toFixed(1).replace('.', ',') : Math.round(x)) + ' ' + u[i]
}
function fmtDate(v) {
  if (!v) return '–'
  const d = serverDate(v)
  return isNaN(d) ? String(v) : d.toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' })
}

onMounted(async () => {
  if (!cache) {
    try { cache = (await auth.api('/api/backups/retention/presets')).presets } catch { cache = null }
  }
  if (cache?.length) presets.value = cache
})
</script>

<style scoped>
.ret { display: flex; flex-direction: column; gap: .5rem; border: 1px solid var(--color-border); border-radius: 8px; padding: .75rem; }
.ret legend { padding: 0 .35rem; font-size: .8rem; color: var(--color-text-muted); }
.ret-presets { display: flex; flex-wrap: wrap; gap: .35rem; }
.ret-sum { margin: 0; font-size: .85rem; }
.ret-grid { padding: 0; }
.ret-help { margin: 0; font-size: .8rem; }
.ret-more { align-self: flex-start; }
.ret-preview { display: flex; flex-wrap: wrap; gap: .25rem .5rem; align-items: baseline; font-size: .85rem; }
.ret-preview .is-warn { color: var(--color-warning); }
.ret-list { flex-basis: 100%; margin: .25rem 0 0; padding-left: 1.1rem; max-height: 12rem; overflow-y: auto; font-size: .8rem; }
.btn-link { background: none; border: 0; padding: 0; color: var(--color-primary); cursor: pointer; font-size: inherit; text-decoration: underline; }
</style>
