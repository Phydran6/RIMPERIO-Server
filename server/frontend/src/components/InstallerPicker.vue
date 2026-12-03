<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Installer je Mandant auswählen (Mandanten → Anlegen/Bearbeiten)

     Welche Installer „Agent hinzufügen“ für diesen Mandanten anbietet, dazu der
     Standort, der in die Befehle kommt, und die sudo-Stufe für Linux. Der
     Katalog kommt vom Server (GET /api/agent-tokens/installers, app/installers.py).
     ============================================================================== -->
<template>
  <fieldset v-if="catalog.length && modelValue" class="picker">
    <legend class="label">Installer in „Agent hinzufügen“</legend>
    <div class="picker-options">
      <label v-for="c in catalog" :key="c.id" class="picker-option">
        <input type="checkbox" :checked="modelValue.offered.includes(c.id)" @change="toggle(c.id, $event.target.checked)">
        <span>{{ c.title }}</span>
      </label>
    </div>
    <div class="picker-row">
      <label class="picker-field">
        <span class="hint">Standort in den Befehlen</span>
        <input :value="modelValue.site" class="input text-sm" placeholder="Standard" maxlength="100"
               @input="set('site', $event.target.value)">
      </label>
      <label v-if="modelValue.offered.includes('linux')" class="picker-field">
        <span class="hint">Linux: Rechte des Dienstkontos</span>
        <select :value="modelValue.linux_sudo" class="select text-sm" @change="set('linux_sudo', $event.target.value)">
          <option value="limited">sudo nur für Updates und Neustart (Standard)</option>
          <option value="full">sudo auch für Befehle aus der Oberfläche</option>
          <option value="none">ohne sudo</option>
        </select>
      </label>
    </div>
    <p v-if="!modelValue.offered.length" class="hint">
      Ohne Auswahl bietet „Agent hinzufügen“ für diesen Mandanten keinen Installer an.
    </p>
  </fieldset>
</template>

<script setup>
const props = defineProps({
  modelValue: { type: Object, default: null },
  catalog: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])

function set(key, value) {
  emit('update:modelValue', { ...props.modelValue, [key]: value })
}

function toggle(id, on) {
  const offered = new Set(props.modelValue.offered)
  if (on) offered.add(id)
  else offered.delete(id)
  // Reihenfolge wie im Katalog
  set('offered', props.catalog.map(c => c.id).filter(x => offered.has(x)))
}
</script>

<style scoped>
.picker { border: 1px solid var(--color-border); border-radius: var(--radius-md, 0.5rem); padding: 0.5rem 0.75rem 0.75rem; }
.picker legend { padding: 0 0.25rem; }
.picker-options { display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; margin-bottom: 0.5rem; }
.picker-option { display: flex; align-items: center; gap: 0.375rem; font-size: 0.875rem; color: var(--color-text-secondary); cursor: pointer; }
.picker-row { display: flex; flex-wrap: wrap; gap: 0.75rem; }
.picker-field { display: flex; flex-direction: column; gap: 0.25rem; min-width: 12rem; flex: 1; }
</style>
