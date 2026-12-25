<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: freie Werte als JSON (seltene Felder,
                   App-Konfiguration). Uebernimmt nur gueltiges JSON.
     ============================================================================== -->
<template>
  <div>
    <textarea :id="id" v-model="text" class="input mj" :rows="rows" spellcheck="false" :disabled="disabled" :aria-invalid="!!error" placeholder="{ }" />
    <p v-if="error" class="is-bad" style="font-size:.8125rem">{{ error }}</p>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'

const props = defineProps({ modelValue: { type: null, default: undefined }, id: { type: String, default: undefined }, rows: { type: Number, default: 4 }, disabled: Boolean })
const emit = defineEmits(['update:modelValue', 'invalid'])
const show = v => (v === undefined || v === null || v === '' ? '' : JSON.stringify(v, null, 2))
const text = ref(show(props.modelValue))
const error = ref('')
let last = JSON.stringify(props.modelValue)

watch(() => props.modelValue, v => {
  if (JSON.stringify(v) !== last) { text.value = show(v); last = JSON.stringify(v); error.value = '' }
})
watch(text, raw => {
  let value
  try { value = raw.trim() ? JSON.parse(raw) : undefined; error.value = '' } catch { error.value = 'Das ist noch kein gültiges JSON.' }
  emit('invalid', !!error.value)
  if (error.value) return
  last = JSON.stringify(value)
  emit('update:modelValue', value)
})
</script>

<style scoped>
.mj { font-family: ui-monospace, Consolas, monospace; font-size: .8125rem; min-height: 5rem; }
</style>
