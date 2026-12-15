<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Backup -> Orte: WOHIN gesichert wird. SMB-Freigabe
                   (z. B. auf dem Synology), STRATO HiDrive (WebDAV/SFTP), WebDAV,
                   SFTP, FTP(S), Cloud-Speicher (S3), SharePoint, OneDrive (Business
                   und privat), Google Drive, Dropbox (per Assistent, Ort waehlen oder
                   anlegen). Uebertragung in Teilen mit
                   mehreren Verbindungen und Nachtfenster (fortsetzbar). RIMPERIO
                   selbst speichert keine Sicherungen (Ordner am Server nur Altbestand).
                   Zugangsdaten liegen in Vaultwarden bzw. lokal verschluesselt.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Backup – Orte</h1>
        <p class="page-subtitle">Wohin gesichert wird – immer außerhalb des RIMPERIO-Servers: eine Freigabe auf dem NAS, STRATO
          HiDrive, ein SFTP-/WebDAV-Server, Cloud-Speicher (S3), SharePoint, OneDrive, Google Drive oder Dropbox. Jeder Ort wird beim
          Testen beschrieben, gelesen und wieder aufgeräumt. Anleitungen im Handbuch:
          <router-link to="/help/docs/backup/hidrive" class="link">HiDrive</router-link> ·
          <router-link to="/help/docs/backup/cloud" class="link">SharePoint, OneDrive, Google Drive, Dropbox</router-link></p>
      </div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="openForm()"><AppIcon name="plus" :size="16" /> Ort anlegen</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <div class="bt-grid">
      <article v-for="t in targets" :key="t.id" class="card bt-card" :style="t.enabled ? '' : 'opacity:.6'">
        <header class="bt-head">
          <span class="rmm-dot" :class="t.last_error ? 'is-offline' : (t.last_ok_at ? 'is-online' : '')" />
          <strong>{{ t.name }}</strong><span class="badge badge-neutral">{{ t.kind_label }}</span>
        </header>
        <div class="rmm-code bt-where">{{ t.where || '–' }}</div>
        <dl class="bt-facts">
          <div><dt>{{ t.kind === 's3' ? 'Access Key' : (t.kind === 'hidrive' ? 'HiDrive-Benutzer' : (CLOUD.includes(t.kind) ? 'Konto / App' : 'Zugang')) }}</dt><dd>{{ t.kind === 'local' ? '–' : (t.username || '–') }}
            <span v-if="t.secret_backend" class="rmm-muted">({{ t.secret_backend === 'vaultwarden' ? 'Vaultwarden' : 'lokal' }})</span></dd></div>
          <div><dt>Aufträge</dt><dd>{{ t.jobs }}</dd></div>
          <div><dt>Zuletzt ok</dt><dd>{{ fmtAgo(t.last_ok_at) }}</dd></div>
          <div v-if="t.free_bytes"><dt>Frei</dt><dd>{{ fmtBytes(t.free_bytes) }}</dd></div>
          <div v-if="t.options && t.options.permission" class="bt-wide"><dt>Recht der App</dt><dd>{{ t.options.permission === 'selected'
            ? 'nur dieser Ort (Sites.Selected)' : 'alle Bibliotheken des Mandanten (Files.ReadWrite.All)' }}
            <template v-if="t.options.secret_expires"> · Geheimnis gültig bis {{ t.options.secret_expires.slice(0, 10) }}</template></dd></div>
          <div v-if="t.transfer" class="bt-wide"><dt>Übertragung</dt><dd>in Teilen à {{ fmtBytes(t.transfer.part_bytes) }},
            {{ t.transfer.streams }} Verbindung{{ t.transfer.streams === 1 ? '' : 'en' }}
            <template v-if="t.transfer.window"> · nur {{ t.transfer.window.start }}–{{ t.transfer.window.end }} Uhr</template></dd></div>
        </dl>
        <p v-if="t.deprecated" class="rmm-note is-error">Ordner auf dem RIMPERIO-Server – RIMPERIO speichert keine Sicherungen
          mehr selbst. Aufträge auf einen Ort außerhalb umstellen; vorhandene Sicherungen lassen sich weiter herunterladen.</p>
        <p v-if="t.last_error" class="rmm-muted bt-err">{{ t.last_error }}</p>
        <footer v-if="auth.isAdmin" class="rmm-actions">
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="test(t)">Testen</button>
          <button class="btn btn-ghost btn-sm" @click="openForm(t)">Bearbeiten</button>
          <button class="btn btn-danger btn-sm" @click="remove(t)">Entfernen</button>
        </footer>
      </article>
    </div>
    <div v-if="!targets.length" class="card"><div class="card-body rmm-muted">Noch kein Ort. Für ein Synology-NAS: SMB-Freigabe (z. B. „Backup“) mit eigenem Benutzer anlegen und hier eintragen.</div></div>

    <div v-if="form" class="modal-backdrop" @click.self="form = null">
      <div class="modal max-w-2xl">
        <div class="card-header"><h2 class="card-title">{{ form.id ? form.name : 'Ort anlegen' }}</h2>
          <button class="btn-icon" aria-label="Schließen" @click="form = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body rmm-form">
          <label v-if="!CLOUD.includes(form.kind) || form.id">Name<input v-model="form.name" class="input" placeholder="z. B. DS920 Backup-Freigabe" /></label>
          <label>Art
            <select v-model="form.kind" class="select" :disabled="!!form.id && CLOUD.includes(form.kind)">
              <option value="smb">SMB-Freigabe (NAS, Windows)</option>
              <option value="hidrive">STRATO HiDrive (Benutzer + Passwort)</option>
              <option value="s3">Cloud-Speicher (S3: AWS, Hetzner, Wasabi, B2, IONOS, R2, MinIO …)</option>
              <option value="webdav">WebDAV (Nextcloud, Synology WebDAV, …)</option>
              <option value="sftp">SFTP</option><option value="ftps">FTPS</option><option value="ftp">FTP (unverschlüsselt)</option>
              <optgroup label="Cloud – mit Assistent">
                <option value="sharepoint">SharePoint (Microsoft 365)</option>
                <option value="onedrive_biz">OneDrive for Business (Microsoft 365)</option>
                <option value="onedrive">OneDrive (privates Microsoft-Konto)</option>
                <option value="gdrive">Google Drive</option>
                <option value="dropbox">Dropbox</option>
              </optgroup>
              <option v-if="form.id && form.kind === 'local'" value="local" disabled>Ordner am RIMPERIO-Server (nicht mehr erlaubt)</option>
            </select></label>
          <template v-if="CLOUD.includes(form.kind)">
            <template v-if="form.id && !rewizard">
              <p class="is-wide rmm-muted">Ort: {{ form.where }}. Ort, Konto und Rechte legt der Assistent fest; hier lassen sich nur Name
                und „aktiv“ ändern.</p>
              <div class="is-wide rmm-actions"><button class="btn btn-secondary btn-sm" @click="rewizard = true">Neu einrichten (Assistent)</button></div>
            </template>
            <CloudTargetWizard v-else :key="form.kind + (form.id || '')" :kind="form.kind" :target="form.id ? form : null"
              :name="form.name" :enabled="form.enabled" @done="cloudDone" />
          </template>
          <template v-else-if="form.kind === 's3'">
            <label>Anbieter
              <select v-model="form.options.provider" class="select" @change="applyPreset">
                <option v-for="(p, key) in presets" :key="key" :value="key">{{ p.label }}</option>
              </select></label>
            <p v-if="form.options.provider === 'hidrive'" class="is-wide rmm-note is-info">„HiDrive S3“ ist ein eigenes STRATO-Produkt
              mit Bucket und Schlüsseln. Für das normale HiDrive mit Benutzer und Passwort:
              <button type="button" class="btn btn-secondary btn-sm" @click="toHiDrive">zu „STRATO HiDrive“ wechseln</button></p>
            <label>Region<input v-model="form.options.region" class="input" placeholder="eu-central-1" @input="applyEndpoint" /></label>
            <label class="is-wide">Endpunkt (leer = Amazon S3)<input v-model="form.host" class="input" placeholder="https://fsn1.your-objectstorage.com" /></label>
            <label>Bucket<input v-model="form.share" class="input" placeholder="firma-backup" /></label>
            <label>Speicherklasse (optional)<input v-model="form.options.storage_class" class="input" placeholder="STANDARD" /></label>
            <label>Access Key<input v-model="form.username" class="input" autocomplete="off" /></label>
            <label>Secret Key<input v-model="form.password" type="password" class="input" autocomplete="off" :placeholder="form.secret_id ? 'hinterlegt – leer = unverändert' : ''" /></label>
            <label class="pol-check"><input v-model="form.options.path_style" type="checkbox" /> Pfad-Adressierung (MinIO, R2, eigene Server)</label>
            <label class="pol-check"><input v-model="form.options.insecure" type="checkbox" /> Zertifikat nicht prüfen (nur eigener Server mit selbst signiertem Zertifikat)</label>
          </template>
          <template v-else-if="form.kind === 'hidrive'">
            <p class="is-wide rmm-note is-info">Nur HiDrive-Benutzer und Passwort eingeben. RIMPERIO probiert WebDAV und SFTP, legt den Ordner
              an, testet Schreiben, Lesen und Löschen und speichert den Weg, der funktioniert.</p>
            <label>HiDrive-Benutzer<input v-model="form.username" class="input" autocomplete="off" placeholder="z. B. backup-homelab"
              @blur="form.username = (form.username || '').trim().toLowerCase()" /></label>
            <label>Passwort<input v-model="form.password" type="password" class="input" autocomplete="off" :placeholder="form.secret_id ? 'hinterlegt – leer = unverändert' : ''" /></label>
            <label class="pol-check is-wide"><input v-model="form.options.window" type="checkbox" /> nur nachts übertragen – große Sicherungen gehen
              Nacht für Nacht in Teilen weiter, bis alles bei HiDrive liegt</label>
            <template v-if="form.options.window">
              <label>von<input v-model="form.options.window_start" type="time" class="input" /></label>
              <label>bis<input v-model="form.options.window_end" type="time" class="input" /></label>
            </template>
            <details class="is-wide bt-more">
              <summary>Erweitert (muss man nicht anfassen)</summary>
              <div class="bt-transfer">
                <label>Zuerst probieren
                  <select v-model="form.options.protocol" class="select">
                    <option value="webdav">WebDAV</option>
                    <option value="sftp">SFTP</option>
                  </select></label>
                <label>Ordner im eigenen Bereich<input v-model="form.path" class="input" placeholder="rimperio" /></label>
                <label>Verbindungen gleichzeitig<input v-model.number="form.options.streams" type="number" min="1" max="8" class="input" placeholder="4" /></label>
                <label>Teilgröße in MB<input v-model="form.options.part_mb" type="number" min="16" max="3072" class="input" placeholder="256" /></label>
                <label class="pol-check is-wide"><input v-model="form.options.small_now" type="checkbox" /> kleine Sicherungen (bis eine Teilgröße) sofort übertragen</label>
                <label class="pol-check is-wide"><input v-model="form.options.ipv4" type="checkbox" /> nur IPv4 (empfohlen)</label>
              </div>
            </details>
            <ul v-if="setupSteps.length" class="is-wide bt-steps">
              <li v-for="(st, i) in setupSteps" :key="i" :class="st.ok ? 'is-ok' : 'is-bad'">
                <AppIcon :name="st.ok ? 'check' : 'close'" :size="14" /> <span>{{ st.text }}</span></li>
            </ul>
            <p v-if="setupTodo" class="is-wide rmm-note is-error" role="alert"><strong>Noch zu tun:</strong> {{ setupTodo }}</p>
          </template>
          <template v-else-if="form.kind === 'webdav'">
            <label class="is-wide">Adresse (URL)<input v-model="form.host" class="input" placeholder="https://cloud.example.de/remote.php/dav/files/benutzer" /></label>
            <label>Benutzer<input v-model="form.username" class="input" autocomplete="off" /></label>
            <label>Passwort<input v-model="form.password" type="password" class="input" autocomplete="off" :placeholder="form.secret_id ? 'hinterlegt – leer = unverändert' : ''" /></label>
            <label class="pol-check"><input v-model="form.options.insecure" type="checkbox" /> Zertifikat nicht prüfen (nur eigener Server)</label>
          </template>
          <template v-else-if="form.kind !== 'local'">
            <label v-if="nasList.length">NAS übernehmen (optional)
              <select v-model.number="form.nas_id" class="select" @change="fromNas">
                <option :value="null">—</option>
                <option v-for="n in nasList" :key="n.id" :value="n.id">{{ n.name }} ({{ n.host }})</option>
              </select></label>
            <label>Server / NAS<input v-model="form.host" class="input" placeholder="192.168.1.20" /></label>
            <label>Port (leer = Standard)<input v-model.number="form.port" type="number" class="input" :placeholder="String(DEFAULT_PORT[form.kind] || '')" /></label>
            <label v-if="form.kind === 'smb'">Freigabe<input v-model="form.share" class="input" placeholder="Backup" /></label>
            <label>Benutzer<input v-model="form.username" class="input" autocomplete="off" /></label>
            <label>Passwort<input v-model="form.password" type="password" class="input" autocomplete="off" :placeholder="form.secret_id ? 'hinterlegt – leer = unverändert' : ''" /></label>
          </template>
          <label v-if="form.kind !== 'hidrive' && !CLOUD.includes(form.kind)" class="is-wide">{{ form.kind === 's3' ? 'Präfix im Bucket' : 'Unterordner' }}
            <input v-model="form.path" class="input" placeholder="rimperio" /></label>
          <fieldset v-if="PARTED.includes(form.kind) && form.kind !== 'hidrive'" class="is-wide bt-transfer">
            <legend>Übertragung</legend>
            <label class="pol-check"><input v-model="form.options.window" type="checkbox" /> nur in einem Zeitfenster übertragen (z. B. nachts)</label>
            <template v-if="form.options.window">
              <label>von<input v-model="form.options.window_start" type="time" class="input" /></label>
              <label>bis<input v-model="form.options.window_end" type="time" class="input" /></label>
              <label class="pol-check is-wide"><input v-model="form.options.small_now" type="checkbox" /> kleine Sicherungen (bis eine Teilgröße) sofort übertragen</label>
            </template>
            <label>Verbindungen gleichzeitig<input v-model.number="form.options.streams" type="number" min="1" max="8" class="input" :placeholder="form.kind === 'hidrive' ? '4' : '2'" /></label>
            <label>Teilgröße in MB<input v-model="form.options.part_mb" type="number" min="16" max="3072" class="input" placeholder="256" /></label>
            <p class="is-wide rmm-muted">Große Sicherungen gehen in Teilen an den Ort – über mehrere Verbindungen gleichzeitig, das gleicht die Latenz
              aus. Schafft RIMPERIO nicht alles im Fenster, wartet der Lauf und macht im nächsten Fenster beim nächsten fehlenden Teil
              weiter. Bis dahin liegt die verschlüsselte Datei auf dem RIMPERIO-Server bereit.
              Ohne Fenster und ohne Teilgröße geht die Datei wie bisher am Stück.</p>
          </fieldset>
          <label class="pol-check"><input v-model="form.enabled" type="checkbox" /> aktiv</label>
          <p class="is-wide rmm-muted">Zugangsdaten landen {{ vaultActive ? 'in Vaultwarden' : 'lokal verschlüsselt' }}. Am Ort entsteht je Auftrag ein Unterordner.
            <template v-if="CLOUD.includes(form.kind)">Hochgeladen wird in Stücken über die Schnittstelle des Anbieters; verschlüsselt ist
              jede Datei schon vorher durch RIMPERIO.</template>
            <template v-else-if="form.kind === 'hidrive'">Sicherungen landen in /users/benutzer/{{ form.path || 'rimperio' }}.</template>
            <template v-else-if="form.kind === 'webdav'">WebDAV: Der Benutzer braucht Lese-, Schreib- und Löschrechte im Ordner.</template>
            <template v-else-if="form.kind === 's3'">S3: Der Schlüssel braucht im Bucket Lesen, Schreiben und Löschen (s3:GetObject, s3:PutObject,
              s3:DeleteObject). Für Schutz vor Ransomware im Bucket Versionierung bzw. Object Lock einschalten.</template>
            <template v-else>SMB: Synology → Systemsteuerung → Freigegebener Ordner, Benutzer mit Lese-/Schreibrecht, SMB2/3.</template></p>
          <p v-if="busy" class="is-wide rmm-note is-info">{{ form.kind === 'hidrive' ? 'Probiere WebDAV und SFTP, lege den Ordner an und teste … (bis zu 2 Minuten)'
            : 'Speichere und teste den Ort … (höchstens 90 Sekunden)' }}</p>
          <p v-if="formError" ref="errBox" class="is-wide rmm-note is-error" role="alert">{{ formError }}</p>
          <div v-if="!CLOUD.includes(form.kind) || (form.id && !rewizard)" class="is-wide rmm-actions">
            <button v-if="form.kind === 'hidrive'" class="btn btn-primary btn-sm" :disabled="busy" @click="setupHiDrive">{{ busy ? 'Richte ein …' : 'Automatisch einrichten' }}</button>
            <button v-else class="btn btn-primary btn-sm" :disabled="busy" @click="save">{{ busy ? 'Teste …' : 'Speichern und testen' }}</button>
            <button class="btn btn-ghost btn-sm" @click="form = null">Abbrechen</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import CloudTargetWizard from '../components/CloudTargetWizard.vue'
import { fmtAgo } from '../utils/rmm'

const auth = useAuthStore()
const targets = ref([])
const nasList = ref([])
const vaultActive = ref(false)
const form = ref(null)
const formError = ref('')
const error = ref('')
const notice = ref('')
const busy = ref(false)
const DEFAULT_PORT = { smb: 445, sftp: 22, ftp: 21, ftps: 21 }
// Orte mit Uebertragung in Teilen (parallel, fortsetzbar, Zeitfenster)
const PARTED = ['hidrive', 'webdav', 'sftp']
// Cloud-Orte: nur per Assistent (components/CloudTargetWizard.vue)
const CLOUD = ['sharepoint', 'onedrive_biz', 'onedrive', 'gdrive', 'dropbox']
const rewizard = ref(false)
const DEFAULT_OPTIONS = { provider: 'aws', region: 'eu-central-1', path_style: false, storage_class: '', insecure: false,
  protocol: 'webdav', ipv4: true, window: false, window_start: '22:00', window_end: '06:00', small_now: true, streams: null, part_mb: null }
const presets = ref({ aws: { label: 'Amazon S3', endpoint: '', region: 'eu-central-1', path_style: false } })
const errBox = ref(null)
const setupSteps = ref([])
const setupTodo = ref('')

function applyEndpoint() {
  const p = presets.value[form.value.options.provider]
  if (p && p.endpoint && p.endpoint.includes('{region}')) form.value.host = p.endpoint.replace('{region}', form.value.options.region || p.region)
}
function applyPreset() {
  const p = presets.value[form.value.options.provider]
  if (!p) return
  form.value.options.region = p.region
  form.value.options.path_style = !!p.path_style
  form.value.host = p.endpoint.replace('{region}', p.region)
}
async function showError(msg) {
  formError.value = msg
  await nextTick()
  errBox.value?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
}
function validate(f) {
  if (!(f.name || '').trim()) return 'Bitte einen Namen angeben.'
  if (CLOUD.includes(f.kind)) return ''
  if (f.kind === 's3') {
    if (!(f.share || '').trim()) return 'Bitte den Bucket angeben.'
    if (!f.secret_id && (!(f.username || '').trim() || !f.password)) return 'Bitte Access Key und Secret Key angeben.'
    return ''
  }
  if (PARTED.includes(f.kind) && f.options.window && !(f.options.window_start && f.options.window_end)) return 'Bitte Beginn und Ende des Zeitfensters angeben.'
  if (PARTED.includes(f.kind) && f.options.part_mb && (f.options.part_mb < 16 || f.options.part_mb > 3072)) return 'Teilgröße zwischen 16 und 3072 MB.'
  if (f.kind === 'hidrive') {
    if (!f.secret_id && (!(f.username || '').trim() || !f.password)) return 'Bitte HiDrive-Benutzer und Passwort angeben.'
    if ((f.username || '') !== (f.username || '').toLowerCase()) return 'HiDrive-Benutzer bitte klein schreiben.'
    return ''
  }
  if (f.kind !== 'local' && !(f.host || '').trim()) return f.kind === 'webdav' ? 'Bitte die WebDAV-Adresse angeben.' : 'Bitte Server bzw. NAS-Adresse angeben.'
  if (f.kind === 'smb' && !(f.share || '').trim()) return 'Für SMB bitte die Freigabe angeben (z. B. Backup).'
  if (f.port && (f.port < 1 || f.port > 65535)) return 'Port zwischen 1 und 65535.'
  return ''
}

function fmtBytes(v) {
  if (!v) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0; let x = Number(v)
  while (x >= 1024 && i < u.length - 1) { x /= 1024; i++ }
  return x.toFixed(i >= 3 ? 1 : 0) + ' ' + u[i]
}
async function load() {
  try {
    const [t, o] = await Promise.all([auth.api('/api/backups/targets'), auth.api('/api/backups/overview')])
    targets.value = t; vaultActive.value = !!o.vault_active; error.value = ''
    if (o.s3_presets) presets.value = o.s3_presets
  } catch (e) { error.value = e.message }
}
async function openForm(t) {
  rewizard.value = false
  formError.value = ''
  setupSteps.value = []
  setupTodo.value = ''
  nasList.value = await auth.api('/api/nas').catch(() => [])
  form.value = t
    ? { ...t, password: '', options: { ...DEFAULT_OPTIONS, region: '', ...(t.options || {}) } }
    : { name: '', kind: 'smb', host: '', port: null, share: '', path: 'rimperio', username: '', password: '', nas_id: null, enabled: true,
        options: { ...DEFAULT_OPTIONS } }
}
// Neuer HiDrive-Ort: nachts übertragen ist die Vorgabe (langsame Leitung zu HiDrive).
watch(() => form.value && form.value.kind, (kind, before) => {
  const f = form.value
  if (!f || f.id || kind !== 'hidrive' || before === 'hidrive') return
  f.options.window = true
  if (!f.name) f.name = 'STRATO HiDrive'
  if (!f.path) f.path = 'rimperio'
})
async function cloudDone(result) {
  const t = result && result.target
  notice.value = t ? `„${t.name}“ eingerichtet: ${t.where}` + (result.test_ok ? ' – Schreiben, Lesen, Löschen ok.' : ' – Test steht noch aus.') : ''
  form.value = null
  await load()
}
function toHiDrive() {
  form.value.kind = 'hidrive'
  form.value.host = ''
  form.value.options.protocol = 'webdav'
}
async function setupHiDrive() {
  formError.value = ''
  setupSteps.value = []
  setupTodo.value = ''
  const f = form.value
  f.username = (f.username || '').trim().toLowerCase()
  if (!(f.name || '').trim()) f.name = 'STRATO HiDrive'
  if (!f.secret_id && (!f.username || !f.password)) { await showError('Bitte HiDrive-Benutzer und Passwort eingeben.'); return }
  const problem = validate(f)
  if (problem) { await showError(problem); return }
  busy.value = true
  try {
    const r = await auth.api('/api/backups/hidrive/setup', { method: 'POST', body: {
      target_id: f.id || null, name: f.name.trim(), username: f.username, password: f.password || '',
      path: (f.path || '').trim() || 'rimperio', enabled: f.enabled, options: targetOptions(f) } })
    setupSteps.value = r.steps || []
    if (!r.ok) {
      setupTodo.value = r.todo || 'Kein Weg zu HiDrive gefunden.'
      await load()
      return
    }
    notice.value = `„${r.target.name}“ eingerichtet über ${r.protocol === 'sftp' ? 'SFTP' : 'WebDAV'}: ${r.where}`
    form.value = null
    await load()
  } catch (e) {
    await showError('Einrichten nicht möglich: ' + (e.message || 'unbekannter Fehler'))
  } finally { busy.value = false }
}
function fromNas() {
  const n = nasList.value.find(x => x.id === form.value.nas_id)
  if (n) { form.value.host = n.host; if (!form.value.name) form.value.name = n.name + ' – Backup' }
}
function targetOptions(f) {
  const o = f.options
  if (CLOUD.includes(f.kind)) return {}
  if (f.kind === 's3') return { provider: o.provider, region: o.region, path_style: o.path_style, storage_class: o.storage_class, insecure: o.insecure }
  if (!PARTED.includes(f.kind)) return {}
  const out = { window: !!o.window, small_now: o.small_now !== false }
  if (o.window) { out.window_start = o.window_start; out.window_end = o.window_end }
  if (o.streams) out.streams = Math.max(1, Math.min(8, Number(o.streams)))
  if (o.part_mb) out.part_mb = String(Math.round(Number(o.part_mb)))
  if (f.kind === 'hidrive') { out.protocol = o.protocol === 'sftp' ? 'sftp' : 'webdav'; out.ipv4 = o.ipv4 !== false }
  if (f.kind === 'webdav') out.insecure = !!o.insecure
  return out
}
async function save() {
  formError.value = ''
  const f = form.value
  const problem = validate(f)
  if (problem) { await showError(problem); return }
  busy.value = true
  let saved = null
  try {
    const body = { name: f.name.trim(), kind: f.kind, host: f.host || '', port: f.port || null, share: f.share || '', path: f.path || '',
      username: f.username || '', password: f.password || '', nas_id: f.nas_id || null, enabled: f.enabled,
      options: targetOptions(f) }
    saved = await auth.api(f.id ? `/api/backups/targets/${f.id}` : '/api/backups/targets', { method: f.id ? 'PUT' : 'POST', body })
  } catch (e) {
    busy.value = false
    await showError('Nicht gespeichert: ' + (e.message || 'unbekannter Fehler'))
    return
  }
  // Ab hier ist der Ort gespeichert - ein fehlgeschlagener Test laesst das Formular offen.
  form.value = { ...f, id: saved.id, secret_id: saved.secret_id, password: '' }
  try {
    const r = await auth.api(`/api/backups/targets/${saved.id}/test`, { method: 'POST' })
    if (!r.ok) {
      await load()
      await showError('Gespeichert, aber der Test schlug fehl: ' + (r.message || 'ohne Begründung'))
      return
    }
    notice.value = `„${saved.name}“ gespeichert. ${r.message}`
    form.value = null
    await load()
  } catch (e) {
    await showError('Gespeichert, Test nicht möglich: ' + (e.message || 'unbekannter Fehler'))
  } finally { busy.value = false }
}
async function test(t) {
  busy.value = true
  try {
    const r = await auth.api(`/api/backups/targets/${t.id}/test`, { method: 'POST' })
    if (r.ok) { notice.value = r.message; error.value = '' } else { error.value = r.message }
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function remove(t) {
  if (!confirm(`Ort „${t.name}“ entfernen? Die Dateien am Ort bleiben liegen.`)) return
  try { await auth.api(`/api/backups/targets/${t.id}`, { method: 'DELETE' }); await load() } catch (e) { error.value = e.message }
}
onMounted(load)
</script>

<style scoped>
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; }
.bt-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fill, minmax(min(100%, 22rem), 1fr)); }
.bt-card { padding: 1rem; display: flex; flex-direction: column; gap: .6rem; }
.bt-head { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.bt-where { overflow-wrap: anywhere; font-size: .8rem; }
.bt-facts { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem 1rem; margin: 0; font-size: .875rem; }
.bt-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.bt-facts dd { margin: 0; }
.bt-err { color: var(--color-danger); overflow-wrap: anywhere; }
.bt-wide { grid-column: 1 / -1; }
.bt-transfer { display: grid; grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr)); gap: .75rem; border: 1px solid var(--color-border);
  border-radius: 8px; padding: .75rem; }
.bt-transfer legend { padding: 0 .35rem; font-size: .8rem; color: var(--color-text-muted); }
.bt-transfer .is-wide { grid-column: 1 / -1; }
.bt-more summary { cursor: pointer; font-size: .85rem; color: var(--color-text-muted); }
.bt-more .bt-transfer { margin-top: .5rem; }
.bt-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .35rem; font-size: .85rem; }
.bt-steps li { display: flex; gap: .4rem; align-items: flex-start; overflow-wrap: anywhere; }
.bt-steps li.is-ok { color: var(--color-success, #22c55e); }
.bt-steps li.is-bad { color: var(--color-danger); }
</style>
