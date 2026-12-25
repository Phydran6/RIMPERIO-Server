<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: einen Befehl an ein oder mehrere Geraete
                   schicken. Zuruecksetzen und Abmelden verlangen den Geraetenamen.
     ============================================================================== -->
<template>
  <div class="modal-backdrop" @click.self="$emit('close')">
    <form class="modal max-w-lg" role="dialog" aria-modal="true" :aria-label="command.label" @submit.prevent="send">
      <div class="card-header">
        <h2 class="card-title">{{ command.label }}</h2>
        <button type="button" class="btn-icon" aria-label="Schließen" @click="$emit('close')"><AppIcon name="close" :size="18" /></button>
      </div>
      <div class="card-body space-y-3 text-sm overflow-y-auto">
        <p class="rmm-muted">{{ devices.length === 1 ? devices[0].name || devices[0].serial : `${devices.length} Geräte` }}</p>
        <p v-if="command.hint">{{ command.hint }}</p>
        <div v-for="f in command.fields" :key="f.name">
          <label v-if="f.type === 'boolean'" class="mcd-check"><input v-model="values[f.name]" type="checkbox" /> {{ f.label }}</label>
          <template v-else>
            <label class="label" :for="`cmd-${f.name}`">{{ f.label }}{{ f.required ? ' *' : '' }}</label>
            <textarea v-if="f.type === 'text'" :id="`cmd-${f.name}`" v-model="values[f.name]" class="input" rows="3" :maxlength="f.max" :required="f.required" />
            <select v-else-if="f.type === 'profile'" :id="`cmd-${f.name}`" v-model="values[f.name]" class="select">
              <option :value="null">– keine –</option>
              <option v-for="p in wifi" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
            <input v-else :id="`cmd-${f.name}`" v-model="values[f.name]" class="input" :type="f.type === 'secret' ? 'password' : 'text'" :autocomplete="f.type === 'secret' ? 'new-password' : 'off'" :maxlength="f.max" :required="f.required" />
          </template>
          <p v-if="f.hint" class="rmm-muted">{{ f.hint }}</p>
        </div>
        <template v-if="needsName">
          <p v-if="devices[0].approval" class="rmm-note is-info">Gibt es einen zweiten Administrator, wartet der Befehl auf dessen Freigabe.</p>
          <label class="label" for="cmd-confirm">Zur Bestätigung den Namen eingeben: <strong>{{ name }}</strong></label>
          <input id="cmd-confirm" v-model="confirm" class="input" autocomplete="off" />
        </template>
        <p v-if="error" class="rmm-note is-error">{{ error }}</p>
        <ul v-if="failures.length" class="rmm-note is-warning"><li v-for="f in failures" :key="f.device_id"><strong>{{ f.name }}</strong>: {{ f.error }}</li></ul>
        <div class="rmm-actions">
          <button type="submit" class="btn btn-sm" :class="command.danger ? 'btn-danger' : 'btn-primary'" :disabled="busy || (needsName && confirm.trim() !== name)">{{ busy ? 'Sende …' : command.label }}</button>
          <button type="button" class="btn btn-ghost btn-sm" @click="$emit('close')">{{ failures.length ? 'Schließen' : 'Abbrechen' }}</button>
        </div>
      </div>
    </form>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const props = defineProps({ command: { type: Object, required: true }, devices: { type: Array, required: true } })
const emit = defineEmits(['close', 'done'])
const auth = useAuthStore()
const values = reactive(Object.fromEntries((props.command.fields || []).map(f => [f.name, f.default ?? (f.type === 'boolean' ? false : f.type === 'profile' ? null : '')])))
const confirm = ref('')
const busy = ref(false)
const error = ref('')
const failures = ref([])
const wifi = ref([])
const needsName = computed(() => ['wipe', 'unenroll'].includes(props.command.key))
const name = computed(() => props.devices[0].display_name || props.devices[0].name || props.devices[0].serial || '')

onMounted(async () => {
  if (!(props.command.fields || []).some(f => f.type === 'profile')) return
  try { wifi.value = (await auth.api('/api/mdm/profiles')).filter(p => p.sections.some(s => s.type === 'com.apple.wifi.managed')) } catch { /* Auswahl bleibt leer */ }
})
async function send() {
  busy.value = true; error.value = ''; failures.value = []
  try {
    if (props.devices.length === 1) {
      const out = await auth.api(`/api/mdm/devices/${props.devices[0].id}/commands`, { method: 'POST', body: { kind: props.command.key, values, confirm: confirm.value } })
      if (out.status === 'error') throw new Error(out.error || 'Das hat nicht geklappt.')
      emit('done', out.status === 'approval' ? `${props.command.label}: wartet auf die Freigabe durch eine zweite Person.` : `${props.command.label}: beauftragt.`)
    } else {
      const out = await auth.api('/api/mdm/commands', { method: 'POST', body: { device_ids: props.devices.map(d => d.id), kind: props.command.key, values } })
      failures.value = out.filter(o => !o.ok)
      const good = out.length - failures.value.length
      if (!failures.value.length) emit('done', `${props.command.label}: an ${good} Geräte geschickt.`)
      else error.value = `An ${good} von ${out.length} Geräten beauftragt. Nicht möglich bei:`
    }
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<style scoped>
.mcd-check { display: flex; gap: .5rem; align-items: center; }
</style>
