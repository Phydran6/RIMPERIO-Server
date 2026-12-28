<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.10.01.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Registrieren: Einladung mit Link, QR-Code und E-Mail.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Geräte registrieren</h1>
      <p class="page-subtitle">Eine Einladung anlegen und den Link auf dem Gerät öffnen – oder den QR-Code mit der Kamera lesen. Die Seite erklärt der Person, was die Verwaltung sieht und was nicht.</p></div></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <section v-if="options && !options.chosen" class="card en-gap"><div class="card-header"><h2 class="card-title">Familie oder Enterprise?</h2></div>
      <div class="card-body space-y-3 text-sm"><p>Davon hängt ab, was es hier gibt. <strong>Family</strong> legt nie ein Arbeitsprofil an und bringt Kindersicherung und Sicherungen der Handys mit. <strong>Enterprise</strong> trennt auf privaten Android-Geräten Firma und Privates auf Wunsch mit einem Arbeitsprofil.</p>
        <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy" @click="choose('home')">Familie</button><button class="btn btn-secondary btn-sm" :disabled="busy" @click="choose('company')">Enterprise</button></div></div></section>

    <form v-if="auth.isAdmin && options" class="card en-gap" @submit.prevent="create">
      <div class="card-header"><h2 class="card-title">Neue Einladung</h2></div>
      <div class="card-body space-y-3 text-sm">
        <p v-if="replaces" class="rmm-note is-info">Stellt „{{ replaces.display_name }}“ um: Das Handy meldet sich mit diesem Link im privaten Bereich an. Danach entfernt sich das alte Arbeitsprofil von selbst. Private Apps und Daten bleiben unberührt. <button type="button" class="btn btn-ghost btn-sm" @click="router.replace('/mdm/enroll'); replaces = null">Doch nicht</button></p>
        <fieldset v-else class="en-kinds"><legend class="sr-only">Was für ein Gerät?</legend>
          <label v-for="k in kinds" :key="k.key" class="en-kind" :class="{ 'is-on': form.kind === k.key, 'is-off': k.blocked }">
            <input v-model="form.kind" type="radio" :value="k.key" :disabled="!!k.blocked" /><span><strong>{{ k.title }}</strong><span class="rmm-muted">{{ k.blocked || k.text }}</span></span></label></fieldset>
        <fieldset v-if="kind?.child && children.length" class="en-kinds"><legend class="label">Für wen?</legend>
          <label class="en-kind" :class="{ 'is-on': !form.child_id }"><input v-model="form.child_id" type="radio" :value="null" /><span><strong>Familiengerät</strong><span class="rmm-muted">Ganz verwaltet, Apps werden gesichert. Keine Zeiten, keine Sperren.</span></span></label>
          <label v-for="c in children" :key="c.id" class="en-kind" :class="{ 'is-on': form.child_id === c.id }"><input v-model="form.child_id" type="radio" :value="c.id" /><span><strong>{{ c.name }} – Kindersicherung</strong><span class="rmm-muted">Die Regeln gelten sofort nach der Anmeldung.</span></span></label></fieldset>
        <p v-if="kind?.child && !children.length" class="rmm-muted">Für ein Kind? Dann zuerst unter <router-link to="/family">Kindersicherung</router-link> das Kind anlegen – hier lässt es sich danach auswählen.</p>
        <p v-if="form.child_id && form.kind === 'own'" class="rmm-muted">Zeiten und Pausen wirken beim iPhone nur, wenn es betreut ist (siehe unten).</p>
        <template v-if="form.kind === 'owner'"><p class="rmm-muted">Das Gerät muss neu oder zurückgesetzt sein. Für den QR-Code auf dem Startbildschirm braucht es ein WLAN – hier eintragen spart das Tippen am Gerät. Das Kennwort steht nur im QR-Code, RIMPERIO speichert es nicht.</p>
          <div class="rmm-form"><label>WLAN (freiwillig)<input v-model="wifi.wifi_ssid" class="input" maxlength="32" placeholder="Name des WLANs" /></label><label>WLAN-Kennwort<input v-model="wifi.wifi_password" class="input" type="password" autocomplete="new-password" maxlength="64" /></label>
            <label class="en-check"><span><input v-model="wifi.system_apps" type="checkbox" /> mitgelieferte Apps des Herstellers behalten</span></label></div></template>
        <div class="rmm-form">
          <label>Name der Person<input v-model="form.user_name" class="input" placeholder="freiwillig" /></label>
          <label>{{ kind?.email ? 'Verwalteter Apple-Account *' : 'E-Mail' }}<input v-model="form.user_email" class="input" type="email" :required="kind?.email" placeholder="dorthin geht die Einladung" /></label>
          <label v-if="!replaces">Für wie viele Geräte?<select v-model.number="form.max_uses" class="select"><option :value="1">eines</option><option :value="5">bis zu 5</option><option :value="25">bis zu 25</option><option :value="0">beliebig viele</option></select></label>
          <label>Gültig<select v-model.number="form.days" class="select"><option :value="1">einen Tag</option><option :value="7">eine Woche</option><option :value="30">30 Tage</option><option :value="365">ein Jahr</option></select></label>
        </div>
        <fieldset v-if="groups.length" class="rmm-actions"><legend class="label">Gleich in diese Gruppen</legend>
          <label v-for="g in groups" :key="g.id"><input v-model="form.group_ids" type="checkbox" :value="g.id" /> {{ g.name }}</label></fieldset>
        <label v-if="form.user_email && options.mail"><input v-model="form.send_mail" type="checkbox" /> Einladung gleich per E-Mail schicken</label>
        <p v-else-if="form.user_email" class="rmm-muted">Der Mailversand ist noch nicht eingerichtet (Einstellungen → E-Mail). Der Link lässt sich trotzdem kopieren und selbst schicken.</p>
        <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy || !kind || !!kind.blocked">{{ busy ? 'Lege an …' : form.user_email && form.send_mail && options.mail ? 'Einladung schicken' : 'Einladung anlegen' }}</button></div>
        <p v-if="problem" class="rmm-note is-error">{{ problem }} <router-link v-if="problem.includes('Einrichtung')" to="/mdm/setup">Zur Einrichtung</router-link></p>
      </div>
    </form>

    <section v-if="fresh" class="card en-gap" aria-live="polite">
      <div class="card-header"><h2 class="card-title">Einladung ist fertig</h2></div>
      <div class="card-body en-fresh">
        <img :src="fresh.provisioning_qr || fresh.qr" :alt="fresh.provisioning_qr ? 'QR-Code für den Startbildschirm des Android-Geräts' : 'QR-Code mit dem Link zur Registrierung'" :width="fresh.provisioning_qr ? 320 : 220" :height="fresh.provisioning_qr ? 320 : 220" />
        <div class="space-y-3 text-sm">
          <p v-if="fresh.mailed" class="rmm-note is-ok">Die Einladung ist per E-Mail an {{ fresh.user_email }} unterwegs.</p>
          <p v-else-if="fresh.mail_error" class="rmm-note is-warning">{{ fresh.mail_error }}</p>
          <p><strong>Jetzt kopieren</strong> – Link und Code zeigt RIMPERIO nur dieses eine Mal.{{ fresh.again ? ' Der alte Link gilt nicht mehr.' : '' }}</p>
          <p class="rmm-code en-url">{{ fresh.url }}</p>
          <div class="rmm-actions"><button class="btn btn-primary btn-sm" @click="copy">{{ copied ? 'Kopiert' : 'Link kopieren' }}</button></div>
          <div v-if="current" class="en-live"><strong>Stand am Gerät</strong><MdmProgress :row="current" /></div>
          <template v-if="fresh.channel === 'owner'">
            <ol><li>Neues oder zurückgesetztes Gerät einschalten und auf dem Begrüßungsbildschirm sechsmal auf dieselbe Stelle tippen.</li><li>Den QR-Code scannen – er steht auch auf der Seite hinter dem Link – und den Schritten am Gerät folgen.</li><li>Das Gerät erscheint danach unter <router-link to="/mdm/devices">Geräte</router-link>.</li></ol>
            <p class="rmm-note is-warning"><strong>Lehnt das Gerät die App ab?</strong> Google lässt bei dieser Einrichtung nur Verwaltungs-Apps zu, die es geprüft hat. Bis RIMPERIO freigegeben ist, können Geräte mit Google Play Protect den QR-Code ablehnen. Dann geht es über das USB-Kabel – das klappt auch bei einem Gerät, das schon läuft, solange kein Konto darauf eingerichtet ist:</p>
            <details><summary class="label">Einrichten über das USB-Kabel (adb)</summary><ol><li><a class="link" href="/api/mdm/android/agent.apk">Verwaltungs-App laden</a> und am Gerät USB-Debugging einschalten.</li><li>Am Computer nacheinander ausführen:<pre class="rmm-code en-url">{{ fresh.adb.join('\n') }}</pre></li><li>Am Gerät auf „Anmelden“ tippen.</li></ol></details>
          </template>
          <ol v-else-if="fresh.channel === 'work'"><li>Link auf dem Android-Gerät öffnen und die Verwaltungs-App laden. Android fragt, ob der Browser Apps installieren darf.</li><li>Danach auf derselben Seite „Jetzt anmelden“ antippen. Das Gerät richtet ein Arbeitsprofil ein.</li><li>Firmen-Apps tragen danach einen kleinen Koffer im Symbol.</li></ol>
          <template v-else-if="fresh.channel === 'app'">
            <ol><li>Link auf dem Android-Gerät öffnen, die Verwaltungs-App laden und installieren.</li><li>Auf derselben Seite „Jetzt anmelden“ antippen. Es entsteht kein Arbeitsprofil. Liegt noch eines von einem früheren Versuch auf dem Gerät, hilft die App beim Entfernen.</li><li>In der App die Freigaben einschalten, die sie dann auflistet.</li></ol>
          </template>
          <ol v-else-if="fresh.channel === 'user'"><li>Auf dem iPhone: Einstellungen → Allgemein → VPN und Geräteverwaltung.</li><li>„Beim Arbeits- oder Schulaccount anmelden“ antippen und den Account {{ fresh.user_email }} eingeben.</li><li>Code eingeben: <strong class="rmm-code">{{ fresh.token }}</strong></li></ol>
          <ol v-else><li>Link in Safari öffnen (oder QR-Code mit der Kamera lesen) und das Profil laden.</li><li>In den Einstellungen „Profil geladen“ antippen und installieren.</li><li>Das Gerät erscheint nach etwa einer Minute unter <router-link to="/mdm/devices">Geräte</router-link>.</li></ol>
        </div>
      </div>
    </section>

    <section class="card en-gap"><div class="card-header"><h2 class="card-title">Einladungen</h2></div>
      <div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Für</th><th>Art</th><th>Stand</th><th>Benutzt</th><th>Gültig bis</th><th></th></tr></thead>
        <tbody><tr v-for="e in rows" :key="e.id"><td>{{ e.label || e.user_name || e.user_email || `Nr. ${e.id}` }} <span v-if="childName(e)" class="badge badge-primary">{{ childName(e) }}</span><div class="rmm-muted">{{ e.user_email }}</div></td>
          <td>{{ e.channel_label }}</td><td class="en-state"><MdmProgress :row="e" /></td><td>{{ e.uses }}{{ e.max_uses ? ` von ${e.max_uses}` : '' }}</td>
          <td>{{ day(e.expires_at) }}<div v-if="e.blocked" class="rmm-muted">{{ e.blocked }}</div></td>
          <td class="en-right"><button v-if="auth.isAdmin && e.renewable" class="btn btn-ghost btn-sm" :disabled="busy" title="Der alte Link gilt danach nicht mehr" @click="again(e)">{{ e.user_email && options?.mail ? 'Erneut schicken' : 'Neuer Link' }}</button>
            <button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="revoke(e)">{{ e.blocked.includes('zurückgezogen') ? 'Löschen' : 'Zurückziehen' }}</button></td></tr>
          <tr v-if="!rows.length"><td colspan="6" class="rmm-muted">Noch keine Einladung.</td></tr></tbody></table></div></section>

    <section class="card"><div class="card-header"><h2 class="card-title">Welche Registrierung kann was?</h2></div>
      <div class="rmm-table-wrap"><table class="table"><thead><tr><th>iPhone und iPad</th><th>Profil von Hand</th><th>Betreut (Apple Business oder Configurator)</th><th>Privates iPhone</th></tr></thead>
        <tbody><tr v-for="r in MATRIX" :key="r[0]"><th scope="row">{{ r[0] }}</th><td v-for="(c, i) in r.slice(1)" :key="i">{{ c }}</td></tr></tbody></table></div>
      <div class="card-body text-sm"><p><strong>Betreut</strong> ist ein iPhone nur, wenn es so eingerichtet wurde: entweder über <strong>Apple Business</strong> (kostenlos für Firmen) oder einmal am Mac mit dem <strong>Apple Configurator</strong>. Der setzt das Gerät dabei zurück – vorher sichern. Als Server dort den Link aus einer Einladung eintragen.</p></div>
      <div class="rmm-table-wrap"><table class="table"><thead><tr><th>Android</th><th>Vollständig verwaltet</th><th>Arbeitsprofil</th><th>Ohne Arbeitsprofil</th></tr></thead>
        <tbody><tr v-for="r in ANDROID_MATRIX" :key="r[0]"><th scope="row">{{ r[0] }}</th><td v-for="(c, i) in r.slice(1)" :key="i">{{ c }}</td></tr></tbody></table></div></section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import MdmProgress from '../../components/mdm/MdmProgress.vue'
import { day } from '../../utils/mdm'
import { every } from '../../utils/poll'

const MATRIX = [
  ['WLAN, Mail, VPN, Code-Vorgaben', 'ja', 'ja', 'ja (Code eingeschränkt)'],
  ['Apps installieren', 'mit Rückfrage', 'von selbst', 'mit Rückfrage'],
  ['Kamera, App Store, Safari sperren', 'teils', 'ja', 'nein'],
  ['Kiosk, Verloren-Modus, Standort', 'nein', 'ja', 'nein'],
  ['Alles löschen', 'ja', 'ja', 'nein, nur Firmendaten'],
  ['Person kann die Verwaltung entfernen', 'ja', 'abschaltbar', 'ja'],
]
const ANDROID_MATRIX = [
  ['Gedacht für', 'Geräte, die uns gehören', 'private Geräte mit Firmen-Apps', 'Handys in Benutzung, ohne getrennten Bereich'],
  ['Einrichten', 'beim ersten Einschalten (QR-Code) oder per USB-Kabel', 'jederzeit, per Link', 'jederzeit, per Link'],
  ['WLAN, Zertifikate, Code-Vorgaben', 'ja', 'ja', 'nein'],
  ['Apps installieren und entfernen', 'eigene von selbst', 'eigene von selbst, nur im Arbeitsprofil', 'ja, die Person bestätigt am Gerät'],
  ['Apps sperren, Kindersicherung', 'ja', 'nur Apps im Arbeitsprofil', 'nein'],
  ['Sicherungen (Family)', 'ja', 'nein', 'ja'],
  ['Bildschirm sperren, Ton, Standort', 'ja', 'nur sperren', 'nach Freigabe am Gerät'],
  ['Kiosk, Verloren-Modus, Systemupdates', 'ja', 'nein', 'nein'],
  ['Private Apps und Daten sichtbar', 'Liste der Apps, wenn eingeschaltet', 'nie', 'Liste der Apps, wenn eingeschaltet'],
  ['Alles löschen', 'ja', 'nein, nur das Arbeitsprofil', 'nein'],
]
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const rows = ref([])
const options = ref(null)                  // was es zur Auswahl gibt - dieselbe Liste wie in der App
const groups = computed(() => options.value?.groups || [])
const children = computed(() => options.value?.children || [])
const kinds = computed(() => options.value?.kinds || [])
const kind = computed(() => kinds.value.find(k => k.key === form.kind))
const replaces = ref(null)                 // Gerät, das von einem Arbeitsprofil umgestellt wird
const fresh = ref(null)
const copied = ref(false)
const current = computed(() => fresh.value && rows.value.find(r => r.id === fresh.value.id))
let timer = null
const busy = ref(false)
const error = ref('')
const problem = ref('')
const blank = { kind: '', user_name: '', user_email: '', max_uses: 1, days: 7, group_ids: [], send_mail: true, child_id: null }
const form = reactive({ ...blank })
const wifi = reactive({ wifi_ssid: '', wifi_password: '', system_apps: true })

const childName = e => children.value.find(c => c.id === e.child_id)?.name

async function load() {
  try {
    const [list, known] = await Promise.all([auth.api('/api/mdm/enrollments'), auth.isAdmin ? auth.api('/api/mdm/enrollments/options') : null])
    rows.value = list
    options.value = known
    if (!kind.value) form.kind = (kinds.value.find(k => k.best && !k.blocked) || kinds.value.find(k => !k.blocked))?.key || ''
  } catch (e) { error.value = e.message }
}
async function convert() {
  if (!auth.isAdmin || !/^\d+$/.test(String(route.query.replaces || ''))) return
  try {
    const d = await auth.api(`/api/mdm/devices/${route.query.replaces}`)
    if (!d.convert || !kinds.value.some(k => k.key === 'app')) return
    replaces.value = d
    Object.assign(form, { kind: 'app', user_name: d.user_name, user_email: d.user_email })
  } catch (e) { error.value = e.message }
}
async function choose(mode) {
  busy.value = true
  try { await auth.api('/api/mdm/org', { method: 'PUT', body: { settings: { mode } } }); form.kind = ''; await load() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function create() {
  busy.value = true; problem.value = ''; fresh.value = null; copied.value = false
  const { platform, channel, ownership, child } = kind.value
  try {
    fresh.value = await auth.api('/api/mdm/enrollments', { method: 'POST', body: { platform, channel, ownership, user_name: form.user_name, user_email: form.user_email,
      max_uses: form.max_uses, days: form.days, group_ids: form.group_ids, child_id: child ? form.child_id : null, replaces: replaces.value?.id ?? null,
      options: channel === 'owner' ? { ...wifi } : {}, send_mail: form.send_mail && !!form.user_email && options.value.mail } })
    Object.assign(form, { ...blank, kind: form.kind, group_ids: [] })
    if (replaces.value) { replaces.value = null; router.replace('/mdm/enroll') }
    await load()
  } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function again(e) {
  busy.value = true; error.value = ''; copied.value = false
  try {
    fresh.value = { ...await auth.api(`/api/mdm/enrollments/${e.id}/resend`, { method: 'POST', body: { send_mail: !!e.user_email && options.value.mail } }), again: true }
    window.scrollTo({ top: 0, behavior: 'smooth' })
    await load()
  } catch (err) { error.value = err.message } finally { busy.value = false }
}
async function copy() {
  try { await navigator.clipboard.writeText(fresh.value.url); copied.value = true } catch { problem.value = 'Der Browser erlaubt das Kopieren hier nicht – bitte den Link markieren.' }
}
async function revoke(e) {
  try { await auth.api(`/api/mdm/enrollments/${e.id}`, { method: 'DELETE' }); await load() } catch (err) { error.value = err.message }
}
async function watchProgress() {
  try { rows.value = await auth.api('/api/mdm/enrollments') } catch { /* beim nächsten Mal */ }
}
onMounted(async () => { timer = every(watchProgress, 5000); await load(); await convert() })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.en-gap { margin-bottom: 1rem; }
.en-kinds { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr)); }
.en-kind { display: flex; gap: .6rem; border: 1px solid var(--color-border); border-radius: var(--radius); padding: .75rem; cursor: pointer; }
.en-kind.is-on { border-color: var(--color-primary); background: var(--primary-soft); }
.en-kind.is-off { cursor: default; opacity: .65; }
.en-kind span span { display: block; }
.en-fresh { display: flex; flex-wrap: wrap; gap: 1.5rem; }
.en-fresh img { flex: none; align-self: flex-start; max-width: 100%; height: auto; background: #fff; padding: .5rem; border-radius: var(--radius); }
.en-fresh > div { flex: 1 1 20rem; }
.en-fresh ol { padding-left: 1.2rem; list-style: decimal; }
.en-state { min-width: 14rem; }
.en-live { border: 1px solid var(--color-border); border-radius: var(--radius); padding: .75rem; display: grid; gap: .4rem; }
.en-url { overflow-wrap: anywhere; }
.en-check { align-self: end; }
.en-fresh pre { white-space: pre-wrap; }
.en-right { text-align: right; }
</style>
