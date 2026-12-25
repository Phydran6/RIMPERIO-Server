<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Einrichtung: Apple Business - neue
                   Geraete richten sich selbst ein (ADE) und App-Lizenzen (VPP).
     ============================================================================== -->
<template>
  <section class="card ab">
    <div class="card-header"><h2 class="card-title">Apple Business</h2></div>
    <div class="card-body text-sm space-y-3">
      <p class="rmm-muted">Kostenlos für Firmen: <a href="https://business.apple.com" target="_blank" rel="noopener noreferrer">business.apple.com</a>. Neue Geräte melden sich beim ersten Einschalten von selbst an und sind betreut; Apps installieren sich ohne Rückfrage und ohne Apple-Account.</p>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

      <div v-for="c in list" :key="c.id" class="ab-con">
        <p><strong>{{ c.kind === 'ade' ? 'Geräte' : 'App-Lizenzen' }}</strong> {{ c.state.org_name || c.name }} <span class="badge" :class="c.status === 'ok' ? 'badge-success' : c.status === 'new' ? 'badge-neutral' : 'badge-danger'">{{ c.status === 'ok' ? 'verbunden' : c.status === 'new' ? 'wartet auf das Token' : 'gestört' }}</span>
          <span v-if="c.expires_at" class="rmm-muted"> Token gültig bis {{ day(c.expires_at) }}{{ c.synced_at ? ` · abgeglichen ${fmtAgo(c.synced_at)}` : '' }}</span></p>
        <p v-if="c.error" class="is-bad">{{ c.error }}</p>
        <ol v-if="c.kind === 'ade' && c.status === 'new'" class="ab-steps"><li>Schlüssel herunterladen: <button class="btn btn-secondary btn-sm" @click="key(c)">Öffentlicher Schlüssel (.pem)</button></li><li>In Apple Business einen MDM-Server anlegen, den Schlüssel dort hochladen und das Token laden (.p7m).</li><li>Token hier hochladen.</li></ol>
        <p v-if="c.kind === 'vpp' && c.status === 'new'" class="rmm-muted">In Apple Business unter „Zahlungen und Abrechnung“ das Inhaltstoken (.vpptoken) laden und hier hochladen.</p>
        <div v-if="auth.isAdmin" class="rmm-actions">
          <label class="btn btn-sm" :class="c.status === 'new' ? 'btn-primary' : 'btn-secondary'">{{ c.status === 'new' ? 'Token hochladen' : 'Neues Token' }}<input type="file" class="sr-only" accept=".p7m,.vpptoken" @change="token(c, $event)" /></label>
          <template v-if="c.status !== 'new'"><button class="btn btn-secondary btn-sm" :disabled="busy" @click="sync(c)">Jetzt abgleichen</button>
            <button v-if="c.kind === 'ade' && !c.discovery" class="btn btn-ghost btn-sm" :disabled="busy" title="Apple nennt privaten iPhones diesen Server, wenn sich jemand mit dem verwalteten Apple-Account anmeldet" @click="discovery(c)">Anmeldung privater iPhones einschalten</button><span v-if="c.discovery" class="badge badge-success">Anmeldung privater iPhones aktiv</span></template>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="drop(c)">{{ sure === c.id ? 'Wirklich trennen?' : 'Trennen' }}</button></div>
        <p v-if="takeover === c.id" class="rmm-note is-warning">{{ warning }} <button class="btn btn-secondary btn-sm" @click="again(c)">Trotzdem übernehmen</button></p>
      </div>
      <div v-if="auth.isAdmin" class="rmm-actions"><button v-if="!list.some(c => c.kind === 'ade')" class="btn btn-primary btn-sm" :disabled="busy" @click="create('ade')">Geräte verbinden</button><button v-if="!list.some(c => c.kind === 'vpp')" class="btn btn-secondary btn-sm" :disabled="busy" @click="create('vpp')">App-Lizenzen verbinden</button></div>

      <template v-if="ade && list.some(c => c.kind === 'ade' && c.status !== 'new')">
        <h3 class="label">Einrichtungsprofile</h3>
        <p class="rmm-muted">Legt fest, was ein neues Gerät beim ersten Einschalten zeigt und in welche Gruppen es kommt.</p>
        <ul class="ab-list"><li v-for="p in ade.profiles" :key="p.id"><strong>{{ p.name }}</strong> <span v-if="p.is_default" class="badge badge-primary">für alle neuen Geräte</span> <span v-if="p.error" class="is-bad">{{ p.error }}</span><button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="open(p)">Bearbeiten</button></li></ul>
        <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" @click="open()">Einrichtungsprofil anlegen</button>
        <form v-if="edit" class="ab-edit space-y-3" @submit.prevent="save">
          <div class="rmm-form"><label>Name *<input v-model="edit.name" class="input" required maxlength="125" /></label><label>Mindestens iOS<input v-model="edit.settings.min_os" class="input" placeholder="z. B. 26.0" /></label>
            <label>Abteilung (steht auf dem Gerät)<input v-model="edit.settings.department" class="input" /></label><label>Hilfe-Telefon<input v-model="edit.settings.support_phone" class="input" /></label></div>
          <div class="ab-opts"><label v-for="o in SWITCHES" :key="o[0]"><input v-model="edit.settings[o[0]]" type="checkbox" /> {{ o[1] }}</label><label><input v-model="edit.is_default" type="checkbox" /> für alle neuen Geräte verwenden</label></div>
          <fieldset v-if="groups.length"><legend class="label">Gleich in diese Gruppen</legend><div class="ab-opts"><label v-for="g in groups" :key="g.id"><input v-model="edit.group_ids" type="checkbox" :value="g.id" /> {{ g.name }}</label></div></fieldset>
          <details><summary class="label">Diese Seiten beim Einrichten überspringen ({{ edit.settings.skip.length }})</summary><button type="button" class="btn btn-ghost btn-sm" @click="edit.settings.skip = edit.settings.skip.length ? [] : ade.skip.map(x => x.key)">Alle an/aus</button><div class="ab-opts"><label v-for="x in ade.skip" :key="x.key"><input v-model="edit.settings.skip" type="checkbox" :value="x.key" /> {{ x.l }}</label></div></details>
          <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy">Speichern</button><button type="button" class="btn btn-ghost btn-sm" @click="edit = null">Abbrechen</button><button v-if="edit.id" type="button" class="btn btn-ghost btn-sm" @click="dropProfile">Löschen</button></div>
        </form>
        <h3 class="label">Geräte aus Apple Business ({{ ade.devices.length }})</h3>
        <div v-if="auth.isAdmin && picked.length" class="rmm-actions"><span class="rmm-muted">{{ picked.length }} ausgewählt</span><select v-model="target" class="select ab-auto" aria-label="Einrichtungsprofil"><option :value="null">Einrichtungsprofil wählen</option><option v-for="p in ade.profiles" :key="p.id" :value="p.id">{{ p.name }}</option></select>
          <input v-if="picked.length === 1" v-model="person" class="input ab-auto" placeholder="Name der Person (freiwillig)" aria-label="Name der Person" /><button class="btn btn-primary btn-sm" :disabled="busy || (!target && !person)" @click="assign">Zuordnen</button></div>
        <div class="rmm-table-wrap"><table class="table"><thead><tr><th></th><th>Seriennummer</th><th>Modell</th><th>Profil</th><th>Person</th></tr></thead><tbody>
          <tr v-for="d in ade.devices.slice(0, 500)" :key="d.id"><td><input v-model="picked" type="checkbox" :value="d.id" :disabled="!auth.isAdmin" :aria-label="`${d.serial} auswählen`" /></td><td class="rmm-code">{{ d.serial }}</td><td>{{ d.description || d.model }}</td><td>{{ ade.profiles.find(p => p.id === d.profile_id)?.name || '–' }} <span class="rmm-muted">{{ STATUS[d.profile_status] || '' }}</span><div class="is-bad">{{ d.error }}</div></td><td>{{ d.user_name || '–' }}</td></tr>
          <tr v-if="!ade.devices.length"><td colspan="5" class="rmm-muted">Noch keine. In Apple Business Geräte diesem Server zuweisen, dann „Jetzt abgleichen“.</td></tr></tbody></table></div>
      </template>
    </div>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'
import { day, download, sendFile } from '../../utils/mdm'

const SWITCHES = [['await_configured', 'Einrichtung erst abschließen, wenn Richtlinien und Apps da sind'], ['removable', 'Die Person darf die Verwaltung entfernen'], ['allow_pairing', 'Verbindung mit Computern erlauben'],
  ['ignore_backup', 'Verwaltung nicht aus einer Sicherung übernehmen (bis iOS 26)'], ['shared', 'Geteiltes iPad (mehrere Personen)'], ['return_to_service', 'Nach dem Zurücksetzen von selbst wieder einrichten']]
const STATUS = { empty: 'offen', assigned: 'zugeordnet', pushed: 'beim Gerät', removed: 'entfernt' }
const auth = useAuthStore()
const list = ref([])
const ade = ref(null)
const groups = ref([])
const edit = ref(null)
const picked = ref([])
const target = ref(null)
const person = ref('')
const busy = ref(false)
const sure = ref(null)
const error = ref('')
const notice = ref('')
const takeover = ref(null)
const warning = ref('')
let lastFile = null

async function run(work) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await work(); await load() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function load() {
  try {
    list.value = await auth.api('/api/mdm/connections')
    if (list.value.some(c => c.kind === 'ade')) {
      const [a, g] = await Promise.all([auth.api('/api/mdm/ade'), auth.api('/api/mdm/groups')])
      ade.value = a; groups.value = g.filter(x => x.kind === 'static')
    }
  } catch (e) { error.value = e.message }
}
const create = kind => run(() => auth.api('/api/mdm/connections', { method: 'POST', body: { kind } }))
const key = c => run(() => download(auth, `/api/mdm/connections/${c.id}/key`, 'rimperio-apple-business.pem'))
const send = (c, file, force) => run(async () => {
  takeover.value = null
  const out = await sendFile(auth, `/api/mdm/connections/${c.id}/token${force ? '?takeover=true' : ''}`, file)
  if (out.warning) { takeover.value = c.id; warning.value = out.warning } else notice.value = 'Verbunden.'
})
function token(c, event) { lastFile = event.target.files?.[0]; event.target.value = ''; if (lastFile) send(c, lastFile, false) }
const again = c => { if (lastFile) send(c, lastFile, true) }
const sync = c => run(async () => { await auth.api(`/api/mdm/connections/${c.id}/sync?full=true`, { method: 'POST' }); notice.value = 'Abgeglichen.' })
const discovery = c => run(() => auth.api(`/api/mdm/connections/${c.id}/discovery`, { method: 'POST' }))
function drop(c) { if (sure.value !== c.id) { sure.value = c.id; return } sure.value = null; run(() => auth.api(`/api/mdm/connections/${c.id}`, { method: 'DELETE' })) }
function open(p) {
  edit.value = p ? JSON.parse(JSON.stringify(p)) : { connection_id: list.value.find(c => c.kind === 'ade').id, name: '', settings: JSON.parse(JSON.stringify(ade.value.defaults)), group_ids: [], is_default: !ade.value.profiles.length }
}
const save = () => run(async () => {
  const { id, connection_id, name, settings, group_ids, is_default } = edit.value
  const out = await auth.api(id ? `/api/mdm/ade/profiles/${id}` : '/api/mdm/ade/profiles', { method: id ? 'PUT' : 'POST', body: { connection_id, name, settings, group_ids, is_default } })
  if (out.error) error.value = out.error
  edit.value = null
})
const dropProfile = () => run(async () => { await auth.api(`/api/mdm/ade/profiles/${edit.value.id}`, { method: 'DELETE' }); edit.value = null })
const assign = () => run(async () => {
  const out = await auth.api('/api/mdm/ade/devices', { method: 'PUT', body: { ids: picked.value, profile_id: target.value, user_name: picked.value.length === 1 && person.value ? person.value : null } })
  if (out.error) throw new Error(out.error)
  picked.value = []; person.value = ''; notice.value = 'Zugeordnet. Gilt beim nächsten Einrichten des Geräts.'
})
onMounted(load)
</script>

<style scoped>
.ab { margin-bottom: 1rem; }
.ab-con, .ab-edit { border: 1px solid var(--color-border); border-radius: var(--radius); padding: .9rem; }
.ab-con p { margin: 0 0 .5rem; }
.ab-steps { list-style: decimal; padding-left: 1.3rem; margin-bottom: .5rem; }
.ab-steps li { padding: .2rem 0; }
.ab-list { list-style: none; padding: 0; margin: 0; }
.ab-opts { display: grid; grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr)); gap: .3rem .75rem; }
.ab-auto { width: auto; }
</style>
