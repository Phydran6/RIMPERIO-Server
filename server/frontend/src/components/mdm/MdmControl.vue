<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.19.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: EINE Einstellung eines Android-Handys: was gilt,
                   was gewuenscht ist, und das passende Bedienfeld dazu.
     ============================================================================== -->
<template>
  <li class="mc" :class="{ 'is-off': !item.possible }">
    <div class="mc-text">
      <label :for="uid">{{ item.title }}</label>
      <AppIcon v-if="item.possible && item.missing" class="mc-lock" name="lock" :size="14" role="img" aria-hidden="false" aria-label="braucht eine Freigabe am Handy" />
      <p v-if="item.hint" class="rmm-muted">{{ item.hint }}</p>
      <p v-if="note" :class="note[1]">{{ note[0] }}</p>
      <p v-if="item.possible && item.missing_text && item.state !== 'grant' && item.wanted" class="rmm-muted">{{ item.missing_text }}</p>
    </div>
    <div class="mc-field">
      <template v-if="item.type === 'percent'">
        <input :id="uid" type="range" min="0" max="100" step="5" :value="shown || 0" :disabled="!active" @input="drag = $event.target.value" @change="pick($event.target.value)" />
        <output class="mc-value" :for="uid">{{ drag ?? shown ? `${drag ?? shown} %` : 'unbekannt' }}</output>
      </template>
      <input v-else-if="item.type === 'switch' && shown" :id="uid" class="mc-switch" type="checkbox" role="switch" :checked="shown === 'on'" :disabled="!active" @change="pick($event.target.checked ? 'on' : 'off')" />
      <template v-else-if="item.type !== 'text'">
        <select :id="uid" class="select" :value="own ? OWN : known ? shown : ''" :disabled="!active" @change="choose($event.target.value)">
          <option v-if="!known && !own" value="" disabled>{{ item.text || 'unbekannt' }}</option>
          <option v-for="o in item.options" :key="o.value" :value="o.value">{{ o.label }}</option>
          <option v-if="item.custom" :value="OWN">{{ item.custom }}</option>
        </select>
      </template>
      <form v-if="item.type === 'text' || own" class="mc-own" @submit.prevent="pick(text.trim())">
        <input :id="own ? null : uid" v-model="text" class="input" :aria-label="item.custom || item.title" :disabled="!active" autocomplete="off" />
        <button v-if="active && text.trim() !== shown" class="btn btn-secondary btn-sm" :disabled="!text.trim()">Setzen</button>
      </form>
    </div>
    <div class="mc-more">
      <template v-if="admin && !ban">
        <label v-if="item.possible && item.holdable" title="Stellt am Handy jemand um, stellt RIMPERIO es zurück."><input type="checkbox" :checked="!!item.wanted?.hold" :disabled="busy || !shown" @change="$emit('set', send(shown), $event.target.checked)" /> festhalten</label>
        <button v-if="item.wanted" type="button" class="mc-undo" :disabled="busy" :title="given" @click="$emit('clear')">Vorgabe aufheben</button>
      </template>
    </div>
  </li>
</template>

<script setup>
import { computed, ref, useId, watch } from 'vue'
import { fmtAgo } from '../../utils/rmm'
import AppIcon from '../AppIcon.vue'

const OWN = '\u0000'
const props = defineProps({ item: { type: Object, required: true }, admin: Boolean, sending: { type: [String, Number], default: undefined } })
const emit = defineEmits(['set', 'clear'])
const uid = useId()
const drag = ref(null)
const ban = props.item.key.startsWith('ban:')
const busy = computed(() => props.sending !== undefined)
const active = computed(() => props.admin && props.item.possible && !busy.value)
// So steht es gerade hier: das Gewünschte, solange es unterwegs ist – sonst das, was am Handy gilt.
const shown = computed(() => {
  if (busy.value) return String(props.sending)
  return String((['waiting', 'grant'].includes(props.item.state) ? props.item.wanted.value : props.item.value) ?? '')
})
const known = computed(() => props.item.options.some(o => o.value === shown.value))
const own = ref(!!props.item.custom && !known.value && !!shown.value)
const text = ref(shown.value)
const given = computed(() => `Vorgabe: ${props.item.wanted.text}${props.item.wanted.by ? ` (${props.item.wanted.by}, ${fmtAgo(props.item.wanted.at)})` : ''}. Am Handy bleibt es, wie es ist.`)
const note = computed(() => {
  const i = props.item
  if (!i.possible) return [i.reason, 'rmm-muted']
  if (i.state === 'waiting') return ['unterwegs', 'mc-warn']
  if (i.state === 'grant') return [`Fehlt am Handy: ${i.error}`, 'mc-warn']
  if (i.state === 'error') return [`${i.wanted.text}: ${i.error}`, 'mc-bad']
  if (i.wanted && !i.wanted.hold && !ban && i.value && i.wanted.value !== i.value) return ['Am Handy inzwischen geändert', 'rmm-muted']
  return null
})

const send = value => (props.item.type === 'percent' ? Number(value) : value)
function pick(value) { drag.value = null; if (value !== '') emit('set', send(value)) }
function choose(value) { own.value = value === OWN; if (own.value) text.value = known.value ? '' : shown.value; else pick(value) }
watch(shown, value => { text.value = value; own.value = !!props.item.custom && !known.value && !!value })
</script>

<style scoped>
.mc { display: grid; grid-template-columns: minmax(0, 1fr) 17rem 8rem; gap: .5rem 1.5rem; align-items: center; padding: .75rem 1.25rem; border-top: 1px solid var(--color-border); font-size: .875rem; }
.mc:first-child { border-top: 0; }
.mc.is-off label { color: var(--color-text-muted); }
.mc-text label { font-weight: 500; }
.mc-lock { display: inline-block; margin-left: .35rem; vertical-align: -2px; color: var(--color-text-muted); }
.mc-field { display: flex; flex-wrap: wrap; gap: .4rem .75rem; align-items: center; }
.mc-field .select, .mc-own { flex: 1 1 12rem; }
.mc-field input[type='range'] { flex: 1 1 8rem; accent-color: var(--color-primary); }
.mc-value { min-width: 3.5rem; text-align: right; font-variant-numeric: tabular-nums; }
.mc-own { display: flex; gap: .4rem; }
.mc-more { display: flex; flex-wrap: wrap; gap: .25rem .75rem; color: var(--color-text-secondary); font-size: .8125rem; }
.mc-more label { display: inline-flex; gap: .35rem; align-items: center; }
.mc-undo { color: var(--color-primary); }
.mc-undo:hover { text-decoration: underline; }
.mc-warn { color: var(--color-warning); font-size: .8125rem; }
.mc-bad { color: var(--color-danger); font-size: .8125rem; }
.mc-switch { appearance: none; position: relative; flex: none; width: 2.5rem; height: 1.4rem; border-radius: 9999px; background: var(--color-border); cursor: pointer; transition: background .15s; }
.mc-switch::after { content: ''; position: absolute; top: .2rem; left: .2rem; width: 1rem; height: 1rem; border-radius: 9999px; background: #fff; box-shadow: 0 1px 2px rgb(0 0 0 / .35); transition: transform .15s; }
.mc-switch:checked { background: var(--color-primary); }
.mc-switch:checked::after { transform: translateX(1.1rem); }
.mc-switch:disabled { opacity: .5; cursor: not-allowed; }
.mc-switch:focus-visible { outline: 2px solid var(--color-primary); outline-offset: 2px; }
@media (max-width: 800px) { .mc { grid-template-columns: 1fr; } .mc-more:empty { display: none; } }
</style>
