<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2027.01.01.22.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Ein Geraet: Zustand, Befehle, Richtlinien, Apps, Sicherungen, Verlauf, alle Daten, Logs.
     ============================================================================== -->
<template>
  <div class="page">
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <template v-if="d">
      <div class="page-header">
        <div>
          <p class="rmm-muted"><router-link to="/mdm/devices">Geräte</router-link> /</p>
          <h1 class="page-title">{{ deviceName(d) }}</h1>
          <p class="page-subtitle">{{ d.model }} · {{ PLATFORM[d.platform] }} {{ d.os_version }}{{ d.user_name ? ` · ${d.user_name}` : '' }}</p>
          <div class="rmm-actions">
            <span class="badge" :class="DEVICE_STATUS[d.status]">{{ d.status_label }}</span>
            <span v-if="d.status === 'enrolled'" class="badge" :class="badge(COMPLIANCE, d.compliance)[0]">{{ badge(COMPLIANCE, d.compliance)[1] }}</span>
            <router-link v-if="d.child" class="badge badge-primary" :to="`/family/${d.child.id}`">Kindersicherung: {{ d.child.name }}</router-link>
            <span v-if="d.lost_mode" class="badge badge-danger">Verloren-Modus</span>
            <span v-if="d.quarantine" class="badge badge-danger">Richtlinien entzogen</span>
            <span v-if="d.awaiting" class="badge badge-primary">wird eingerichtet</span>
            <span class="rmm-muted"><span class="rmm-dot" :class="d.online ? 'is-online' : ''" /> gesehen {{ fmtAgo(d.last_seen_at) }}</span>
          </div>
        </div>
        <div v-if="auth.isAdmin && d.commands.length" class="rmm-actions">
          <button v-for="c in quick" :key="c.key" class="btn btn-secondary btn-sm" :disabled="!!c.blocked" :title="c.blocked || c.hint" @click="command = c">{{ c.label }}</button>
          <button class="btn btn-secondary btn-sm" :aria-expanded="menu" @click="menu = !menu">Weitere Befehle</button>
        </div>
      </div>
      <LiveStrip :about="`mdm:${route.params.id}`" auto />
      <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
      <p v-if="d.status !== 'enrolled' && d.status_reason" class="rmm-note is-info">{{ d.status_reason }}</p>
      <p v-if="d.push_error" class="rmm-note is-warning">Das Gerät lässt sich gerade nicht wecken: {{ d.push_error }}</p>
      <p v-if="d.convert" class="rmm-note is-warning">{{ d.convert }} <router-link v-if="auth.isAdmin" :to="`/mdm/enroll?replaces=${d.id}`">Jetzt umstellen</router-link></p>

      <section v-if="menu" class="card dv-gap">
        <ul class="card-body dv-cmds">
          <li v-for="c in rest" :key="c.key">
            <button class="btn btn-sm" :class="c.danger ? 'btn-danger' : 'btn-secondary'" :disabled="!!c.blocked" @click="command = c">{{ c.label }}</button>
            <span class="rmm-muted">{{ c.blocked ? `Geht hier nicht: ${c.blocked}` : c.hint }}</span>
          </li>
          <li v-if="d.bypass"><button class="btn btn-secondary btn-sm" @click="showBypass">Umgehungscode anzeigen</button>
            <span v-if="bypass" class="rmm-code">{{ bypass }}</span><span v-else class="rmm-muted">Für die Aktivierungssperre. Das Anzeigen steht danach im Tagebuch.</span></li>
        </ul>
      </section>

      <div class="rmm-tabs" role="tablist">
        <button v-for="t in TABS" :key="t.key" role="tab" :aria-selected="tab === t.key" :class="{ 'is-active': tab === t.key }" @click="tab = t.key">{{ t.label }}<template v-if="t.key === 'policies' && broken"> ({{ broken }} Problem{{ broken > 1 ? 'e' : '' }})</template></button>
      </div>

      <template v-if="tab === 'info'">
        <section v-if="bad.length" class="card dv-gap"><div class="card-header"><h2 class="card-title">Verstöße gegen Regeln</h2></div>
          <ul class="card-body dv-list"><li v-for="(c, i) in bad" :key="i"><span class="badge badge-danger">Verstoß</span> {{ c.label }}<span class="rmm-muted">{{ c.text ? ` – ${c.text}` : '' }} ({{ c.policy }})</span></li></ul></section>
        <section class="card dv-gap"><div class="card-header"><h2 class="card-title">Gerät</h2></div>
          <dl class="card-body rmm-grid"><div v-for="[k, v] in facts" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></div></dl></section>
        <section class="card dv-gap"><div class="card-header"><h2 class="card-title">Sicherheit</h2></div>
          <dl class="card-body rmm-grid"><div v-for="[k, v] in security" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></div></dl></section>
        <section v-if="d.location" class="card dv-gap"><div class="card-header"><h2 class="card-title">Letzter Standort</h2></div>
          <div class="card-body"><p>{{ Number(d.location.lat).toFixed(5) }}, {{ Number(d.location.lon).toFixed(5) }}
            <span v-if="d.location.accuracy" class="rmm-muted"> auf {{ Math.round(d.location.accuracy) }} m genau</span><span class="rmm-muted"> · {{ fmtTime(d.location.at) }}</span></p>
            <a class="btn btn-secondary btn-sm" target="_blank" rel="noopener noreferrer" :href="`https://www.openstreetmap.org/?mlat=${d.location.lat}&mlon=${d.location.lon}#map=17/${d.location.lat}/${d.location.lon}`">Auf der Karte öffnen (OpenStreetMap)</a></div></section>
        <section v-if="auth.isAdmin" class="card dv-gap"><div class="card-header"><h2 class="card-title">Zuordnung</h2></div>
          <form class="card-body space-y-3" @submit.prevent="save">
            <div class="rmm-form">
              <label v-if="d.platform === 'android'">Name des Geräts<input v-model="form.name" class="input" maxlength="200" /></label>
              <label>Person<input v-model="form.user_name" class="input" /></label>
              <label>E-Mail<input v-model="form.user_email" class="input" type="email" /></label>
              <label v-if="!['user', 'work'].includes(d.channel)">Gehört<select v-model="form.ownership" class="select"><option value="company">der Firma bzw. dem Haushalt</option><option value="personal">der Person</option></select></label>
              <label class="is-wide">Notiz<textarea v-model="form.note" class="input" rows="2" /></label>
            </div>
            <fieldset class="rmm-actions"><legend class="label">Gruppen</legend>
              <label v-for="g in statics" :key="g.id"><input v-model="form.group_ids" type="checkbox" :value="g.id" /> {{ g.name }}</label>
              <span v-for="g in d.groups.filter(x => x.kind === 'dynamic')" :key="g.id" class="badge badge-neutral" title="Diese Gruppe füllt sich nach einer Regel">{{ g.name }}</span>
              <span v-if="!statics.length && !d.groups.length" class="rmm-muted">Es gibt noch keine Gruppen.</span></fieldset>
            <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy">Speichern</button></div>
          </form></section>
        <section v-if="auth.isAdmin" class="card dv-gap"><div class="card-header"><h2 class="card-title">Eintrag löschen</h2></div>
          <div class="card-body space-y-3">
            <p class="rmm-muted">{{ d.status === 'enrolled' ? 'Löscht das Gerät aus RIMPERIO und nimmt ihm alle Einstellungen und zugewiesenen Apps. Besser ist meist „Verwaltung beenden“.' : 'Entfernt den Eintrag samt Verlauf. Am Gerät ändert sich nichts.' }}{{ d.app_backup ? ' Alles, was von diesem Gerät gesichert ist, wird mitgelöscht. Kommt ein neues Handy, vorher dorthin übertragen (unter Sicherungen).' : '' }}</p>
            <div class="rmm-actions"><input v-if="d.status === 'enrolled'" v-model="confirm" class="input dv-confirm" :placeholder="`Name: ${d.display_name}`" aria-label="Name zur Bestätigung" />
              <button class="btn btn-danger btn-sm" :disabled="busy || (d.status === 'enrolled' && confirm.trim() !== d.display_name)" @click="remove">Eintrag löschen</button></div></div></section>
      </template>

      <MdmControls v-if="tab === 'controls'" :id="d.id" :key="d.id" :name="deviceName(d)" />

      <section v-if="tab === 'policies'" class="card"><div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Richtlinie</th><th>Stand</th><th>Hinweise</th></tr></thead>
        <tbody>
          <tr v-for="p in d.policies" :key="p.profile_id || p.name"><td><router-link v-if="p.profile_id" :to="`/mdm/policies/${p.profile_id}`">{{ p.name }}</router-link><span v-else>{{ p.name }}</span><div class="rmm-muted">{{ fmtAgo(p.updated_at) }}</div></td>
            <td><span class="badge" :class="badge(STATE, p.status)[0]">{{ badge(STATE, p.status)[1] }}</span></td>
            <td><div v-for="(e, i) in p.errors" :key="i" class="is-bad">{{ e }}</div><div v-for="(s, i) in p.skipped" :key="'s' + i" class="rmm-muted">{{ s.section }}: {{ s.reason }}</div></td></tr>
          <tr v-if="!d.policies.length"><td colspan="3" class="rmm-muted">Diesem Gerät ist keine Richtlinie zugewiesen.</td></tr>
        </tbody></table></div>
        <div v-if="d.certificates.length" class="card-body"><h3 class="label">Zertifikate vom Server</h3>
          <ul class="dv-list"><li v-for="c in d.certificates" :key="c.id">{{ c.subject }} <span class="rmm-muted">{{ c.purpose === 'identity' ? 'Anmeldung am Server' : 'WLAN, VPN, Mail' }} · gültig bis {{ day(c.not_after) }}{{ c.renew ? ' · wird gerade erneuert' : '' }}</span></li></ul></div>
      </section>

      <section v-if="tab === 'apps'" class="card">
        <div class="card-body rmm-actions"><input v-model="appq" class="input dv-confirm" type="search" placeholder="App suchen" aria-label="App suchen" /><label><input v-model="managed" type="checkbox" /> nur verwaltete</label></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>App</th><th>Version</th><th>Stand</th><th>Größe</th><th></th></tr></thead>
          <tbody><tr v-for="a in shownApps" :key="a.identifier"><td><router-link v-if="a.app_id" :to="`/mdm/apps?open=${a.app_id}`">{{ a.name }}</router-link><template v-else>{{ a.name }}</template><div class="rmm-muted rmm-code">{{ a.identifier }}</div>
              <details v-if="appFacts(a).length" class="rmm-muted"><summary>Mehr</summary><div v-for="[k, v] in appFacts(a)" :key="k">{{ k }}: {{ v }}</div></details></td>
            <td>{{ a.version || '–' }}<div v-if="a.update_available" class="is-warn">Update vorhanden</div></td>
            <td><span class="badge" :class="appState(a)[0]">{{ appState(a)[1] }}</span><span v-if="a.control?.lock === 'on'" class="badge badge-danger">gesperrt</span><span v-if="a.control?.lock === 'allow'" class="badge badge-success">freigegeben</span><span v-if="a.control?.keep" class="badge badge-neutral">nicht löschbar</span><div v-if="a.error" class="is-bad">{{ a.error }}</div></td><td>{{ a.size_mb ? `${Math.round(a.size_mb)} MB` : '–' }}</td>
            <td><button v-if="auth.isAdmin && d.status === 'enrolled' && a.control && !a.control.fixed" class="btn btn-secondary btn-sm" @click="appControl = a">Verwalten</button></td></tr>
            <tr v-if="!shownApps.length"><td colspan="5" class="rmm-muted">{{ apps.length ? 'Keine App passt.' : d.ownership === 'personal' ? 'Auf privaten Geräten zeigt RIMPERIO nur Apps, die es selbst installiert hat.' : 'Noch keine App-Liste empfangen.' }}</td></tr></tbody></table></div>
      </section>

      <template v-if="tab === 'backups'"><template v-if="d.app_backup"><MdmAppBackups :id="d.id" class="dv-gap" /><MdmData :id="d.id" class="dv-gap" /><MdmMedia :id="d.id" class="dv-gap" /></template>
        <p v-else-if="phone" class="rmm-note is-info">Von diesem Handy wird nichts gesichert. Einschalten unter <router-link to="/mdm/setup">Einrichtung → Sicherungen</router-link>, für alle Android-Handys der Familie.</p>
        <MdmTransfer v-if="phone || d.app_backup" :id="d.id" class="dv-gap" /><MdmDeviceJobs :id="d.id" /></template>
      <MdmDetails v-if="tab === 'details'" :base="base" />
      <MdmLogs v-if="tab === 'logs'" :base="base" />

      <template v-if="tab === 'history'">
        <section class="card dv-gap"><div class="card-header"><h2 class="card-title">Befehle</h2></div><div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Befehl</th><th>Stand</th><th>Von</th><th>Wann</th><th></th></tr></thead>
          <tbody><tr v-for="c in history.commands" :key="c.id"><td>{{ c.label }}</td><td><span class="badge" :class="badge(COMMAND, c.status)[0]">{{ badge(COMMAND, c.status)[1] }}</span><div v-if="c.error" class="rmm-muted">{{ c.error }}</div></td>
            <td>{{ c.created_by || 'RIMPERIO' }}</td><td>{{ fmtTime(c.created_at) }}</td>
            <td><button v-if="auth.isAdmin && ['queued', 'notnow', 'approval'].includes(c.status)" class="btn btn-ghost btn-sm" @click="cancel(c)">Abbrechen</button></td></tr>
            <tr v-if="!history.commands.length"><td colspan="5" class="rmm-muted">Noch keine Befehle.</td></tr></tbody></table></div></section>
        <section class="card"><div class="card-header"><h2 class="card-title">Ereignisse</h2></div>
          <ul class="card-body dv-list"><li v-for="e in history.events" :key="e.id"><span class="rmm-muted">{{ fmtTime(e.at) }}</span> <span :class="{ 'is-bad': e.level === 'error', 'is-warn': e.level === 'warning' }">{{ e.message }}</span><span v-if="e.actor" class="rmm-muted"> · {{ e.actor }}</span></li></ul></section>
      </template>
    </template>
    <MdmAppControl v-if="appControl" :key="appControl.identifier" :app="appControl" :base="base" @close="appControl = null" @saved="controlled" />
    <MdmCommandDialog v-if="command" :command="command" :devices="[d]" @close="command = null" @done="done" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LiveStrip from '../../components/LiveStrip.vue'
import { useAuthStore } from '../../stores/auth'
import MdmAppBackups from '../../components/mdm/MdmAppBackups.vue'
import MdmAppControl from '../../components/mdm/MdmAppControl.vue'
import MdmCommandDialog from '../../components/mdm/MdmCommandDialog.vue'
import MdmControls from '../../components/mdm/MdmControls.vue'
import MdmData from '../../components/mdm/MdmData.vue'
import MdmDeviceJobs from '../../components/mdm/MdmDeviceJobs.vue'
import MdmDetails from '../../components/mdm/MdmDetails.vue'
import MdmLogs from '../../components/mdm/MdmLogs.vue'
import MdmMedia from '../../components/mdm/MdmMedia.vue'
import MdmTransfer from '../../components/mdm/MdmTransfer.vue'
import { fmtAgo, fmtTime } from '../../utils/rmm'
import { badge, COMMAND, COMPLIANCE, day, DEVICE_STATUS, deviceName, PLATFORM, STATE } from '../../utils/mdm'
import { isBeta } from '../../utils/mdmBeta'
import { every } from '../../utils/poll'

const QUICK = ['sync', 'lock', 'lost_on', 'lost_off', 'locate']
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const d = ref(null)
const apps = ref([])
const history = ref({ commands: [], events: [] })
const groups = ref([])
const tab = ref(route.query.tab === 'controls' || (route.query.tab === 'backups' && auth.isAdmin) ? route.query.tab : 'info')
const menu = ref(false)
const command = ref(null)
const appControl = ref(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const confirm = ref('')
const bypass = ref('')
const appq = ref('')
const managed = ref(false)
const form = reactive({ name: '', user_name: '', user_email: '', ownership: 'company', note: '', group_ids: [] })
let timer = null

const base = computed(() => `/api/mdm/devices/${route.params.id}`)
const quick = computed(() => d.value.commands.filter(c => QUICK.includes(c.key) && !(c.key === 'lost_on' && d.value.lost_mode) && !(c.key === 'lost_off' && !d.value.lost_mode) && !(c.key === 'locate' && c.blocked)))
const phone = computed(() => d.value.home && d.value.platform === 'android' && ['app', 'owner'].includes(d.value.channel))
const rest = computed(() => d.value.commands.filter(c => !quick.value.includes(c)))
const TABS = computed(() => [{ key: 'info', label: 'Übersicht' }, ...(d.value?.platform === 'android' ? [{ key: 'controls', label: 'Einstellungen' }] : []),
  { key: 'policies', label: 'Richtlinien' }, { key: 'apps', label: 'Apps' },
  ...(auth.isAdmin ? [{ key: 'backups', label: 'Sicherungen' }] : []),
  ...(d.value?.platform === 'android' ? [{ key: 'details', label: 'Alle Daten' }, ...(auth.isAdmin ? [{ key: 'logs', label: 'Logs' }] : [])] : []),
  { key: 'history', label: 'Verlauf' }])
const STORES = { 'com.android.vending': 'Google Play', 'com.sec.android.app.samsungapps': 'Galaxy Store', 'org.fdroid.fdroid': 'F-Droid', 'com.google.android.packageinstaller': 'Datei (APK)', 'de.phytech.rimperio.mdm': 'RIMPERIO' }
const appFacts = a => {
  const x = a.details || {}
  return clean([['Installiert über', STORES[x.installer] || x.installer], ['Installiert', x.installed_at ? fmtTime(x.installed_at) : null], ['Aktualisiert', x.updated_at ? fmtTime(x.updated_at) : null],
    ['Abgeschaltet', x.enabled === false ? 'ja' : null], ['Erlaubte Rechte', (x.permissions || []).join(', ')]])
}
const statics = computed(() => groups.value.filter(g => g.kind === 'static'))
const broken = computed(() => d.value.policies.filter(p => ['failed', 'partial'].includes(p.status)).length)
const bad = computed(() => (d.value.compliance_detail || []).filter(c => c.state === 'violation'))
const appState = a => (a.status && a.status !== 'installed' ? badge(STATE, a.status) : a.managed ? ['badge-success', 'verwaltet'] : ['badge-neutral', 'installiert'])
const shownApps = computed(() => apps.value.filter(a => (!managed.value || a.managed) && `${a.name} ${a.identifier}`.toLowerCase().includes(appq.value.toLowerCase())))
const yes = v => (v === true ? 'ja' : v === false ? 'nein' : null)
const clean = list => list.filter(([, v]) => v !== null && v !== undefined && v !== '')
const facts = computed(() => {
  const x = d.value
  return clean([['Modell', x.model], ['Modellnummer', x.product], ['Seriennummer', x.serial], ['IMEI', x.imei], ['Telefonnummer', x.phone],
    ['Version', `${PLATFORM[x.platform]} ${x.os_version}${x.build ? ` (${x.build})` : ''}`], ['Update', updateText(x.update)],
    ['Netz', [x.info.network, x.info.carrier, x.info.ip].filter(Boolean).join(' · ')], ['Akku', x.battery !== null && x.battery !== undefined ? `${Math.round(x.battery)} %` : null],
    ['Speicher', x.storage_total ? `${Math.round(x.storage_free || 0)} von ${Math.round(x.storage_total)} GB frei` : null],
    ['Registriert', `${fmtTime(x.enrolled_at)} · ${x.channel_label}`], [x.platform === 'android' ? 'Vollständig verwaltet' : 'Betreut', yes(x.supervised)], ['Sicherheitsstand', x.security_patch ? day(x.security_patch) : null],
    ['Verwaltung', x.platform === 'android' ? `MDM RIMPERIO ${x.agent_version}${isBeta(x.agent_version) ? ' (Beta)' : ''}` : x.ddm.ready ? 'deklarativ – das Gerät meldet Änderungen selbst' : 'klassisch'], ['Bestand gelesen', fmtAgo(x.inventory_at)]])
})
const security = computed(() => {
  const s = d.value.security
  return clean([['Code gesetzt', yes(s.PasscodePresent)], ['Code entspricht den Richtlinien', yes(s.PasscodeCompliantWithProfiles ?? s.PasscodeCompliant)],
    ['Verschlüsselt', yes(s.encrypted)], ['Anzeichen für Root', s.rooted === true ? s.root_signs || 'ja' : yes(s.rooted)], ['Google Play Protect', yes(s.play_protect)],
    ['USB-Debugging', yes(s.adb)], ['Entwickleroptionen', yes(s.developer)],
    ['Aktivierungssperre', yes(d.value.info.IsActivationLockEnabled)], ['„Wo ist?“ aktiv', yes(d.value.info.IsDeviceLocatorServiceEnabled)],
    ['Umgehungscode hinterlegt', d.value.platform === 'android' ? null : yes(d.value.bypass)], ['iCloud-Sicherung', yes(d.value.info.IsCloudBackupEnabled)]])
})
function updateText(u) {
  if (u.failure) return `fehlgeschlagen: ${u.failure}`
  if (u.pending) return `${u.pending} wird geladen`
  if (u.target) return `${u.target.version} bis ${day(u.target.date)}, ${u.target.time} Uhr`
  return null
}
function fill() {
  Object.assign(form, { name: d.value.name, user_name: d.value.user_name, user_email: d.value.user_email, ownership: d.value.ownership || 'company', note: d.value.note,
    group_ids: d.value.groups.filter(g => g.kind === 'static').map(g => g.id) })
}
async function load(first = false) {
  try {
    d.value = await auth.api(base.value)
    if (first) fill()
    error.value = ''
    if (tab.value === 'apps') apps.value = await auth.api(`${base.value}/apps`)
    if (tab.value === 'history') history.value = await auth.api(`${base.value}/history`)
  } catch (e) { error.value = e.message }
}
async function save() {
  busy.value = true
  const { name, ...rest } = form
  try { d.value = await auth.api(base.value, { method: 'PUT', body: d.value.platform === 'android' ? { name, ...rest } : rest }); fill(); notice.value = 'Gespeichert.' } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function remove() {
  busy.value = true
  try { await auth.api(`${base.value}?confirm=${encodeURIComponent(confirm.value)}`, { method: 'DELETE' }); router.push('/mdm/devices') } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function cancel(c) {
  try { await auth.api(`/api/mdm/commands/${c.id}`, { method: 'DELETE' }); await load() } catch (e) { error.value = e.message }
}
async function showBypass() {
  try { bypass.value = (await auth.api(`${base.value}/bypass-code`, { method: 'POST' })).code } catch (e) { error.value = e.message }
}
function controlled(rows) { apps.value = rows; appControl.value = null; notice.value = 'Gespeichert. Das Gerät übernimmt es, sobald es sich meldet.' }
function done(text) { command.value = null; menu.value = false; notice.value = text; load() }
watch(tab, () => load())
onMounted(async () => {
  await load(true)
  timer = every(() => load(), 10000)
  if (auth.isAdmin) try { groups.value = await auth.api('/api/mdm/groups') } catch { /* ohne Gruppen */ }
})
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.dv-gap { margin-bottom: 1rem; }
td .badge + .badge { margin-left: .25rem; }
.dv-list, .dv-cmds { list-style: none; margin: 0; font-size: .875rem; }
.dv-list li { padding: .25rem 0; }
.dv-cmds li { display: grid; grid-template-columns: minmax(13rem, auto) 1fr; gap: .75rem; align-items: center; padding: .35rem 0; }
.dv-cmds .btn { justify-self: start; }
.dv-confirm { width: 18rem; max-width: 100%; }
@media (max-width: 640px) { .dv-cmds li { grid-template-columns: 1fr; gap: .2rem; } }
</style>
