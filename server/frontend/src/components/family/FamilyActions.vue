<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Schnellknoepfe - Pause, weiter, mehr Zeit, Lernzeit, freigeben
     ============================================================================== -->
<template>
  <div class="rmm-actions">
    <button v-if="now && isPaused(now)" type="button" class="btn btn-primary btn-sm" :disabled="busy" @click="act('resume')"><AppIcon name="play" :size="15" /> {{ ENDS[now.mode === 'learning' ? 'learning' : now.reason] }}</button>
    <button v-if="!now || now.reason !== 'pause'" type="button" class="btn btn-sm" :class="now && isPaused(now) ? 'btn-secondary' : 'btn-primary'" :disabled="busy" @click="act('pause')"><AppIcon name="lock" :size="15" /> {{ now ? 'Pause' : 'Pause für alle' }}</button>
    <button v-if="!now" type="button" class="btn btn-secondary btn-sm" :disabled="busy" @click="act('resume')"><AppIcon name="play" :size="15" /> Weiter für alle</button>
    <select class="select fa-select" :aria-label="now ? 'Mehr Zeit geben' : 'Allen mehr Zeit geben'" :disabled="busy" @change="pick">
      <option value="">{{ now ? 'Mehr Zeit …' : 'Mehr Zeit für alle …' }}</option>
      <option v-for="m in [15, 30, 60, 120]" :key="m" :value="'extra:' + m">+ {{ fmtMinutes(m) }}</option>
    </select>
    <select v-if="full" class="select fa-select" aria-label="Weitere Aktionen" :disabled="busy" @change="pick">
      <option value="">Mehr …</option>
      <optgroup label="Pause für"><option v-for="m in [30, 60, 120]" :key="m" :value="'pause:' + m">{{ fmtMinutes(m) }}</option></optgroup>
      <optgroup label="Lernzeit – nur Lern-Apps"><option v-for="m in [30, 60, 120]" :key="m" :value="'learning:' + m">{{ fmtMinutes(m) }}</option></optgroup>
      <optgroup label="Alles freigeben"><option v-for="m in [60, 120, 240]" :key="m" :value="'free:' + m">{{ fmtMinutes(m) }}</option></optgroup>
    </select>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { fmtMinutes, isPaused } from '../../utils/family'

// Ohne child gilt der Knopf für alle Kinder.
const props = defineProps({ child: { type: Number, default: 0 }, now: { type: Object, default: null }, full: Boolean })
const emit = defineEmits(['done', 'error'])
const auth = useAuthStore()
const busy = ref(false)
const ENDS = { pause: 'Pause beenden', free: 'Freigabe beenden', learning: 'Lernzeit beenden' }

async function act(what, minutes = 0) {
  busy.value = true
  try {
    const path = props.child ? `/api/family/children/${props.child}/action` : '/api/family/action'
    emit('done', await auth.api(path, { method: 'POST', body: { do: what, minutes } }))
  } catch (e) { emit('error', e.message) } finally { busy.value = false }
}
function pick(e) {
  const [what, minutes] = e.target.value.split(':')
  e.target.value = ''
  if (what) act(what, Number(minutes))
}
</script>

<style scoped>
.fa-select { width: auto; padding-top: .3rem; padding-bottom: .3rem; font-size: .8125rem; }
</style>
