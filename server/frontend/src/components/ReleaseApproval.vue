<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2027.01.01.20.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Releases mit dem Passkey freigeben: Passkey dafür anlegen (Befehl für die
                   Konsole), wartendes Release mit seinen Änderungen zeigen, freigeben. Die Prüfung
                   macht der Server selbst (docs/security/release-signing.md).
     ============================================================================== -->
<template>
  <section v-if="signing" class="card card-body mb-4" aria-label="Freigabe von Updates">
    <h3 class="section-title">Freigabe</h3>
    <p v-if="error" class="note note-fail" role="alert">{{ error }}</p>
    <p v-if="done" class="note note-ok" role="status">{{ done }}</p>

    <!-- Ein Release ansehen und freigeben -->
    <div v-if="release">
      <p class="lead"><strong>{{ label(release.tag) }}</strong></p>
      <template v-if="release.changes.known">
        <p class="muted">
          {{ release.changes.total }} Commits seit {{ release.product === 'rimperio-mdm' ? 'der letzten Freigabe' : 'dem installierten Stand' }} ·
          <a :href="release.changes.url" target="_blank" rel="noopener">auf GitHub ansehen</a>
        </p>
        <ul v-if="release.changes.commits.length" class="list">
          <li v-for="c in release.changes.commits" :key="c.sha">{{ c.title }} <span class="muted">– {{ c.author }}</span></li>
        </ul>
        <details v-if="release.changes.sensitive.length" class="mt-2">
          <summary>{{ release.changes.sensitive.length }} heikle Dateien (Updates, Rechte, Abhängigkeiten)</summary>
          <ul class="list"><li v-for="f in release.changes.sensitive" :key="f" class="font-mono">{{ f }}</li></ul>
        </details>
        <p v-if="release.changes.files_cut || release.changes.commits_cut" class="note note-warn">
          Das ist nicht alles: So viele Änderungen zeigt GitHub hier nur teilweise. Den Rest bitte auf GitHub ansehen.
        </p>
      </template>
      <p v-else class="muted">Erste Freigabe, darum kein Vergleich. <a :href="release.changes.url" target="_blank" rel="noopener">Stand auf GitHub ansehen</a></p>
      <details class="mt-2">
        <summary>Geprüft: Tag, main, Herkunft von {{ release.files }} Dateien</summary>
        <pre class="manifest">{{ release.manifest }}</pre>
      </details>
      <p class="note note-warn">Hast du dieses Release nicht selbst veranlasst? Dann nicht freigeben und dein GitHub-Konto prüfen.</p>
      <p v-if="!rightOrigin" class="note note-fail">Der Passkey gilt nur unter {{ release.origins.join(', ') }}. Bitte RIMPERIO dort öffnen.</p>
      <div class="actions">
        <button class="btn btn-primary" :disabled="busy || !rightOrigin" @click="approve">
          {{ busy ? 'Moment…' : release.installed || release.product === 'rimperio-mdm' ? 'Mit Passkey freigeben' : 'Freigeben und installieren' }}
        </button>
        <button class="btn btn-secondary" :disabled="busy" @click="release = null">Nicht jetzt</button>
      </div>
    </div>

    <!-- Neuer Passkey: Befehl für die Konsole -->
    <div v-else-if="code">
      <p class="lead">Jetzt einmal auf dem Server bestätigen. Auf der Konsole oder per SSH:</p>
      <pre class="manifest">{{ code.command }}</pre>
      <p class="muted">Der Befehl zeigt danach diesen Fingerabdruck: <span class="font-mono wrap">{{ code.fingerprint }}</span></p>
      <p class="muted">Ab dann nimmt dieser Server nur noch Releases an, die du freigegeben hast.</p>
      <div class="actions">
        <button class="btn btn-primary" @click="copy">{{ copied ? 'Kopiert' : 'Befehl kopieren' }}</button>
        <button class="btn btn-secondary" @click="finishSetup">Fertig</button>
      </div>
    </div>

    <template v-else>
      <template v-if="passkeys.length">
        <div v-for="tag in waiting" :key="tag" class="waiting">
          <span><strong>{{ label(tag) }}</strong> wartet auf deine Freigabe.</span>
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="prepare(tag)">{{ busy ? 'Prüfe…' : 'Ansehen' }}</button>
        </div>
        <div v-if="!signing.verified" class="waiting">
          <span>Der installierte Stand <strong>v{{ version }}</strong> ist noch nicht bestätigt. Bis dahin bekommen die Agents keine Updates.</span>
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="prepare(`v${version}`)">{{ busy ? 'Prüfe…' : 'Bestätigen' }}</button>
        </div>
        <p v-if="!waiting.length && signing.verified" class="muted">Nichts wartet auf deine Freigabe.</p>
        <p v-for="p in passkeys" :key="p.fingerprint" class="muted wrap">Passkey {{ p.name }} ({{ p.rp }}): <span class="font-mono">{{ p.fingerprint }}</span></p>
      </template>
      <p v-else class="muted">
        Updates erst nach deiner Freigabe: RIMPERIO zeigt die Änderungen, du bestätigst am Handy oder PC mit einem Passkey.
        Ohne ihn kommt nichts auf diesen Server, auch nicht über ein gekapertes GitHub-Konto.
      </p>
      <button class="btn btn-secondary btn-sm mt-2" :disabled="busy || !supported" @click="register">
        {{ passkeys.length ? 'Weiteren Passkey anlegen' : 'Passkey für Freigaben anlegen' }}
      </button>
      <p v-if="!supported" class="muted">Passkeys gehen nur über https:// mit gültigem Zertifikat.</p>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { createCredential, describeError, getCredential, isSupported } from '../utils/webauthn'

const props = defineProps({
  signing: { type: Object, default: null },
  unsigned: { type: String, default: null },
  version: { type: String, default: '' },
})
const emit = defineEmits(['changed', 'started'])
const auth = useAuthStore()
const supported = isSupported()
const busy = ref(false)
const error = ref('')
const done = ref('')
const release = ref(null)
const code = ref(null)
const copied = ref(false)
const mdm = ref(null)
const approved = ref([])             // in dieser Sitzung freigegeben; der Server meldet es erst beim nächsten Abruf

const passkeys = computed(() => props.signing?.passkeys || [])
const waiting = computed(() => [props.unsigned, mdm.value].filter(t => t && !approved.value.includes(t)))
const rightOrigin = computed(() => !release.value || release.value.origins.includes(window.location.origin))
const label = (tag) => tag.startsWith('mdm-') ? `RIMPERIO-MDM ${tag.slice(4)}` : `RIMPERIO ${tag}`

async function run(fn) {
  busy.value = true
  error.value = ''
  done.value = ''
  try { await fn() } catch (e) { error.value = describeError(e) } finally { busy.value = false }
}
const post = (path, body) => auth.api(`/api/updates/release/${path}`, { method: 'POST', body })

async function loadPending() {
  try { mdm.value = (await auth.api('/api/updates/release/pending')).mdm } catch { mdm.value = null }
}
watch(() => passkeys.value.length, (n) => { if (n) loadPending() }, { immediate: true })

const register = () => run(async () => {
  const { handle, options } = await post('passkey/options')
  code.value = await post('passkey/code', { handle, credential: await createCredential(options) })
  copied.value = false
})
async function copy() {
  try { await navigator.clipboard.writeText(code.value.command); copied.value = true } catch { error.value = 'Kopieren ging nicht – bitte von Hand markieren.' }
}
function finishSetup() {
  code.value = null
  emit('changed')
}
const prepare = (tag) => run(async () => { release.value = await post('prepare', { tag }) })
const approve = () => run(async () => {
  const { handle, options } = release.value
  // Jede Aufgabe gilt einmal: Nach einem Fehler neu ansehen. Nur der Abbruch am Gerät verbraucht sie nicht.
  const credential = await getCredential(options)
  release.value = null
  const res = await post('approve', { handle, credential })
  approved.value.push(res.tag)
  if (res.started) {
    done.value = `${label(res.tag)} ist freigegeben und wird jetzt installiert.`
    emit('started')
  } else {
    done.value = `${label(res.tag)} ist freigegeben.`
    if (res.error) error.value = `Das Update ist nicht gestartet: ${res.error}`
    emit('changed')
  }
  loadPending()
})
</script>

<style scoped>
.note { margin: 0.625rem 0; padding: 0.5rem 0.75rem; border-radius: var(--radius); font-size: 0.8125rem; }
.note-warn { background-color: var(--warning-soft); color: var(--color-warning); }
.note-fail { background-color: var(--danger-soft); color: var(--color-danger); }
.note-ok { border: 1px solid var(--color-success); color: var(--color-text-secondary); }
.lead { color: var(--color-text); margin-bottom: 0.5rem; }
.muted { color: var(--color-text-muted); font-size: 0.8125rem; margin-top: 0.375rem; }
.list { margin: 0.5rem 0 0 1.125rem; list-style: disc; max-height: 16rem; overflow-y: auto; font-size: 0.8125rem; color: var(--color-text-secondary); }
.list li { overflow-wrap: anywhere; margin-bottom: 0.25rem; }
.manifest { margin-top: 0.5rem; padding: 0.625rem; border: 1px solid var(--color-border); border-radius: var(--radius); font-size: 0.75rem; white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }
.wrap { overflow-wrap: anywhere; }
.waiting { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem; margin-top: 0.5rem; }
.actions { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.75rem; }
summary { cursor: pointer; font-size: 0.8125rem; color: var(--color-text-secondary); }
</style>
