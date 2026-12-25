<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Kind anlegen oder aendern
     ============================================================================== -->
<template>
  <div class="modal-backdrop" @click.self="$emit('close')">
    <form class="modal max-w-2xl" role="dialog" aria-modal="true" :aria-label="child ? 'Kind bearbeiten' : 'Kind hinzufügen'" @submit.prevent="save">
      <div class="card-header"><h2 class="card-title">{{ child ? 'Kind bearbeiten' : 'Kind hinzufügen' }}</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="$emit('close')"><AppIcon name="close" :size="18" /></button></div>
      <div class="card-body space-y-3 text-sm overflow-y-auto">
        <div class="rmm-form">
          <label>Name<input v-model="form.name" class="input" maxlength="100" required autofocus /></label>
          <label>Zeitzone<input v-model="form.timezone" class="input" list="fc-zones" required /></label>
          <datalist id="fc-zones"><option v-for="z in zones" :key="z" :value="z" /></datalist>
        </div>
        <fieldset><legend class="label">Farbe</legend><div class="rmm-actions">
          <label v-for="(hex, key) in COLORS" :key="key" class="fc-color" :title="COLOR_LABEL[key]"><input v-model="form.color" type="radio" name="color" :value="key" class="sr-only" /><span :style="{ background: hex }" aria-hidden="true" /><span class="sr-only">{{ COLOR_LABEL[key] }}</span></label>
        </div></fieldset>
        <fieldset><legend class="label">Wer sind die Eltern?</legend>
          <p class="rmm-muted">Eingetragene Eltern sehen dieses Kind, ändern Regeln und entscheiden über Wünsche – ohne Admin-Rechte. Admins dürfen das immer.</p>
          <div class="fc-users"><label v-for="u in users" :key="u.id"><input v-model="form.guardians" type="checkbox" :value="u.id" /> {{ u.name }}</label></div>
          <router-link to="/users" class="rmm-muted">Fehlt jemand? Benutzer anlegen</router-link></fieldset>
        <p v-if="error" class="rmm-note is-error">{{ error }}</p>
        <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy">{{ child ? 'Speichern' : 'Hinzufügen' }}</button>
          <button v-if="child" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich löschen? Regeln und Nutzungszeiten sind dann weg, die Geräte wieder frei.' : 'Kind löschen' }}</button></div>
      </div>
    </form>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { COLORS, COLOR_LABEL } from '../../utils/family'

const props = defineProps({ child: { type: Object, default: null } })
const emit = defineEmits(['close', 'saved', 'removed'])
const auth = useAuthStore()
const users = ref([])
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const zones = Intl.supportedValuesOf ? Intl.supportedValuesOf('timeZone') : []
const form = reactive({
  name: props.child?.name || '', color: props.child?.color || 'blue', guardians: [...(props.child?.guardians || [])],
  timezone: props.child?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'Europe/Berlin',
})
async function save() {
  busy.value = true; error.value = ''
  try {
    emit('saved', await auth.api(props.child ? `/api/family/children/${props.child.id}` : '/api/family/children', { method: props.child ? 'PUT' : 'POST', body: form }))
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true; error.value = ''
  try { await auth.api(`/api/family/children/${props.child.id}`, { method: 'DELETE' }); emit('removed') } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(async () => { try { users.value = (await auth.api('/api/family/options')).users } catch (e) { error.value = e.message } })
</script>

<style scoped>
.fc-color span:not(.sr-only) { display: block; width: 2rem; height: 2rem; border-radius: 9999px; cursor: pointer; border: 3px solid var(--color-surface); outline: 2px solid transparent; }
.fc-color input:checked + span { outline-color: var(--color-text-primary); }
.fc-color input:focus-visible + span { outline-color: var(--color-primary); }
.fc-users { display: grid; grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr)); gap: .35rem; margin: .5rem 0; }
</style>
