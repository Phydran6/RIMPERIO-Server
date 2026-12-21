<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.21.10.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Eine weitere KI (neben der Haupt-KI) einrichten: Weg, Adresse,
                   Schluessel, Modell; speichern, testen, entfernen. Z. B. Ollama als Ausweich,
                   wenn das Claude-Abo-Limit erreicht ist.
     ============================================================================== -->

<template>
  <div class="conn-box">
    <div class="flex flex-wrap items-center gap-2">
      <strong>{{ form.name || current?.label?.split(' —')[0] || 'Neue KI' }}</strong>
      <span v-if="current?.local" class="badge badge-success">bleibt im Haus</span>
      <span v-if="!form.id" class="badge">neu</span>
      <span class="grow" />
      <button v-if="form.id" type="button" class="btn btn-ghost btn-sm" @click="open = !open">
        {{ open ? 'Zuklappen' : 'Bearbeiten' }}
      </button>
    </div>
    <p v-if="!open && form.id" class="hint">{{ current?.label }}<span v-if="form.model"> · {{ form.model }}</span>
      <span v-if="form.webhook_url"> · {{ form.webhook_url }}</span></p>

    <div v-if="open" class="space-y-3 mt-2">
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label class="label">Name</label>
          <input v-model="form.name" type="text" class="input" maxlength="60" placeholder="z. B. Ollama im Büro">
        </div>
        <div>
          <label class="label">Weg</label>
          <select v-model="form.provider" class="select">
            <option v-for="p in choices" :key="p.id" :value="p.id">{{ p.label }}</option>
          </select>
        </div>
      </div>
      <p v-if="current?.hint" class="hint">{{ current.hint }}</p>

      <div v-if="current?.needs_url" class="space-y-1">
        <label class="label">{{ isN8n ? 'Webhook-Adresse' : 'Adresse' }}</label>
        <input v-model="form.webhook_url" type="url" class="input"
               :placeholder="current.url_placeholder || current.default_url || 'https://n8n.example.com/webhook/rimperio'">
        <label v-if="!isN8n" class="toggle mt-1">
          <input v-model="form.verify_tls" type="checkbox">
          <span>Zertifikat prüfen (aus nur bei selbst signiertem Zertifikat)</span>
        </label>
        <template v-if="isN8n">
          <label class="label mt-2">Kopfzeile <span class="hint">(optional, „Name: Wert“)</span></label>
          <input v-model="form.webhook_header" type="text" class="input" placeholder="X-Auth: geheim">
        </template>
      </div>

      <div v-if="current?.needs_key || current?.key_optional" class="space-y-1">
        <label class="label">{{ form.provider === 'claude_code' ? 'Token (aus „claude setup-token“)' : 'API-Schlüssel' }}
          <span v-if="current?.key_optional" class="hint">(optional)</span></label>
        <input v-model="apiKey" type="password" class="input" autocomplete="off"
               :placeholder="form.api_key_set && form.provider === savedProvider ? 'Leer lassen = gespeicherten behalten' : ''">
        <p class="hint">{{ current?.key_hint || '' }}
          <a v-if="current?.key_url" class="link" :href="$safeUrl(current.key_url)" target="_blank" rel="noopener">{{ current.key_url }}</a>
        </p>
      </div>

      <div v-if="!isN8n">
        <label class="label">Modell</label>
        <div class="flex gap-2">
          <select v-if="models.length" v-model="form.model" class="select">
            <option value="">— Modell wählen —</option>
            <option v-for="m in models" :key="m.id" :value="m.id">{{ m.label }}</option>
            <option v-if="form.model && !models.some(m => m.id === form.model)" :value="form.model">{{ form.model }} (eingetragen)</option>
          </select>
          <input v-else v-model="form.model" type="text" class="input" :placeholder="current?.default_model || 'Modellname'">
          <button type="button" class="btn btn-secondary btn-sm shrink-0" :disabled="loadingModels" @click="loadModels">
            {{ loadingModels ? '…' : 'Modelle laden' }}
          </button>
        </div>
        <p v-if="modelNote" class="hint">{{ modelNote }}</p>
      </div>

      <div class="flex flex-wrap gap-2">
        <button type="button" class="btn btn-primary btn-sm" :disabled="busy" @click="save">{{ busy ? '…' : 'Speichern' }}</button>
        <button v-if="form.id" type="button" class="btn btn-secondary btn-sm" :disabled="busy" @click="test">Verbindung testen</button>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ form.id ? 'Entfernen' : 'Verwerfen' }}</button>
      </div>
      <p v-if="error" class="alert alert-danger">{{ error }}</p>
      <p v-if="result" class="alert" :class="result.ok ? 'alert-success' : 'alert-danger'">
        {{ result.message }}<span v-if="result.answer"> — „{{ result.answer }}“</span>
      </p>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'

const props = defineProps({
  connection: { type: Object, required: true },
  providers: { type: Array, default: () => [] },
})
const emit = defineEmits(['saved', 'removed'])

const auth = useAuthStore()
const form = ref({ verify_tls: true, provider: 'ollama', ...props.connection })
const savedProvider = ref(props.connection.provider)
const open = ref(!props.connection.id)
const apiKey = ref('')
const models = ref([])
const modelNote = ref('')
const loadingModels = ref(false)
const busy = ref(false)
const error = ref('')
const result = ref(null)

const choices = computed(() => props.providers.filter(p => p.id !== 'off'))
const current = computed(() => props.providers.find(p => p.id === form.value.provider))
const isN8n = computed(() => ['n8n_external', 'n8n_local'].includes(form.value.provider))

watch(() => form.value.provider, (now, before) => {
  if (before && now !== before) {
    models.value = []
    modelNote.value = ''
    form.value.model = current.value?.default_model || ''
  }
})

async function loadModels() {
  loadingModels.value = true
  modelNote.value = ''
  try {
    const data = await auth.api('/api/ai/models', { method: 'POST', body: {
      provider: form.value.provider, webhook_url: form.value.webhook_url || '', api_key: apiKey.value || '',
      verify_tls: form.value.verify_tls !== false, connection: form.value.id || '' } })
    models.value = data.models || []
    modelNote.value = data.error || (models.value.length ? `${models.value.length} Modell(e) gefunden.` : '')
    if (models.value.length === 1 && !form.value.model) form.value.model = models.value[0].id
  } catch (err) {
    modelNote.value = err.message
  } finally {
    loadingModels.value = false
  }
}

async function save() {
  busy.value = true
  error.value = ''
  result.value = null
  try {
    const body = {
      name: form.value.name || '', provider: form.value.provider, model: form.value.model || '',
      webhook_url: form.value.webhook_url || '', webhook_header: form.value.webhook_header || '',
      verify_tls: form.value.verify_tls !== false,
    }
    if (apiKey.value) body.api_key = apiKey.value
    const data = form.value.id
      ? await auth.api(`/api/ai/connections/${form.value.id}`, { method: 'PUT', body })
      : await auth.api('/api/ai/connections', { method: 'POST', body })
    form.value = { ...form.value, ...data.connection }
    savedProvider.value = data.connection.provider
    apiKey.value = ''
    open.value = false
    emit('saved', data)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function test() {
  busy.value = true
  result.value = null
  try {
    result.value = await auth.api(`/api/ai/test?connection=${encodeURIComponent(form.value.id)}`, { method: 'POST' })
  } catch (err) {
    result.value = { ok: false, message: err.message }
  } finally {
    busy.value = false
  }
}

async function remove() {
  if (!form.value.id) { emit('removed', null); return }
  if (!confirm(`„${form.value.name || current.value?.label}“ entfernen? Bereiche, die sie nutzen, fragen dann wieder die Haupt-KI.`)) return
  busy.value = true
  try {
    const data = await auth.api(`/api/ai/connections/${form.value.id}`, { method: 'DELETE' })
    emit('removed', data)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.conn-box { border: 1px solid var(--color-border); border-radius: .6rem; padding: .7rem; }
.grow { flex: 1; }
.toggle { display: flex; align-items: center; gap: .5rem; font-size: .8125rem; color: var(--color-text-secondary); cursor: pointer; }
.alert { padding: .625rem .875rem; border-radius: var(--radius); font-size: .8125rem; border: 1px solid var(--color-border); }
.alert-danger { background-color: var(--danger-soft); color: var(--color-danger); border-color: var(--color-danger); }
.alert-success { background-color: var(--primary-soft); color: var(--color-success); }
</style>
