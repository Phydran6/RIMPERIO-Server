<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: alle Felder eines Bausteins. Bei vielen
                   Feldern (Einschraenkungen: ueber 170) mit Suche und "nur gesetzte".
     ============================================================================== -->
<template>
  <div>
    <div v-if="fields.length > 14" class="mfs-bar">
      <input v-model="q" class="input" type="search" placeholder="Einstellung suchen, z. B. Kamera" aria-label="Einstellung suchen" />
      <label><input v-model="onlySet" type="checkbox" /> nur festgelegte ({{ setCount }})</label>
      <label><input v-model="old" type="checkbox" /> auch veraltete</label>
    </div>
    <MdmField v-for="f in shown" :key="f.k" :field="f" :values="values" :sections="sections" :skip="skip" :disabled="disabled" />
    <p v-if="free" class="rmm-muted">Weitere, hier nicht aufgeführte Schlüssel lassen sich mit „Eigenes Profil“ verteilen.</p>
    <p v-if="!shown.length" class="rmm-muted">{{ onlySet && !q ? 'Noch nichts festgelegt.' : 'Keine Einstellung passt zur Suche.' }}</p>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import MdmField from './MdmField.vue'

const props = defineProps({
  fields: { type: Array, required: true }, values: { type: Object, required: true },
  sections: { type: Array, default: () => [] }, skip: { type: Array, default: () => [] },
  find: { type: String, default: '' }, disabled: Boolean,
})
const q = ref(props.find)
const onlySet = ref(false)
const old = ref(false)
watch(() => props.find, v => { q.value = v })

const isSet = f => {
  const v = props.values[f.k]
  return !(v === undefined || v === null || v === '' || (typeof v === 'object' && !Object.keys(v).length))
}
const free = computed(() => props.fields.some(f => String(f.k).startsWith('ANY')))
const setCount = computed(() => props.fields.filter(isSet).length)
const shown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  return props.fields.filter(f => {
    if (String(f.k).startsWith('ANY') || (f.auto && !isSet(f))) return false
    if (needle) return `${f.l} ${f.k} ${f.d || ''}`.toLowerCase().includes(needle)
    if (onlySet.value) return isSet(f)
    return isSet(f) || old.value || props.fields.length <= 14 || !(f.dep || f.rem)
  })
})
</script>

<style scoped>
.mfs-bar { margin-top: .75rem; display: flex; flex-wrap: wrap; gap: .5rem 1rem; align-items: center; margin-bottom: .5rem; font-size: .8125rem; }
.mfs-bar .input { max-width: 22rem; }
</style>
