<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Assistent fuer Cloud-Backup-Orte: SharePoint und
                   OneDrive for Business (eigene Entra-App mit Logo, Zugriff nur
                   auf den Ort), OneDrive privat, Google Drive, Dropbox. Website,
                   Bibliothek, Benutzer und Ordner waehlen oder im Assistenten
                   anlegen - der Ort muss vorher nicht existieren.
     ============================================================================== -->
<template>
  <div class="cw is-wide">
    <!-- 1. Start ----------------------------------------------------------- -->
    <template v-if="!flow">
      <p class="rmm-note is-info">{{ INTRO[kind] }}</p>

      <template v-if="kind === 'onedrive'">
        <label class="pol-check"><input v-model="start.msaMode" type="radio" value="app" /> App automatisch in Entra anlegen
          (Anmeldung als Entra-Administrator, danach mit dem privaten Konto)</label>
        <label class="pol-check"><input v-model="start.msaMode" type="radio" value="own" /> Eigene App-Registrierung verwenden</label>
        <label v-if="start.msaMode === 'own'">Anwendungs-ID (Client-ID)<input v-model="start.client_id" class="input"
          placeholder="00000000-0000-0000-0000-000000000000" autocomplete="off" /></label>
      </template>

      <template v-if="kind === 'gdrive'">
        <label class="pol-check"><input v-model="start.gMode" type="radio" value="user" /> Google-Konto (Meine Ablage) – mit eigenem OAuth-Client</label>
        <label class="pol-check"><input v-model="start.gMode" type="radio" value="service" /> Google Workspace – geteilte Ablage mit Dienstkonto</label>
        <template v-if="start.gMode === 'user'">
          <details class="cw-guide" :open="!target">
            <summary>So legen Sie den OAuth-Client an (einmalig, ca. 5 Minuten)</summary>
            <ol>
              <li>console.cloud.google.com → oben ein Projekt wählen oder „Neues Projekt“ anlegen.</li>
              <li>„APIs und Dienste“ → „Bibliothek“ → <strong>Google Drive API</strong> → Aktivieren.</li>
              <li>„Google Auth Platform“ (bzw. „OAuth-Zustimmungsbildschirm“) → App-Name „RIMPERIO Backup“,
                Nutzertyp „Extern“ (privates Konto) oder „Intern“ (Workspace).</li>
              <li>Bei „Extern“: unter „Zielgruppe“ <strong>„App veröffentlichen“ (In Produktion)</strong> – im Status
                „Test“ läuft die Freigabe nach 7 Tagen ab. Eine Prüfung durch Google ist nicht nötig, RIMPERIO
                verlangt nur das nicht sensible Recht <code>drive.file</code>.</li>
              <li>„Clients“ → „Client erstellen“ → Typ <strong>„Fernseher und Geräte mit begrenzter Eingabe“</strong> →
                Client-ID und Clientschlüssel hier eintragen.</li>
            </ol>
            <p class="rmm-muted">RIMPERIO sieht damit nur die Ordner und Dateien, die es selbst angelegt hat – nicht den
              Rest der Ablage. Den Ordner legt der Assistent gleich an.</p>
          </details>
          <label>Client-ID<input v-model="start.client_id" class="input" autocomplete="off"
            :placeholder="target ? 'hinterlegt – leer = unverändert' : '…apps.googleusercontent.com'" /></label>
          <label>Clientschlüssel<input v-model="start.client_secret" type="password" class="input" autocomplete="off"
            :placeholder="target ? 'hinterlegt – leer = unverändert' : 'GOCSPX-…'" /></label>
        </template>
        <template v-else>
          <details class="cw-guide" :open="!target">
            <summary>So legen Sie das Dienstkonto an</summary>
            <ol>
              <li>console.cloud.google.com → Projekt wählen → <strong>Google Drive API</strong> aktivieren.</li>
              <li>„IAM und Verwaltung“ → „Dienstkonten“ → „Dienstkonto erstellen“ (z. B. rimperio-backup), keine Rollen nötig.</li>
              <li>Beim Dienstkonto → „Schlüssel“ → „Schlüssel hinzufügen“ → JSON. Die Datei hier hochladen oder einfügen.</li>
              <li>Eine vorhandene geteilte Ablage: in Google Drive die Ablage → „Mitglieder verwalten“ → die E-Mail des
                Dienstkontos als <strong>Inhaltsverwalter</strong> hinzufügen. Oder die Ablage gleich im Assistenten anlegen.</li>
            </ol>
            <p class="rmm-muted">Dienstkonten haben keinen eigenen Speicher – sie sichern nur in geteilte Ablagen.</p>
          </details>
          <label>Schlüsseldatei (.json)<input type="file" accept=".json,application/json" class="input" @change="readKey" /></label>
          <label class="is-wide">oder Inhalt einfügen<textarea v-model="start.service_account" class="input cw-json" rows="4"
            :placeholder="target ? 'hinterlegt – leer = unverändert' : '{ &quot;type&quot;: &quot;service_account&quot;, … }'" /></label>
        </template>
      </template>

      <template v-if="kind === 'dropbox'">
        <details class="cw-guide" :open="!target">
          <summary>So legen Sie die Dropbox-App an (einmalig, ca. 3 Minuten)</summary>
          <ol>
            <li>dropbox.com/developers/apps → „Create app“ → „Scoped access“.</li>
            <li>Zugriff: <strong>„App folder“</strong> (RIMPERIO sieht nur seinen eigenen Ordner unter Apps/…) oder „Full Dropbox“
              (beliebiger Ordner, auch Team-Bereich). Name z. B. „RIMPERIO Backup &lt;Firma&gt;“.</li>
            <li>Reiter „Permissions“: <code>account_info.read</code>, <code>files.metadata.read</code>,
              <code>files.metadata.write</code>, <code>files.content.read</code>, <code>files.content.write</code> anhaken →
              „Submit“.</li>
            <li>Reiter „Settings“: den <strong>App key</strong> hier eintragen. Logo optional unter „Branding“.</li>
          </ol>
        </details>
        <label>App-Key<input v-model="start.app_key" class="input" autocomplete="off"
          :placeholder="target ? 'hinterlegt – leer = unverändert' : 'z. B. a1b2c3d4e5f6g7h'" /></label>
        <label>App-Secret (optional)<input v-model="start.app_secret" type="password" class="input" autocomplete="off" /></label>
      </template>

      <div class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="busy" @click="begin">{{ busy ? 'Starte …' : START_LABEL[kind] }}</button>
      </div>
    </template>

    <!-- 2. Laufender Assistent ------------------------------------------------ -->
    <template v-else>
      <template v-if="flow.status === 'waiting'">
        <p>{{ flow.prompt || 'Im Anmeldefenster diesen Code eingeben, anmelden und zustimmen:' }}</p>
        <div class="cw-row">
          <span class="cw-code">{{ flow.user_code }}</span>
          <button class="btn btn-secondary btn-sm" @click="copy(flow.user_code)">{{ copied ? 'Kopiert' : 'Code kopieren' }}</button>
          <button class="btn btn-secondary btn-sm" @click="openLogin">Anmeldefenster öffnen ↗</button>
        </div>
        <p class="rmm-muted">Wartet auf die Anmeldung …</p>
      </template>
      <template v-else-if="flow.status === 'code'">
        <p>{{ flow.prompt }}</p>
        <div class="cw-row">
          <button class="btn btn-secondary btn-sm" @click="openDropbox">Dropbox-Fenster öffnen ↗</button>
          <input v-model="dropboxCode" class="input cw-grow" placeholder="Code von Dropbox" autocomplete="off" />
          <button class="btn btn-primary btn-sm" :disabled="busy || !dropboxCode.trim()" @click="sendCode">Code einlösen</button>
        </div>
      </template>
      <p v-else-if="['starting', 'preparing', 'working'].includes(flow.status)" class="rmm-note is-info">
        {{ flow.status === 'working' ? 'Richte den Ort ein und teste ihn … (bei Microsoft bis zu 3 Minuten)'
          : 'RIMPERIO bereitet den Zugriff vor … (bei Microsoft bis zu 4 Minuten)' }}</p>

      <ul class="cw-steps">
        <li v-for="st in flow.steps" :key="st.id" :class="'is-' + st.status">
          <span class="cw-mark">{{ MARKS[st.status] }}</span>
          <span>{{ st.label }}<span v-if="st.detail" class="rmm-muted"> — {{ st.detail }}</span></span>
        </li>
      </ul>

      <!-- 3. Ort waehlen / anlegen -------------------------------------------- -->
      <div v-if="flow.status === 'ready'" class="cw-place">
        <p v-if="flow.account" class="rmm-muted">Angemeldet: {{ flow.account }}</p>

        <!-- SharePoint: Website -->
        <fieldset v-if="kind === 'sharepoint'" class="cw-box">
          <legend>1. Website</legend>
          <div class="cw-row">
            <input v-model="q.sites" class="input cw-grow" placeholder="Website suchen (leer = alle)" @keyup.enter="loadSites" />
            <button class="btn btn-secondary btn-sm" :disabled="busy" @click="loadSites">Suchen</button>
          </div>
          <ul class="cw-list">
            <li v-for="s in lists.sites" :key="s.id" :class="{ 'is-sel': sel.site && sel.site.id === s.id }" @click="pickSite(s)">
              <strong>{{ s.name }}</strong> <span class="rmm-muted">{{ s.web_url }}</span></li>
            <li v-if="!lists.sites.length" class="rmm-muted">Keine Website gefunden.</li>
          </ul>
          <div class="cw-row">
            <input v-model="newName.site" class="input cw-grow" placeholder="Neue Website, z. B. IT-Sicherungen" />
            <label class="pol-check"><input v-model="newPrivate" type="checkbox" /> privat</label>
            <button class="btn btn-secondary btn-sm" :disabled="busy || !newName.site.trim()" @click="createSite">Website anlegen</button>
          </div>
          <p class="rmm-muted">Eine neue Website ist eine Microsoft-365-Gruppe mit Teamwebsite; Sie werden Besitzer.</p>
        </fieldset>

        <!-- SharePoint: Bibliothek -->
        <fieldset v-if="kind === 'sharepoint' && sel.site" class="cw-box">
          <legend>2. Bibliothek in „{{ sel.site.name }}“</legend>
          <ul class="cw-list">
            <li v-for="d in lists.drives" :key="d.id" :class="{ 'is-sel': sel.drive && sel.drive.id === d.id }" @click="pickDrive(d)">
              <strong>{{ d.name }}</strong> <span v-if="d.detail" class="rmm-muted">{{ d.detail }}</span></li>
            <li v-if="!lists.drives.length" class="rmm-muted">Keine Bibliothek – unten eine anlegen.</li>
          </ul>
          <div class="cw-row">
            <input v-model="newName.library" class="input cw-grow" placeholder="Neue Bibliothek, z. B. Backups" />
            <button class="btn btn-secondary btn-sm" :disabled="busy || !newName.library.trim()" @click="createLibrary">Bibliothek anlegen</button>
          </div>
        </fieldset>

        <!-- OneDrive for Business: Benutzer -->
        <fieldset v-if="kind === 'onedrive_biz'" class="cw-box">
          <legend>1. Wessen OneDrive?</legend>
          <div class="cw-row">
            <input v-model="q.users" class="input cw-grow" placeholder="Name oder E-Mail" @keyup.enter="loadUsers" />
            <button class="btn btn-secondary btn-sm" :disabled="busy" @click="loadUsers">Suchen</button>
          </div>
          <ul class="cw-list">
            <li v-for="u in lists.users" :key="u.id" :class="{ 'is-sel': sel.user && sel.user.id === u.id }" @click="pickUser(u)">
              <strong>{{ u.name }}</strong> <span class="rmm-muted">{{ u.detail }}</span></li>
            <li v-if="!lists.users.length" class="rmm-muted">Niemand gefunden.</li>
          </ul>
          <p class="rmm-muted">Tipp: ein eigenes Konto nur für Sicherungen (z. B. backup@firma.de mit OneDrive-Lizenz).</p>
        </fieldset>

        <!-- Google Workspace: geteilte Ablage -->
        <fieldset v-if="kind === 'gdrive' && flow.mode === 'service'" class="cw-box">
          <legend>1. Geteilte Ablage</legend>
          <ul class="cw-list">
            <li v-for="d in lists.drives" :key="d.id" :class="{ 'is-sel': sel.drive && sel.drive.id === d.id }" @click="pickDrive(d)">
              <strong>{{ d.name }}</strong></li>
            <li v-if="!lists.drives.length" class="rmm-muted">Das Dienstkonto ist in keiner geteilten Ablage Mitglied – unten eine anlegen
              oder es in Google Drive als Inhaltsverwalter hinzufügen und neu laden.</li>
          </ul>
          <div class="cw-row">
            <input v-model="newName.shared" class="input cw-grow" placeholder="Neue geteilte Ablage, z. B. RIMPERIO-Backup" />
            <input v-model="newMember" class="input cw-grow" placeholder="Verwalter (E-Mail, optional)" />
            <button class="btn btn-secondary btn-sm" :disabled="busy || !newName.shared.trim()" @click="createShared">Anlegen</button>
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="loadDrives">Neu laden</button>
          </div>
        </fieldset>

        <!-- Dropbox: Bereich -->
        <fieldset v-if="kind === 'dropbox' && flow.team" class="cw-box">
          <legend>Bereich</legend>
          <label class="pol-check"><input v-model="space" type="radio" value="home" @change="resetFolders" /> eigener Ordner</label>
          <label class="pol-check"><input v-model="space" type="radio" value="team" @change="resetFolders" /> Team-Bereich „{{ flow.team.name }}“</label>
        </fieldset>

        <!-- Ordner (alle) -->
        <fieldset v-if="folderReady" class="cw-box">
          <legend>{{ FOLDER_STEP[kind] }}</legend>
          <nav class="cw-crumbs">
            <template v-for="(c, i) in crumbs" :key="i">
              <span v-if="i" class="rmm-muted">›</span>
              <button class="btn btn-ghost btn-sm" :disabled="i === crumbs.length - 1" @click="goCrumb(i)">{{ c.name }}</button>
            </template>
          </nav>
          <ul class="cw-list">
            <li v-for="f in lists.folders" :key="f.id || f.path" @click="openFolder(f)">📁 {{ f.name }}</li>
            <li v-if="!lists.folders.length" class="rmm-muted">{{ kind === 'gdrive' && flow.mode === 'user'
              ? 'Hier liegt noch kein Ordner von RIMPERIO.' : 'Keine Unterordner.' }}</li>
          </ul>
          <div class="cw-row">
            <input v-model="newName.folder" class="input cw-grow" placeholder="Neuer Ordner" @keyup.enter="createFolder" />
            <button class="btn btn-secondary btn-sm" :disabled="busy || !newName.folder.trim()" @click="createFolder">Ordner anlegen und öffnen</button>
          </div>
        </fieldset>

        <!-- Abschluss -->
        <fieldset v-if="folderReady" class="cw-box">
          <legend>Fertig</legend>
          <p>Sicherungen landen in: <strong>{{ placeLabel }}</strong></p>
          <label>Name des Orts<input v-model="finalName" class="input" @input="nameTouched = true" /></label>
          <label v-if="BUSINESS.includes(kind)" class="pol-check"><input v-model="restrict" type="checkbox" />
            RIMPERIO darf nur hier schreiben (empfohlen; sonst Files.ReadWrite.All für alle Bibliotheken des Mandanten)</label>
          <div class="rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="busy" @click="finishFlow">Diesen Ort verwenden</button>
          </div>
        </fieldset>
      </div>

      <p v-if="flow.status === 'done'" class="rmm-note" :class="flow.result && flow.result.test_ok ? 'is-ok' : 'is-error'">
        {{ flow.result && flow.result.test_ok ? 'Fertig – der Ort ist gespeichert und getestet.'
          : 'Gespeichert, der Test ist aber noch nicht durchgegangen. Später unter „Testen“ erneut prüfen.' }}</p>
      <p v-if="flow.error" class="rmm-note is-error" role="alert">{{ flow.error }}</p>
      <div class="rmm-actions">
        <button v-if="flow.status === 'done'" class="btn btn-primary btn-sm" @click="emit('done', flow.result)">Schließen</button>
        <button v-else-if="flow.status === 'error'" class="btn btn-secondary btn-sm" @click="restart">Neu starten</button>
        <button v-else class="btn btn-ghost btn-sm" :disabled="flow.status === 'working'" @click="abort">Assistent abbrechen</button>
      </div>
    </template>
    <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { safeUrl } from '../utils/safeUrl'

const props = defineProps({
  kind: { type: String, required: true },
  target: { type: Object, default: null },
  name: { type: String, default: '' },
  enabled: { type: Boolean, default: true },
})
const emit = defineEmits(['done'])
const auth = useAuthStore()

const MARKS = { ok: '✓', error: '✕', warn: '!', running: '…', pending: '·' }
const BUSINESS = ['sharepoint', 'onedrive_biz']
const LABEL = { sharepoint: 'SharePoint', onedrive_biz: 'OneDrive for Business', onedrive: 'OneDrive', gdrive: 'Google Drive', dropbox: 'Dropbox' }
const INTRO = {
  sharepoint: 'Mit einem Entra-Administrator anmelden – RIMPERIO legt sich eine eigene App „RIMPERIO Backup“ mit Logo an. '
    + 'Danach Website, Bibliothek und Ordner wählen oder gleich hier anlegen. Am Ende darf die App nur an diesem Ort schreiben.',
  onedrive_biz: 'Mit einem Entra-Administrator anmelden – RIMPERIO legt sich eine eigene App „RIMPERIO Backup“ mit Logo an. '
    + 'Danach den Benutzer wählen, in dessen OneDrive gesichert wird, und den Ordner. Am Ende darf die App nur in diesem OneDrive schreiben.',
  onedrive: 'Privates OneDrive (Microsoft-Konto). Private Konten melden sich nur an einer passenden App an: RIMPERIO legt sie mit '
    + 'einer Entra-Administrator-Anmeldung selbst an (mit Logo) – danach meldet sich das private Konto an.',
  gdrive: 'Google erlaubt keine fremde App für Sicherungen ohne Prüfung – darum braucht es einen eigenen OAuth-Client '
    + '(Google-Konto) bzw. ein Dienstkonto (Google Workspace). Die Schritte stehen unten.',
  dropbox: 'Dropbox braucht eine eigene App (App-Key). Danach in Dropbox freigeben, den Code hier einfügen und den Ordner wählen oder anlegen.',
}
const START_LABEL = { sharepoint: 'Mit Microsoft anmelden', onedrive_biz: 'Mit Microsoft anmelden', onedrive: 'Mit Microsoft anmelden',
  gdrive: 'Weiter', dropbox: 'Bei Dropbox freigeben' }
const FOLDER_STEP = { sharepoint: '3. Ordner in der Bibliothek', onedrive_biz: '2. Ordner im OneDrive', onedrive: 'Ordner im OneDrive',
  gdrive: 'Ordner', dropbox: 'Ordner' }

const flow = ref(null)
const busy = ref(false)
const error = ref('')
const copied = ref(false)
const dropboxCode = ref('')
const start = reactive({ msaMode: 'app', gMode: 'user', client_id: '', client_secret: '', service_account: '', app_key: '', app_secret: '' })
const q = reactive({ sites: '', users: '' })
const lists = reactive({ sites: [], drives: [], users: [], folders: [] })
const sel = reactive({ site: null, drive: null, user: null })
const newName = reactive({ site: '', library: '', folder: 'RIMPERIO-Backup', shared: '' })
const newPrivate = ref(true)
const newMember = ref('')
const space = ref('home')
const crumbs = ref([])
const finalName = ref(props.name || '')
const restrict = ref(true)
const nameTouched = ref(!!props.name)
let timer = null
let loginWindow = null

if (props.kind === 'gdrive' && props.target && props.target.options && props.target.options.mode === 'service') start.gMode = 'service'

const folderReady = computed(() => {
  if (!flow.value || flow.value.status !== 'ready') return false
  if (props.kind === 'sharepoint') return !!sel.drive
  if (props.kind === 'onedrive_biz') return !!sel.drive
  if (props.kind === 'gdrive' && flow.value.mode === 'service') return !!sel.drive
  return true
})
const current = computed(() => crumbs.value[crumbs.value.length - 1] || null)
const placeLabel = computed(() => {
  const head = props.kind === 'sharepoint' ? `${sel.site?.name} › ${sel.drive?.name}`
    : props.kind === 'onedrive_biz' ? `OneDrive von ${sel.user?.name}` : ''
  // SharePoint/OneDrive for Business: der Anfang der Pfadleiste steht schon im Kopf
  const trail = crumbs.value.slice(BUSINESS.includes(props.kind) ? 1 : 0).map(c => c.name)
  return [head, ...trail].filter(Boolean).join(' › ')
})

function query(params) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, v)
  return p.toString()
}
async function call(fn) {
  busy.value = true
  error.value = ''
  try { return await fn() } catch (e) { error.value = e.message || 'Fehler'; return null } finally { busy.value = false }
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); copied.value = true; setTimeout(() => { copied.value = false }, 2000) } catch { /* von Hand */ }
}
function openLogin() {
  const url = safeUrl(flow.value?.verification_uri) || 'https://microsoft.com/devicelogin'
  loginWindow = window.open(url, 'rimperio-cloud-login', 'width=520,height=720')
}
function openDropbox() {
  const url = safeUrl(flow.value?.auth_url)
  if (url) window.open(url, 'rimperio-dropbox', 'width=720,height=760')
}
function readKey(ev) {
  const file = ev.target.files && ev.target.files[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => { start.service_account = String(reader.result || '') }
  reader.readAsText(file)
}

// ---------------------------------------------------------------- Ablauf
async function begin() {
  error.value = ''
  const body = { kind: props.kind, target_id: props.target ? props.target.id : null }
  if (props.kind === 'onedrive' && start.msaMode === 'own') {
    if (!start.client_id.trim()) { error.value = 'Bitte die Anwendungs-ID eintragen.'; return }
    body.client_id = start.client_id.trim()
  }
  if (props.kind === 'gdrive') {
    if (start.gMode === 'service') {
      if (!start.service_account.trim() && !props.target) { error.value = 'Bitte den JSON-Schlüssel des Dienstkontos angeben.'; return }
      body.service_account = start.service_account.trim()
    } else {
      if ((!start.client_id.trim() || !start.client_secret.trim()) && !props.target) { error.value = 'Bitte Client-ID und Clientschlüssel eintragen.'; return }
      body.client_id = start.client_id.trim(); body.client_secret = start.client_secret.trim()
    }
  }
  if (props.kind === 'dropbox') {
    if (!start.app_key.trim() && !props.target) { error.value = 'Bitte den App-Key eintragen.'; return }
    body.app_key = start.app_key.trim(); body.app_secret = start.app_secret.trim()
  }
  const microsoft = ['sharepoint', 'onedrive_biz', 'onedrive'].includes(props.kind)
  const google = props.kind === 'gdrive' && start.gMode === 'user'
  // Fenster sofort oeffnen (noch im Klick), sonst blockt der Browser das Popup.
  if (microsoft || google || props.kind === 'dropbox') loginWindow = window.open('about:blank', 'rimperio-cloud-login', 'width=600,height=760')
  const res = await call(() => auth.api('/api/backups/cloud/start', { method: 'POST', body }))
  if (!res) { if (loginWindow && !loginWindow.closed) loginWindow.close(); return }
  flow.value = res
  const url = safeUrl(res.auth_url || res.verification_uri)
  if (loginWindow && !loginWindow.closed) { if (url) loginWindow.location.href = url; else loginWindow.close() }
  if (res.user_code) copy(res.user_code)
  poll()
}
function poll() {
  clearInterval(timer)
  timer = setInterval(async () => {
    if (!flow.value || !['starting', 'waiting', 'preparing', 'working'].includes(flow.value.status)) { clearInterval(timer); return }
    try {
      const before = flow.value.user_code
      const res = await auth.api(`/api/backups/cloud/${flow.value.flow}`)
      flow.value = res
      if (res.user_code && res.user_code !== before) copy(res.user_code)
    } catch (e) { error.value = e.message; clearInterval(timer) }
  }, 2500)
}
watch(() => flow.value && flow.value.status, (now, before) => {
  if (now === 'ready' && before !== 'ready') onReady()
  if (now === 'working') poll()
})
async function sendCode() {
  const res = await call(() => auth.api(`/api/backups/cloud/${flow.value.flow}/code`, { method: 'POST', body: { code: dropboxCode.value.trim() } }))
  if (res) flow.value = res
}
async function abort() {
  clearInterval(timer)
  if (flow.value && flow.value.status !== 'done') await auth.api(`/api/backups/cloud/${flow.value.flow}`, { method: 'DELETE' }).catch(() => {})
  flow.value = null
}
async function restart() { await abort() }
onBeforeUnmount(() => {
  clearInterval(timer)
  if (flow.value && !['done', 'error'].includes(flow.value.status)) auth.api(`/api/backups/cloud/${flow.value.flow}`, { method: 'DELETE' }).catch(() => {})
})

// ---------------------------------------------------------------- Auswahl
function browse(what, params = {}) {
  return auth.api(`/api/backups/cloud/${flow.value.flow}/browse?` + query({ what, ...params }))
}
function create(body) {
  return auth.api(`/api/backups/cloud/${flow.value.flow}/create`, { method: 'POST', body })
}
function onReady() {
  if (!finalName.value) finalName.value = LABEL[props.kind] + (flow.value.account ? ` – ${flow.value.account.replace(/ \(.*\)$/, '')}` : '')
  if (props.kind === 'sharepoint') loadSites()
  else if (props.kind === 'onedrive_biz') loadUsers()
  else if (props.kind === 'gdrive' && flow.value.mode === 'service') loadDrives()
  else resetFolders()
}
async function loadSites() {
  const r = await call(() => browse('sites', { q: q.sites }))
  if (r) lists.sites = r.items
}
async function loadUsers() {
  const r = await call(() => browse('users', { q: q.users }))
  if (r) lists.users = r.items
}
async function loadDrives() {
  const r = await call(() => browse('drives', props.kind === 'sharepoint' ? { site: sel.site.id } : {}))
  if (r) lists.drives = r.items
}
async function pickSite(s) {
  sel.site = s; sel.drive = null; lists.drives = []
  await loadDrives()
  if (lists.drives.length === 1) pickDrive(lists.drives[0])
}
function suggestName(text) { if (!nameTouched.value) finalName.value = text }
function pickDrive(d) {
  sel.drive = d
  if (props.kind === 'sharepoint') suggestName(`SharePoint – ${sel.site.name} › ${d.name}`)
  if (props.kind === 'gdrive') suggestName(`Google Drive – ${d.name}`)
  resetFolders()
}
async function pickUser(u) {
  sel.user = u; sel.drive = null
  suggestName(`OneDrive – ${u.name}`)
  const r = await call(() => browse('userdrive', { user_id: u.id }))
  if (r) { sel.drive = r.item; resetFolders() }
}
async function createSite() {
  const r = await call(() => create({ what: 'site', name: newName.site.trim(), private: newPrivate.value }))
  if (r) { newName.site = ''; lists.sites = [r.item, ...lists.sites.filter(s => s.id !== r.item.id)]; await pickSite(r.item) }
}
async function createLibrary() {
  const r = await call(() => create({ what: 'library', name: newName.library.trim(), site: sel.site.id }))
  if (r) { newName.library = ''; lists.drives = [...lists.drives.filter(d => d.id !== r.item.id), r.item]; pickDrive(r.item) }
}
async function createShared() {
  const r = await call(() => create({ what: 'shared_drive', name: newName.shared.trim(), member: newMember.value.trim() }))
  if (r) {
    newName.shared = ''
    if (r.note) error.value = r.note
    lists.drives = [...lists.drives, r.item]
    pickDrive(r.item)
  }
}

// Ordner: Microsoft und Dropbox nach Pfad, Google nach ID
function rootCrumb() {
  if (props.kind === 'gdrive') return flow.value.mode === 'service' ? { id: sel.drive.id, name: sel.drive.name, path: '' }
    : { id: 'root', name: 'Meine Ablage', path: '' }
  if (props.kind === 'dropbox') return { id: '', name: space.value === 'team' ? (flow.value.team?.name || 'Team') : 'Dropbox', path: '' }
  if (props.kind === 'sharepoint') return { id: '', name: sel.drive.name, path: '' }
  return { id: '', name: 'OneDrive', path: '' }
}
function folderParams() {
  const c = current.value
  if (props.kind === 'gdrive') return { parent: c.id, drive: flow.value.mode === 'service' ? sel.drive.id : '' }
  if (props.kind === 'dropbox') return { path: c.path, space: space.value }
  return { drive: sel.drive ? sel.drive.id : '', path: c.path }
}
async function loadFolders() {
  const r = await call(() => browse('folders', folderParams()))
  lists.folders = r ? r.items : []
}
function resetFolders() {
  if (!folderReady.value) return
  crumbs.value = [rootCrumb()]
  loadFolders()
}
function openFolder(f) {
  crumbs.value = [...crumbs.value, { id: f.id, name: f.name, path: f.path || '' }]
  loadFolders()
}
function goCrumb(i) { crumbs.value = crumbs.value.slice(0, i + 1); loadFolders() }
async function createFolder() {
  const name = newName.folder.trim()
  if (!name) return
  const r = await call(() => create({ what: 'folder', name, ...folderParams() }))
  if (r) { newName.folder = ''; openFolder(r.item) }
}

async function finishFlow() {
  const c = current.value
  const place = { path: c ? c.path : '' }
  if (props.kind === 'sharepoint') Object.assign(place, { site_id: sel.site.id, site_name: sel.site.name, drive_id: sel.drive.id, drive_name: sel.drive.name, web_url: sel.drive.web_url })
  if (props.kind === 'onedrive_biz') Object.assign(place, { drive_id: sel.drive.id, site_id: sel.drive.site_id, user_name: sel.user.name })
  if (props.kind === 'gdrive') {
    Object.assign(place, { folder_id: c.id, path_label: crumbs.value.slice(1).map(x => x.name).join('/') })
    if (flow.value.mode === 'service') Object.assign(place, { drive_id: sel.drive.id, drive_name: sel.drive.name })
  }
  if (props.kind === 'dropbox') place.space = space.value
  const res = await call(() => auth.api(`/api/backups/cloud/${flow.value.flow}/finish`, { method: 'POST',
    body: { name: finalName.value.trim(), enabled: props.enabled, restrict: restrict.value, place } }))
  if (res) { flow.value = res; poll() }
}
</script>

<style scoped>
.cw { display: flex; flex-direction: column; gap: .75rem; }
.cw label { display: flex; flex-direction: column; gap: .25rem; font-size: .875rem; }
.cw .pol-check { flex-direction: row; align-items: center; gap: .5rem; }
.cw-row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
.cw-grow { flex: 1 1 12rem; min-width: 0; }
.cw-code { font-family: ui-monospace, Consolas, monospace; font-size: 1.4rem; font-weight: 700; letter-spacing: .15em;
  padding: .2rem .7rem; border-radius: var(--radius); background: var(--primary-soft); color: var(--color-primary); }
.cw-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .3rem; font-size: .85rem; }
.cw-steps li { display: flex; gap: .5rem; overflow-wrap: anywhere; }
.cw-mark { width: 1rem; text-align: center; font-weight: 700; flex-shrink: 0; }
.cw-steps li.is-ok .cw-mark { color: var(--color-success); }
.cw-steps li.is-error .cw-mark { color: var(--color-danger); }
.cw-steps li.is-warn .cw-mark { color: var(--color-warning); }
.cw-steps li.is-pending { opacity: .6; }
.cw-place { display: flex; flex-direction: column; gap: .75rem; }
.cw-box { border: 1px solid var(--color-border); border-radius: 8px; padding: .75rem; display: flex; flex-direction: column; gap: .5rem; }
.cw-box legend { padding: 0 .35rem; font-size: .8rem; color: var(--color-text-muted); }
.cw-list { list-style: none; margin: 0; padding: 0; max-height: 14rem; overflow-y: auto; border: 1px solid var(--color-border);
  border-radius: 6px; font-size: .875rem; }
.cw-list li { padding: .4rem .6rem; cursor: pointer; border-bottom: 1px solid var(--color-border); overflow-wrap: anywhere; }
.cw-list li:last-child { border-bottom: 0; }
.cw-list li:hover { background: var(--primary-soft); }
.cw-list li.is-sel { background: var(--primary-soft); color: var(--color-primary); }
.cw-crumbs { display: flex; flex-wrap: wrap; align-items: center; gap: .15rem; }
.cw-guide summary { cursor: pointer; font-size: .875rem; color: var(--color-text-secondary); }
.cw-guide ol { margin: .5rem 0 0 1.2rem; display: flex; flex-direction: column; gap: .3rem; font-size: .85rem; list-style: decimal; }
.cw-json { font-family: ui-monospace, Consolas, monospace; font-size: .75rem; }
</style>
