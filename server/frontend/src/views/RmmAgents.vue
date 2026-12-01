<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Fernwartung: Liste der Rechner mit RIMPERIO-Agent
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Rechner</h1>
        <p class="page-subtitle">
          Rechner mit RIMPERIO-Agent: {{ agents.length }} angebunden · {{ online }} online.
          Logs desselben Rechners hängen am selben Gerät.
        </p>
      </div>
      <div class="rmm-actions">
        <button class="btn btn-secondary btn-sm" @click="load"><AppIcon name="refresh" :size="16" /> Aktualisieren</button>
        <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="toggleAdd">
          <AppIcon name="plus" :size="16" /> Agent hinzufügen
        </button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <section v-if="showAdd" class="card mb-4">
      <div class="card-header">
        <h2 class="card-title">Agent hinzufügen</h2>
        <button class="btn-icon" title="Schließen" aria-label="Schließen" @click="showAdd = false"><AppIcon name="close" :size="18" /></button>
      </div>
      <div class="card-body">
        <p class="rmm-muted mb-3">
          RIMPERIO hat dafür eben eine <strong>Einladung</strong> erzeugt (gültig {{ INVITE_DAYS }} Tage, für bis zu
          {{ INVITE_USES }} Rechner) und in die Befehle eingesetzt — einfach kopieren und auf dem Rechner ausführen.
          Ein eigener Schlüssel (etwa der Generalschlüssel) lässt sich unten eintragen.
          Alle Schlüssel: <router-link to="/agent-tokens">Zugangsschlüssel</router-link>.
        </p>
        <div class="agent-key">
          <label class="rmm-muted flex-1">Zugangsschlüssel (automatisch erzeugt, änderbar)
            <input v-model="key" class="input rmm-code" placeholder="wird erzeugt …" />
          </label>
          <button class="btn btn-secondary btn-sm" :disabled="keyBusy" @click="newInvite">{{ keyBusy ? 'Erzeuge…' : 'Neu erzeugen' }}</button>
          <button class="btn btn-secondary btn-sm" :disabled="!key" @click="copy('key', key)">{{ copied === 'key' ? 'Kopiert ✓' : 'Kopieren' }}</button>
        </div>
        <p v-if="keyNote" class="rmm-muted mt-1">{{ keyNote }}</p>
        <template v-for="c in commands" :key="c.id">
          <div class="cmd-head mt-4">
            <h3 class="card-title">{{ c.title }}</h3>
            <button class="btn btn-primary btn-sm" @click="copy(c.id, c.text)">
              <AppIcon :name="copied === c.id ? 'check' : 'copy'" :size="14" /> {{ copied === c.id ? 'Kopiert' : 'Kopieren' }}
            </button>
          </div>
          <pre class="rmm-pre cmd-pre" title="Klicken zum Kopieren" @click="copy(c.id, c.text)">{{ c.text }}</pre>
        </template>
        <div class="cmd-head mt-4">
          <h3 class="card-title">Windows per Active Directory (GPO) – automatisch</h3>
          <button class="btn btn-secondary btn-sm" @click="gpo.open = !gpo.open">{{ gpo.open ? 'Zuklappen' : 'Einrichten' }}</button>
        </div>
        <p class="rmm-muted">
          Für Windows-Server und -Clients in einer Domäne: RIMPERIO baut ein Paket für den Domänencontroller
          (MSI, Startskript, Einrichtungsskript). Das Skript legt dort die Gruppenrichtlinie an und verknüpft sie mit den
          gewählten OUs – danach installiert sich der Agent beim nächsten Start jedes Rechners selbst und hält sich per MSI
          aktuell. Mit eigener Einladung. <a :href="GPO_DOC" target="_blank" rel="noopener">Anleitung</a>
        </p>
        <div v-if="gpo.open" class="rmm-form mt-2">
          <label>Standort<input v-model="gpo.site" class="input" :disabled="gpo.site_from_ad" /></label>
          <label class="pol-check"><input v-model="gpo.site_from_ad" type="checkbox" /> Standort = AD-Standort des Rechners</label>
          <label>Name der GPO<input v-model="gpo.gpo_name" class="input" maxlength="64" /></label>
          <label>Ordner in NETLOGON<input v-model="gpo.share_folder" class="input" maxlength="64" /></label>
          <label>Einladung gültig (Tage)<input v-model.number="gpo.expires_days" type="number" min="1" max="1825" class="input" /></label>
          <label>für bis zu (Rechner)<input v-model.number="gpo.max_uses" type="number" min="1" max="10000" class="input" /></label>
          <details class="is-wide">
            <summary class="rmm-muted" style="cursor:pointer">Erweitert</summary>
            <div class="rmm-form mt-2">
              <label class="is-wide">Nur aus diesen Netzen anmelden (optional)
                <input v-model="gpo.allowed_cidrs" class="input" placeholder="z. B. 10.0.0.0/8, 192.168.0.0/16" /></label>
              <label class="pol-check"><input v-model="gpo.upgrade" type="checkbox" /> ältere Agents beim Start per MSI aktualisieren</label>
              <label class="pol-check"><input v-model="gpo.skip_domain_controllers" type="checkbox" /> Domänencontroller auslassen</label>
              <label class="pol-check"><input v-model="gpo.insecure" type="checkbox" /> Zertifikat nicht prüfen (nur Labor)</label>
            </div>
          </details>
          <p v-if="gpo.error" class="is-wide rmm-note is-error">{{ gpo.error }}</p>
          <p v-if="gpo.notice" class="is-wide rmm-note is-info">{{ gpo.notice }}</p>
          <div class="is-wide rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="gpo.busy" @click="downloadGpo">
              <AppIcon name="download" :size="14" /> {{ gpo.busy ? 'Baue Paket …' : 'GPO-Paket herunterladen' }}
            </button>
          </div>
          <div class="is-wide">
            <div class="cmd-head">
              <span class="rmm-muted">Dann auf dem Domänencontroller (PowerShell als Domänen-Administrator, im entpackten Ordner):</span>
              <button class="btn btn-secondary btn-sm" @click="copy('gpo', cmdGpo)">
                <AppIcon :name="copied === 'gpo' ? 'check' : 'copy'" :size="14" /> {{ copied === 'gpo' ? 'Kopiert' : 'Kopieren' }}
              </button>
            </div>
            <pre class="rmm-pre cmd-pre" title="Klicken zum Kopieren" @click="copy('gpo', cmdGpo)">{{ cmdGpo }}</pre>
            <p class="rmm-muted">
              Ohne <code>-LinkOU</code> fragt das Skript nach den OUs; <code>-ComputerGroup NAME</code> beschränkt auf eine
              AD-Gruppe, <code>-Remove</code> nimmt alles wieder heraus. Die Konfiguration mit der Einladung dürfen nur
              Computerkonten und Administratoren lesen.
            </p>
          </div>
        </div>

        <p class="rmm-muted mt-2">
          Der Agent läuft unter dem Dienstkonto <code>rimperio</code>, <strong>nicht als root</strong>
          (anderes Konto: <code>--user NAME</code>; fehlt es, wird es angelegt). Alles liegt unter
          <code>/opt/RMM/rimperio</code>. Updates und Neustart spielt er über ein festes Hilfsskript per
          <code>sudo</code> ein (<code>--sudo limited</code>, Standard); <code>--sudo full</code> erlaubt
          Befehlen aus der Oberfläche zusätzlich <code>sudo</code>, <code>--sudo none</code> nimmt alle Rechte.
        </p>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <input v-model="filter" class="input" style="max-width: 18rem" placeholder="Suchen (Name, Standort, OS, IP)" />
        <select v-model="site" class="select" style="max-width: 12rem">
          <option value="">Alle Standorte</option>
          <option v-for="s in sites" :key="s" :value="s">{{ s }}</option>
        </select>
      </div>
      <div class="rmm-table-wrap">
        <table class="table table-clickable">
          <thead>
            <tr><th></th><th>Rechner</th><th>Standort</th><th>System</th><th>CPU</th><th>RAM</th><th>Platte</th><th>Zuletzt</th></tr>
          </thead>
          <tbody>
            <tr v-if="!shown.length">
              <td colspan="8" class="rmm-muted" style="text-align:center; padding: 2rem">
                {{ loading ? 'Lade …' : 'Noch keine Rechner. Über „Agent hinzufügen“ den ersten anbinden.' }}
              </td>
            </tr>
            <tr v-for="a in shown" :key="a.agent_uid" @click="$router.push(`/rmm/agents/${a.agent_uid}`)">
              <td><span class="rmm-dot" :class="a.online ? 'is-online' : 'is-offline'" :title="a.online ? 'online' : 'offline'"></span></td>
              <td>
                <strong>{{ a.hostname }}</strong>
                <span v-if="a.uninstall_pending" class="badge badge-warning rmm-badge-removing">wird deinstalliert</span>
                <div class="rmm-muted">{{ a.description || a.local_ip || '' }}</div>
              </td>
              <td>{{ a.site }}</td>
              <td>{{ a.os || PLATFORM_LABEL[a.platform] || '–' }}</td>
              <td :class="loadClass(a.last_cpu)">{{ fmtPct(a.last_cpu) }}</td>
              <td :class="loadClass(a.last_mem)">{{ fmtPct(a.last_mem) }}</td>
              <td :class="loadClass(a.last_disk)">{{ fmtPct(a.last_disk) }}</td>
              <td :title="fmtTime(a.last_seen)">{{ fmtAgo(a.last_seen) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { fmtAgo, fmtPct, fmtTime, loadClass, PLATFORM_LABEL } from '../utils/rmm'

const auth = useAuthStore()
const agents = ref([])
const loading = ref(true)
const error = ref('')
const filter = ref('')
const site = ref('')
const showAdd = ref(false)
const key = ref('')
const keyBusy = ref(false)
const keyNote = ref('')
const copied = ref('')
const INVITE_DAYS = 7
const INVITE_USES = 25
let timer = null

const online = computed(() => agents.value.filter(a => a.online).length)
const sites = computed(() => [...new Set(agents.value.map(a => a.site))].sort())
const shown = computed(() => {
  const f = filter.value.trim().toLowerCase()
  return agents.value.filter(a => (!site.value || a.site === site.value) &&
    (!f || [a.hostname, a.site, a.os, a.local_ip, a.public_ip, a.description]
      .some(v => (v || '').toLowerCase().includes(f))))
})

const server = window.location.origin
const raw = 'https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/agent/installer'
const k = computed(() => key.value.trim() || 'ZUGANGSSCHLÜSSEL')
const cmdWindows = computed(() =>
  `& ([scriptblock]::Create((irm ${raw}/windows/install-agent.ps1))) \`\n  -Server ${server} -Secret ${k.value} -Site Standard`)
const cmdMsi = computed(() =>
  `msiexec /i rimperio-agent.msi SERVER=${server} SECRET=${k.value} SITE=Standard /qn`)
const cmdLinux = computed(() =>
  `curl -sSL ${raw}/linux/install-agent.sh | sudo bash -s -- \\\n  --server ${server} --secret ${k.value} --site Standard --user rimperio`)

const GPO_DOC = 'https://github.com/Phydran6/RIMPERIO-Server/blob/main/docs/rmm/active-directory.md'
const cmdGpo = `Unblock-File .\\*.ps1\n.\\Deploy-RimperioGpo.ps1 -LinkOU 'OU=Server,DC=firma,DC=local','OU=Clients,DC=firma,DC=local'`
const gpo = reactive({
  open: false, busy: false, error: '', notice: '',
  site: 'Standard', site_from_ad: false, gpo_name: 'RIMPERIO Agent', share_folder: 'RIMPERIO',
  expires_days: 365, max_uses: 500, allowed_cidrs: '', upgrade: true, skip_domain_controllers: false, insecure: false,
})

// ZIP fuer den Domaenencontroller (POST /api/rmm/gpo-package) - mit eigener Einladung.
async function downloadGpo() {
  gpo.error = ''
  gpo.notice = ''
  gpo.busy = true
  try {
    const { open, busy, error, notice, ...body } = gpo
    const res = await fetch('/api/rmm/gpo-package', { method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}` },
      body: JSON.stringify({ ...body, server: '' }) })
    if (!res.ok) {
      let m = `HTTP ${res.status}`
      try { const d = (await res.json()).detail; m = typeof d === 'string' ? d : (d?.[0]?.msg || m) } catch { /* Text */ }
      throw new Error(m)
    }
    const name = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'RIMPERIO-GPO.zip'
    const url = URL.createObjectURL(await res.blob())
    const link = document.createElement('a'); link.href = url; link.download = name; document.body.appendChild(link); link.click(); link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
    gpo.notice = `${name} heruntergeladen – auf den Domänencontroller kopieren, entpacken, Skript ausführen.` +
      (res.headers.get('X-Rimperio-Msi') === '0' ? ' Das MSI fehlt im Paket (GitHub nicht erreichbar); das Skript lädt es selbst.' : '')
  } catch (e) {
    gpo.error = e.message
  } finally {
    gpo.busy = false
  }
}

const commands = computed(() => [
  { id: 'win', title: 'Windows (PowerShell als Administrator)', text: cmdWindows.value },
  { id: 'msi', title: 'Windows per MSI (Intune, Softwareverteilung)', text: cmdMsi.value },
  { id: 'linux', title: 'Linux', text: cmdLinux.value },
])

async function toggleAdd() {
  showAdd.value = !showAdd.value
  // Beim Öffnen gleich einen Schlüssel erzeugen - selbst ausdenken muss den niemand.
  if (showAdd.value && !key.value) await newInvite()
}

async function newInvite() {
  keyBusy.value = true
  keyNote.value = ''
  try {
    const stamp = new Date().toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
    const data = await auth.api('/api/agent-tokens', { method: 'POST', body: {
      name: 'Rechner hinzufügen ' + stamp, kind: 'enroll',
      expires_in_hours: INVITE_DAYS * 24, max_uses: INVITE_USES,
      note: 'Automatisch beim Öffnen von „Agent hinzufügen“ erzeugt.' } })
    key.value = data.token
    keyNote.value = 'Der Schlüssel ist nur jetzt lesbar — danach steht er nur noch als Prüfsumme in der Datenbank.'
  } catch (e) {
    keyNote.value = 'Konnte keinen Schlüssel erzeugen: ' + e.message + ' — bitte einen vorhandenen eintragen.'
  } finally {
    keyBusy.value = false
  }
}

async function copy(id, text) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // Ohne Zwischenablage-Recht (http://): über ein verstecktes Textfeld.
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    try { document.execCommand('copy') } catch { /* dann eben markieren */ }
    area.remove()
  }
  copied.value = id
  setTimeout(() => { if (copied.value === id) copied.value = '' }, 2000)
}

async function load() {
  try {
    agents.value = await auth.api('/api/rmm/agents')
    error.value = ''
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

onMounted(() => { load(); timer = setInterval(load, 30000) })
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.agent-key { display: flex; flex-wrap: wrap; gap: .5rem; align-items: flex-end; }
.agent-key label { display: flex; flex-direction: column; gap: .25rem; min-width: 16rem; }
.cmd-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
.cmd-pre { cursor: copy; }
.cmd-pre:hover { border-color: var(--color-primary); }
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; }
</style>
