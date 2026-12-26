<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Fernwartung: Liste der Rechner mit RIMPERIO-Agent,
                   Agent-Update (von Hand oder automatisch, app/agentupdate.py)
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
        <!-- Mandanten: der Betreiber waehlt, fuer wen die Installer gelten. Einladung,
             Standort und angebotene Installer kommen dann von diesem Mandanten. -->
        <div v-if="setup.can_choose" class="agent-key mb-3">
          <label class="rmm-muted">Für Mandant
            <select v-model="target" class="select" @change="switchTarget">
              <option v-for="c in setup.choices" :key="c.id" :value="c.id">
                {{ c.name }}{{ c.is_active ? '' : ' (gesperrt)' }}
              </option>
            </select>
          </label>
          <p class="rmm-muted flex-1">
            Rechner, die sich mit diesen Befehlen anmelden, gehören
            <strong>{{ setup.tenant ? setup.tenant.name : 'dem Betreiber' }}</strong>.
            Welche Installer ein Mandant bekommt, steht unter
            <router-link to="/tenants">Mandanten → Bearbeiten</router-link>.
          </p>
        </div>
        <p v-else-if="setup.tenant" class="rmm-muted mb-3">
          Rechner, die sich mit diesen Befehlen anmelden, gehören <strong>{{ setup.tenant.name }}</strong>.
        </p>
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
          <label class="rmm-muted">Standort
            <input v-model="siteName" class="input" style="max-width: 12rem" placeholder="Standard" />
          </label>
          <button class="btn btn-secondary btn-sm" :disabled="keyBusy" @click="newInvite">{{ keyBusy ? 'Erzeuge…' : 'Neu erzeugen' }}</button>
          <button class="btn btn-secondary btn-sm" :disabled="!key" @click="copy('key', key)">{{ copied === 'key' ? 'Kopiert ✓' : 'Kopieren' }}</button>
        </div>
        <p v-if="keyNote" class="rmm-muted mt-1">{{ keyNote }}</p>
        <p v-if="setup.loaded && !commands.length && !offersDsm" class="rmm-note mt-4">
          Für {{ setup.tenant ? setup.tenant.name : 'diesen Mandanten' }} ist kein Installer freigegeben
          (<router-link to="/tenants">Mandanten → Bearbeiten</router-link>).
        </p>
        <template v-for="c in commands" :key="c.id">
          <div class="cmd-head mt-4">
            <h3 class="card-title">{{ c.title }}</h3>
            <button class="btn btn-primary btn-sm" @click="copy(c.id, c.text)">
              <AppIcon :name="copied === c.id ? 'check' : 'copy'" :size="14" /> {{ copied === c.id ? 'Kopiert' : 'Kopieren' }}
            </button>
          </div>
          <pre class="rmm-pre cmd-pre" title="Klicken zum Kopieren" @click="copy(c.id, c.text)">{{ c.text }}</pre>
        </template>
        <template v-if="offersWindows">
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
        </template>
        <template v-if="offersDsm">
          <div class="cmd-head mt-4">
            <h3 class="card-title">{{ dsmEntry.title }}</h3>
            <button class="btn btn-primary btn-sm" :disabled="dsmBusy" @click="downloadDsm">
              <AppIcon name="download" :size="14" /> {{ dsmBusy ? 'Baue Paket…' : 'Paket herunterladen' }}
            </button>
          </div>
          <p class="rmm-muted">{{ dsmEntry.hint }}</p>
          <p v-if="dsmNote" class="rmm-muted mt-1">{{ dsmNote }}</p>
        </template>
        <p v-if="offersLinux" class="rmm-muted mt-2">
          Der Agent läuft unter dem Dienstkonto <code>rimperio</code>, <strong>nicht als root</strong>
          (anderes Konto: <code>--user NAME</code>; fehlt es, wird es angelegt). Alles liegt unter
          <code>/opt/RMM/rimperio</code>. Updates und Neustart spielt er über ein festes Hilfsskript per
          <code>sudo</code> ein (<code>--sudo limited</code>, Standard); <code>--sudo full</code> erlaubt
          Befehlen aus der Oberfläche zusätzlich <code>sudo</code>, <code>--sudo none</code> nimmt alle Rechte.
        </p>
      </div>
    </section>

    <!-- Agent-Update: Agents auf die Version des Servers bringen -->
    <section v-if="upd" class="card mb-4">
      <div class="card-header">
        <h2 class="card-title">Agent-Update</h2>
        <div class="rmm-actions">
          <span class="rmm-muted">Zielversion <strong>{{ upd.target }}</strong></span>
          <button v-if="auth.isAdmin && upd.paused" class="btn btn-secondary btn-sm" :disabled="updBusy" @click="resumeUpdates">
            Automatik fortsetzen
          </button>
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="updBusy || !upd.outdated" @click="updateAll">
            <AppIcon name="download" :size="14" /> {{ upd.outdated ? `${upd.outdated} veraltete jetzt aktualisieren` : 'Alle aktuell' }}
          </button>
        </div>
      </div>
      <div class="card-body">
        <p class="rmm-muted">
          Ändert sich etwas am Agent, bringt RIMPERIO die Rechner auf die neue Version: erst einen als Vorreiter, danach in
          Gruppen. Fertig ist ein Update erst, wenn sich der Agent mit der neuen Version zurückmeldet. Linux über das
          Hilfsskript (Prüfsumme ist Pflicht), Windows per MSI bzw. Programmdatei (Prüfsumme und Signatur),
          Synology-Pakete über das DSM-Paket.
          <span v-if="!upd.release_ready"> Die Dateien zu {{ upd.target }} liegen noch nicht im Release – die Automatik wartet.</span>
        </p>
        <p v-if="upd.paused" class="rmm-note is-error mt-2">Automatik angehalten: {{ upd.paused_reason }}</p>
        <div class="upd-counts mt-2">
          <span v-for="(n, k) in upd.counts" :key="k" class="badge" :class="UPD_BADGE[k] || 'badge-neutral'">{{ UPD_LABEL[k] || k }}: {{ n }}</span>
        </div>
        <div v-if="auth.isAdmin" class="rmm-form mt-3">
          <label class="pol-check"><input v-model="updCfg.auto" type="checkbox" @change="saveUpd" /> automatisch aktualisieren</label>
          <label class="pol-check"><input v-model="updCfg.only_changed" type="checkbox" @change="saveUpd" /> nur, wenn sich am Agent etwas geändert hat</label>
          <label>gleichzeitig (nach dem Vorreiter)
            <input v-model.number="updCfg.batch" type="number" min="1" max="50" class="input" style="max-width: 6rem" @change="saveUpd" /></label>
          <label class="pol-check"><input v-model="updCfg.window.enabled" type="checkbox" @change="saveUpd" /> nur im Zeitfenster</label>
          <template v-if="updCfg.window.enabled">
            <label>von<input v-model="updCfg.window.start" type="time" class="input" style="max-width: 8rem" @change="saveUpd" /></label>
            <label>bis<input v-model="updCfg.window.end" type="time" class="input" style="max-width: 8rem" @change="saveUpd" /></label>
          </template>
        </div>
        <div v-if="auth.isAdmin && qga" class="rmm-form mt-3">
          <label class="pol-check"><input v-model="qga.auto" type="checkbox" @change="saveQga" />
            QEMU-Gastagent auf Linux-VMs unter Proxmox automatisch installieren</label>
          <label class="pol-check"><input v-model="qga.vm_option" type="checkbox" @change="saveQga" />
            danach die VM-Option „QEMU Guest Agent“ in Proxmox einschalten</label>
        </div>
        <p v-if="updNote" class="rmm-muted mt-2">{{ updNote }}</p>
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
            <tr><th></th><th>Rechner</th><th>Standort</th><th>System</th><th>Agent</th><th>CPU</th><th>RAM</th><th>Platte</th><th>RAID</th><th>Zuletzt</th></tr>
          </thead>
          <tbody>
            <tr v-if="!shown.length">
              <td colspan="10" class="rmm-muted" style="text-align:center; padding: 2rem">
                {{ loading ? 'Lade …' : 'Noch keine Rechner. Über „Agent hinzufügen“ den ersten anbinden.' }}
              </td>
            </tr>
            <tr v-for="a in shown" :key="a.agent_uid" @click="$router.push(`/rmm/agents/${a.agent_uid}`)">
              <td><span class="rmm-dot" :class="powerDot(a)" :title="powerLabel(a)"></span></td>
              <td>
                <strong>{{ a.hostname }}</strong>
                <span v-if="a.uninstall_pending" class="badge badge-warning rmm-badge-removing">wird deinstalliert</span>
                <div class="rmm-muted">{{ a.description || a.local_ip || '' }}</div>
              </td>
              <td>{{ a.site }}</td>
              <td>{{ a.os || PLATFORM_LABEL[a.platform] || '–' }}</td>
              <td>
                {{ a.version || '–' }}
                <span v-if="updOf(a) && !['current', 'unchanged', 'unknown'].includes(updOf(a).status)"
                      class="badge" :class="UPD_BADGE[updOf(a).status] || 'badge-neutral'"
                      :title="updOf(a).error || ''">{{ updOf(a).label }}</span>
              </td>
              <td :class="loadClass(a.last_cpu)">{{ fmtPct(a.last_cpu) }}</td>
              <td :class="loadClass(a.last_mem)">{{ fmtPct(a.last_mem) }}</td>
              <td :class="loadClass(a.last_disk)">{{ fmtPct(a.last_disk) }}</td>
              <td>
                <span v-if="a.raid && a.raid.state" class="badge" :class="RAID_BADGE[a.raid.state]"
                      :title="`${a.raid.arrays} Verbund/Verbünde`">{{ RAID_LABEL[a.raid.state] }}</span>
                <span v-else-if="a.raid && a.raid.unmonitored" class="badge badge-danger" title="RAID-Controller ohne Werkzeug">nicht überwacht</span>
                <span v-else class="rmm-muted">–</span>
              </td>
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
import { useAuthStore, tenantHeaders } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { fmtAgo, fmtPct, fmtTime, loadClass, PLATFORM_LABEL, powerDot, powerLabel, RAID_BADGE, RAID_LABEL } from '../utils/rmm'
import { every } from '../utils/poll'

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
const upd = ref(null)
const updCfg = ref({ auto: true, only_changed: true, batch: 5, window: { enabled: false, start: '22:00', end: '05:00' } })
const updBusy = ref(false)
const updNote = ref('')
const UPD_LABEL = { current: 'aktuell', unchanged: 'aktuell (Agent unverändert)', outdated: 'Update verfügbar',
  queued: 'eingereiht', running: 'läuft', restarting: 'startet neu', failed: 'fehlgeschlagen',
  unsupported: 'über DSM-Paket', unknown: 'Version unbekannt' }
const UPD_BADGE = { current: 'badge-success', unchanged: 'badge-success', outdated: 'badge-warning',
  queued: 'badge-primary', running: 'badge-primary', restarting: 'badge-primary', failed: 'badge-danger' }
const updByUid = computed(() => Object.fromEntries((upd.value?.agents || []).map(r => [r.agent_uid, r])))
const updOf = a => updByUid.value[a.agent_uid]

async function loadUpd() {
  try {
    upd.value = await auth.api('/api/agent-update')
    updCfg.value = JSON.parse(JSON.stringify(upd.value.config))
  } catch { upd.value = null }
}
// QEMU-Gastagent auf Proxmox-VMs (app/guestagent.py)
const qga = ref(null)
async function loadQga() {
  try { qga.value = await auth.api('/api/guest-agent/config') } catch { qga.value = null }
}
async function saveQga() {
  try {
    qga.value = await auth.api('/api/guest-agent/config', { method: 'PUT', body: qga.value })
    updNote.value = 'Gespeichert.'
  } catch (e) { updNote.value = 'Nicht gespeichert: ' + e.message; await loadQga() }
}
async function saveUpd() {
  try {
    await auth.api('/api/agent-update/config', { method: 'PUT', body: updCfg.value })
    updNote.value = 'Gespeichert.'
    await loadUpd()
  } catch (e) { updNote.value = 'Nicht gespeichert: ' + e.message }
}
async function updateAll() {
  updBusy.value = true
  try {
    const r = await auth.api('/api/agent-update/all', { method: 'POST', body: {} })
    updNote.value = `Angestoßen: ${r.started.length}` + (r.skipped.length
      ? ` · übersprungen: ${r.skipped.map(x => `${x.hostname} (${x.reason})`).join(', ')}` : '')
    await loadUpd()
  } catch (e) { updNote.value = e.message } finally { updBusy.value = false }
}
async function resumeUpdates() {
  updBusy.value = true
  try { await auth.api('/api/agent-update/resume', { method: 'POST' }); await loadUpd() }
  catch (e) { updNote.value = e.message } finally { updBusy.value = false }
}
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
// Standort steht im Befehl: nur harmlose Zeichen (wie app/installers.py).
const siteArg = computed(() => siteName.value.replace(/[^\p{L}\p{N}_ .-]/gu, '').trim().slice(0, 100) || 'Standard')
const quoted = computed(() => (/\s/.test(siteArg.value) ? `"${siteArg.value}"` : siteArg.value))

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
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}`, ...tenantHeaders() },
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

// Welche Installer es gibt und wie ihr Befehl aussieht. Welche davon angeboten
// werden, sagt der Server je Mandant (GET /api/agent-tokens/installers).
const BUILD = {
  windows: () => `& ([scriptblock]::Create((irm ${raw}/windows/install-agent.ps1))) \`\n  -Server ${server} -Secret ${k.value} -Site ${quoted.value}`,
  msi: () => `msiexec /i rimperio-agent.msi SERVER=${server} SECRET=${k.value} SITE=${quoted.value} /qn`,
  linux: () => `curl -sSL ${raw}/linux/install-agent.sh | sudo bash -s -- \\\n  --server ${server} --secret ${k.value} --site ${quoted.value} --user rimperio` +
    (setup.value.linux_sudo && setup.value.linux_sudo !== 'limited' ? ` --sudo ${setup.value.linux_sudo}` : ''),
}

const setup = ref({ loaded: false, can_choose: false, choices: [], tenant: null, installers: [], linux_sudo: 'limited' })
const target = ref(null)
const siteName = ref('Standard')
const dsmBusy = ref(false)
const dsmNote = ref('')

const commands = computed(() => setup.value.installers
  .filter(i => i.kind === 'command' && BUILD[i.id])
  .map(i => ({ id: i.id, title: i.title, text: BUILD[i.id]() })))
const dsmEntry = computed(() => setup.value.installers.find(i => i.id === 'dsm') || {})
const offersDsm = computed(() => !!dsmEntry.value.id)
const offersLinux = computed(() => setup.value.installers.some(i => i.id === 'linux'))
const offersWindows = computed(() => setup.value.installers.some(i => i.id === 'windows' || i.id === 'msi'))

async function loadSetup() {
  const q = target.value === null ? '' : `?tenant_id=${target.value}`
  try {
    setup.value = { ...await auth.api('/api/agent-tokens/installers' + q), loaded: true }
  } catch (e) {
    // Aelterer Server ohne Installer-Auswahl: wie bisher alle anbieten.
    setup.value = { loaded: true, can_choose: false, choices: [], tenant: null, linux_sudo: 'limited',
      installers: Object.keys(BUILD).map(id => ({ id, kind: 'command', title: LEGACY_TITLES[id] })) }
  }
  target.value = setup.value.can_choose ? (setup.value.tenant_id ?? 0) : null
  siteName.value = setup.value.site || 'Standard'
}
const LEGACY_TITLES = { windows: 'Windows (PowerShell als Administrator)', msi: 'Windows per MSI (GPO, Intune)', linux: 'Linux' }

async function toggleAdd() {
  showAdd.value = !showAdd.value
  // Beim Öffnen gleich einen Schlüssel erzeugen - selbst ausdenken muss den niemand.
  if (showAdd.value && !setup.value.loaded) await loadSetup()
  if (showAdd.value && !key.value) await newInvite()
}

// Anderer Mandant: andere Installer, anderer Standort - und eine eigene Einladung.
async function switchTarget() {
  await loadSetup()
  key.value = ''
  dsmNote.value = ''
  await newInvite()
}

async function newInvite() {
  keyBusy.value = true
  keyNote.value = ''
  try {
    const stamp = new Date().toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
    const who = setup.value.tenant ? ` (${setup.value.tenant.name})` : ''
    const body = {
      name: ('Rechner hinzufügen' + who + ' ' + stamp).slice(0, 100), kind: 'enroll',
      expires_in_hours: INVITE_DAYS * 24, max_uses: INVITE_USES,
      note: 'Automatisch beim Öffnen von „Agent hinzufügen“ erzeugt.' }
    if (setup.value.can_choose && target.value !== null) body.tenant_id = target.value
    const data = await auth.api('/api/agent-tokens', { method: 'POST', body })
    key.value = data.token
    keyNote.value = 'Der Schlüssel ist nur jetzt lesbar — danach steht er nur noch als Prüfsumme in der Datenbank.'
  } catch (e) {
    keyNote.value = 'Konnte keinen Schlüssel erzeugen: ' + e.message + ' — bitte einen vorhandenen eintragen.'
  } finally {
    keyBusy.value = false
  }
}

// Synology-Paket: baut der Server, mit eigener Einladung fuer denselben Mandanten.
async function downloadDsm() {
  dsmBusy.value = true
  dsmNote.value = ''
  try {
    const body = { server: '', site: siteArg.value }
    if (setup.value.can_choose && target.value !== null) body.tenant_id = target.value
    const res = await fetch('/api/nas/dsm-package', { method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.token}`, ...tenantHeaders() },
      body: JSON.stringify(body) })
    if (!res.ok) { let m = `HTTP ${res.status}`; try { m = (await res.json()).detail || m } catch { /* Text */ } throw new Error(m) }
    const name = (res.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/)?.[1] || 'RIMPERIO-Agent.spk'
    const url = URL.createObjectURL(await res.blob())
    const link = document.createElement('a'); link.href = url; link.download = name; document.body.appendChild(link); link.click(); link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
    dsmNote.value = `${name} heruntergeladen – im DSM-Paketzentrum über „Manuelle Installation“ einspielen.`
  } catch (e) {
    dsmNote.value = 'Paket ließ sich nicht bauen: ' + e.message
  } finally {
    dsmBusy.value = false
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

onMounted(() => { load(); loadUpd(); loadQga(); timer = every(() => Promise.all([load(), loadUpd()]), 30000) })
onUnmounted(() => timer?.())
</script>

<style scoped>
.agent-key { display: flex; flex-wrap: wrap; gap: .5rem; align-items: flex-end; }
.agent-key label { display: flex; flex-direction: column; gap: .25rem; min-width: 16rem; }
.cmd-head { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
.cmd-pre { cursor: copy; }
.upd-counts { display: flex; flex-wrap: wrap; gap: .4rem; }
.cmd-pre:hover { border-color: var(--color-primary); }
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; }
</style>
