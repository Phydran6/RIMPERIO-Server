<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.11.30.23.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Eine Anfrage: Methode, Pfad, Ausfuehren, curl, Antwort.

     Benutzt auf "Dienste & Endpunkte" (Endpunkte und Pruefschritte). Die
     Anfrage geht mit der Anmeldung dieser Sitzung raus, wenn sie eine braucht -
     im curl-Befehl steht dafuer $TOKEN (siehe "Zugangstoken holen").
     ============================================================================== -->

<template>
  <div class="runner">
    <div class="runner-line">
      <span class="method" :style="{ color: methodColor, borderColor: methodColor }">{{ method }}</span>
      <code class="path" :title="fullPath">{{ fullPath }}</code>
      <span v-if="label" class="runner-label">{{ label }}</span>
      <span class="badge" :class="authClass">{{ AUTH_LABEL[request.auth || 'none'] }}</span>
      <span class="flex-1" />
      <a
        v-if="openable"
        :href="fullPath"
        target="_blank"
        rel="noopener"
        class="btn btn-ghost btn-sm"
        title="Im neuen Tab öffnen"
      >
        <AppIcon name="external" :size="14" />
      </a>
      <button
        v-if="runnable"
        class="btn btn-secondary btn-sm"
        :disabled="busy || blockedReason !== ''"
        :title="blockedReason || 'Jetzt aus dem Browser abschicken'"
        @click="run"
      >
        <AppIcon :name="busy ? 'refresh' : 'play'" :size="14" :class="busy ? 'spin' : ''" />
        Ausführen
      </button>
      <button v-if="isHttp" class="btn btn-ghost btn-sm" title="curl-Befehl kopieren" @click="copyCurl">
        <AppIcon :name="copied ? 'check' : 'copy'" :size="14" />
        curl
      </button>
    </div>

    <p v-if="blockedReason && runnable" class="runner-hint">{{ blockedReason }}</p>

    <div v-if="result" class="result" :class="result.ok ? 'is-ok' : 'is-bad'">
      <div class="result-head">
        <span class="font-semibold">
          {{ result.status ? `HTTP ${result.status}` : 'Keine Antwort' }}
          <span v-if="result.statusText" class="font-normal">{{ result.statusText }}</span>
        </span>
        <span class="text-xs">{{ result.ms }} ms</span>
        <span v-if="result.contentType" class="text-xs muted">{{ result.contentType.split(';')[0] }}</span>
        <span class="flex-1" />
        <button class="btn btn-ghost btn-sm" title="Antwort kopieren" @click="copyBody">
          <AppIcon :name="bodyCopied ? 'check' : 'copy'" :size="13" />
        </button>
        <button class="btn btn-ghost btn-sm" title="Schließen" @click="result = null">
          <AppIcon name="close" :size="13" />
        </button>
      </div>
      <p v-if="result.error" class="result-error">{{ result.error }}</p>
      <pre v-if="result.body" class="result-body">{{ result.body }}</pre>
      <p v-if="result.truncated" class="text-xs muted px-3 pb-2">Gekürzt – die vollständige Antwort liefert curl.</p>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from './AppIcon.vue'
import { AUTH_LABEL, curlFor, fill } from '../utils/serviceCatalog'
import { copyText, METHOD_COLORS, sendRequest } from '../utils/httpProbe'

const props = defineProps({
  request: { type: Object, required: true },   // { method, path, auth, body }
  ctx: { type: Object, required: true },       // { origin, host, dir }
  label: { type: String, default: '' },
})

const auth = useAuthStore()
const busy = ref(false)
const result = ref(null)
const copied = ref(false)
const bodyCopied = ref(false)

const method = computed(() => (props.request.method || 'GET').toUpperCase())
const isHttp = computed(() => ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(method.value))
const fullPath = computed(() => fill(props.request.path, props.ctx))
const methodColor = computed(() => METHOD_COLORS[method.value] || 'var(--color-text-muted)')

// Ohne Anmeldung und GET: einfach als Link oeffnen (Monitoring-Adressen).
const openable = computed(() => method.value === 'GET' && (props.request.auth || 'none') === 'none')
const runnable = computed(() => isHttp.value)

const blockedReason = computed(() => {
  const need = props.request.auth || 'none'
  if (need === 'agent') return 'Braucht den Schlüssel eines Agents – nur per curl prüfbar.'
  if (need === 'admin' && !auth.isAdmin) return 'Nur für Administratoren.'
  return ''
})

const authClass = computed(() => ({
  none: 'badge-success',
  user: 'badge-neutral',
  admin: 'badge-warning',
  agent: 'badge-primary',
}[props.request.auth || 'none']))

async function run() {
  if (method.value !== 'GET'
      && !window.confirm(`${method.value} ${fullPath.value} wirklich abschicken?`)) return
  busy.value = true
  result.value = await sendRequest({ ...props.request, path: fullPath.value }, auth.token)
  busy.value = false
}

async function copyCurl() {
  if (await copyText(curlFor(props.request, props.ctx))) {
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  }
}

async function copyBody() {
  if (result.value && await copyText(result.value.body || result.value.error)) {
    bodyCopied.value = true
    setTimeout(() => { bodyCopied.value = false }, 1500)
  }
}
</script>

<style scoped>
.runner-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.375rem 0.5rem;
  min-width: 0;
}

.method {
  flex-shrink: 0;
  min-width: 3.25rem;
  padding: 0.0625rem 0.375rem;
  border: 1px solid;
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 0.6875rem;
  font-weight: 700;
  text-align: center;
}

.path {
  font-family: var(--font-mono);
  font-size: 0.8125rem;
  color: var(--color-text-primary);
  overflow-wrap: anywhere;
  min-width: 0;
}

.runner-label {
  font-size: 0.8125rem;
  color: var(--color-text-muted);
}

.runner-hint {
  margin-top: 0.25rem;
  font-size: 0.75rem;
  color: var(--color-text-muted);
}

.result {
  margin-top: 0.5rem;
  border: 1px solid var(--color-border);
  border-left-width: 3px;
  border-radius: var(--radius);
  background-color: var(--color-surface);
  overflow: hidden;
}

.result.is-ok { border-left-color: var(--color-success); }
.result.is-bad { border-left-color: var(--color-danger); }

.result-head {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  padding: 0.25rem 0.25rem 0.25rem 0.75rem;
  font-size: 0.8125rem;
  border-bottom: 1px solid var(--color-border);
}

.result.is-ok .result-head > span:first-child { color: var(--color-success); }
.result.is-bad .result-head > span:first-child { color: var(--color-danger); }

.result-error {
  padding: 0.5rem 0.75rem;
  font-size: 0.8125rem;
  color: var(--color-danger);
}

.result-body {
  max-height: 20rem;
  margin: 0;
  padding: 0.625rem 0.75rem;
  overflow: auto;
  font-family: var(--font-mono);
  font-size: 0.75rem;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--color-text-primary);
}

.muted { color: var(--color-text-muted); }

.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
