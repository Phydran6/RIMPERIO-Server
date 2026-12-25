<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Liste zum Eintippen oder Auswaehlen (Apps, Internetseiten)
     ============================================================================== -->
<template>
  <div class="fl">
    <span class="label">{{ label }}</span>
    <ul v-if="modelValue.length" class="fl-items"><li v-for="v in modelValue" :key="v"><span :title="v">{{ names[v] || v }}</span>
      <button type="button" :aria-label="`${names[v] || v} entfernen`" @click="$emit('update:modelValue', modelValue.filter(x => x !== v))"><AppIcon name="close" :size="13" /></button></li></ul>
    <div class="rmm-actions"><input v-model="text" class="input fl-input" :aria-label="label" :list="id" :placeholder="placeholder" @keydown.enter.prevent="add" />
      <button type="button" class="btn btn-secondary btn-sm" :disabled="!text.trim()" @click="add">Hinzufügen</button></div>
    <datalist :id="id"><option v-for="s in suggestions" :key="s.id" :value="s.id">{{ s.name }}</option></datalist>
    <span v-if="hint" class="rmm-muted">{{ hint }}</span>
  </div>
</template>

<script setup>
import { computed, ref, useId } from 'vue'
import AppIcon from '../AppIcon.vue'

const props = defineProps({ modelValue: { type: Array, required: true }, label: { type: String, required: true }, hint: { type: String, default: '' }, placeholder: { type: String, default: '' }, suggestions: { type: Array, default: () => [] } })
const emit = defineEmits(['update:modelValue'])
const id = useId()
const text = ref('')
const names = computed(() => Object.fromEntries(props.suggestions.map(s => [s.id, s.name])))
// Wer den Namen tippt („YouTube“), meint die App mit diesem Namen.
function add() {
  const typed = text.value.trim()
  if (!typed) return
  const value = props.suggestions.find(s => s.name.toLowerCase() === typed.toLowerCase())?.id || typed
  if (!props.modelValue.includes(value)) emit('update:modelValue', [...props.modelValue, value])
  text.value = ''
}
</script>

<style scoped>
.fl { display: flex; flex-direction: column; gap: .35rem; }
.fl-items { display: flex; flex-wrap: wrap; gap: .35rem; }
.fl-items li { display: inline-flex; align-items: center; gap: .35rem; padding: .15rem .3rem .15rem .6rem; border-radius: 9999px; background: var(--primary-soft); font-size: .8125rem; max-width: 100%; }
.fl-items li span { overflow: hidden; text-overflow: ellipsis; }
.fl-items button { display: inline-flex; padding: .2rem; border-radius: 9999px; }
.fl-input { flex: 1 1 12rem; width: auto; }
</style>
