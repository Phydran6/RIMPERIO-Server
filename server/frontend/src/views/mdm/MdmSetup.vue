<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Einrichtung: Firma oder Zuhause, Adresse, Push, Apple Business, Vorgaben.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Einrichtung</h1><p class="page-subtitle">Einmal erledigen, danach nur noch das Push-Zertifikat jedes Jahr verlängern.</p></div></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p><p v-if="warning" class="rmm-note is-warning">{{ warning }}</p>
    <template v-if="org">
      <section class="card ms-gap"><div class="card-header"><h2 class="card-title">Firma oder Zuhause?</h2></div>
        <div class="card-body space-y-3 text-sm"><div class="ms-modes" role="radiogroup" aria-label="Betriebsart">
          <button v-for="m in MODES" :key="m.key" type="button" role="radio" :aria-checked="chosen && s.mode === m.key" class="ms-mode" :class="{ 'is-on': chosen && s.mode === m.key }" :disabled="!auth.isAdmin || busy" @click="setMode(m.key)"><strong>{{ m.title }}</strong><span class="rmm-muted">{{ m.text }}</span></button></div>
          <p class="rmm-muted">Es fehlt in keiner Betriebsart eine Funktion – es ändern sich nur Vorlagen, Vorgaben und Wortwahl. Wechseln geht jederzeit.</p>
          <p><router-link to="/family">Kindersicherung für die Familie einrichten</router-link></p></div></section>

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
          <p><label><input v-model="s.android_instant" type="checkbox" /> Android-Geräte halten eine Verbindung offen, damit Befehle sofort ankommen</label><br /><span class="rmm-muted">Kostet etwas Akku. Aus: Die Geräte melden sich etwa alle 15 Minuten.</span></p>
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

const MODES = [
  { key: 'company', title: 'Firma', text: 'Strengere Vorlagen, Regeln mit Folgen, Apple Business, Freigabe durch eine zweite Person. Private Daten der Mitarbeiter bleiben verborgen.' },
  { key: 'home', title: 'Zuhause und Homelab', text: 'Einfache Vorlagen für WLAN, eigenen DNS und Updates. Keine Freigaben, weniger Fachwörter.' },
]
const auth = useAuthStore()
const org = ref(null)
const chosen = ref(false)
const showBusiness = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const warning = ref('')
const s = computed(() => org.value.settings)
async function load() {
  try {
    const [o, view] = await Promise.all([auth.api('/api/mdm/org'), auth.api('/api/mdm/overview')])
    org.value = o; chosen.value = !!view.steps.find(x => x.key === 'mode')?.done
  } catch (e) { error.value = e.message }
}
async function put(body, text) {
  busy.value = true; error.value = ''; notice.value = ''; warning.value = ''
  try { const out = await auth.api('/api/mdm/org', { method: 'PUT', body }); warning.value = out.warning || ''; notice.value = text; org.value = out } catch (e) { error.value = e.message } finally { busy.value = false; window.scrollTo({ top: 0, behavior: 'smooth' }) }
}
async function setMode(mode) { await put({ settings: { mode } }, mode === 'home' ? 'Eingestellt für Zuhause.' : 'Eingestellt für eine Firma.'); if (!error.value) chosen.value = true }
const save = () => put({ name: org.value.name, phone: org.value.phone, email: org.value.email, note: org.value.note, server_url: org.value.server_url,
  settings: Object.fromEntries(Object.entries(s.value).filter(([k]) => k !== 'mode')) }, 'Gespeichert.')
onMounted(load)
</script>

<style scoped>
.ms-gap { margin-bottom: 1rem; }
.ms-modes { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr)); }
.ms-mode { text-align: left; border: 1px solid var(--color-border); border-radius: var(--radius); padding: 1rem; }
.ms-mode.is-on { border-color: var(--color-primary); background: var(--primary-soft); }
.ms-mode strong, .ms-mode span { display: block; }
.ms-auto { width: auto; display: inline-block; }
fieldset { border: 0; min-width: 0; }
</style>
