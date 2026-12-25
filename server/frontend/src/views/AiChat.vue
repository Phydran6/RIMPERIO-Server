<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.11.29.05
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - KI-Chat im Browser: der Analyse-Chat aus App und Telegram
                   (Lagebericht + Frage an die eingestellte KI, Belege), mit Nutzungs-
                   limit des Claude-Abos wie in der Claude-App; Auswahl der KI je Frage
                   (automatisch mit Ausweichen, z. B. Claude-Limit -> Ollama, oder eine bestimmte).
     ============================================================================== -->

<template>
  <div class="page chat-page">
    <div class="page-header">
      <div>
        <h1 class="page-title">KI-Chat</h1>
        <p class="page-subtitle">
          Frag RIMPERIO, was los ist. Die KI bekommt einen Lagebericht (Logs, Alarme, Checks, Updates)
          und antwortet mit Belegen.
          <span v-if="chainNames" class="hint">Über: {{ chainNames }}</span>
          <span v-else-if="status?.provider_label" class="hint">Über: {{ status.provider_label }}</span>
        </p>
      </div>
      <div class="flex gap-2">
        <select v-if="(status?.connections || []).length > 1" v-model="connection" class="select" title="Welche KI">
          <option value="">KI: automatisch</option>
          <option v-for="c in status.connections" :key="c.id" :value="c.id">nur {{ c.name }}</option>
        </select>
        <select v-model.number="hours" class="select" title="Zeitraum">
          <option :value="0">Zeitraum aus der Frage</option>
          <option :value="1">letzte Stunde</option>
          <option :value="24">letzte 24 Stunden</option>
          <option :value="168">letzte 7 Tage</option>
        </select>
        <button type="button" class="btn btn-secondary" :disabled="!turns.length || waiting" @click="reset">Neues Gespräch</button>
      </div>
    </div>

    <p v-if="status && !status.allowed" class="alert alert-warning">
      {{ status.reason }}
      <router-link v-if="auth.isAdmin" class="link" to="/ai">KI einrichten</router-link>
    </p>

    <ClaudeLimitBanner :usage="limit" />

    <section class="card chat-card">
      <div ref="scroller" class="chat-log">
        <div v-if="!turns.length" class="chat-empty">
          <p class="hint">Zum Beispiel:</p>
          <div class="flex flex-wrap gap-2">
            <button v-for="s in status?.suggestions || []" :key="s" type="button" class="btn btn-secondary btn-sm"
                    :disabled="!canAsk" @click="send(s)">{{ s }}</button>
          </div>
        </div>

        <div v-for="(turn, i) in turns" :key="i" class="bubble" :class="turn.role">
          <div class="bubble-text">{{ turn.content }}</div>
          <div v-if="turn.meta" class="bubble-meta">
            {{ turn.meta.summary }}<span v-if="turn.meta.duration_seconds"> · {{ turn.meta.duration_seconds }} s</span>
            <span v-if="turn.meta.connection_name"> · {{ turn.meta.connection_name }}</span>
            <span v-if="turn.meta.model"> · {{ turn.meta.model }}</span>
            <div v-if="turn.meta.fallback_note">↪ {{ turn.meta.fallback_note }}</div>
          </div>
          <details v-if="turn.meta?.evidence?.length" class="evidence">
            <summary>Belege ({{ turn.meta.evidence.length }})</summary>
            <ul>
              <li v-for="e in turn.meta.evidence" :key="e.id">
                <code>#{{ e.id }}</code> {{ e.ts ? serverDate(e.ts).toLocaleString('de-DE') : '' }}
                <strong>{{ e.host }}</strong> {{ (e.level || '').toUpperCase() }}: {{ e.text }}
              </li>
            </ul>
          </details>
        </div>

        <div v-if="waiting" class="bubble assistant pending">
          <div class="bubble-text">
            <span class="dots">Denkt nach</span>
            <span v-if="jobSummary" class="hint"> – {{ jobSummary }}</span>
            <span class="hint"> ({{ elapsed }} s)</span>
          </div>
        </div>
        <p v-if="error" class="alert" :class="limit?.limited ? 'alert-warning' : 'alert-danger'">{{ error }}</p>
      </div>

      <form class="chat-input" @submit.prevent="send()">
        <textarea v-model="question" class="textarea" rows="2" :disabled="!canAsk || waiting"
                  :placeholder="limit?.limited ? 'Limit erreicht – ' + (limit.resets_text ? 'wieder ' + limit.resets_text : 'bitte später') : 'Frage stellen …'"
                  @keydown.enter.exact.prevent="send()" />
        <button type="submit" class="btn btn-primary" :disabled="!canAsk || waiting || !question.trim()">Senden</button>
      </form>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import ClaudeLimitBanner from '../components/ClaudeLimitBanner.vue'
import { serverDate } from '../utils/time'

const auth = useAuthStore()
const status = ref(null)
const limit = ref(null)
const turns = ref([])
const question = ref('')
const hours = ref(0)
const connection = ref('')
const chainNames = computed(() => (status.value?.chain || []).map(c => c.name).join(' → '))
const waiting = ref(false)
const error = ref('')
const jobSummary = ref('')
const elapsed = ref(0)
const scroller = ref(null)
let timer = null
let alive = true

// Limit erreicht: wie in der Claude-App erst nach dem Zuruecksetzen wieder fragen -
// es sei denn, eine andere KI springt ein (Server: limited=false) oder ist gewaehlt.
const pickedClaude = computed(() => !connection.value
  || (status.value?.connections || []).find(c => c.id === connection.value)?.provider === 'claude_code')
const limited = computed(() => pickedClaude.value && !!(limit.value?.limited || (connection.value && limit.value?.claude_limited))
  && (!limit.value.resets_at || serverDate(limit.value.resets_at) > new Date()))
const canAsk = computed(() => !!status.value?.allowed && !limited.value)

async function loadStatus() {
  try {
    status.value = await auth.api('/api/app/chat/status')
    limit.value = status.value.limit || null
  } catch (err) {
    error.value = err.message
  }
}

function scrollDown() {
  nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
}

const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms))

async function send(text) {
  const q = (text ?? question.value).trim()
  if (!q || waiting.value || !canAsk.value) return
  error.value = ''
  const history = turns.value.map(t => ({ role: t.role, content: t.content }))
  turns.value.push({ role: 'user', content: q })
  question.value = ''
  waiting.value = true
  elapsed.value = 0
  jobSummary.value = ''
  scrollDown()
  const started = Date.now()
  timer = setInterval(() => { elapsed.value = Math.round((Date.now() - started) / 1000) }, 1000)
  try {
    const body = { question: q, history }
    if (hours.value) body.hours = hours.value
    if (connection.value) body.connection = connection.value
    let job = await auth.api('/api/app/chat/jobs', { method: 'POST', body })
    jobSummary.value = job.summary || ''
    while (alive && job.status === 'running') {
      await sleep(2000)
      job = await auth.api(`/api/app/chat/jobs/${job.job}`)
    }
    if (job.status === 'done') {
      const r = job.result
      turns.value.push({ role: 'assistant', content: r.answer, meta: r })
    } else if (job.status === 'error') {
      if (job.limit) limit.value = job.limit
      throw new Error(job.error)
    }
  } catch (err) {
    error.value = err.message
    // Frage zuruecklegen, damit sie nach einem Fehler nicht neu getippt werden muss.
    if (turns.value.length && turns.value[turns.value.length - 1].role === 'user') {
      question.value = turns.value.pop().content
    }
    await loadStatus()          // Limit erreicht? Dann zeigt der Banner, bis wann.
  } finally {
    clearInterval(timer)
    waiting.value = false
    scrollDown()
  }
}

function reset() {
  turns.value = []
  error.value = ''
}

onMounted(loadStatus)
onBeforeUnmount(() => { alive = false; clearInterval(timer) })
</script>

<style scoped>
.chat-card {
  display: flex;
  flex-direction: column;
  min-height: 60vh;
}

.chat-log {
  flex: 1;
  overflow-y: auto;
  max-height: 65vh;
  padding: 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.chat-empty {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.bubble {
  max-width: 85%;
  padding: 0.625rem 0.875rem;
  border-radius: var(--radius);
  border: 1px solid var(--color-border);
  font-size: 0.875rem;
}

.bubble.user {
  align-self: flex-end;
  background-color: var(--primary-soft);
  border-color: var(--color-primary);
}

.bubble.assistant {
  align-self: flex-start;
  background-color: var(--color-surface-elevated);
}

.bubble-text {
  white-space: pre-wrap;
  word-break: break-word;
}

.bubble-meta {
  margin-top: 0.375rem;
  font-size: 0.75rem;
  color: var(--color-text-muted);
}

.evidence {
  margin-top: 0.375rem;
  font-size: 0.75rem;
}

.evidence summary {
  cursor: pointer;
  color: var(--color-text-secondary);
}

.evidence ul {
  margin-top: 0.25rem;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.pending .dots::after {
  content: '…';
}

.chat-input {
  display: flex;
  gap: 0.5rem;
  padding: 0.75rem;
  border-top: 1px solid var(--color-border);
  align-items: flex-end;
}

.chat-input .textarea {
  flex: 1;
  resize: vertical;
}
</style>
