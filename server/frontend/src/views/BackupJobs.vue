<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Backup -> Auftraege: WAS gesichert wird, WANN und WOHIN.
                   RIMPERIO selbst, Ordner auf Rechnern (auch Raspberry Pi),
                   NAS-Konfiguration, Hyper Backup, Proxmox-VMs (auch weiter an einen Ort,
                   z. B. STRATO HiDrive), FRITZ!Box-Konfiguration. Aufbewahrung mit
                   Generationen, Höchstalter und Speichergrenze (RetentionEditor).
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Backup – Aufträge</h1>
        <p class="page-subtitle">
          Was wird gesichert, wann und wohin. Alles, was RIMPERIO selbst ablegt, ist verschlüsselt (AES-256-GCM);
          das Passwort liegt {{ ov.key?.backend === 'vaultwarden' ? 'in Vaultwarden' : 'lokal verschlüsselt' }} als „{{ ov.key?.name || 'Backup-Schlüssel' }}“.
          Orte unter <router-link to="/backups/targets">Orte</router-link>, Ergebnisse unter <router-link to="/backups/runs">Verlauf</router-link>.
        </p>
      </div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="!targets.length && false" @click="openForm()"><AppIcon name="plus" :size="16" /> Auftrag anlegen</button>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <p v-if="auth.isAdmin && !usableTargets.length" class="rmm-note is-info">Noch kein Ort außerhalb des Servers – RIMPERIO
      speichert selbst keine Sicherungen. Zuerst unter <router-link to="/backups/targets">Orte</router-link> festlegen, wohin
      gesichert wird (SMB-Freigabe auf dem NAS, SFTP oder Cloud-Speicher S3). Ohne Ort lassen sich nur Hyper-Backup- und
      Proxmox-Aufträge anlegen (die speichern am NAS bzw. auf dem Proxmox-Speicher).</p>
    <p v-if="localJobs.length" class="rmm-note is-error">{{ localJobs.length }} Auftrag/Aufträge sichern noch in einen Ordner auf dem
      RIMPERIO-Server ({{ localJobs.map(j => j.name).join(', ') }}). Das ist nicht mehr erlaubt – bitte auf einen Ort außerhalb umstellen,
      sonst laufen sie nicht mehr.</p>
    <p v-if="auth.isAdmin && !ov.vault_active" class="rmm-note is-info">Tipp: Mit <router-link to="/integrations/vault">Vaultwarden</router-link>
      liegen Backup-Passwort und alle Zugänge zentral in deinem Tresor statt nur auf diesem Server.</p>

    <div class="bj-tiles">
      <div class="card bj-tile"><span class="rmm-muted">Aufträge</span><strong>{{ ov.jobs || 0 }}</strong><span class="rmm-muted">{{ ov.enabled || 0 }} aktiv</span></div>
      <div class="card bj-tile"><span class="rmm-muted">Zuletzt erfolgreich</span><strong class="is-ok">{{ ov.ok || 0 }}</strong></div>
      <div class="card bj-tile"><span class="rmm-muted">Fehlgeschlagen</span><strong :class="ov.failed ? 'is-bad' : ''">{{ ov.failed || 0 }}</strong></div>
      <div class="card bj-tile"><span class="rmm-muted">Überfällig</span><strong :class="ov.overdue ? 'is-warn' : ''">{{ ov.overdue || 0 }}</strong></div>
      <div class="card bj-tile"><span class="rmm-muted">Belegt an den Orten</span><strong>{{ fmtBytes(ov.stored_bytes) }}</strong></div>
    </div>

    <section class="card">
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Auftrag</th><th>Was</th><th>Wohin</th><th>Wann</th><th>Letzter Lauf</th><th></th></tr></thead>
          <tbody>
            <tr v-if="!jobs.length"><td colspan="6" class="rmm-muted">Noch keine Aufträge.</td></tr>
            <tr v-for="j in jobs" :key="j.id" :style="j.enabled ? '' : 'opacity:.6'">
              <td><strong>{{ j.name }}</strong>
                <div><span class="badge badge-neutral">{{ j.kind_label }}</span>
                  <span v-if="j.encrypt" class="badge badge-success" title="AES-256-GCM">verschlüsselt</span>
                  <span v-if="j.overdue" class="badge badge-warning">überfällig</span></div></td>
              <td class="bj-src">{{ j.source_label }}</td>
              <td>{{ j.target ? j.target.name : (j.kind === 'nas_task' ? 'Ziel der Hyper-Backup-Aufgabe' : j.kind === 'pve' ? 'Proxmox-Speicher' : '–') }}
                <div v-if="j.kind === 'pve' && j.target" class="rmm-muted">über Proxmox{{ j.source?.keep_on_pve ? ', Kopie bleibt dort' : '' }}</div></td>
              <td>{{ fmtSchedule(j.schedule) }}<div class="rmm-muted">nächster: {{ j.next_run_at ? fmtTime(j.next_run_at) : '–' }}</div>
                <div v-if="!ownStorage(j)" class="rmm-muted" :title="'Aufbewahrung: ' + (j.retention_summary || '')">behalten: {{ j.retention_summary || j.keep_last }}</div></td>
              <td>
                <template v-if="j.last_run">
                  <span class="badge" :class="RUN[j.last_run.status]?.[0]">{{ RUN[j.last_run.status]?.[1] || j.last_run.status }}</span>
                  {{ fmtAgo(j.last_run.started_at) }}
                  <div class="rmm-muted">{{ fmtBytes(j.last_run.size_bytes) }}</div>
                  <div v-if="j.last_run.status === 'running' && j.last_run.detail?.confirm" class="bj-confirm">{{ j.last_run.detail.confirm }}</div>
                  <div v-if="j.last_run.error" class="rmm-muted bj-err">{{ j.last_run.error }}</div>
                </template>
                <span v-else class="rmm-muted">noch nie</span>
              </td>
              <td class="rmm-actions" style="justify-content:flex-end">
                <template v-if="auth.isAdmin">
                  <button class="btn btn-primary btn-sm" :disabled="busy || j.running" @click="run(j)">{{ j.running ? 'läuft …' : 'Jetzt sichern' }}</button>
                  <router-link class="btn btn-ghost btn-sm" :to="{ path: '/backups/runs', query: { job: j.id } }">Verlauf</router-link>
                  <button class="btn btn-ghost btn-sm" @click="openForm(j)">Bearbeiten</button>
                  <button v-if="j.kind !== 'nas_task'" class="btn btn-ghost btn-sm" title="Gleiche Quelle und gleicher Zeitplan, anderer Ort" @click="copyJob(j)">Kopieren</button>
                  <button class="btn btn-ghost btn-sm" @click="remove(j)">Entfernen</button>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Formular ------------------------------------------------------------ -->
    <div v-if="form" class="modal-backdrop" @click.self="form = null">
      <div class="modal max-w-3xl">
        <div class="card-header"><h2 class="card-title">{{ form.id ? form.name : 'Backup-Auftrag anlegen' }}</h2>
          <button class="btn-icon" aria-label="Schließen" @click="form = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body rmm-form overflow-y-auto">
          <label class="is-wide">Was soll gesichert werden?
            <select v-model="form.kind" class="select" :disabled="!!form.id">
              <option v-for="(label, k) in KINDS" :key="k" :value="k">{{ label }}</option>
            </select></label>
          <label class="is-wide">Name<input v-model="form.name" class="input" :placeholder="suggestName" /></label>

          <!-- Quelle -->
          <template v-if="form.kind === 'rimperio'">
            <div class="is-wide bj-scopes">
              <span class="rmm-muted">Bereiche (leer = Standard):</span>
              <label v-for="s in scopes" :key="s.id" class="pol-check" :title="s.hint"><input v-model="form.source.scopes" type="checkbox" :value="s.id" /> {{ s.label }}</label>
            </div>
          </template>
          <template v-if="form.kind === 'files'">
            <label class="is-wide">Rechner
              <select v-model="form.source.agent_uid" class="select">
                <option value="">— wählen —</option>
                <option v-for="a in agents" :key="a.agent_uid" :value="a.agent_uid">{{ a.hostname }} ({{ a.platform }}{{ a.online ? '' : ', offline' }})</option>
              </select></label>
            <label class="is-wide">Ordner (einer je Zeile)
              <textarea v-model="pathsText" class="input" rows="3" :placeholder="selectedAgent?.platform === 'windows' ? 'C:\\Daten\nD:\\Projekte' : '/etc\n/home\n/opt/homeassistant'" /></label>
            <label class="is-wide">Ausschließen (Muster, einer je Zeile, optional)
              <textarea v-model="excludesText" class="input" rows="2" placeholder="*.tmp&#10;node_modules" /></label>
            <p class="is-wide rmm-muted">Der Agent packt die Ordner (tar.gz) und schickt sie per HTTPS an RIMPERIO; verschlüsselt wird beim Empfang,
              der Rechner bekommt nie Zugang zum Ort. Linux: mit root-Rechten über das Hilfsskript des Agents (Agent ab diesem Stand),
              sonst nur, was das Dienstkonto lesen darf. Windows: tar.exe (ab Windows 10).</p>
          </template>
          <template v-if="form.kind === 'nas_config' || form.kind === 'nas_task'">
            <label class="is-wide">NAS
              <select v-model.number="form.source.nas_id" class="select" @change="loadTasks">
                <option :value="null">— wählen —</option>
                <option v-for="n in nasList.filter(x => x.vendor === 'synology')" :key="n.id" :value="n.id">{{ n.name }} ({{ n.host }})</option>
              </select></label>
            <label v-if="form.kind === 'nas_task'" class="is-wide">Hyper-Backup-Aufgabe
              <select v-model="form.source.task_id" class="select" @change="taskName">
                <option :value="null">— wählen —</option>
                <option v-for="t in tasks" :key="t.id" :value="t.id">{{ t.name }} (#{{ t.id }})</option>
              </select></label>
            <p v-if="form.kind === 'nas_config'" class="is-wide rmm-muted">Die DSM-Konfiguration (.dss: Benutzer, Freigaben, Einstellungen) – klein und schnell, ideal vor jedem Update.</p>
            <p v-else class="is-wide rmm-muted">RIMPERIO startet die Aufgabe auf dem NAS und wartet auf das Ergebnis. Ziel, Versionierung und Verschlüsselung
              stellt Hyper Backup selbst ein.</p>
          </template>
          <template v-if="form.kind === 'fritz_config'">
            <label class="is-wide">FRITZ!Box
              <select v-model.number="form.source.fritz_id" class="select">
                <option :value="null">— wählen —</option>
                <option v-for="f in fritzList" :key="f.id" :value="f.id">{{ f.name }} ({{ f.model || f.host }})</option>
              </select></label>
            <p class="is-wide rmm-muted">Die Konfiguration der Box (.export: Internet, WLAN, Telefonie, Heimnetz, Benutzer) – wie
              <em>System → Sicherung</em> an der Box. RIMPERIO holt sie über die Sonde; das Kennwort der Datei liegt im Tresor.
              Vor jedem FRITZ!OS-Update aus RIMPERIO läuft der Auftrag automatisch.</p>
          </template>
          <template v-if="form.kind === 'pve'">
            <label>Proxmox-Host
              <select v-model.number="form.source.host_id" class="select">
                <option :value="null">— wählen —</option>
                <option v-for="h in pveHosts" :key="h.id" :value="h.id">{{ h.name }}</option>
              </select></label>
            <label>VM / Container
              <select v-model="guestKey" class="select">
                <option value="">— wählen —</option>
                <option v-for="g in guests" :key="g.key" :value="g.key">{{ g.vmid }} · {{ g.name }} ({{ g.type === 'lxc' ? 'CT' : 'VM' }}, {{ g.node }})</option>
              </select></label>
            <label class="is-wide">Speicher in Proxmox (leer = Standard des Hosts{{ ownStorage(form) ? '' : ' bzw. „local“' }})<input v-model="form.source.storage" class="input" :placeholder="ownStorage(form) ? 'local / pbs' : 'local'" /></label>
            <p class="is-wide rmm-muted">Ohne Ort bleibt die Sicherung auf dem Proxmox-Speicher. Mit Ort (z. B. STRATO HiDrive, S3, NAS)
              legt Proxmox sie zuerst dort ab, schickt sie dann per HTTPS an RIMPERIO, und RIMPERIO bringt sie – verschlüsselt –
              an den Ort. Dafür braucht der Zugang zu Proxmox Shell-Rechte (root@pam) und der Speicher muss Dateien ablegen
              (z. B. „local“, NFS, CIFS – nicht Proxmox Backup Server).</p>
            <template v-if="!ownStorage(form)">
              <label class="pol-check is-wide"><input v-model="form.source.keep_on_pve" type="checkbox" /> Kopie zusätzlich in Proxmox behalten
                <span class="rmm-muted">(sonst dort gelöscht, sobald sie am Ort ist)</span></label>
              <label class="pol-check is-wide"><input v-model="form.source.insecure" type="checkbox" /> Zertifikat von RIMPERIO nicht prüfen
                <span class="rmm-muted">(nur bei selbstsigniertem Zertifikat nötig)</span></label>
            </template>
          </template>

          <!-- Ziel: beim Anlegen beliebig viele Orte (je Ort ein Auftrag) -->
          <fieldset v-if="!form.id && form.kind !== 'nas_task' && usableTargets.length" class="is-wide bj-targets">
            <legend>Wohin – ein oder mehrere Orte{{ form.kind === 'pve' ? ' (keiner = nur Proxmox-Speicher)' : '' }}</legend>
            <label v-for="t in usableTargets" :key="t.id" class="pol-check"><input v-model="form.target_ids" type="checkbox" :value="t.id" />
              {{ t.name }} <span class="rmm-muted">– {{ t.kind_label }}</span>
              <span v-if="usedFor(t.id)" class="badge badge-neutral" title="Für diese Quelle gibt es schon einen Auftrag auf diesem Ort">schon vorhanden</span></label>
            <p class="rmm-muted">Mehrere Orte = ein Auftrag je Ort, mit gleicher Quelle und gleichem Zeitplan. Jeder Ort hat seinen
              eigenen Verlauf und seine eigene Aufbewahrung; ist ein Ort einmal nicht erreichbar, laufen die anderen trotzdem.
              Geräte wie die FRITZ!Box oder das NAS werden dabei zur selben Uhrzeit nur einmal abgefragt.</p>
          </fieldset>
          <label v-else-if="form.kind !== 'nas_task'" class="is-wide">Wohin
            <select v-model.number="form.target_id" class="select">
              <option :value="null">{{ form.kind === 'pve' ? '— nur Proxmox-Speicher —' : '— Ort wählen —' }}</option>
              <option v-for="t in usableTargets" :key="t.id" :value="t.id">{{ t.name }} – {{ t.kind_label }}</option>
            </select>
            <span v-if="!usableTargets.length" class="rmm-note" :class="form.kind === 'pve' ? '' : 'is-error'">Kein Ort vorhanden. Bitte zuerst unter
              <router-link to="/backups/targets">Backup → Orte</router-link> einen anlegen.</span>
            <span v-if="form.id" class="rmm-muted">Weitere Orte für dieselbe Quelle: in der Liste „Kopieren“.</span></label>
          <template v-if="!ownStorage(form)">
            <label class="pol-check"><input v-model="form.encrypt" type="checkbox" :disabled="needsEncrypt && form.encrypt" /> verschlüsseln (empfohlen)</label>
            <span v-if="needsEncrypt" class="rmm-note is-wide">Sensible Bereiche (Benutzer, Token, Zugangsdaten) werden nur verschlüsselt gesichert.</span>
            <label v-if="form.encrypt" class="pol-check"><input v-model="form.own_key" type="checkbox" /> eigener Schlüssel für diesen Auftrag</label>
          </template>

          <!-- Zeitplan -->
          <label>Zeitplan
            <select v-model="form.schedule.type" class="select">
              <option value="daily">täglich</option><option value="weekly">an bestimmten Tagen</option>
              <option value="hourly">alle paar Stunden</option><option value="manual">nur von Hand</option>
            </select></label>
          <label v-if="['daily', 'weekly'].includes(form.schedule.type)">Uhrzeit<input v-model="form.schedule.time" type="time" class="input" /></label>
          <label v-if="form.schedule.type === 'hourly'">alle … Stunden<input v-model.number="form.schedule.every_hours" type="number" min="1" max="168" class="input" /></label>
          <div v-if="form.schedule.type === 'weekly'" class="is-wide bj-days">
            <label v-for="(dn, i) in DAYS" :key="i" class="pol-check"><input v-model="form.schedule.days" type="checkbox" :value="i" /> {{ dn }}</label>
          </div>
          <RetentionEditor v-if="!ownStorage(form)" v-model="form.ret" :preview="retPreview" @change="schedulePreview" />
          <label>Melden, wenn älter als (Stunden, 0 = aus Zeitplan)<input v-model.number="form.max_age_hours" type="number" min="0" class="input" /></label>
          <label class="pol-check"><input v-model="form.enabled" type="checkbox" /> aktiv</label>
          <label class="is-wide">Notiz<input v-model="form.note" class="input" /></label>
          <p v-if="formError" class="is-wide rmm-note is-error">{{ formError }}</p>
          <div class="is-wide rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="busy" @click="save">Speichern</button>
            <button class="btn btn-ghost btn-sm" @click="form = null">Abbrechen</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import RetentionEditor from '../components/RetentionEditor.vue'
import { fmtAgo, fmtTime } from '../utils/rmm'

const auth = useAuthStore()
const route = useRoute()
const jobs = ref([])
const targets = ref([])
// RIMPERIO speichert nicht selbst: nur Orte ausserhalb des Servers sind waehlbar.
const usableTargets = computed(() => targets.value.filter(t => t.enabled && t.kind !== 'local'))
// Sensible Bereiche (users, agents, nas_backup …) nur verschluesselt - das Backend lehnt sonst ab.
// Leere Auswahl = Standardumfang, und der enthaelt sensible Bereiche.
const needsEncrypt = computed(() => {
  if (!form.value || form.value.kind !== 'rimperio') return false
  const picked = form.value.source.scopes || []
  const list = picked.length ? scopes.value.filter(s => picked.includes(s.id)) : scopes.value.filter(s => s.default)
  return list.some(s => s.sensitive)
})
const localJobs = computed(() => jobs.value.filter(j => j.target && j.target.kind === 'local'))
const ov = ref({})
const agents = ref([])
const nasList = ref([])
const fritzList = ref([])
const pveHosts = ref([])
const scopes = ref([])
const tasks = ref([])
const form = ref(null)
const formError = ref('')
const error = ref('')
const notice = ref('')
const busy = ref(false)
const pathsText = ref('')
const excludesText = ref('')
const guestKey = ref('')
let timer = null

const KINDS = { rimperio: 'RIMPERIO-Server (Datenbank, Einstellungen)', files: 'Ordner auf einem Rechner (Linux, Windows, Raspberry Pi)',
  nas_config: 'NAS-Konfiguration (Synology .dss)', nas_task: 'Hyper Backup auf dem NAS anstoßen und überwachen', pve: 'Proxmox-VM/-Container (vzdump)',
  fritz_config: 'FRITZ!Box-Konfiguration (.export)' }
const RUN = { done: ['badge-success', 'ok'], error: ['badge-danger', 'Fehler'], running: ['badge-primary', 'läuft'],
  waiting: ['badge-primary', 'wartet auf Rechner'], paused: ['badge-warning', 'pausiert – nächstes Fenster'], deleted: ['badge-neutral', 'entfernt'] }
const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']

// NAS-Aufgabe und Proxmox ohne Ort sichern auf ihr eigenes Ziel – ohne Verschlüsselung und Aufbewahrung hier.
function ownStorage(f) {
  if (!f) return false
  if (f.kind === 'nas_task') return true
  if (f.kind !== 'pve') return false
  return !(f.id ? f.target_id : (f.target_ids || []).length)
}
const selectedAgent = computed(() => agents.value.find(a => a.agent_uid === form.value?.source?.agent_uid))
const guests = computed(() => {
  const h = pveHosts.value.find(x => x.id === form.value?.source?.host_id)
  return (h?.guests || []).map(g => ({ ...g, key: `${g.node}|${g.vmid}|${g.type || 'qemu'}` }))
})
const suggestName = computed(() => {
  const f = form.value
  if (!f) return ''
  if (f.kind === 'files') return (selectedAgent.value?.hostname || 'Rechner') + ' – Ordner'
  if (f.kind === 'fritz_config') return (fritzList.value.find(x => x.id === f.source.fritz_id)?.name || 'FRITZ!Box') + ' – Konfiguration'
  if (f.kind === 'nas_config') return (nasList.value.find(n => n.id === f.source.nas_id)?.name || 'NAS') + ' – Konfiguration'
  if (f.kind === 'nas_task') return (nasList.value.find(n => n.id === f.source.nas_id)?.name || 'NAS') + ' – ' + (f.source.task_name || 'Hyper Backup')
  if (f.kind === 'pve') return 'Proxmox ' + (f.source.vmid || '')
  return 'RIMPERIO-Server'
})
watch(guestKey, k => {
  if (!form.value || !k) return
  const [node, vmid, type] = k.split('|')
  Object.assign(form.value.source, { node, vmid: Number(vmid), guest_type: type })
})

function fmtBytes(v) {
  if (v == null || isNaN(v) || !v) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0; let x = Number(v)
  while (x >= 1024 && i < u.length - 1) { x /= 1024; i++ }
  return (i >= 2 ? x.toFixed(1) : Math.round(x)) + ' ' + u[i]
}
function fmtSchedule(s) {
  if (!s || s.type === 'manual') return 'nur von Hand'
  if (s.type === 'hourly') return `alle ${s.every_hours || 6} h`
  if (s.type === 'weekly') return (s.days || []).map(d => DAYS[d]).join(', ') + ' ' + (s.time || '')
  return 'täglich ' + (s.time || '02:30')
}

async function load() {
  try {
    const [j, t, o] = await Promise.all([auth.api('/api/backups/jobs'), auth.api('/api/backups/targets'), auth.api('/api/backups/overview')])
    jobs.value = j; targets.value = t; ov.value = o
    error.value = ''
    clearTimeout(timer)
    if (j.some(x => x.running || ['running', 'waiting'].includes(x.last_run?.status))) timer = setTimeout(load, 4000)
  } catch (e) { error.value = e.message }
}
async function loadRefs() {
  const tasksList = [auth.api('/api/rmm/agents').catch(() => []), auth.api('/api/nas').catch(() => []),
    auth.api('/api/patching/pve/hosts').catch(() => []), auth.api('/api/backup/overview').catch(() => ({ scopes: [] })),
    auth.api('/api/fritzbox').catch(() => [])]
  const [a, n, p, b, fz] = await Promise.all(tasksList)
  agents.value = a; nasList.value = n; pveHosts.value = p; scopes.value = b.scopes || []; fritzList.value = fz
}
async function loadTasks() {
  tasks.value = []
  if (form.value?.kind === 'nas_task' && form.value.source.nas_id) {
    try { tasks.value = await auth.api(`/api/nas/${form.value.source.nas_id}/backup-tasks`) } catch { /* leer */ }
  }
}
function taskName() {
  const t = tasks.value.find(x => x.id === form.value.source.task_id)
  form.value.source.task_name = t?.name || ''
}

function blank(kind = 'rimperio') {
  return { name: '', kind, source: { scopes: [], paths: [], excludes: [], agent_uid: '', nas_id: null, task_id: null, host_id: null, storage: '', fritz_id: null, keep_on_pve: false, insecure: false },
    target_id: usableTargets.value[0]?.id ?? null, target_ids: [], encrypt: true, own_key: false,
    schedule: { type: 'daily', time: '02:30', days: [6], every_hours: 6, tz: 'Europe/Berlin' },
    keep_last: 3, keep_days: 0, max_age_hours: 0, enabled: true, note: '',
    // Aufbewahrung neuer Auftraege: Smart (7 Tage, 4 Wochen, 12 Monate je eine)
    ret: { ...SMART_RET } }
}
const SMART_RET = { keep_last: 3, keep_days: 0, daily: 7, weekly: 4, monthly: 12, yearly: 0, max_days: 0, max_gb: 0 }
const RET_EXTRA = ['daily', 'weekly', 'monthly', 'yearly', 'max_days', 'max_gb']
const retPreview = ref(null)
let previewTimer = null
function schedulePreview() {
  clearTimeout(previewTimer)
  const f = form.value
  if (!f?.id) { retPreview.value = null; return }
  previewTimer = setTimeout(async () => {
    const r = f.ret || {}
    try {
      retPreview.value = await auth.api(`/api/backups/jobs/${f.id}/retention/preview`, { method: 'POST', body: {
        keep_last: Math.max(0, Number(r.keep_last) || 0), keep_days: Math.max(0, Number(r.keep_days) || 0),
        retention: Object.fromEntries(RET_EXTRA.map(k => [k, Math.max(0, Number(r[k]) || 0)])) } })
    } catch { retPreview.value = null }
  }, 400)
}
async function openForm(j, preset) {
  formError.value = ''
  retPreview.value = null
  await loadRefs()
  if (j) {
    form.value = { ...blank(j.kind), ...JSON.parse(JSON.stringify(j)), own_key: !!j.key_secret_id }
    form.value.ret = { ...SMART_RET, ...(j.retention || {}), keep_last: j.keep_last ?? 0, keep_days: j.keep_days ?? 0 }
    form.value.source = { ...blank(j.kind).source, ...j.source }
    form.value.schedule = { ...blank().schedule, ...j.schedule }
  } else {
    form.value = blank(preset?.kind)
    if (preset?.nas) form.value.source.nas_id = Number(preset.nas)
    if (preset?.fritz) form.value.source.fritz_id = Number(preset.fritz)
    if (preset?.agent) form.value.source.agent_uid = String(preset.agent)
    if (preset?.task) { form.value.source.task_id = isNaN(Number(preset.task)) ? preset.task : Number(preset.task); form.value.source.task_name = preset.task_name || '' }
    if (['nas_config', 'fritz_config'].includes(preset?.kind)) form.value.schedule = { ...form.value.schedule, type: 'weekly', days: [6], time: '02:00' }
    // Vorschlag: der erste Ort, auf den diese Quelle noch nicht gesichert wird
    const free = usableTargets.value.find(t => !usedFor(t.id))
    form.value.target_ids = free ? [free.id] : []
  }
  pathsText.value = (form.value.source.paths || []).join('\n')
  excludesText.value = (form.value.source.excludes || []).join('\n')
  guestKey.value = form.value.source.vmid ? `${form.value.source.node}|${form.value.source.vmid}|${form.value.source.guest_type || 'qemu'}` : ''
  schedulePreview()
  await loadTasks()
}
// Gleiche Quelle wie die Formular-Quelle (fuer „schon vorhanden“ und den Vorschlag)
function sameSource(j, f) {
  if (!f || j.kind !== f.kind) return false
  const a = j.source || {}; const b = f.source || {}
  if (f.kind === 'fritz_config') return a.fritz_id === b.fritz_id
  if (f.kind === 'nas_config') return a.nas_id === b.nas_id
  if (f.kind === 'files') return a.agent_uid === b.agent_uid && (a.paths || []).join('|') === (b.paths || []).join('|')
  if (f.kind === 'pve') return a.host_id === b.host_id && Number(a.vmid) === Number(b.vmid)
  return f.kind === 'rimperio'
}
function usedFor(targetId) {
  return jobs.value.some(j => j.target_id === targetId && sameSource(j, form.value))
}
async function copyJob(j) {
  await openForm(j)
  const f = form.value
  delete f.id
  f.name = j.name.replace(/\s+→\s+[^→]+$/, '')
  f.last_run = null
  f.own_key = false
  const free = usableTargets.value.find(t => !usedFor(t.id))
  f.target_ids = free ? [free.id] : []
}
async function save() {
  formError.value = ''
  const f = form.value
  const body = { ...f, name: (f.name || '').trim() || suggestName.value, source: { ...f.source } }
  delete body.id; delete body.target; delete body.last_run; delete body.running
  delete body.ret; delete body.retention_summary; delete body.retention_managed; delete body.retention
  if (!f.id && f.kind !== 'nas_task') {
    body.target_ids = (f.target_ids || []).filter(id => usableTargets.value.some(t => t.id === id))
    body.target_id = body.target_ids[0] ?? null
  } else delete body.target_ids
  if (f.kind === 'files') {
    body.source.paths = pathsText.value.split('\n').map(s => s.trim()).filter(Boolean)
    body.source.excludes = excludesText.value.split('\n').map(s => s.trim()).filter(Boolean)
  }
  // Wochentage nur bei „wöchentlich“ – sonst lief „täglich“ früher nur sonntags.
  body.schedule = { ...f.schedule }
  if (body.schedule.type !== 'weekly') delete body.schedule.days
  if (needsEncrypt.value) body.encrypt = true
  const own = f.kind === 'nas_task' || (f.kind === 'pve' && !body.target_id)
  if (own) { body.target_id = null; body.encrypt = false }
  else if (!body.target_id || !usableTargets.value.some(t => t.id === body.target_id)) {
    formError.value = usableTargets.value.length
      ? 'Bitte einen Ort wählen, wohin gesichert wird.'
      : 'Es gibt noch keinen Ort außerhalb des Servers – bitte zuerst unter Backup → Orte einen anlegen.'
    return
  }
  if (!own) {
    const r = f.ret || {}
    body.keep_last = Math.max(0, Number(r.keep_last) || 0)
    body.keep_days = Math.max(0, Number(r.keep_days) || 0)
    body.retention = Object.fromEntries(RET_EXTRA.map(k => [k, Math.max(0, Number(r[k]) || 0)]))
    if (!body.keep_last && !body.keep_days && !['daily', 'weekly', 'monthly', 'yearly'].some(k => body.retention[k])) {
      formError.value = 'Bitte angeben, wie viele Sicherungen behalten werden (letzte n, Tage oder je Tag/Woche/Monat).'; return
    }
  }
  const pending = f.id && !own && retPreview.value?.delete_count ? retPreview.value : null
  busy.value = true
  try {
    const res = await auth.api(f.id ? `/api/backups/jobs/${f.id}` : '/api/backups/jobs', { method: f.id ? 'PUT' : 'POST', body })
    form.value = null
    notice.value = Array.isArray(res) ? `${res.length} Aufträge angelegt – je Ort einer: ${res.map(r => r.name).join(', ')}.` : 'Gespeichert.'
    if (pending && confirm(`Nach der neuen Aufbewahrung sind ${pending.delete_count} ältere Sicherung(en) überzählig.\n\n`
        + 'OK = jetzt am Ort löschen, Abbrechen = beim nächsten Lauf bzw. beim nächtlichen Aufräumen')) {
      try {
        const out = await auth.api(`/api/backups/jobs/${f.id}/retention/apply`, { method: 'POST' })
        notice.value = `Gespeichert – ${out.removed} alte Sicherung(en) gelöscht.`
      } catch (e) { error.value = e.message }
    }
    await load()
  } catch (e) { formError.value = e.message } finally { busy.value = false }
}
async function run(j) {
  busy.value = true
  try { await auth.api(`/api/backups/jobs/${j.id}/run`, { method: 'POST' }); notice.value = `„${j.name}“ gestartet.`; await load() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function remove(j) {
  if (!confirm(`Auftrag „${j.name}“ entfernen?`)) return
  const files = confirm('Auch die gespeicherten Sicherungen dieses Auftrags am Ort löschen?\n\nOK = löschen, Abbrechen = Dateien behalten')
  try { await auth.api(`/api/backups/jobs/${j.id}?delete_files=${files}`, { method: 'DELETE' }); await load() } catch (e) { error.value = e.message }
}

function onKey(e) { if (e.key === 'Escape' && form.value) form.value = null }
onMounted(async () => {
  window.addEventListener('keydown', onKey)
  await load()
  if (route.query.new && auth.isAdmin) openForm(null, { kind: String(route.query.new), nas: route.query.nas, task: route.query.task, task_name: route.query.task_name, agent: route.query.agent, fritz: route.query.fritz })
})
onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); clearTimeout(timer); clearTimeout(previewTimer) })
</script>

<style scoped>
.pol-check { flex-direction: row !important; align-items: center; gap: .4rem !important; }
.bj-tiles { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); }
.bj-tile { padding: .75rem 1rem; display: flex; flex-direction: column; gap: .15rem; }
.bj-tile strong { font-size: 1.4rem; }
.bj-tile .is-ok { color: var(--color-success); }
.bj-tile .is-bad { color: var(--color-danger); }
.bj-tile .is-warn { color: var(--color-warning); }
.bj-src { max-width: 22rem; overflow-wrap: anywhere; }
.bj-err { color: var(--color-danger); max-width: 18rem; overflow-wrap: anywhere; }
.bj-confirm { color: var(--color-warning); font-weight: 600; max-width: 18rem; overflow-wrap: anywhere; }
.bj-targets { display: flex; flex-direction: column; gap: .35rem; border: 1px solid var(--color-border); border-radius: 8px; padding: .75rem; }
.bj-targets legend { padding: 0 .35rem; font-size: .8rem; color: var(--color-text-muted); }
.bj-targets p { margin: .25rem 0 0; font-size: .8rem; }
.bj-scopes, .bj-days { display: flex; flex-wrap: wrap; gap: .4rem 1rem; align-items: center; }
td .badge + .badge { margin-left: .25rem; }
</style>
