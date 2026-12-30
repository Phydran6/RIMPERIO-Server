<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.30.00.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Einrichtung: Enterprise oder Family, Adresse, Push, Apple Business, Vorgaben.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Einrichtung</h1><p class="page-subtitle">Einmal erledigen, danach nur noch das Push-Zertifikat jedes Jahr verlängern.</p></div></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p><p v-if="warning" class="rmm-note is-warning">{{ warning }}</p>
    <template v-if="org">
      <section class="card ms-gap"><div class="card-header"><h2 class="card-title">Enterprise oder Family?</h2></div>
        <div class="card-body space-y-3 text-sm"><div class="ms-modes" role="radiogroup" aria-label="Betriebsart">
          <button v-for="m in MODES" :key="m.key" type="button" role="radio" :aria-checked="chosen && s.mode === m.key" class="ms-mode" :class="{ 'is-on': chosen && s.mode === m.key }" :disabled="!auth.isAdmin || busy" @click="setMode(m.key)"><strong>{{ m.title }}</strong><span class="rmm-muted">{{ m.text }}</span></button></div>
          <p class="rmm-muted">Gilt für diese RIMPERIO-Instanz{{ auth.isProvider ? '; jeder Mandant wählt für sich' : '' }}. Richtlinien, Apps, Updates und Fernbefehle gibt es in beiden. Zurück zu Enterprise geht es erst, wenn weder Kinder noch Sicherungen von Handys da sind.</p>
          <p v-if="s.mode === 'home'" class="rmm-actions"><router-link class="btn btn-secondary btn-sm" to="/mdm/enroll">Familiengerät hinzufügen</router-link><router-link class="btn btn-secondary btn-sm" to="/family">Kindersicherung einrichten</router-link></p></div></section>

      <form v-if="s.mode === 'home'" class="card ms-gap" @submit.prevent="save"><div class="card-header"><h2 class="card-title">Sicherungen</h2>
          <button v-if="auth.isAdmin && gaps.length" type="button" class="btn btn-primary btn-sm" :disabled="busy" @click="all">Alles sichern</button></div>
        <fieldset :disabled="!auth.isAdmin" class="card-body space-y-3 text-sm">
          <p><label><input v-model="s.app_backup" type="checkbox" /> Android-Handys der Familie täglich sichern: alle Apps mit ihren Rechten</label><br /><span class="rmm-muted">Nur im WLAN und am Ladekabel. Es wird nur übertragen, was sich geändert hat. Was hier neu dazukommt, muss die Person am Handy erst erlauben.</span></p>
          <template v-if="s.app_backup">
            <p><label><input v-model="s.backup_files" type="checkbox" /> auch die Dateien der Apps</label><br /><span class="rmm-muted">Etwa die eigene Sicherung von WhatsApp. Am Handy einmal den Dateizugriff einschalten – das verlangt Android.</span></p>
            <p><label><input v-model="s.backup_media" type="checkbox" :disabled="s.backup_all_files" /> auch Bilder und Videos</label><br /><span class="rmm-muted">Aus Versehen gelöscht? Dann lassen sie sich einzeln zurückholen. Administratoren können die Bilder ansehen – sagen Sie das den Personen vorher; es steht auch auf dem Gerät.</span></p>
            <p><label><input v-model="s.backup_all_files" type="checkbox" @change="s.backup_media ||= s.backup_all_files" /> auch alle übrigen Dateien</label><br /><span class="rmm-muted">Der ganze freigegebene Speicher: Downloads, Dokumente, Musik, dazu Bilder und Videos aus Messengern.</span></p>
            <fieldset v-if="kinds.length"><legend class="label">Persönliches</legend>
              <p v-for="k in kinds" :key="k.key"><label><input v-model="s.backup_data" type="checkbox" :value="k.key" /> {{ k.label }}</label> <span class="rmm-muted">– {{ k.text }}</span></p></fieldset>
            <p><label><input v-model="s.backup_self" type="checkbox" /> jeder darf auf dem eigenen Handy selbst zurückholen</label><br /><span class="rmm-muted">In „MDM RIMPERIO“ unter „Sicherung“. Auf Kindergeräten geht das nie.</span></p>
            <p><label>Ablageort <select v-model.number="s.backup_target" class="select ms-auto"><option :value="0">dieser Server</option><option v-for="t in places" :key="t.id" :value="t.id">{{ t.name }} ({{ t.kind_label }})</option></select></label><br />
              <span class="rmm-muted">Mit einem Ort außerhalb ist der Server nur Durchgang: Jede Datei geht verschlüsselt dorthin und wird hier gelöscht, auch was jetzt schon hier liegt. Orte anlegen: <router-link to="/backups/targets">Backup → Orte</router-link>. Beim Wechsel zieht nichts zurück; was an einem Ort liegt, bleibt dort und lässt sich weiter zurückholen.</span></p>
            <div class="rmm-form"><label>Stände je App<input v-model.number="s.backup_keep" class="input" type="number" min="1" max="20" /></label><label>Apps: höchstens … GB je Handy<input v-model.number="s.backup_quota_gb" class="input" type="number" min="1" max="2000" /></label>
              <template v-if="s.backup_media || s.backup_all_files"><label>Bilder und Dateien: höchstens … GB je Handy<input v-model.number="s.backup_media_gb" class="input" type="number" min="1" max="10000" /></label><label>Am Handy Gelöschtes aufheben (Tage)<input v-model.number="s.backup_media_days" class="input" type="number" min="1" max="3650" /></label></template>
              <label v-if="s.backup_media && !s.backup_all_files" class="is-wide">Ordner für Bilder und Videos (je Zeile einer)<textarea v-model="mediaFolders" class="input rmm-code" rows="3" /><span class="rmm-muted">DCIM ist die Kamera, Pictures enthält meist auch Bildschirmfotos. Bilder aus WhatsApp liegen unter Android/media/com.whatsapp/WhatsApp/Media.</span></label>
              <label v-if="s.backup_files" class="is-wide">Weitere Ordner von Apps (je Zeile: Paketname = Ordner)<textarea v-model="folders" class="input rmm-code" rows="3" placeholder="org.thoughtcrime.securesms = Signal/Backups" /><span class="rmm-muted">Für Apps, die ihre Sicherung in einen eigenen Ordner legen. Der Ordner zählt ab dem Speicher des Geräts, also ohne /sdcard.</span></label></div>
          </template>
          <p class="rmm-muted">Auf diesem Server liegt Persönliches verschlüsselt, Apps, Bilder und Dateien unverschlüsselt. An einem Ablageort außerhalb ist alles verschlüsselt. Die RIMPERIO-Sicherung enthält die Dateien nicht. Eine zusätzliche Kopie an weitere Orte bringt ein <router-link to="/backups/jobs?new=mdm_device">Backup-Auftrag je Gerät</router-link>.</p>
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="busy">Speichern</button></fieldset></form>

      <form class="card ms-gap" @submit.prevent="save"><div class="card-header"><h2 class="card-title">Grunddaten</h2></div>
        <div class="card-body space-y-3 text-sm"><fieldset :disabled="!auth.isAdmin" class="rmm-form">
          <label>{{ s.mode === 'home' ? 'Name (steht auf den Geräten)' : 'Name der Firma (steht auf den Geräten)' }}<input v-model="org.name" class="input" /></label>
          <label>Telefon für Hilfe<input v-model="org.phone" class="input" /></label><label>Mailadresse für Hilfe<input v-model="org.email" class="input" type="email" /></label><label>Hilfeseite<input v-model="s.support_url" class="input" placeholder="https://…" /></label>
          <label class="is-wide">Adresse dieses Servers für die Geräte<input v-model="org.server_url" class="input" :placeholder="org.effective_url || 'https://rimperio.example.de'" />
            <span class="rmm-muted">Muss von überall erreichbar sein, auch aus dem Mobilfunknetz, und ein gültiges Zertifikat haben. Registrierte Geräte behalten diese Adresse für immer – also bitte eine, die bleibt.</span></label>
          <label class="is-wide">Text auf der Registrierungsseite<textarea v-model="org.note" class="input" rows="2" /></label></fieldset>
          <details><summary class="label">Eigene Zertifizierungsstelle (ohne Let’s Encrypt)</summary><p class="rmm-muted">Hat der Server ein Zertifikat aus dem eigenen Homelab, hier dessen Stammzertifikat (PEM) eintragen – es kommt mit ins Profil. Android-Geräte bekommen es über den QR-Code.</p><textarea v-model="s.tls_ca" class="input rmm-code" rows="4" :disabled="!auth.isAdmin" placeholder="-----BEGIN CERTIFICATE-----" /></details>
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="busy">Speichern</button></div></form>

      <MdmPush @changed="load" />
      <MdmAndroid />
      <MdmAppleBusiness v-if="s.mode !== 'home' || showBusiness" />
      <p v-else class="ms-gap"><button class="btn btn-ghost btn-sm" @click="showBusiness = true">Apple Business anzeigen (nur für Firmen und Selbstständige)</button></p>

      <form class="card" @submit.prevent="save"><div class="card-header"><h2 class="card-title">Vorgaben</h2></div>
        <fieldset :disabled="!auth.isAdmin" class="card-body space-y-3 text-sm">
          <p><label><input v-model="s.approval" type="checkbox" /> Zurücksetzen und Abmelden erst nach Freigabe durch einen zweiten Administrator</label></p>
          <p><label>Standort abfragen <select v-model="s.location" class="select ms-auto"><option value="never">nie</option><option value="lost">nur im Verloren-Modus</option><option value="always">wenn das Gerät es zulässt</option></select></label><br /><span class="rmm-muted">iPhones geben ihren Standort nur im Verloren-Modus heraus – das legt Apple fest.</span></p>
          <p><label><input v-model="s.android_live" type="checkbox" /> Android-Geräte halten dauernd eine Verbindung offen, damit Befehle sofort ankommen</label><br /><span class="rmm-muted">Die App läuft dann ununterbrochen, das kostet Akku. Aus: Sie meldet sich etwa alle 15 Minuten (im Ruhezustand später) und ruht dazwischen. Dann kommen auch „Sperren“ und „Verloren“ erst mit der nächsten Meldung an. Kindergeräte mit voller Verwaltung erfahren eine Pause trotzdem sofort, solange der Bildschirm an ist.</span></p>
          <p><label><input v-model="s.company_apps" type="checkbox" /> auf eigenen Geräten alle installierten Apps auflisten</label></p>
          <p><label><input v-model="s.personal_apps" type="checkbox" /> auch auf Geräten der Personen alle Apps auflisten</label><br /><span class="rmm-muted">Sagt etwas über das Privatleben. In Firmen vorher mit Betriebsrat oder Datenschutz klären.</span></p>
          <p><label><input v-model="s.details" type="checkbox" /> auf eigenen Android-Geräten alles einlesen, was das Gerät hergibt</label><br /><span class="rmm-muted">Netz, SIM, Sensoren, Akku, Einstellungen, Konten, Rechte der Apps. Keine Nachrichten, Fotos oder Passwörter.</span></p>
          <p><label><input v-model="s.device_logs" type="checkbox" /> Logs von vollständig verwalteten Android-Geräten mitschreiben</label><br /><span class="rmm-muted">Entsperren, App-Starts, Installationen, USB, Zertifikate und das Protokoll der Verwaltungs-App. Zeigt, wann jemand das Gerät benutzt – in Firmen vorher klären.</span></p>
          <p v-if="s.device_logs"><label><input v-model="s.network_logs" type="checkbox" /> dazu jede Netzwerkverbindung: welche App spricht mit welcher Adresse</label><br /><span class="rmm-muted">Verrät, was jemand aufruft. Android weist die Person am Gerät darauf hin.</span></p>
          <p><label><input v-model="s.notify_unenroll" type="checkbox" /> melden, wenn sich ein Gerät abmeldet</label></p>
          <div class="rmm-form"><label>Bestand abfragen alle … Stunden<input v-model.number="s.inventory_hours" class="input" type="number" min="1" max="168" /></label><label>Alarm ohne Kontakt nach … Tagen<input v-model.number="s.offline_days" class="input" type="number" min="1" max="90" /></label><label v-if="s.device_logs">Logs aufheben (Tage)<input v-model.number="s.logs_days" class="input" type="number" min="1" max="365" /></label><label>Verlauf aufheben (Tage)<input v-model.number="s.events_days" class="input" type="number" min="30" max="3650" /></label></div>
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" :disabled="busy">Speichern</button></fieldset></form>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import MdmAndroid from '../../components/mdm/MdmAndroid.vue'
import MdmAppleBusiness from '../../components/mdm/MdmAppleBusiness.vue'
import MdmPush from '../../components/mdm/MdmPush.vue'
import { backupGaps, everything } from '../../utils/mdm'

const MODES = [
  { key: 'company', title: 'Enterprise', text: 'Für Firmen: strenge Vorlagen, Regeln mit Folgen, Apple Business, Freigabe durch eine zweite Person. Private Apps und Daten der Mitarbeiter bleiben verborgen. Keine Kindersicherung, keine Sicherungen der Handys.' },
  { key: 'home', title: 'Family', text: 'Für zu Hause, zwei Bereiche: Familiengeräte verwalten und sichern, nie mit Arbeitsprofil. Und Geräte der Kinder mit Zeiten und Regeln schützen.' },
]
const auth = useAuthStore()
const org = ref(null)
const chosen = ref(false)
const showBusiness = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const warning = ref('')
const folders = ref('')
const mediaFolders = ref('')
const kinds = ref([])
const places = ref([])
const s = computed(() => org.value.settings)
const gaps = computed(() => (kinds.value.length ? backupGaps(s.value, kinds.value) : []))
function take(value) {
  org.value = value
  mediaFolders.value = (value.settings.backup_media_folders || []).join('\n')
  folders.value = Object.entries(value.settings.backup_folders || {}).flatMap(([app, list]) => list.map(f => `${app} = ${f}`)).join('\n')
}
function readFolders() {
  const out = {}
  for (const line of folders.value.split('\n').map(l => l.trim()).filter(Boolean)) {
    const at = line.indexOf('=')
    if (at < 1) throw new Error(`Weitere Ordner: „${line}“ – bitte so schreiben: Paketname = Ordner`)
    ;(out[line.slice(0, at).trim()] ||= []).push(line.slice(at + 1).trim())
  }
  return out
}
async function load() {
  try {
    const [o, view] = await Promise.all([auth.api('/api/mdm/org'), auth.api('/api/mdm/overview')])
    take(o); chosen.value = !!view.steps.find(x => x.key === 'mode')?.done
    if (auth.isAdmin) {
      kinds.value = (await auth.api('/api/mdm/backups')).kinds
      const id = o.settings.backup_target
      places.value = (await auth.api('/api/backups/targets')).filter(t => t.id === id || (t.enabled && !t.deprecated))
    }
  } catch (e) { error.value = e.message }
}
async function put(body, text) {
  busy.value = true; error.value = ''; notice.value = ''; warning.value = ''
  try { const out = await auth.api('/api/mdm/org', { method: 'PUT', body }); warning.value = out.warning || ''; notice.value = text; take(out) } catch (e) { error.value = e.message } finally { busy.value = false; window.scrollTo({ top: 0, behavior: 'smooth' }) }
}
async function setMode(mode) { await put({ settings: { mode } }, mode === 'home' ? 'Family ist eingestellt.' : 'Enterprise ist eingestellt.'); if (!error.value) { chosen.value = true; window.dispatchEvent(new Event('rimperio:mdm-mode')) } }
async function all() { await put({ settings: everything(kinds.value) }, 'Alles eingeschaltet. Auf den Handys erscheint gleich eine Nachfrage.') }
async function save() {
  let backup_folders
  try { backup_folders = readFolders() } catch (e) { error.value = e.message; window.scrollTo({ top: 0, behavior: 'smooth' }); return }
  await put({ name: org.value.name, phone: org.value.phone, email: org.value.email, note: org.value.note, server_url: org.value.server_url,
    settings: { ...Object.fromEntries(Object.entries(s.value).filter(([k]) => k !== 'mode')), backup_folders,
      backup_media_folders: mediaFolders.value.split('\n').map(l => l.trim()).filter(Boolean) } }, 'Gespeichert.')
}
onMounted(load)
</script>

<style scoped>
.ms-gap { margin-bottom: 1rem; }
.ms-modes { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr)); }
.ms-mode { display: flex; flex-direction: column; text-align: left; border: 1px solid var(--color-border); border-radius: var(--radius); padding: 1rem; }
.ms-mode.is-on { border-color: var(--color-primary); background: var(--primary-soft); }
.ms-mode strong, .ms-mode span { display: block; }
.ms-auto { width: auto; display: inline-block; }
fieldset { border: 0; min-width: 0; }
</style>
