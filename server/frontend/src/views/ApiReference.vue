<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.11.30.23.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - API-Referenz: alle Endpunkte aus dem OpenAPI-Schema.

     Die Uebersicht, die man von anderen Systemen kennt (Swagger/"API-Docs"),
     direkt in der Oberflaeche: nach Bereichen gruppiert, durchsuchbar, je
     Endpunkt Parameter, Anfrage-Rumpf, Antworten, curl-Befehl und "Ausprobieren"
     mit der Anmeldung dieser Sitzung. Swagger UI und ReDoc gibt es zusaetzlich
     im neuen Tab (Ticket, eine Minute gueltig).

     Nur fuer Administratoren - das Schema ist ein Lageplan aller Endpunkte.
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">API-Referenz</h2>
        <p class="page-subtitle">
          {{ spec ? `${spec.info?.title} ${spec.info?.version} · ${totalCount} Endpunkte in ${tags.length} Bereichen` : 'Alle Endpunkte des Servers' }}
        </p>
      </div>
      <div class="flex items-center gap-2 flex-wrap">
        <button class="btn btn-secondary btn-sm" @click="openDocs('docs')">
          <AppIcon name="external" :size="15" /> Swagger UI
        </button>
        <button class="btn btn-secondary btn-sm" @click="openDocs('redoc')">
          <AppIcon name="external" :size="15" /> ReDoc
        </button>
        <button class="btn btn-ghost btn-sm" :disabled="!spec" @click="download">
          <AppIcon name="download" :size="15" /> openapi.json
        </button>
      </div>
    </div>

    <p v-if="error" class="note-fail mb-4">{{ error }}</p>

    <!-- Kurz: wie spricht man die API an -->
    <div class="card mb-4">
      <div class="card-body text-sm space-y-2" style="color: var(--color-text-secondary)">
        <p>
          <span class="font-semibold" style="color: var(--color-text-primary)">Basis-Adresse:</span>
          <code class="font-mono">{{ origin }}/api</code> ·
          <span class="font-semibold" style="color: var(--color-text-primary)">Anmeldung:</span>
          <code class="font-mono">POST /api/auth/login</code> (Formular <code>username</code>, <code>password</code>) →
          <code class="font-mono">Authorization: Bearer &lt;access_token&gt;</code>
        </p>
        <p>
          Ohne Anmeldung: <code class="font-mono">GET /api/health</code> und <code class="font-mono">/api/health/ready</code>.
          „Ausprobieren“ schickt die Anfrage mit <em>dieser</em> Sitzung ab – Änderungen wirken echt.
          Zustand der Dienste: <router-link to="/status" class="link">Dienste &amp; Endpunkte</router-link>.
        </p>
      </div>
    </div>

    <!-- Suche und Filter -->
    <div class="filters mb-4">
      <input v-model="query" class="input" type="search" placeholder="Suchen: Pfad, Beschreibung, Bereich …" />
      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="m in METHODS"
          :key="m"
          class="chip"
          :class="{ 'is-on': methods.has(m) }"
          :style="{ '--tone': METHOD_COLORS[m] }"
          @click="toggleMethod(m)"
        >{{ m }}</button>
      </div>
    </div>

    <div v-if="!spec && !error" class="skeleton" style="height: 16rem" />

    <div v-if="spec" class="layout">
      <!-- Bereiche -->
      <nav class="tag-nav">
        <button class="tag-link" :class="{ 'is-on': !activeTag }" @click="activeTag = ''">
          <span>Alle</span><span class="count">{{ filteredCount }}</span>
        </button>
        <button
          v-for="tag in visibleTags"
          :key="tag.name"
          class="tag-link"
          :class="{ 'is-on': activeTag === tag.name }"
          @click="activeTag = tag.name"
        >
          <span class="truncate">{{ tag.name }}</span><span class="count">{{ tag.ops.length }}</span>
        </button>
      </nav>

      <!-- Endpunkte -->
      <div class="min-w-0">
        <p v-if="!visibleTags.length" class="empty-state">Nichts gefunden.</p>
        <section v-for="tag in shownTags" :key="tag.name" class="mb-6">
          <p class="section-title mb-2">{{ tag.name }} <span class="muted font-normal">· {{ tag.ops.length }}</span></p>
          <div class="card ops">
            <div v-for="op in tag.ops" :key="op.key" class="op" :class="{ 'is-open': opened === op.key, deprecated: op.deprecated }">
              <button class="op-head" @click="toggle(op)">
                <span class="method" :style="{ color: METHOD_COLORS[op.method], borderColor: METHOD_COLORS[op.method] }">{{ op.method }}</span>
                <code class="op-path">{{ op.path }}</code>
                <span class="op-summary">{{ op.summary }}</span>
                <span class="flex-1" />
                <AppIcon v-if="op.secured" name="lock" :size="13" class="muted" title="Anmeldung nötig" />
                <AppIcon name="chevronDown" :size="15" class="chevron" :class="{ 'is-open': opened === op.key }" />
              </button>

              <div v-if="opened === op.key" class="op-body">
                <p v-if="op.description" class="op-desc">{{ op.description }}</p>
                <p class="text-xs muted mb-3">
                  {{ op.secured ? 'Anmeldung nötig (Bearer-Token).' : 'Ohne Anmeldung erreichbar.' }}
                  <span v-if="op.operationId"> · operationId <code>{{ op.operationId }}</code></span>
                </p>

                <!-- Parameter -->
                <div v-if="op.params.length" class="mb-3">
                  <p class="sub-title">Parameter</p>
                  <div class="table-wrap">
                    <table class="table text-sm">
                      <thead><tr><th>Name</th><th>Ort</th><th>Typ</th><th>Wert</th></tr></thead>
                      <tbody>
                        <tr v-for="p in op.params" :key="p.in + p.name">
                          <td>
                            <code>{{ p.name }}</code><span v-if="p.required" class="req">*</span>
                            <p v-if="p.description" class="text-xs muted">{{ p.description }}</p>
                          </td>
                          <td class="muted">{{ p.in }}</td>
                          <td class="muted"><code>{{ typeOf(p.schema) }}</code></td>
                          <td>
                            <input v-model="form.params[p.in + ':' + p.name]" class="input input-sm" :placeholder="placeholderOf(p)" />
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <!-- Rumpf -->
                <div v-if="op.body" class="mb-3">
                  <p class="sub-title">Anfrage-Rumpf <span class="font-normal normal-case">({{ op.body.contentType }})</span></p>
                  <textarea v-if="op.body.isJson" v-model="form.body" class="textarea font-mono text-xs" rows="8" spellcheck="false" />
                  <p v-else class="text-xs muted">Formular/Datei – bitte per curl oder Swagger UI senden. Felder: <code>{{ op.body.fields.join(', ') || '–' }}</code></p>
                </div>

                <!-- Antworten -->
                <div v-if="op.responses.length" class="mb-3">
                  <p class="sub-title">Antworten</p>
                  <ul class="text-sm space-y-1">
                    <li v-for="r in op.responses" :key="r.code">
                      <span class="font-mono font-semibold" :style="{ color: r.code.startsWith('2') ? 'var(--color-success)' : 'var(--color-warning)' }">{{ r.code }}</span>
                      <span class="muted"> {{ r.description }}</span>
                      <code v-if="r.schema" class="muted"> · {{ r.schema }}</code>
                    </li>
                  </ul>
                </div>

                <!-- Ausprobieren -->
                <div class="flex flex-wrap items-center gap-2">
                  <button class="btn btn-primary btn-sm" :disabled="busy || (op.body && !op.body.isJson)" @click="send(op)">
                    <AppIcon :name="busy ? 'refresh' : 'play'" :size="14" :class="busy ? 'spin' : ''" />
                    Ausprobieren
                  </button>
                  <button class="btn btn-secondary btn-sm" @click="copyCurl(op)">
                    <AppIcon :name="copied ? 'check' : 'copy'" :size="14" /> curl kopieren
                  </button>
                  <code class="text-xs muted url-preview">{{ buildUrl(op) }}</code>
                </div>
                <p v-if="missing(op).length" class="text-xs mt-1" style="color: var(--color-warning)">
                  Pflichtfeld fehlt: {{ missing(op).join(', ') }}
                </p>

                <div v-if="result" class="result" :class="result.ok ? 'is-ok' : 'is-bad'">
                  <div class="result-head">
                    <span class="font-semibold">{{ result.status ? `HTTP ${result.status}` : 'Keine Antwort' }}</span>
                    <span class="text-xs">{{ result.ms }} ms</span>
                    <span class="flex-1" />
                    <button class="btn btn-ghost btn-sm" @click="result = null"><AppIcon name="close" :size="13" /></button>
                  </div>
                  <p v-if="result.error" class="px-3 py-2 text-sm" style="color: var(--color-danger)">{{ result.error }}</p>
                  <pre v-if="result.body" class="result-body">{{ result.body }}</pre>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { copyText, METHOD_COLORS, sendRequest } from '../utils/httpProbe'

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']

const auth = useAuthStore()
const route = useRoute()
const origin = window.location.origin
const spec = ref(null)
const error = ref('')
const query = ref(String(route.query.q || ''))
const methods = ref(new Set())
const activeTag = ref('')
const opened = ref('')
const busy = ref(false)
const result = ref(null)
const copied = ref(false)
const form = reactive({ params: {}, body: '' })

// ---------------------------------------------------------------------------
// Schema aufbereiten
// ---------------------------------------------------------------------------
function resolve(schema, depth = 0) {
  if (!schema || depth > 6) return schema || {}
  if (schema.$ref) {
    const name = schema.$ref.split('/').pop()
    return resolve(spec.value?.components?.schemas?.[name], depth + 1)
  }
  return schema
}

function refName(schema) {
  if (!schema) return ''
  if (schema.$ref) return schema.$ref.split('/').pop()
  if (schema.type === 'array' && schema.items?.$ref) return `${schema.items.$ref.split('/').pop()}[]`
  return ''
}

function typeOf(schema) {
  const s = resolve(schema)
  if (s.anyOf) return s.anyOf.map(typeOf).filter(t => t !== 'null').join(' | ') || 'null'
  if (s.enum) return s.enum.join(' | ')
  if (s.type === 'array') return `${typeOf(s.items)}[]`
  return s.format ? `${s.type} (${s.format})` : (s.type || 'any')
}

function example(schema, depth = 0) {
  const s = resolve(schema)
  if (depth > 5) return null
  if (s.example !== undefined) return s.example
  if (s.default !== undefined) return s.default
  if (s.anyOf) return example(s.anyOf.find(x => x.type !== 'null') || s.anyOf[0], depth + 1)
  if (s.allOf) return example(s.allOf[0], depth + 1)
  if (s.enum) return s.enum[0]
  switch (s.type) {
    case 'object': {
      const out = {}
      for (const [k, v] of Object.entries(s.properties || {})) out[k] = example(v, depth + 1)
      return out
    }
    case 'array': return [example(s.items, depth + 1)]
    case 'integer': case 'number': return 0
    case 'boolean': return false
    case 'string':
      if (s.format === 'date-time') return new Date().toISOString()
      return ''
    default:
      return s.properties ? example({ ...s, type: 'object' }, depth) : null
  }
}

const operations = computed(() => {
  if (!spec.value) return []
  const out = []
  const globalSecured = !!spec.value.security?.length
  for (const [path, item] of Object.entries(spec.value.paths || {})) {
    for (const [m, op] of Object.entries(item)) {
      const method = m.toUpperCase()
      if (!METHODS.includes(method)) continue
      const params = [...(item.parameters || []), ...(op.parameters || [])]
      let body = null
      const content = op.requestBody?.content || {}
      const contentType = Object.keys(content)[0]
      if (contentType) {
        const schema = content[contentType].schema
        const resolved = resolve(schema)
        body = {
          contentType,
          isJson: contentType.includes('json'),
          schema,
          fields: Object.keys(resolved.properties || {}),
        }
      }
      out.push({
        key: `${method} ${path}`,
        method, path, op,
        tag: op.tags?.[0] || 'Sonstiges',
        summary: op.summary || '',
        description: op.description || '',
        operationId: op.operationId,
        deprecated: !!op.deprecated,
        secured: op.security ? op.security.length > 0 : globalSecured,
        params,
        body,
        responses: Object.entries(op.responses || {}).map(([code, r]) => ({
          code, description: r.description || '',
          schema: refName(r.content?.['application/json']?.schema),
        })),
      })
    }
  }
  return out
})

const totalCount = computed(() => operations.value.length)

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return operations.value.filter(op => {
    if (methods.value.size && !methods.value.has(op.method)) return false
    if (!q) return true
    return `${op.path} ${op.summary} ${op.description} ${op.tag} ${op.method}`.toLowerCase().includes(q)
  })
})
const filteredCount = computed(() => filtered.value.length)

const tags = computed(() => {
  const map = new Map()
  for (const op of operations.value) if (!map.has(op.tag)) map.set(op.tag, [])
  return [...map.keys()]
})

const visibleTags = computed(() => {
  const map = new Map()
  for (const op of filtered.value) {
    if (!map.has(op.tag)) map.set(op.tag, [])
    map.get(op.tag).push(op)
  }
  return [...map.entries()]
    .map(([name, ops]) => ({ name, ops: ops.sort((a, b) => a.path.localeCompare(b.path) || METHODS.indexOf(a.method) - METHODS.indexOf(b.method)) }))
    .sort((a, b) => a.name.localeCompare(b.name, 'de'))
})
const shownTags = computed(() => activeTag.value
  ? visibleTags.value.filter(t => t.name === activeTag.value)
  : visibleTags.value)

// ---------------------------------------------------------------------------
// Ausprobieren
// ---------------------------------------------------------------------------
function toggle(op) {
  if (opened.value === op.key) { opened.value = ''; return }
  opened.value = op.key
  result.value = null
  form.params = {}
  for (const p of op.params) {
    const def = resolve(p.schema).default
    if (def !== undefined && def !== null) form.params[`${p.in}:${p.name}`] = String(def)
  }
  form.body = op.body?.isJson ? JSON.stringify(example(op.body.schema), null, 2) : ''
}

function placeholderOf(p) {
  const s = resolve(p.schema)
  if (s.enum) return s.enum.join(' | ')
  return p.required ? 'Pflicht' : 'optional'
}

function missing(op) {
  return op.params.filter(p => p.required && !String(form.params[`${p.in}:${p.name}`] ?? '').trim()).map(p => p.name)
}

function buildUrl(op) {
  let path = op.path
  const qs = new URLSearchParams()
  for (const p of op.params) {
    const value = String(form.params[`${p.in}:${p.name}`] ?? '').trim()
    if (p.in === 'path') path = path.replace(`{${p.name}}`, value ? encodeURIComponent(value) : `{${p.name}}`)
    else if (p.in === 'query' && value) qs.append(p.name, value)
  }
  const s = qs.toString()
  return s ? `${path}?${s}` : path
}

function headerParams(op) {
  const headers = {}
  for (const p of op.params) {
    const value = String(form.params[`${p.in}:${p.name}`] ?? '').trim()
    if (p.in === 'header' && value) headers[p.name] = value
  }
  return headers
}

async function send(op) {
  if (missing(op).length) return
  if (op.method !== 'GET' && !window.confirm(`${op.method} ${buildUrl(op)} wirklich abschicken? Das wirkt echt.`)) return
  let body
  if (op.body?.isJson && form.body.trim()) {
    try { JSON.parse(form.body) } catch (e) {
      result.value = { ok: false, status: 0, ms: 0, body: '', error: `Rumpf ist kein gültiges JSON: ${e.message}` }
      return
    }
    body = form.body
  }
  busy.value = true
  result.value = await sendRequest({
    method: op.method, path: buildUrl(op), auth: op.secured ? 'user' : 'none',
    body, headers: headerParams(op),
  }, auth.token)
  busy.value = false
}

async function copyCurl(op) {
  const parts = ['curl -s']
  if (op.method !== 'GET') parts.push(`-X ${op.method}`)
  parts.push(`"${origin}${buildUrl(op)}"`)
  if (op.secured) parts.push('-H "Authorization: Bearer $TOKEN"')
  for (const [k, v] of Object.entries(headerParams(op))) parts.push(`-H "${k}: ${v}"`)
  if (op.body?.isJson && form.body.trim()) {
    parts.push('-H "Content-Type: application/json"')
    parts.push(`-d '${form.body.replace(/\s*\n\s*/g, ' ').replace(/'/g, "'\\''")}'`)
  } else if (op.body) {
    for (const f of op.body.fields) parts.push(`-F "${f}=…"`)
  }
  if (await copyText(parts.join(' \\\n  '))) {
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  }
}

function toggleMethod(m) {
  const next = new Set(methods.value)
  next.has(m) ? next.delete(m) : next.add(m)
  methods.value = next
}

// ---------------------------------------------------------------------------
// Laden, Swagger/ReDoc, Herunterladen
// ---------------------------------------------------------------------------
async function load() {
  try {
    spec.value = await auth.api('/api/openapi.json')
  } catch (e) {
    error.value = `Schema nicht abrufbar: ${e.message}`
  }
}

async function openDocs(kind) {
  const tab = window.open('', '_blank')
  try {
    const ticket = await auth.ticket('api-docs')
    const url = `/api/${kind}?token=${encodeURIComponent(ticket)}`
    if (tab) { tab.opener = null; tab.location.href = url } else window.location.href = url
  } catch (e) {
    tab?.close()
    error.value = e.message
  }
}

function download() {
  const blob = new Blob([JSON.stringify(spec.value, null, 2)], { type: 'application/json' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `rimperio-openapi-${spec.value.info?.version || 'api'}.json`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

onMounted(load)
</script>

<style scoped>
.muted { color: var(--color-text-muted); }

.note-fail {
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius);
  background-color: var(--danger-soft);
  color: var(--color-danger);
  font-size: 0.875rem;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

.filters .input { flex: 1; min-width: 14rem; }

.chip {
  padding: 0.25rem 0.625rem;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-full);
  font-family: var(--font-mono);
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--color-text-muted);
}

.chip.is-on {
  border-color: var(--tone);
  color: var(--tone);
  background-color: var(--hover-surface);
}

.layout {
  display: grid;
  grid-template-columns: 14rem minmax(0, 1fr);
  gap: 1.25rem;
  align-items: start;
}

.tag-nav {
  position: sticky;
  top: calc(var(--header-height, 3.5rem) + 1rem);
  display: flex;
  flex-direction: column;
  gap: 0.125rem;
  max-height: calc(100vh - 8rem);
  overflow-y: auto;
}

.tag-link {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.375rem 0.625rem;
  border-radius: var(--radius);
  font-size: 0.8125rem;
  text-align: left;
  color: var(--color-text-secondary);
}

.tag-link:hover { background-color: var(--hover-surface); }
.tag-link.is-on { background-color: var(--primary-soft); color: var(--color-primary); font-weight: 600; }
.count { font-size: 0.75rem; color: var(--color-text-muted); font-variant-numeric: tabular-nums; }

.ops { overflow: hidden; }
.op + .op { border-top: 1px solid var(--color-border); }
.op.deprecated .op-path { text-decoration: line-through; }

.op-head {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  width: 100%;
  padding: 0.5rem 0.75rem;
  text-align: left;
}

.op-head:hover, .op.is-open .op-head { background-color: var(--hover-surface); }

.method {
  flex-shrink: 0;
  min-width: 3.5rem;
  padding: 0.0625rem 0.375rem;
  border: 1px solid;
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 0.6875rem;
  font-weight: 700;
  text-align: center;
}

.op-path {
  font-family: var(--font-mono);
  font-size: 0.8125rem;
  color: var(--color-text-primary);
  overflow-wrap: anywhere;
}

.op-summary {
  font-size: 0.8125rem;
  color: var(--color-text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.chevron { flex-shrink: 0; color: var(--color-text-muted); transition: transform var(--duration) var(--ease); }
.chevron.is-open { transform: rotate(180deg); }

.op-body {
  padding: 0.75rem 1rem 1rem;
  border-top: 1px solid var(--color-border);
}

.op-desc {
  margin-bottom: 0.5rem;
  font-size: 0.875rem;
  white-space: pre-line;
  color: var(--color-text-secondary);
}

.sub-title {
  margin-bottom: 0.375rem;
  font-size: 0.6875rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--color-text-muted);
}

.table-wrap { overflow-x: auto; }
.req { color: var(--color-danger); margin-left: 0.125rem; }
.input-sm { padding: 0.25rem 0.5rem; font-size: 0.8125rem; min-width: 8rem; }

.url-preview { overflow-wrap: anywhere; }

.result {
  margin-top: 0.75rem;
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
  border-bottom: 1px solid var(--color-border);
  font-size: 0.8125rem;
}

.result.is-ok .result-head > span:first-child { color: var(--color-success); }
.result.is-bad .result-head > span:first-child { color: var(--color-danger); }

.result-body {
  max-height: 24rem;
  margin: 0;
  padding: 0.625rem 0.75rem;
  overflow: auto;
  font-family: var(--font-mono);
  font-size: 0.75rem;
  white-space: pre-wrap;
  word-break: break-word;
}

.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 900px) {
  .layout { grid-template-columns: 1fr; }
  .tag-nav {
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
    max-height: none;
  }
}
</style>
