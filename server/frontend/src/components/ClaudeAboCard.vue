<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.11.29.05
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Claude-Abo einrichten ohne Kommandozeile: Anmelde-
                   Assistent (Link -> bei Claude anmelden -> Code einfuegen),
                   Gueltigkeit des Tokens (1 Jahr) und Nutzungslimit.
     ============================================================================== -->

<template>
  <div class="claude-abo space-y-3">
    <!-- Stand: Token und Limit -->
    <div v-if="status && status.token_expires_at" class="token-line" :class="'is-' + status.token_state">
      <strong>{{ stateLabel }}</strong>
      <span>
        gültig bis {{ formatDate(status.token_expires_at) }}
        <template v-if="status.token_days_left >= 0">(noch {{ status.token_days_left }} Tage)</template>
        <template v-if="status.token_estimated"> – Datum geschätzt</template>
      </span>
    </div>
    <p v-if="status?.usage?.auth_error" class="alert alert-danger">
      Claude hat das Token abgelehnt: {{ status.usage.auth_error }} Bitte neu anmelden.
    </p>
    <ClaudeLimitBanner :usage="status?.usage" show-bar />

    <!-- Assistent -->
    <div v-if="step === 'idle'" class="flex flex-wrap gap-2 items-center">
      <button type="button" class="btn btn-primary" :disabled="busy || status?.login_available === false" @click="start">
        {{ busy ? 'Starte …' : (hasToken ? 'Neu anmelden / Token erneuern' : 'Mit Claude-Konto anmelden') }}
      </button>
      <span class="hint">Ohne Kommandozeile – dauert etwa eine Minute.</span>
    </div>
    <p v-if="status?.login_available === false" class="hint">
      Claude Code ist im Backend nicht installiert – RIMPERIO aktualisieren, dann geht die Anmeldung hier.
    </p>

    <ol v-if="step === 'code'" class="steps">
      <li>
        <strong>Bei Claude anmelden:</strong>
        <a class="btn btn-secondary btn-sm ml-1" :href="$safeUrl(url)" target="_blank" rel="noopener">Anmeldeseite öffnen</a>
        <p class="hint">Mit dem Konto, das dein Pro- oder Max-Abo hat. Danach „Autorisieren“ klicken.</p>
      </li>
      <li>
        <strong>Code einfügen,</strong> den Claude danach anzeigt:
        <div class="flex gap-2 mt-1">
          <input v-model="code" type="text" class="input" autocomplete="off" spellcheck="false"
                 placeholder="Code von der Claude-Seite" @keyup.enter="finish">
          <button type="button" class="btn btn-primary shrink-0" :disabled="busy || !code.trim()" @click="finish">
            {{ busy ? 'Prüfe …' : 'Fertig' }}
          </button>
        </div>
      </li>
      <li class="list-none">
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="cancel">Abbrechen</button>
      </li>
    </ol>

    <p v-if="error" class="alert alert-danger">{{ error }}</p>
    <p v-if="done" class="alert" :class="done.ok ? 'alert-success' : 'alert-warning'">
      {{ done.ok ? 'Angemeldet. ' : 'Token gespeichert, aber der Test schlug fehl: ' }}{{ done.message }}
    </p>

    <p class="hint">
      Angemeldet wird direkt bei Anthropic (claude.ai); RIMPERIO bekommt nur das Token, das Claude Code
      daraus erzeugt (gilt ein Jahr, RIMPERIO erinnert 30, 7 und 1 Tag vorher). Nur für dein eigenes Abo
      und deine eigene Nutzung – für Kunden einen API-Schlüssel nehmen.
    </p>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import ClaudeLimitBanner from './ClaudeLimitBanner.vue'
import { serverDate } from '../utils/time'

const props = defineProps({
  // claude-Block aus /api/ai/config (config.claude) - falls schon geladen.
  initial: { type: Object, default: null },
  hasToken: { type: Boolean, default: false },
})
const emit = defineEmits(['saved'])

const auth = useAuthStore()
const status = ref(props.initial)
const step = ref('idle')
const loginId = ref('')
const url = ref('')
const code = ref('')
const busy = ref(false)
const error = ref('')
const done = ref(null)

const stateLabel = computed(() => ({
  ok: 'Token gültig',
  soon: 'Token läuft bald ab',
  expired: 'Token abgelaufen',
  invalid: 'Token ungültig',
}[status.value?.token_state] || 'Token'))

function formatDate(iso) {
  try {
    return serverDate(iso).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' })
  } catch {
    return iso
  }
}

async function refresh() {
  try {
    status.value = await auth.api('/api/ai/claude')
  } catch {
    /* Anzeige ist Beiwerk */
  }
}

async function start() {
  busy.value = true
  error.value = ''
  done.value = null
  try {
    const data = await auth.api('/api/ai/claude-login/start', { method: 'POST' })
    loginId.value = data.login_id
    url.value = data.url
    code.value = ''
    step.value = 'code'
    window.open(data.url, '_blank', 'noopener')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function finish() {
  if (!code.value.trim()) return
  busy.value = true
  error.value = ''
  try {
    const data = await auth.api('/api/ai/claude-login/finish', {
      method: 'POST', body: { login_id: loginId.value, code: code.value.trim() } })
    done.value = data.test
    step.value = 'idle'
    emit('saved', data)
    await refresh()
  } catch (err) {
    error.value = err.message
    // Ein falscher Code beendet die Anmeldung bei Claude Code - neu starten.
    step.value = 'idle'
  } finally {
    busy.value = false
  }
}

async function cancel() {
  try {
    await auth.api('/api/ai/claude-login/cancel', { method: 'POST', body: { login_id: loginId.value } })
  } catch {
    /* egal */
  }
  step.value = 'idle'
}

onMounted(() => { if (!status.value) refresh() })
defineExpose({ refresh })
</script>

<style scoped>
.token-line {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  font-size: 0.8125rem;
  padding: 0.5rem 0.75rem;
  border-radius: var(--radius);
  border: 1px solid var(--color-border);
}

.token-line.is-ok strong {
  color: var(--color-success);
}

.token-line.is-soon strong {
  color: var(--color-warning);
}

.token-line.is-expired strong,
.token-line.is-invalid strong {
  color: var(--color-danger);
}

.steps {
  list-style: decimal;
  padding-left: 1.25rem;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  font-size: 0.875rem;
}
</style>
