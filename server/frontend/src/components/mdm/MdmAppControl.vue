<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.19.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: eine App auf einem Android-Geraet sperren, freigeben, anbieten oder entfernen.
     ============================================================================== -->
<template>
  <div class="modal-backdrop" @click.self="$emit('close')">
    <form class="modal max-w-lg" role="dialog" aria-modal="true" :aria-label="`${app.name} verwalten`" @submit.prevent="save">
      <div class="card-header">
        <h2 class="card-title">{{ app.name }} verwalten</h2>
        <button type="button" class="btn-icon" aria-label="Schließen" @click="$emit('close')"><AppIcon name="close" :size="18" /></button>
      </div>
      <div class="card-body space-y-3 text-sm overflow-y-auto">
        <p class="rmm-muted">Gilt nur für dieses Gerät.</p>
        <fieldset><legend class="label">Was soll mit der App sein?</legend>
          <label v-for="c in choices" :key="c.key" class="mac-choice"><input v-model="choice" type="radio" name="choice" :value="c.key" /><span>{{ c.label }}<br /><span class="rmm-muted">{{ c.text }}</span></span></label>
        </fieldset>
        <p v-if="now.limited" class="rmm-muted">Ohne Arbeitsprofil fragt Android die Person am Gerät, bevor eine App installiert oder gelöscht wird. Sperren geht nicht.</p>
        <label v-if="choice !== 'remove' && !now.limited" class="mac-choice"><input v-model="keep" type="checkbox" /><span>Darf nicht gelöscht werden<br /><span class="rmm-muted">Die App lässt sich am Gerät nicht deinstallieren.</span></span></label>
        <p v-if="choice === 'remove'" class="rmm-note is-warning">Die App wird samt ihren Daten vom Gerät gelöscht. Das lässt sich nicht rückgängig machen.</p>
        <p v-if="error" class="rmm-note is-error">{{ error }}</p>
        <div class="rmm-actions">
          <button class="btn btn-sm" :class="choice === 'remove' ? 'btn-danger' : 'btn-primary'" :disabled="busy">{{ choice === 'remove' ? 'App löschen' : 'Speichern' }}</button>
          <button type="button" class="btn btn-ghost btn-sm" @click="$emit('close')">Abbrechen</button>
        </div>
      </div>
    </form>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const GIVEN = { required: 'installiert halten', available: 'anbieten', remove: 'entfernen' }
const props = defineProps({ app: { type: Object, required: true }, base: { type: String, required: true } })
const emit = defineEmits(['close', 'saved'])
const auth = useAuthStore()
const now = props.app.control
const choice = ref(now.lock === 'on' ? 'lock' : now.intent || (now.lock === 'allow' ? 'allow' : ''))
const keep = ref(now.keep)
const busy = ref(false)
const error = ref('')
const choices = computed(() => [
  { key: '', label: 'Keine eigene Vorgabe', text: !now.intent && now.effective ? `Es gilt die Zuweisung aus dem App-Katalog: ${GIVEN[now.effective]}.` : 'Es gelten nur die Richtlinien.' },
  ...(now.limited ? [] : [{ key: 'allow', label: 'Freigeben', text: 'Erlaubt, auch wenn eine Richtlinie sie sperrt. Zeiten der Kindersicherung gelten weiter.' },
  { key: 'lock', label: 'Sperren', text: 'Bleibt grau sichtbar, startet nicht und meldet nichts. Die Daten bleiben. Telefon, Startbildschirm und Tastatur nimmt das Gerät davon aus.' }]),
  { key: 'available', label: 'Zum Laden anbieten', text: 'Steht in „RIMPERIO Verwaltung“ unter Apps. Wer will, lädt sie.' },
  { key: 'required', label: 'Verwalten und installiert halten', text: 'Fehlt sie, fordert RIMPERIO zum Installieren auf. Im App-Katalog lassen sich Einstellungen mitgeben.' },
  ...(props.app.system ? [] : [{ key: 'remove', label: 'Vom Gerät löschen', text: 'Entfernt die App und alles, was sie gespeichert hat.' }]),
])

async function save() {
  busy.value = true
  const body = { intent: ['available', 'required', 'remove'].includes(choice.value) ? choice.value : '', lock: { lock: 'on', allow: 'allow' }[choice.value] || '', keep: choice.value !== 'remove' && keep.value }
  // Anbieten und Installieren heißt auch: benutzen dürfen.
  if (!now.limited && ['available', 'required'].includes(body.intent)) body.lock = 'allow'
  try { emit('saved', await auth.api(`${props.base}/apps/${encodeURIComponent(props.app.identifier)}`, { method: 'PUT', body })) } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<style scoped>
.mac-choice { display: flex; gap: .6rem; align-items: flex-start; padding: .35rem 0; }
.mac-choice input { margin-top: .2rem; }
</style>
