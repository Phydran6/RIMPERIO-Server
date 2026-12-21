<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.21.10.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Automatisierung -> KI-Auswertung: Haupt-KI waehlen, testen, fragen;
                   Claude-Abo per Anmelde-Assistent (ClaudeAboCard) mit Token-Ablauf und Limit;
                   weitere KIs (AiConnectionEditor), je Bereich KI + Ausweichen + Anweisung.
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">{{ t('ai.title') }}</h1>
        <p class="page-subtitle">{{ t('ai.intro') }}</p>
      </div>
    </div>

    <p v-if="error" class="alert alert-danger">{{ error }}</p>
    <p v-if="message" class="alert alert-success">{{ message }}</p>

    <!-- ========================================================== Weg waehlen -->
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">Haupt-KI</h2>
      </div>
      <div class="card-body space-y-4">
        <p class="hint">Die KI, die alle Bereiche fragt, solange unten nichts anderes zugeordnet ist. Weitere KIs
          (z. B. Ollama als Ausweich, wenn das Claude-Limit erreicht ist) richtest du weiter unten ein.</p>
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label">Name <span class="hint">(optional)</span></label>
            <input v-model="config.name" type="text" class="input" maxlength="60" :placeholder="(current?.label || '').split(' —')[0]">
          </div>
        </div>
        <div class="provider-grid">
          <label
            v-for="option in providers"
            :key="option.id"
            class="provider"
            :class="{ 'is-picked': config.provider === option.id }"
          >
            <input v-model="config.provider" type="radio" :value="option.id">
            <span>
              <strong>
                {{ locale === 'en' ? option.label_en : option.label }}
                <!-- Der Unterschied, auf den es bei Logdaten ankommt: bleibt
                     die Auswertung im Haus oder nicht? -->
                <span v-if="option.local" class="badge badge-success ml-1">bleibt im Haus</span>
              </strong>
              <em>{{ option.hint }}</em>
            </span>
          </label>
        </div>

        <p v-if="config.provider !== 'off' && !current?.local" class="alert alert-warning">
          {{ t('ai.dataWarning') }}
        </p>
        <p v-else-if="current?.local" class="alert alert-info">
          Läuft die Gegenstelle in deinem Netz (Open WebUI oder Ollama mit lokalem Modell),
          verlässt keine Logzeile das Haus. Zeigt die Adresse nach außen, gehen die
          ausgewählten Zeilen dorthin.
        </p>

        <!-- Claude-Abo: Anmeldung per Assistent, Token-Ablauf und Nutzungslimit. -->
        <ClaudeAboCard v-if="config.provider === 'claude_code'" :key="'claude-' + claudeKey"
                       :initial="config.claude || null" :has-token="!!config.api_key_set" @saved="claudeSaved" />

        <!-- Nur zeigen, was der gewählte Weg braucht. -->
        <details v-if="config.provider === 'claude_code'" class="manual-token">
          <summary class="hint">Token lieber von Hand einfügen (aus „claude setup-token“)</summary>
          <div class="space-y-1 mt-2">
            <input v-model="apiKey" type="password" class="input" autocomplete="off"
                   :placeholder="config.api_key_set ? t('ai.apiKeyKeep') : 'sk-ant-oat01-…'">
            <p class="hint">{{ current?.key_hint || '' }}</p>
          </div>
        </details>
        <div v-else-if="current?.needs_key || current?.key_optional" class="space-y-1">
          <label class="label">{{ t('ai.apiKey') }} <span v-if="current?.key_optional" class="hint">({{ t('common.optional') }})</span></label>
          <input
            v-model="apiKey"
            type="password"
            class="input"
            autocomplete="off"
            :placeholder="config.api_key_set ? t('ai.apiKeyKeep') : ''"
          >
          <p class="hint">
            {{ config.api_key_set ? t('ai.apiKeySet') : '' }}
            {{ current.key_hint || '' }}
            <a v-if="current.key_url" class="link" :href="$safeUrl(current.key_url)" target="_blank" rel="noopener">
              {{ current.key_url }}
            </a>
          </p>
        </div>

        <div v-if="current?.needs_url" class="space-y-1">
          <label class="label">{{ isN8n ? t('ai.webhookUrl') : 'Adresse' }}</label>
          <input v-model="config.webhook_url" type="url" class="input"
                 :placeholder="current.url_placeholder || current.default_url || 'https://n8n.example.com/webhook/rimperio'">
          <p v-if="!isN8n" class="hint">Wie im Browser – ohne /api oder /v1, das ergänzt RIMPERIO. „localhost“ geht nicht:
            aus Sicht von RIMPERIO ist das der eigene Container – IP oder Namen des KI-Rechners nehmen.</p>
          <label v-if="!isN8n" class="toggle mt-2">
            <input v-model="config.verify_tls" type="checkbox">
            <span>Zertifikat prüfen (aus nur bei selbst signiertem Zertifikat)</span>
          </label>
          <template v-if="isN8n">
            <label class="label mt-2">Kopfzeile <span class="hint">({{ t('common.optional') }}, „Name: Wert“)</span></label>
            <input v-model="config.webhook_header" type="text" class="input" placeholder="X-Auth: geheim">
          </template>
        </div>

        <div v-if="config.provider !== 'off'" class="grid gap-3 sm:grid-cols-2">
          <div v-if="!isN8n">
            <label class="label">{{ t('ai.model') }}</label>
            <!-- Bei Open WebUI hängt hinter der Adresse das, was der Betreiber
                 selbst installiert hat - den Namen kann niemand erraten. Also
                 abfragen statt abtippen lassen. -->
            <div class="flex gap-2">
              <select v-if="models.length && !manualModel" v-model="config.model" class="select">
                <option value="">— Modell wählen —</option>
                <option v-for="entry in models" :key="entry.id" :value="entry.id">{{ entry.label }}</option>
                <option v-if="config.model && !models.some(m => m.id === config.model)" :value="config.model">{{ config.model }} (eingetragen)</option>
              </select>
              <input v-else v-model="config.model" type="text" class="input" :placeholder="current?.default_model || 'Modellname'"
                     list="ai-model-options">
              <button type="button" class="btn btn-secondary btn-sm shrink-0" :disabled="loadingModels" @click="loadModels">
                {{ loadingModels ? '…' : 'Modelle laden' }}
              </button>
            </div>
            <label v-if="models.length" class="toggle mt-1">
              <input v-model="manualModel" type="checkbox"><span>Modellnamen selbst eintragen</span>
            </label>
            <datalist id="ai-model-options">
              <option v-for="entry in models" :key="entry.id" :value="entry.id">{{ entry.label }}</option>
            </datalist>
            <p v-if="modelNote" class="hint">{{ modelNote }}</p>
          </div>
          <div>
            <label class="label">{{ t('ai.maxLogs') }}</label>
            <input v-model.number="config.max_logs" type="number" min="1" :max="limits.max_logs" class="input">
          </div>
        </div>

        <div v-if="config.provider !== 'off'" class="space-y-2">
          <label class="toggle">
            <input v-model="config.include_raw" type="checkbox">
            <span>{{ t('ai.includeRaw') }}</span>
          </label>
          <label class="toggle">
            <input v-model="config.enabled_for_users" type="checkbox">
            <span>{{ t('ai.allowUsers') }}</span>
          </label>
        </div>

        <div class="flex flex-wrap gap-2">
          <button class="btn btn-primary" :disabled="saving" @click="save">
            {{ saving ? t('common.saving') : t('common.save') }}
          </button>
          <button
            class="btn btn-secondary"
            :disabled="testing || config.provider === 'off'"
            @click="test"
          >
            {{ testing ? t('common.loading') : t('ai.testConnection') }}
          </button>
        </div>

        <p v-if="testResult" class="alert" :class="testResult.ok ? 'alert-success' : 'alert-danger'">
          {{ testResult.message }}
          <span v-if="testResult.answer"> — „{{ testResult.answer }}“</span>
        </p>
      </div>
    </section>

    <!-- ======================================================== Weitere KIs -->
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">Weitere KIs</h2>
      </div>
      <div class="card-body space-y-3">
        <p class="hint">Mehrere KIs gleichzeitig: z. B. das Claude-Abo als Haupt-KI und Ollama im eigenen Netz als
          Ausweich. Ist das Claude-Limit erreicht oder eine KI nicht erreichbar, fragt RIMPERIO die nächste.
          Welche KI wofür, legst du unten je Bereich fest.</p>
        <AiConnectionEditor v-for="conn in extraConnections" :key="conn.id || conn._new" :connection="conn"
                            :providers="providers" @saved="connectionSaved" @removed="connectionRemoved(conn, $event)" />
        <button type="button" class="btn btn-secondary btn-sm"
                :disabled="extraConnections.length >= maxConnections || extraConnections.some(c => !c.id)"
                @click="addConnection">+ KI hinzufügen</button>
      </div>
    </section>

    <!-- ================================================= KI und Anweisung je Bereich -->
    <section v-if="available.length" class="card">
      <div class="card-header">
        <h2 class="card-title">KI je Bereich</h2>
      </div>
      <div class="card-body space-y-3">
        <div class="area-box">
          <strong>Ausweichen (allgemein)</strong>
          <p class="hint">Scheitert die erste KI eines Bereichs (Claude-Limit erreicht, Gegenstelle aus, Fehler),
            fragt RIMPERIO diese KIs der Reihe nach. Gilt für alle Bereiche mit „Ausweichen: wie allgemein“.</p>
          <div class="flex flex-wrap gap-3">
            <label v-for="c in available" :key="c.id" class="toggle">
              <input type="checkbox" :checked="fallback.includes(c.id)" @change="toggleFallback(c.id, $event.target.checked)">
              <span>{{ c.name }}<span v-if="fallback.includes(c.id)" class="hint"> ({{ fallback.indexOf(c.id) + 1 }}.)</span></span>
            </label>
          </div>
        </div>

        <p class="hint">Je Bereich: welche KI fragt, worauf ausgewichen wird, und eine Vorlage für die Anweisung
          (Prompt), nach Bedarf anpassbar. Leer = RIMPERIO-Vorgabe. Bei Bereichen mit fester Antwortform (Updates,
          DB-Updates, Logzeile erklären) wird dein Text als zusätzlicher Hinweis angehängt – das Antwortformat
          bleibt, damit RIMPERIO die Antwort lesen kann.</p>
        <div v-for="area in areas" :key="area.id" class="area-box">
          <div class="flex flex-wrap items-center gap-2">
            <strong>{{ area.label }}</strong><span class="hint">{{ area.hint }}</span>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <label class="hint">KI</label>
            <select class="select area-select" :value="route(area.id).primary" @change="setPrimary(area.id, $event.target.value)">
              <option value="">Haupt-KI ({{ config.main_name || '–' }})</option>
              <option v-for="c in available.filter(c => c.id !== 'main')" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
            <label class="hint">Ausweichen</label>
            <select class="select area-select" :value="fallbackChoice(area.id)" @change="setFallback(area.id, $event.target.value)">
              <option value="default">wie allgemein ({{ fallbackNames || 'keine' }})</option>
              <option value="none">nicht ausweichen</option>
              <option v-for="c in available" :key="c.id" :value="c.id">auf {{ c.name }}</option>
            </select>
            <span class="grow" />
            <select class="select area-select" :value="(config.prompt_templates || {})[area.id] || ''" @change="pickTemplate(area.id, $event.target.value)">
              <option value="">Vorlage …</option>
              <option v-for="tpl in templates[area.id] || []" :key="tpl.id" :value="tpl.id">{{ tpl.label }}</option>
            </select>
          </div>
          <p class="hint">Fragt: {{ chainText(area.id) }}</p>
          <textarea v-model="prompts[area.id]" class="textarea" rows="3"
                    :placeholder="area.id === 'log_analysis' ? defaultPrompt : 'Vorgabe von RIMPERIO – hier optional eigene Hinweise ergänzen'"></textarea>
        </div>
        <div class="flex flex-wrap gap-2">
          <button class="btn btn-primary" :disabled="savingAreas" @click="saveAreas">
            {{ savingAreas ? t('common.saving') : t('common.save') }}
          </button>
        </div>
        <p v-if="areasMessage" class="alert" :class="areasError ? 'alert-danger' : 'alert-success'">{{ areasMessage }}</p>
      </div>
    </section>

    <!-- ============================================================== Fragen -->
    <section v-if="available.length" class="card">
      <div class="card-header">
        <h2 class="card-title">{{ t('ai.ask') }}</h2>
      </div>
      <div class="card-body space-y-3">
        <div>
          <label class="label">{{ t('ai.question') }}</label>
          <input v-model="question" type="text" class="input"
                 placeholder="Was ist heute Nacht auf srv01 schiefgelaufen?">
        </div>

        <div class="grid gap-3 sm:grid-cols-4">
          <div>
            <label class="label">KI</label>
            <select v-model="ask.connection" class="select">
              <option value="">Automatisch ({{ chainText('log_analysis') }})</option>
              <option v-for="c in available" :key="c.id" :value="c.id">nur {{ c.name }}</option>
            </select>
          </div>
          <div>
            <label class="label">Host</label>
            <input v-model="ask.hostname" type="text" class="input">
          </div>
          <div>
            <label class="label">Ab Schweregrad</label>
            <select v-model="ask.min_severity" class="select">
              <option value="">{{ t('common.none') }}</option>
              <option value="error">error</option>
              <option value="warning">warning</option>
              <option value="critical">critical</option>
            </select>
          </div>
          <div>
            <label class="label">Zeitraum (Stunden)</label>
            <input v-model.number="ask.hours" type="number" min="1" max="720" class="input">
          </div>
        </div>

        <div class="flex flex-wrap gap-2">
          <button class="btn btn-ghost" :disabled="busy" @click="preview">{{ t('ai.preview') }}</button>
          <button class="btn btn-primary" :disabled="busy" @click="analyze">
            {{ busy ? t('common.loading') : t('ai.ask') }}
          </button>
        </div>

        <div v-if="previewData" class="preview-box">
          <p class="hint">
            {{ previewData.count }} Zeilen · {{ previewData.characters }} Zeichen ·
            ca. {{ previewData.approx_tokens }} Token → {{ previewData.target }}
          </p>
          <pre class="preview-text">{{ previewData.sample }}</pre>
        </div>

        <div v-if="answer" class="answer-box">
          <p class="hint">
            {{ answer.connection_name || answer.provider }} · {{ answer.model }} · {{ answer.logs_sent }} Zeilen ·
            {{ answer.duration_seconds }}s
          </p>
          <p v-if="answer.fallback_note" class="hint">↪ {{ answer.fallback_note }}</p>
          <p class="answer-text">{{ answer.answer }}</p>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { useI18n } from '../i18n'
import ClaudeAboCard from '../components/ClaudeAboCard.vue'
import AiConnectionEditor from '../components/AiConnectionEditor.vue'

const auth = useAuthStore()
const { t, locale } = useI18n()

const config = ref({ provider: 'off', max_logs: 100 })
const providers = ref([])
const models = ref([])
const modelNote = ref('')
const loadingModels = ref(false)
const limits = ref({ max_logs: 500 })
const defaultPrompt = ref('')
const apiKey = ref('')
const areas = ref([])
const templates = ref({})
const prompts = ref({})
const manualModel = ref(false)
const claudeKey = ref(0)

// ------------------------------------------------------------ mehrere KIs
const extraConnections = ref([])
const maxConnections = ref(10)
const routing = ref({})
const fallback = ref([])
const savingAreas = ref(false)
const areasMessage = ref('')
const areasError = ref(false)
let newCounter = 0

const available = computed(() => config.value.available || [])
const nameOf = (id) => (available.value.find(c => c.id === id) || {}).name || ''
const fallbackNames = computed(() => fallback.value.map(nameOf).filter(Boolean).join(' → '))

function applyConfig(cfg) {
  config.value = { ...config.value, ...cfg }
  const pending = extraConnections.value.filter(c => !c.id)
  extraConnections.value = [...(cfg.connections || []), ...pending]
  routing.value = JSON.parse(JSON.stringify(cfg.routing || {}))
  fallback.value = [...(cfg.fallback || [])]
}

function addConnection() {
  extraConnections.value.push({ _new: ++newCounter, id: '', name: '', provider: 'ollama', model: '',
    webhook_url: '', webhook_header: '', verify_tls: true })
}
function connectionSaved(data) {
  extraConnections.value = extraConnections.value.filter(c => c.id)
  applyConfig(data.config)
}
function connectionRemoved(conn, data) {
  extraConnections.value = extraConnections.value.filter(c => c !== conn)
  if (data?.config) applyConfig(data.config)
}

function route(area) {
  return routing.value[area] || { primary: '', fallback: null }
}
function setPrimary(area, id) {
  routing.value = { ...routing.value, [area]: { ...route(area), primary: id } }
}
function fallbackChoice(area) {
  const fb = route(area).fallback
  if (fb == null) return 'default'
  return fb.length ? fb[0] : 'none'
}
function setFallback(area, choice) {
  const fb = choice === 'default' ? null : choice === 'none' ? [] : [choice]
  routing.value = { ...routing.value, [area]: { ...route(area), fallback: fb } }
}
function toggleFallback(id, on) {
  fallback.value = on ? [...fallback.value.filter(x => x !== id), id] : fallback.value.filter(x => x !== id)
}
// Wie der Server: erste KI des Bereichs (ausgeschaltete fallen weg), dann Ausweichen.
function chainText(area) {
  const r = route(area)
  const ids = [r.primary || 'main', ...(r.fallback == null ? fallback.value : r.fallback)]
  const names = []
  for (const id of ids) {
    const n = nameOf(id)
    if (n && !names.includes(n)) names.push(n)
  }
  if (!names.length && available.value.length) names.push(available.value[0].name)
  return names.join(' → ') || 'keine KI'
}

async function saveAreas() {
  savingAreas.value = true
  areasMessage.value = ''
  areasError.value = false
  try {
    await auth.api('/api/ai/config', { method: 'PUT', body: {
      prompts: { ...prompts.value }, prompt_templates: config.value.prompt_templates || {},
      system_prompt: prompts.value.log_analysis || '' } })
    const data = await auth.api('/api/ai/routing', { method: 'PUT', body: {
      routing: routing.value, fallback: fallback.value } })
    applyConfig(data.config)
    areasMessage.value = t('common.success')
  } catch (err) {
    areasError.value = true
    areasMessage.value = err.message
  } finally {
    savingAreas.value = false
  }
}

// Assistent fertig: Server hat Weg, Token und Modell schon gespeichert.
function claudeSaved(data) {
  if (data?.config) applyConfig(data.config)
  if (data?.test) testResult.value = data.test
  apiKey.value = ''
}
watch(() => config.value.provider, (now, before) => { if (before && now !== before) { models.value = []; modelNote.value = ''; manualModel.value = false } })
const isN8n = computed(() => ['n8n_external', 'n8n_local'].includes(config.value.provider))

function pickTemplate(area, id) {
  const tpl = (templates.value[area] || []).find(x => x.id === id)
  config.value.prompt_templates = { ...(config.value.prompt_templates || {}), [area]: id }
  if (tpl) prompts.value = { ...prompts.value, [area]: tpl.text }
}

const saving = ref(false)
const testing = ref(false)
const busy = ref(false)
const error = ref('')
const message = ref('')
const testResult = ref(null)

const question = ref('')
const ask = ref({ hostname: '', min_severity: '', hours: 24, connection: '' })
const previewData = ref(null)
const answer = ref(null)

const current = computed(() => providers.value.find(p => p.id === config.value.provider))

async function load() {
  try {
    const data = await auth.api('/api/ai/config')
    config.value = data.config
    applyConfig(data.config)
    maxConnections.value = data.max_connections || 10
    providers.value = data.providers
    limits.value = data.limits
    defaultPrompt.value = data.default_system_prompt
    areas.value = data.areas || []
    templates.value = data.templates || {}
    prompts.value = { ...(data.config.prompts || {}) }
    if (!prompts.value.log_analysis && data.config.system_prompt) prompts.value.log_analysis = data.config.system_prompt
    if (config.value.verify_tls === undefined) config.value.verify_tls = true
    if (config.value.provider !== 'off' && !isN8n.value && (config.value.webhook_url || config.value.api_key_set)) loadModels()
  } catch (err) {
    error.value = err.message
  }
}

async function save() {
  saving.value = true
  error.value = ''
  message.value = ''
  try {
    const body = { ...config.value }
    // Leeres Feld heißt "Schlüssel behalten" - deshalb nur mitschicken, wenn
    // wirklich etwas eingetippt wurde.
    if (apiKey.value) body.api_key = apiKey.value
    for (const key of ['api_key_set', 'provider_label', 'connections', 'available', 'routing', 'fallback', 'main_name', 'claude']) delete body[key]
    body.prompts = { ...prompts.value }
    body.system_prompt = prompts.value.log_analysis || ''
    const data = await auth.api('/api/ai/config', { method: 'PUT', body })
    config.value = data.config
    applyConfig(data.config)
    apiKey.value = ''
    claudeKey.value++
    message.value = t('common.success')
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}

/**
 * Holt die Modellliste der eingerichteten Gegenstelle (derzeit Open WebUI).
 *
 * Warum das nicht automatisch passiert: es braucht Adresse UND Schlüssel, und
 * beides ist erst nach dem Speichern hinterlegt. Ein Knopf sagt klarer, was
 * gerade passiert, als eine Abfrage, die im Hintergrund still scheitert.
 */
async function loadModels() {
  loadingModels.value = true
  modelNote.value = ''
  try {
    // Mit den Angaben aus dem Formular - auch bevor gespeichert ist.
    const data = await auth.api('/api/ai/models', { method: 'POST', body: {
      provider: config.value.provider, webhook_url: config.value.webhook_url || '',
      api_key: apiKey.value || '', verify_tls: config.value.verify_tls !== false } })
    models.value = data.models || []
    modelNote.value = data.error
      || (models.value.length ? `${models.value.length} Modell(e) gefunden – bitte eines auswählen.` : '')
    if (models.value.length === 1 && !config.value.model) config.value.model = models.value[0].id
  } catch (err) {
    modelNote.value = err.message
  } finally {
    loadingModels.value = false
  }
}

async function test() {
  testing.value = true
  testResult.value = null
  try {
    testResult.value = await auth.api('/api/ai/test', { method: 'POST' })
  } catch (err) {
    testResult.value = { ok: false, message: err.message }
  } finally {
    testing.value = false
  }
}

function askBody() {
  return {
    question: question.value,
    hostname: ask.value.hostname || null,
    min_severity: ask.value.min_severity || null,
    hours: ask.value.hours,
    connection: ask.value.connection || null,
  }
}

async function preview() {
  busy.value = true
  error.value = ''
  answer.value = null
  try {
    previewData.value = await auth.api('/api/ai/preview', { method: 'POST', body: askBody() })
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function analyze() {
  busy.value = true
  error.value = ''
  previewData.value = null
  try {
    answer.value = await auth.api('/api/ai/analyze', { method: 'POST', body: askBody() })
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.manual-token summary {
  cursor: pointer;
}

.provider-grid {
  display: grid;
  gap: 0.5rem;
}

@media (min-width: 768px) {
  .provider-grid {
    grid-template-columns: 1fr 1fr;
  }
}

.provider {
  display: flex;
  align-items: flex-start;
  gap: 0.625rem;
  padding: 0.75rem;
  border-radius: var(--radius);
  border: 1px solid var(--color-border);
  cursor: pointer;
  font-size: 0.8125rem;
}

.provider:hover {
  background-color: var(--hover-surface);
}

.provider.is-picked {
  border-color: var(--color-primary);
  background-color: var(--primary-soft);
}

.provider input {
  margin-top: 0.1875rem;
  flex-shrink: 0;
}

.provider span {
  display: flex;
  flex-direction: column;
  gap: 0.1875rem;
  min-width: 0;
}

.provider strong {
  color: var(--color-text-primary);
  font-weight: 600;
}

.provider em {
  font-style: normal;
  font-size: 0.6875rem;
  color: var(--color-text-muted);
}

.toggle {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.8125rem;
  color: var(--color-text-secondary);
  cursor: pointer;
}

.preview-box,
.answer-box {
  padding: 0.75rem;
  border-radius: var(--radius);
  border: 1px solid var(--color-border);
  background-color: var(--color-surface-elevated);
}

.preview-text {
  margin-top: 0.5rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.6875rem;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 16rem;
  overflow: auto;
  color: var(--color-text-secondary);
}

.answer-text {
  margin-top: 0.5rem;
  white-space: pre-wrap;
  font-size: 0.875rem;
  color: var(--color-text-primary);
  line-height: 1.6;
}

.alert {
  padding: 0.625rem 0.875rem;
  border-radius: var(--radius);
  font-size: 0.8125rem;
  margin-bottom: 0.75rem;
  border: 1px solid var(--color-border);
}

.alert-danger {
  background-color: var(--danger-soft);
  color: var(--color-danger);
  border-color: var(--color-danger);
}

.alert-success {
  background-color: var(--primary-soft);
  color: var(--color-success);
}

/* Fuer den umgekehrten Fall: die Daten bleiben hier. Das ist eine gute
   Nachricht und soll nicht wie eine Warnung aussehen. */
.alert-info {
  background-color: var(--success-soft);
  color: var(--color-success);
}

.alert-warning {
  background-color: var(--primary-soft);
  color: var(--color-warning);
  border-color: var(--color-warning);
}
.area-box { border: 1px solid var(--color-border); border-radius: .6rem; padding: .7rem; display: flex; flex-direction: column; gap: .5rem; }
.area-select { max-width: 16rem; }
.grow { flex: 1; }
</style>
