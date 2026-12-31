<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Container: wer gehoert wem, und was ist zu aktualisieren.

     Die Seite beantwortet eine einzige Frage, und zwar fuer jeden Container
     einzeln: WIE aktualisiere ich das Ding?

       RIMPERIO selbst   aus dem Quellcode gebaut -> RIMPERIO-Server -> Updates
       Fremde Dienste  fertiges Image aus einer Registry -> hier, auf Knopfdruck
       Andere          laeuft daneben, gehoert nicht dazu -> nur zur Kenntnis

     Vorher hiessen alle Container "rimperio-irgendwas", und damit sah es so aus,
     als gehoerte PostgreSQL zu RIMPERIO. Tut es nicht - und genau diese
     Verwechslung hat dazu gefuehrt, dass fremde Images nie aktualisiert wurden.

     Wie in Open WebUI selbst: je Dienst die laufende und die neueste Version
     samt "Was ist neu?". Das Update laeuft als Auftrag im Hintergrund
     (Sicherung, Image holen, neu erzeugen); die Seite zeigt den Fortschritt
     und darf zwischendurch geschlossen werden.

     "Einstellungen" (nur fremde Dienste) bearbeitet die eigene Compose-Anpassung
     in docker-compose.override.yml: pruefen, speichern, anwenden. Anwenden ist
     ebenfalls ein Auftrag und nimmt sich bei Fehlschlag selbst zurueck
     (backend/app/container_config.py).
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">Container</h2>
        <p class="page-subtitle">
          Was läuft hier — und wie wird welcher Teil aktualisiert?
        </p>
      </div>
      <div class="flex gap-2">
        <button class="btn btn-secondary btn-sm" :disabled="loading" @click="load()">
          <AppIcon name="refresh" :size="16" />
          Neu laden
        </button>
        <button class="btn btn-primary btn-sm" :disabled="checking" @click="check(true)">
          <AppIcon name="download" :size="16" />
          {{ checking ? 'Prüfe Registries…' : 'Auf Updates prüfen' }}
        </button>
      </div>
    </div>
    <LiveStrip area="container" auto />

    <div v-if="error" class="card mb-4" style="border-color: var(--color-danger)">
      <div class="card-body text-sm" style="color: var(--color-danger)">{{ error }}</div>
    </div>

    <div v-if="data && !data.available" class="card mb-4" style="border-color: var(--color-warning)">
      <div class="card-body">
        <p class="font-semibold mb-1" style="color: var(--color-warning)">Kein Zugriff auf den Server</p>
        <p class="text-sm" style="color: var(--color-text-secondary)">{{ data.reason }}</p>
      </div>
    </div>

    <!-- Kurzfassung ganz oben: die eine Zahl, die zählt -->
    <div v-if="summary" class="card mb-4" :style="{ borderColor: pending.length ? 'var(--color-warning)' : 'var(--color-border)' }">
      <div class="card-body flex items-center gap-4">
        <span
          class="stat-icon"
          :style="{
            backgroundColor: pending.length ? 'var(--warning-soft)' : 'var(--success-soft)',
            color: pending.length ? 'var(--color-warning)' : 'var(--color-success)',
          }"
        >
          <AppIcon :name="pending.length ? 'warning' : 'check'" :size="20" />
        </span>
        <div class="min-w-0">
          <p class="font-semibold" style="color: var(--color-text-primary)">{{ summary }}</p>
          <p class="text-sm" style="color: var(--color-text-muted)">
            Geprüft wird direkt bei der Registry — es wird nichts heruntergeladen und
            nichts ausgetauscht. Eingespielt wird erst auf Klick.
          </p>
        </div>
      </div>
    </div>

    <!-- Gruppen: eigen / fremd / andere -->
    <div v-for="group in groups" :key="group.key" class="mb-6">
      <h3 class="section-title">{{ group.title }}</h3>
      <p class="hint mb-3">{{ group.explain }}</p>

      <div v-if="!group.items.length" class="empty-state">
        <p class="empty-state-title">Nichts in dieser Gruppe.</p>
      </div>

      <div v-else class="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <div
          v-for="item in group.items"
          :key="item.name"
          class="card"
          :style="{ borderColor: borderFor(item) }"
        >
          <div class="card-header flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="card-title truncate">{{ item.name }}</p>
              <p class="text-xs mt-0.5" style="color: var(--color-text-muted)">{{ item.role || '—' }}</p>
            </div>
            <span class="badge" :class="item.running ? 'badge-success' : 'badge-warning'">
              {{ item.running ? 'läuft' : item.state }}
            </span>
          </div>

          <div class="card-body space-y-3">
            <dl class="text-sm space-y-1">
              <div class="flex gap-2">
                <dt class="w-24 shrink-0" style="color: var(--color-text-muted)">Image</dt>
                <dd class="min-w-0 break-all" style="color: var(--color-text-secondary)">{{ item.image || '—' }}</dd>
              </div>
              <div class="flex gap-2">
                <dt class="w-24 shrink-0" style="color: var(--color-text-muted)">Update über</dt>
                <dd style="color: var(--color-text-secondary)">
                  <template v-if="item.update_path === 'source'">
                    <router-link to="/updates" class="link">RIMPERIO-Server → Updates</router-link>
                    <span class="hint"> (aus dem Quellcode gebaut)</span>
                  </template>
                  <template v-else>Image aus der Registry</template>
                </dd>
              </div>
              <div v-if="item.status" class="flex gap-2">
                <dt class="w-24 shrink-0" style="color: var(--color-text-muted)">Zustand</dt>
                <dd style="color: var(--color-text-secondary)">{{ item.status }}</dd>
              </div>
            </dl>

            <!-- Version: was läuft, was ist erschienen -->
            <div v-if="versionOf(item)" class="text-sm space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span style="color: var(--color-text-muted)">Version</span>
                <span class="font-medium" style="color: var(--color-text-primary)">
                  {{ versionText(versionOf(item)) }}
                </span>
                <template v-if="versionOf(item).newer">
                  <AppIcon name="chevronRight" :size="14" />
                  <span class="badge badge-warning">{{ versionOf(item).latest }} erschienen</span>
                </template>
                <span v-else-if="versionOf(item).latest && versionOf(item).installed" class="badge badge-success">
                  neueste
                </span>
              </div>
              <p v-if="versionOf(item).release_url" class="text-xs" style="color: var(--color-text-muted)">
                <a :href="versionOf(item).release_url" target="_blank" rel="noopener" class="link">
                  {{ versionOf(item).release_name || 'Veröffentlichungen' }}
                </a>
                <template v-if="versionOf(item).published_at"> · {{ date(versionOf(item).published_at) }}</template>
                <template v-if="versionOf(item).notes">
                  ·
                  <button class="link" @click="toggleNotes(item)">
                    {{ notesOpen[item.component] ? 'Notizen ausblenden' : 'Was ist neu?' }}
                  </button>
                </template>
              </p>
              <pre v-if="notesOpen[item.component]" class="console notes">{{ versionOf(item).notes }}</pre>
            </div>

            <!-- Laufender oder gerade beendeter Auftrag -->
            <div v-if="jobOf(item)" class="rounded p-3 text-sm" :style="jobStyle(jobOf(item))">
              <p class="font-medium flex items-center gap-2" :style="{ color: jobColor(jobOf(item)) }">
                <span v-if="jobOf(item).status === 'running'" class="spinner" />
                {{ jobTitle(jobOf(item)) }}
              </p>
              <p class="text-xs mt-1 break-words" style="color: var(--color-text-secondary)">{{ jobOf(item).message }}</p>
              <p v-if="jobOf(item).pre_backup?.message" class="text-xs mt-1" style="color: var(--color-text-muted)">
                {{ jobOf(item).pre_backup.message }}
              </p>
            </div>

            <!-- Ergebnis der Registry-Abfrage -->
            <div v-if="item.update" class="rounded p-3 text-sm" :style="noteStyle(item)">
              <p v-if="item.update.update_available" class="font-medium" style="color: var(--color-warning)">
                Ein neueres Image liegt bereit{{ versionOf(item)?.newer ? ` (${versionOf(item).latest})` : '' }}.
              </p>
              <p v-else-if="item.update.error" style="color: var(--color-text-muted)">
                {{ item.update.error }}
              </p>
              <p v-else style="color: var(--color-success)">Aktuell.</p>
              <p v-if="item.update.remote_digest" class="text-xs mt-1 break-all" style="color: var(--color-text-muted)">
                Registry: {{ short(item.update.remote_digest) }} ·
                lokal: {{ short(item.update.local_digest) || 'unbekannt' }}
              </p>
            </div>

            <div class="flex flex-wrap gap-2">
              <button
                v-if="item.update_path === 'image' && item.service"
                class="btn btn-primary btn-sm"
                :disabled="busy === item.component || jobOf(item)?.status === 'running'"
                @click="askUpdate(item)"
              >
                <AppIcon name="download" :size="14" />
                {{ jobOf(item)?.status === 'running' || busy === item.component
                  ? 'Läuft…'
                  : (item.update?.update_available ? 'Jetzt aktualisieren' : 'Image holen & neu starten') }}
              </button>
              <button
                v-if="item.service && item.component !== 'backend'"
                class="btn btn-secondary btn-sm"
                :disabled="busy === item.component"
                @click="lifecycle(item, 'restart')"
              >
                <AppIcon name="refresh" :size="14" />
                Neu starten
              </button>
              <button class="btn btn-ghost btn-sm" @click="showLogs(item)">
                <AppIcon name="logs" :size="14" />
                Protokoll
              </button>
              <button
                v-if="item.can_configure"
                class="btn btn-ghost btn-sm"
                :disabled="jobOf(item)?.status === 'running'"
                @click="openConfig(item)"
              >
                <AppIcon name="settings" :size="14" />
                Einstellungen
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Aufräumen -->
    <div class="card">
      <div class="card-header"><p class="card-title">Alte Images wegräumen</p></div>
      <div class="card-body">
        <p class="text-sm mb-3" style="color: var(--color-text-secondary)">
          Nach ein paar Updates liegen die alten Stände als Karteileichen herum und fressen
          genau den Platz, den der Plattenwächter gerade freigeräumt hat. Das hier entfernt
          alle Images, die kein Container mehr benutzt.
        </p>
        <button class="btn btn-secondary btn-sm" :disabled="pruning" @click="prune">
          <AppIcon name="trash" :size="14" />
          {{ pruning ? 'Räume auf…' : 'Ungenutzte Images entfernen' }}
        </button>
        <p v-if="pruneMessage" class="text-sm mt-2" style="color: var(--color-success)">{{ pruneMessage }}</p>
      </div>
    </div>

    <!-- Protokoll eines Containers -->
    <div v-if="logView" class="modal-backdrop" @click.self="logView = null">
      <div class="modal">
        <div class="card-header flex items-center justify-between">
          <p class="card-title">Protokoll: {{ logView.name }}</p>
          <button class="btn-icon" @click="logView = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body">
          <pre class="console">{{ logView.lines.join('\n') || 'Keine Ausgabe.' }}</pre>
        </div>
      </div>
    </div>

    <!-- Compose-Einstellungen eines fremden Dienstes -->
    <div v-if="cfg" class="modal-backdrop" @click.self="closeConfig">
      <div class="modal cfg-modal">
        <div class="card-header flex items-center justify-between">
          <p class="card-title">Einstellungen: {{ cfg.name }}</p>
          <button class="btn-icon" aria-label="Schließen" @click="closeConfig"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body space-y-3">
          <p v-if="cfg.loading" class="text-sm" style="color: var(--color-text-muted)">Lese die Einstellungen …</p>
          <template v-else-if="cfg.data">
            <p class="text-sm" style="color: var(--color-text-secondary)">
              Was hier steht, legt der Server in <code>{{ cfg.data.file }}</code> über die Grundeinstellung
              von „{{ cfg.data.service }}“. Server-Updates lassen die Datei unangetastet.
            </p>
            <div class="flex gap-2">
              <button class="btn btn-sm" :class="cfg.tab === 'edit' ? 'btn-primary' : 'btn-secondary'" @click="cfg.tab = 'edit'">
                Anpassung{{ cfg.data.customized ? '' : ' (keine)' }}<span v-if="cfgDirty" class="cfg-dirty">●</span>
              </button>
              <button class="btn btn-sm" :class="cfg.tab === 'effective' ? 'btn-primary' : 'btn-secondary'" @click="cfg.tab = 'effective'">
                Wirksam
              </button>
            </div>

            <template v-if="cfg.tab === 'effective'">
              <pre class="console">{{ cfg.data.effective || cfg.data.effective_error || 'Keine Angabe.' }}</pre>
              <p class="hint">Grundeinstellung und Anpassung zusammen, Passwörter verdeckt. Werte wie ${DB_PASSWORD} kommen aus der .env.</p>
            </template>
            <template v-else>
              <textarea
                v-model="cfg.text"
                class="cfg-text"
                spellcheck="false"
                wrap="off"
                :disabled="cfg.busy"
                @keydown.tab.prevent="cfgTab"
              />
              <div v-if="cfg.result" class="rounded p-3 text-sm"
                :style="{ backgroundColor: cfg.result.ok ? 'var(--success-soft)' : 'var(--danger-soft)' }">
                <p class="whitespace-pre-wrap break-words"
                  :style="{ color: cfg.result.ok ? 'var(--color-success)' : 'var(--color-danger)' }">{{ cfg.result.message }}</p>
              </div>
              <ul class="text-xs space-y-1" style="color: var(--color-text-muted)">
                <li v-for="hint in cfg.data.hints || []" :key="hint">{{ hint }}</li>
              </ul>
              <div class="flex flex-wrap items-center gap-2">
                <button class="btn btn-secondary btn-sm" :disabled="cfg.busy" @click="checkConfig">Prüfen</button>
                <button
                  v-if="cfg.data.customized"
                  class="btn btn-ghost btn-sm"
                  style="color: var(--color-danger)"
                  :disabled="cfg.busy"
                  @click="saveConfig(true, '')"
                >
                  Anpassungen entfernen
                </button>
                <span class="flex-1" />
                <button class="btn btn-secondary btn-sm" :disabled="cfg.busy" @click="saveConfig(false)">Nur speichern</button>
                <button class="btn btn-primary btn-sm" :disabled="cfg.busy" @click="saveConfig(true)">
                  {{ cfg.busy ? 'Läuft …' : 'Speichern und anwenden' }}
                </button>
              </div>
            </template>
          </template>
          <p v-else-if="cfg.error" class="text-sm" style="color: var(--color-danger)">{{ cfg.error }}</p>
        </div>
      </div>
    </div>

    <!-- Sicherungsfrage vor dem Austausch -->
    <BackupPrompt
      :open="promptOpen"
      :operation="promptOperation"
      :warning="promptWarning"
      :scopes="backupScopes"
      @confirm="runUpdate"
      @cancel="promptOpen = false"
    />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import LiveStrip from '../components/LiveStrip.vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import BackupPrompt from '../components/BackupPrompt.vue'
import { serverDate } from '../utils/time'

const auth = useAuthStore()

const data = ref(null)
const loading = ref(false)
const checking = ref(false)
const busy = ref('')
const error = ref('')
const pruning = ref(false)
const pruneMessage = ref('')
const logView = ref(null)

const promptOpen = ref(false)
const promptOperation = ref('')
const promptWarning = ref('')
const pendingTarget = ref(null)
const backupScopes = ref([])

const jobList = ref([])
const notesOpen = ref({})
let jobTimer = null

const groups = computed(() => data.value?.groups || [])
const pending = computed(() => data.value?.updates_pending || [])
const summary = computed(() => data.value?.summary || '')

function short(digest) {
  if (!digest) return ''
  return digest.replace('sha256:', '').slice(0, 12)
}

function date(value) {
  try { return serverDate(value).toLocaleDateString('de-DE') } catch { return value }
}

function versionOf(item) {
  const v = item.version
  if (!v || !(v.installed || v.latest || v.release_url || v.build_date)) return null
  return v
}

// Images ohne Versionsnummer (docker-proxy: "nightly"): Baudatum statt "unbekannt".
function versionText(v) {
  const text = v.installed || (v.build_date ? `Stand ${date(v.build_date)}` : 'unbekannt')
  return v.base ? `${text} (${v.base})` : text
}

function toggleNotes(item) {
  notesOpen.value = { ...notesOpen.value, [item.component]: !notesOpen.value[item.component] }
}

function jobOf(item) {
  return jobList.value.find((j) => j.component === item.component) || null
}

function jobTitle(job) {
  const config = job.kind === 'config'
  if (job.status === 'running') {
    if (job.step === 'backup') return 'Sicherung läuft…'
    return config ? 'Einstellung wird angewendet…' : 'Update läuft…'
  }
  if (job.status === 'done') return config ? 'Einstellung übernommen' : 'Update fertig'
  return config ? 'Einstellung nicht übernommen' : 'Update fehlgeschlagen'
}

function jobColor(job) {
  if (job.status === 'failed') return 'var(--color-danger)'
  return job.status === 'done' ? 'var(--color-success)' : 'var(--color-warning)'
}

function jobStyle(job) {
  return { backgroundColor: job.status === 'failed' ? 'var(--danger-soft)' : 'var(--color-surface-elevated)' }
}

function setJobs(list) {
  const before = jobList.value
  jobList.value = list || []
  const running = jobList.value.some((j) => j.status === 'running')
  if (running && !jobTimer) jobTimer = setInterval(pollJobs, 3000)
  if (!running && jobTimer) { clearInterval(jobTimer); jobTimer = null }
  // Gerade fertig geworden: Stand neu holen (neue Version, neuer Abdruck).
  const finished = jobList.value.some((j) => j.status !== 'running'
    && before.some((b) => b.component === j.component && b.status === 'running'))
  if (finished) check(true)
}

async function pollJobs() {
  try {
    const result = await auth.api('/api/containers/jobs')
    setJobs(result.jobs)
  } catch {
    // Waehrend Caddy neu erzeugt wird, ist die Seite kurz nicht erreichbar.
    // Einfach weiter fragen.
  }
}

function borderFor(item) {
  if (item.update?.update_available) return 'var(--color-warning)'
  if (!item.running && item.critical) return 'var(--color-danger)'
  return 'var(--color-border)'
}

function noteStyle(item) {
  if (item.update?.update_available) return { backgroundColor: 'var(--warning-soft)' }
  return { backgroundColor: 'var(--color-surface-elevated)' }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await auth.api('/api/containers')
    setJobs(data.value?.jobs)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function check(force = false) {
  checking.value = true
  error.value = ''
  try {
    data.value = await auth.api(`/api/containers/check${force ? '?force=true' : ''}`, { method: 'POST' })
    setJobs(data.value?.jobs)
  } catch (e) {
    error.value = e.message
  } finally {
    checking.value = false
  }
}

function askUpdate(item) {
  pendingTarget.value = item
  promptOperation.value = `${item.name} auf ein neueres Image heben`
  promptWarning.value = item.critical
    ? 'Dieser Container gehört zum Kern. Während des Austauschs ist RIMPERIO kurz nicht erreichbar.'
    : 'Der Container wird gestoppt, neu erzeugt und wieder gestartet.'
  promptOpen.value = true
}

async function runUpdate(decision) {
  promptOpen.value = false
  const item = pendingTarget.value
  if (!item) return

  busy.value = item.component
  error.value = ''
  try {
    const job = await auth.api(`/api/containers/${item.component}/update`, {
      method: 'POST',
      body: { confirm: item.component, backup: decision },
    })
    setJobs([job, ...jobList.value.filter((j) => j.component !== item.component)])
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = ''
    pendingTarget.value = null
  }
}

async function lifecycle(item, action) {
  busy.value = item.component
  error.value = ''
  try {
    await auth.api(`/api/containers/${item.component}/lifecycle`, {
      method: 'POST',
      body: { action },
    })
    await load()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = ''
  }
}

async function showLogs(item) {
  try {
    const result = await auth.api(`/api/containers/${encodeURIComponent(item.name)}/logs?lines=300`)
    logView.value = { name: item.name, lines: result.lines || [] }
  } catch (e) {
    error.value = e.message
  }
}

// --- Compose-Einstellungen ----------------------------------------------------
const cfg = ref(null)
const cfgDirty = computed(() => !!cfg.value?.data && cfg.value.text !== cfg.value.loaded)

async function openConfig(item) {
  cfg.value = { component: item.component, name: item.name, critical: item.critical, loading: true,
    data: null, error: '', text: '', loaded: '', tab: 'edit', busy: false, result: null }
  try {
    const data = await auth.api(`/api/containers/${encodeURIComponent(item.component)}/config`)
    // Ohne Anpassung steht die Vorlage (nur Kommentare) im Feld - leer
    // gespeichert bleibt es bei der Grundeinstellung.
    const text = data.content || data.template || ''
    Object.assign(cfg.value, { data, text, loaded: text, loading: false })
  } catch (e) {
    Object.assign(cfg.value, { error: e.message, loading: false })
  }
}

function closeConfig() {
  if (cfg.value?.busy) return
  if (cfgDirty.value && !confirm('Ungespeicherte Änderungen verwerfen?')) return
  cfg.value = null
}

function cfgTab(event) {
  const area = event.target
  const { selectionStart: start, selectionEnd: end } = area
  cfg.value.text = cfg.value.text.slice(0, start) + '  ' + cfg.value.text.slice(end)
  requestAnimationFrame(() => { area.selectionStart = area.selectionEnd = start + 2 })
}

async function checkConfig() {
  const c = cfg.value
  c.busy = true
  c.result = null
  try {
    const r = await auth.api(`/api/containers/${encodeURIComponent(c.component)}/config/check`, {
      method: 'POST', body: { content: c.text },
    })
    c.result = { ok: true, message: r.message }
  } catch (e) {
    c.result = { ok: false, message: e.message }
  } finally {
    c.busy = false
  }
}

async function saveConfig(apply, content) {
  const c = cfg.value
  const reset = content !== undefined
  if (apply) {
    const text = [
      reset ? `${c.name} läuft danach wieder mit der Grundeinstellung.`
        : `${c.name} wird mit der neuen Einstellung neu erzeugt.`,
      'Läuft der Dienst danach nicht sauber, holt der Server den alten Stand selbst zurück.',
      c.critical ? 'Gehört zum Kern – RIMPERIO ist dabei kurz nicht erreichbar.' : '',
    ].filter(Boolean).join('\n\n')
    if (!confirm(text)) return
  }
  c.busy = true
  c.result = null
  try {
    const r = await auth.api(`/api/containers/${encodeURIComponent(c.component)}/config`, {
      method: 'PUT', body: { content: reset ? content : c.text, apply },
    })
    if (r.job) {
      setJobs([r.job, ...jobList.value.filter((j) => j.component !== c.component)])
      cfg.value = null
      return
    }
    c.result = { ok: true, message: r.message }
    const data = await auth.api(`/api/containers/${encodeURIComponent(c.component)}/config`)
    const text = data.content || data.template || ''
    Object.assign(c, { data, text, loaded: text })
  } catch (e) {
    c.result = { ok: false, message: e.message }
  } finally {
    if (cfg.value) cfg.value.busy = false
  }
}

async function prune() {
  pruning.value = true
  pruneMessage.value = ''
  error.value = ''
  try {
    const result = await auth.api('/api/containers/prune-images', { method: 'POST' })
    pruneMessage.value = result.message
  } catch (e) {
    error.value = e.message
  } finally {
    pruning.value = false
  }
}

async function loadBackupScopes() {
  try {
    const overview = await auth.api('/api/backup/overview')
    backupScopes.value = overview.scopes || []
  } catch {
    // Ohne Bereichsliste bleibt der Dialog benutzbar - er sichert dann den
    // Standardumfang. Kein Grund, die Seite deswegen scheitern zu lassen.
  }
}

onMounted(async () => {
  await load()
  loadBackupScopes()
  // Versionen und Abdrücke aus dem Zwischenspeicher des Servers - schnell,
  // nur beim allerersten Mal fragt er die Registries.
  if (data.value?.available) check(false)
})

onBeforeUnmount(() => {
  if (jobTimer) clearInterval(jobTimer)
})
</script>

<style scoped>
.cfg-modal {
  width: min(960px, 96vw);
  max-width: 96vw;
}

.cfg-text {
  width: 100%;
  height: 45vh;
  min-height: 16rem;
  padding: 0.6rem 0.75rem;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  background-color: var(--color-surface-elevated);
  color: var(--color-text-primary);
  font: 12.5px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: pre;
  overflow: auto;
  resize: vertical;
  tab-size: 2;
}

.cfg-dirty {
  color: var(--color-warning);
  margin-left: 0.3rem;
}

.notes {
  max-height: 16rem;
  margin-top: 0.25rem;
}

.spinner {
  width: 0.8rem;
  height: 0.8rem;
  border-radius: 9999px;
  border: 2px solid currentColor;
  border-right-color: transparent;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.console {
  background-color: var(--color-surface-elevated);
  color: var(--color-text-secondary);
  border-radius: 6px;
  padding: 0.75rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.75rem;
  line-height: 1.5;
  max-height: 60vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
